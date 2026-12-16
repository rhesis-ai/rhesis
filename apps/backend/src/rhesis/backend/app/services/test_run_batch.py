"""Start a batch of test runs: one per test set and experiment version, sharing a batch id.

The quota and job slots are checked for the whole batch, and every run is created (its
models checked, its experiment resolved) before any is queued, so a refusal starts nothing.
"""

import logging
import uuid
from datetime import datetime
from itertools import product
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud import test_run as test_run_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.entity_counts import attach_counts
from rhesis.backend.app.schemas.tag import TagRead
from rhesis.backend.app.schemas.test_run_batch import (
    MAX_BATCH_RUNS,
    BatchExperiment,
    TestRunBatchCreate,
    TestRunBatchSummary,
)
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest
from rhesis.backend.app.services.job_capacity import enforce_job_capacity
from rhesis.backend.app.services.run_config import (
    RunConfigKey,
    build_parameters_ref,
    build_run_config,
)
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.test_run_launch import RunTrigger, launch_runs
from rhesis.backend.app.services.test_set import (
    NothingToRun,
    count_test_set_tests,
    enforce_test_execution_quota,
    resolve_execution_targets,
    resolve_metrics_source,
    tagged_test_filter,
    tagged_test_match,
)
from rhesis.backend.app.utils.name_generator import generate_memorable_name

logger = logging.getLogger(__name__)


class BatchTargets(NamedTuple):
    """What a batch would run, and what it would leave out."""

    test_sets: List[models.TestSet]
    #: (test set name, why it has nothing to run), in the order they were considered.
    skipped: List[Tuple[str, str]]


def resolve_batch_test_sets(
    db: Session, user: models.User, request: TestRunBatchCreate
) -> BatchTargets:
    """The batch's test sets, each checked the way a single run checks it.

    A set with nothing to run is left out rather than refusing the whole batch: a tag
    collects sets that change on their own, and one of them going empty should not stop
    the rest. What was left out is reported so nobody has to infer it from a count.
    """
    if request.test_set_tag is not None:
        candidates = [
            str(test_set.id)
            for test_set in test_set_crud.get_test_sets_tagged(db, request.test_set_tag)
        ]
        if not candidates:
            raise ValueError(f"No test sets carry the tag: {request.test_set_tag}.")
    else:
        candidates = list(dict.fromkeys(str(test_set_id) for test_set_id in request.test_set_ids))

    test_sets: List[models.TestSet] = []
    skipped: List[Tuple[str, str]] = []
    problems = []
    for identifier in candidates:
        try:
            test_set, _ = resolve_execution_targets(
                db,
                identifier,
                request.endpoint_id,
                user,
                request.run_settings.tests_tagged,
                request.run_settings.tests_tagged_match,
            )
            test_sets.append(test_set)
        except NothingToRun as exc:
            name = test_set_crud.get_test_set_name(db, uuid.UUID(identifier)) or identifier
            skipped.append((name, str(exc)))
        except ValueError as exc:
            problems.append(str(exc))
    if problems:
        raise ValueError(" ".join(problems))
    if not test_sets:
        raise ValueError(
            "No test set in this batch has anything to run. "
            + " ".join(reason for _, reason in skipped)
        )
    return BatchTargets(test_sets, skipped)


def _batch_attributes(
    batch_id: str,
    name: str,
    size: int,
    index: int,
    request: TestRunBatchCreate,
    skipped: List[Tuple[str, str]] = (),
) -> Dict[str, Any]:
    attributes: Dict[str, Any] = {
        "batch_id": batch_id,
        "batch_name": name,
        "batch_size": size,
        "batch_index": index,
    }
    if skipped:
        attributes["batch_skipped"] = [{"test_set": name, "reason": why} for name, why in skipped]
    if request.experiments:
        attributes["batch_experiments"] = [
            {"experiment_id": str(e.experiment_id), "version": e.version}
            for e in request.experiments
        ]
    if request.test_set_tag is not None:
        attributes["batch_set_tag"] = request.test_set_tag
    return attributes


def start_batch(
    db: Session,
    user: models.User,
    request: TestRunBatchCreate,
    *,
    trigger: RunTrigger | None = None,
    scheduled_for: datetime | None = None,
) -> Dict[str, Any]:
    """Start every run of the batch the request describes, or none."""
    settings = request.run_settings
    metrics = run_metric_entries(db, str(user.organization_id), settings.metrics)
    shared = build_run_config(
        execution_options=settings.execution_options,
        metrics=metrics,
        tests_tagged=settings.tests_tagged,
        tests_tagged_match=settings.tests_tagged_match,
        execution_model_id=settings.execution_model_id,
        evaluation_model_id=settings.evaluation_model_id,
    )
    return _start(db, user, request, shared, trigger=trigger, scheduled_for=scheduled_for)


def _member_run_config(
    db: Session,
    user: models.User,
    shared: Dict[str, Any],
    test_set: models.TestSet,
    experiment: Optional[BatchExperiment],
) -> Dict[str, Any]:
    """One member's settings: the batch's, with its set's metrics and its experiment's version."""
    run_config = dict(shared)
    run_config[RunConfigKey.METRICS_SOURCE.value] = resolve_metrics_source(
        db, test_set.id, run_config.get(RunConfigKey.METRICS.value)
    )
    if experiment is not None:
        run_config[RunConfigKey.PARAMETERS_REF.value] = {
            **(shared.get(RunConfigKey.PARAMETERS_REF.value) or {}),
            **build_parameters_ref(experiment.experiment_id, experiment.version),
        }
    return run_config


def _start(
    db: Session,
    user: models.User,
    request: TestRunBatchCreate,
    shared: Dict[str, Any],
    *,
    trigger: RunTrigger | None = None,
    scheduled_for: datetime | None = None,
    schedule_id: uuid.UUID | None = None,
) -> Dict[str, Any]:
    """Start one run per set and experiment, sharing ``shared`` settings; every run is
    prepared before any is queued. ``schedule_id`` marks them as that schedule's."""
    settings = request.run_settings
    test_sets, skipped = resolve_batch_test_sets(db, user, request)
    experiments: List[Optional[BatchExperiment]] = list(request.experiments) or [None]
    size = len(test_sets) * len(experiments)
    if size > MAX_BATCH_RUNS:
        raise ValueError(
            f"This batch would start {size} runs; a batch can start at most {MAX_BATCH_RUNS}."
        )

    organization_id, user_id = str(user.organization_id), str(user.id)
    tests_per_round = sum(
        count_test_set_tests(
            db, test_set.id, settings.tests_tagged, match=settings.tests_tagged_match
        )
        for test_set in test_sets
    )
    enforce_test_execution_quota(db, organization_id, user_id, tests_per_round * len(experiments))
    enforce_job_capacity(db, organization_id, user_id, slots=size)

    is_batch = size > 1 or request.test_set_tag is not None
    batch_id = str(uuid.uuid4()) if is_batch else None
    batch_name = generate_memorable_name(db, organization_id) if is_batch else None

    members = list(product(test_sets, experiments))
    runs = [
        {
            "test_set": test_set,
            "endpoint_id": request.endpoint_id,
            "run_config": _member_run_config(db, user, shared, test_set, experiment),
            "schedule_id": schedule_id,
            "attributes": (
                _batch_attributes(batch_id, batch_name, size, index, request, skipped)
                if batch_id
                else {}
            ),
            "trigger": trigger,
            "scheduled_for": scheduled_for,
        }
        for index, (test_set, experiment) in enumerate(members)
    ]
    test_runs = launch_runs(db, user, runs)
    logger.info("Started batch of %d runs (batch %s)", size, batch_id)
    return {
        "batch_id": batch_id,
        "name": batch_name,
        "test_set_tag": request.test_set_tag,
        "skipped": [{"test_set": name, "reason": why} for name, why in skipped],
        "members": [
            {
                "test_set_id": test_set.id,
                "test_set_name": test_set.name,
                "experiment_id": experiment.experiment_id if experiment else None,
                "version": experiment.version if experiment else None,
                "test_run_id": test_run.id,
                "test_run_name": test_run.name,
            }
            for (test_set, experiment), test_run in zip(members, test_runs, strict=True)
        ],
    }


# --- schedules --------------------------------------------------------------------------------


def batch_request(
    test_set_tag: str, endpoint_id: uuid.UUID, settings: TestSetExecutionRequest
) -> TestRunBatchCreate:
    """The batch a schedule's settings start. An experiment becomes the batch's one experiment."""
    experiments = (
        [BatchExperiment(experiment_id=settings.experiment_id, version=settings.version)]
        if settings.experiment_id
        else []
    )
    shared = settings.model_copy(update={"experiment_id": None, "version": None})
    return TestRunBatchCreate(
        test_set_tag=test_set_tag,
        endpoint_id=endpoint_id,
        experiments=experiments,
        run_settings=shared,
    )


def start_schedule_runs(
    db: Session,
    schedule: models.TestRunSchedule,
    user: models.User,
    *,
    trigger: RunTrigger,
    scheduled_for: datetime | None = None,
) -> Dict[str, Any]:
    """Start what a schedule runs, marked as the schedule's: its test set's run, or a batch
    over the sets carrying its tag. Each run gets a copy of the schedule's settings."""
    run_config = dict(schedule.run_config or {})
    request = TestRunBatchCreate(
        test_set_ids=[schedule.test_set_id] if schedule.test_set_id else None,
        test_set_tag=schedule.test_set_tag,
        endpoint_id=schedule.endpoint_id,
        run_settings=TestSetExecutionRequest(
            tests_tagged=tagged_test_filter(run_config),
            tests_tagged_match=tagged_test_match(run_config),
        ),
    )
    return _start(
        db,
        user,
        request,
        run_config,
        trigger=trigger,
        scheduled_for=scheduled_for,
        schedule_id=schedule.id,
    )


# --- reading a batch --------------------------------------------------------------------------

RUNNING_STATUSES = {"Queued", "Progress"}
PROBLEM_STATUSES = {"Failed", "Partial", "Cancelled"}


def batch_status(statuses: list[str | None]) -> str:
    """One status for the batch: running until every run ends, Failed only if all failed."""
    if any(s in RUNNING_STATUSES or s is None for s in statuses):
        return "Progress" if any(s == "Progress" for s in statuses) else "Queued"
    if statuses and all(s == "Failed" for s in statuses):
        return "Failed"
    if any(s in PROBLEM_STATUSES for s in statuses):
        return "Partial"
    return "Completed"


def _totals(runs: Iterable[models.TestRun], stats: dict, usage: dict) -> Dict[str, Any]:
    totals = {"total_tests": 0, "results": 0, "passed": 0, "failed": 0, "errors": 0}
    cost = 0.0
    for run in runs:
        run_stats = stats.get(str(run.id)) or {}
        totals["total_tests"] += int((run.attributes or {}).get("total_tests") or 0)
        totals["results"] += run_stats.get("total", 0)
        for key in ("passed", "failed", "errors"):
            totals[key] += run_stats.get(key, 0)
        cost += float((usage.get(str(run.id)) or {}).get("total_cost_usd") or 0)
    return totals | {"total_cost_usd": cost}


def _named(obj) -> Dict[str, Any] | None:
    return {"id": obj.id, "name": getattr(obj, "name", None)} if obj is not None else None


def _test_sets(runs: Iterable[models.TestRun]) -> List[Dict[str, Any]]:
    """The sets a batch ran, each once, in run order."""
    found: Dict[Any, Dict[str, Any]] = {}
    for run in runs:
        if run.test_set is not None:
            found.setdefault(run.test_set.id, _named(run.test_set))
    return list(found.values())


def _experiments(runs: Iterable[models.TestRun]) -> List[Dict[str, Any]]:
    """The experiment versions a batch ran, each once, in run order."""
    found: Dict[tuple, Dict[str, Any]] = {}
    for run in runs:
        if run.experiment_id is None:
            continue
        run_config = run.run_config or {}
        version = run_config.get(RunConfigKey.PARAMETER_VERSION.value)
        found.setdefault(
            (run.experiment_id, version),
            {
                "experiment_id": run.experiment_id,
                "name": run_config.get(RunConfigKey.PARAMETER_EXPERIMENT_NAME.value),
                "version": version,
            },
        )
    return list(found.values())


def _schedule_refs(db: Session, runs: Iterable[models.TestRun]) -> Dict[str, Dict[str, Any]]:
    """The schedule behind each batch, looked up once for the whole page rather than per batch."""
    from rhesis.backend.app.crud.test_run_schedule import schedule_names

    ids = {run.schedule_id for run in runs if run.schedule_id is not None}
    # A schedule that was removed is left out; its runs stay.
    return {
        key: {"id": uuid.UUID(key), "name": name}
        for key, name in schedule_names(db, sorted(ids)).items()
    }


def _summaries(
    db: Session,
    batch_rows: list[tuple[str, datetime]],
    organization_id: str,
    also_run_ids: Sequence[uuid.UUID] = (),
) -> tuple[list[Dict[str, Any]], Dict[str, list], dict, dict]:
    """``also_run_ids`` rides along in the stats and usage queries, so a caller that
    needs them for other runs too doesn't run those rollups a second time."""
    from rhesis.backend.jobs.execution.result_processor import get_test_statistics_for_runs

    runs = test_run_crud.get_batch_runs(db, [batch_id for batch_id, _ in batch_rows])
    run_ids = list(dict.fromkeys([run.id for run in runs] + list(also_run_ids)))
    stats = get_test_statistics_for_runs(db, run_ids, organization_id=organization_id)
    usage = test_run_crud.get_usage_statistics_for_runs(
        db, run_ids, organization_id=organization_id
    )
    schedules = _schedule_refs(db, runs)
    by_batch: Dict[str, list] = {}
    for run in runs:
        by_batch.setdefault((run.attributes or {}).get("batch_id"), []).append(run)

    summaries = []
    for batch_id, created_at in batch_rows:
        members = by_batch.get(batch_id, [])
        if not members:
            continue
        first = members[0]
        attributes = first.attributes or {}
        statuses = [run.status.name if run.status else None for run in members]
        run_config = first.run_config or {}
        summaries.append(
            {
                "batch_id": batch_id,
                "name": attributes.get("batch_name"),
                "created_at": created_at,
                "test_set_tag": attributes.get("batch_set_tag"),
                "skipped": attributes.get("batch_skipped") or [],
                "tests_tagged": tagged_test_filter(run_config),
                "tests_tagged_match": tagged_test_match(run_config).value,
                "status": batch_status(statuses),
                "test_sets": _test_sets(members),
                "experiments": _experiments(members),
                "run_count": len(members),
                "runs_done": sum(1 for s in statuses if s and s not in RUNNING_STATUSES),
                "endpoint": _named(first.endpoint),
                "schedule": schedules.get(str(first.schedule_id)),
                "trigger": attributes.get("trigger") or "manual",
                "scheduled_for": attributes.get("scheduled_for"),
                "totals": _totals(members, stats, usage),
            }
        )
    return summaries, by_batch, stats, usage


def latest_batch_by_schedule(
    db: Session, organization_id: str, schedule_ids: Sequence[uuid.UUID]
) -> Dict[str, Dict[str, Any]]:
    """Each schedule's newest batch by schedule id, for a page of schedules at once."""
    newest = test_run_crud.latest_batch_per_schedule(db, schedule_ids)
    if not newest:
        return {}
    summaries, _, _, _ = _summaries(
        db, [(batch_id, started) for batch_id, started in newest.values()], organization_id
    )
    by_batch = {summary["batch_id"]: summary for summary in summaries}
    return {
        schedule_id: by_batch[batch_id]
        for schedule_id, (batch_id, _) in newest.items()
        if batch_id in by_batch
    }


def list_batches(
    db: Session,
    organization_id: str,
    *,
    test_set_tag: str | None = None,
    schedule_id: uuid.UUID | None = None,
    test_set_ids: Sequence[uuid.UUID] | None = None,
    before: datetime | None = None,
    limit: int = 20,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """Batches, newest first, each with its totals so far."""
    rows = test_run_crud.list_batch_ids(
        db,
        test_set_tag=test_set_tag,
        schedule_id=schedule_id,
        test_set_ids=test_set_ids,
        before=before,
        limit=limit,
        offset=offset,
    )
    return _summaries(db, rows, organization_id)[0]


_STAT_KEYS = ("total", "passed", "failed", "errors", "cancelled")


def _summed(runs: Iterable[models.TestRun], per_run: dict, keys: Sequence[str]) -> Dict[str, int]:
    """*keys* of each run's figures in *per_run*, added up over *runs*."""
    summed = dict.fromkeys(keys, 0)
    for run in runs:
        for key, value in (per_run.get(str(run.id)) or {}).items():
            if key in summed:
                summed[key] += value or 0
    return summed


def _summed_usage(runs: Iterable[models.TestRun], usage: dict) -> Dict[str, Any]:
    summed = test_run_crud.empty_usage()
    for run in runs:
        run_usage = usage.get(str(run.id)) or {}
        for key in test_run_crud.USAGE_FIELDS:
            summed[key] += run_usage.get(key) or 0
        for key in ("models", "providers"):
            summed[key] = list(dict.fromkeys(summed[key] + (run_usage.get(key) or [])))
    for key in test_run_crud.USAGE_FIELDS:
        if isinstance(summed[key], float):
            summed[key] = round(summed[key], 6)
    return summed


class BatchListPage(NamedTuple):
    """A page of the runs list with one row per batch."""

    #: What each batch's row shows, keyed by the id of the run standing in for it.
    batch_rows: Dict[str, Dict[str, Any]]
    #: Per-run stats and usage for every run on the page and every run in its batches.
    stats: dict
    usage: dict


def batch_list_page(
    db: Session, runs: Sequence[models.TestRun], organization_id: str
) -> BatchListPage:
    """Stats, usage and batch rows for a page of the runs list, in one pass.

    The stats and usage rollups run once, over the page's own runs and every run in
    its batches together, rather than once for the page and again for the batches.
    """
    from rhesis.backend.app.crud.annotation import get_annotation_statistics_for_runs

    leaders = {
        (run.attributes or {}).get("batch_id"): run
        for run in runs
        if (run.attributes or {}).get("batch_id")
    }
    singles = [run.id for run in runs if not (run.attributes or {}).get("batch_id")]
    summaries, by_batch, stats, usage = _summaries(
        db,
        [(batch_id, run.created_at) for batch_id, run in leaders.items()],
        organization_id,
        also_run_ids=singles,
    )
    members_all = [run for members in by_batch.values() for run in members]
    attach_counts(db, members_all)
    annotations = get_annotation_statistics_for_runs(db, [run.id for run in members_all])
    batch_rows = {}
    for summary in summaries:
        members = by_batch[summary["batch_id"]]
        batch_rows[str(leaders[summary["batch_id"]].id)] = {
            "batch": TestRunBatchSummary.model_validate(summary).model_dump(mode="json"),
            "stats": _summed(members, stats, _STAT_KEYS),
            "usage": _summed_usage(members, usage),
            "counts": _summed(members, _activity(members, annotations), _COUNT_KEYS),
            "tags": _merged_tags(members),
        }
    return BatchListPage(batch_rows, stats, usage)


_COUNT_KEYS = ("comments", "tasks", "annotated_tests", "corrected_tests")


def _activity(runs: Iterable[models.TestRun], annotations: dict) -> Dict[str, dict]:
    """Each run's comment, task and annotation counts, keyed by run id."""
    return {
        str(run.id): {"comments": run.comments_count, "tasks": run.tasks_count}
        | (annotations.get(str(run.id)) or {})
        for run in runs
    }


def _merged_tags(runs: Iterable[models.TestRun]) -> List[Dict[str, Any]]:
    """Every run's labels, each once: a batch's labels go on all of its runs."""
    found: Dict[Any, Dict[str, Any]] = {}
    for run in runs:
        for tag in run.tags:
            found.setdefault(tag.id, TagRead.model_validate(tag).model_dump(mode="json"))
    return list(found.values())


def fold_batch_rows(items: List[Dict[str, Any]], page: BatchListPage) -> None:
    """Turn the serialized rows standing in for a batch into batch rows, in place.

    The row keeps its run's id, so cancelling or deleting it from the list would act on
    that one run, not the batch, and isn't offered. Update stays: on a batch row it
    renames the batch.
    """
    for item in items:
        row = page.batch_rows.get(str(item.get("id")))
        if row is None:
            continue
        counts = (item.get("counts") or {}) | row["counts"]
        item.update(row)
        item["counts"] = counts
        item["permitted_actions"] = [
            action
            for action in item.get("permitted_actions") or []
            if action.endswith((":read", ":update"))
        ]


def _run_item(run: models.TestRun, stats: dict, usage: dict) -> Dict[str, Any]:
    attributes = run.attributes or {}
    return {
        "id": run.id,
        "name": run.name,
        "status": run.status.name if run.status else None,
        "test_set": _named(run.test_set),
        "experiment_id": run.experiment_id,
        "version": (run.run_config or {}).get(RunConfigKey.PARAMETER_VERSION.value),
        "started_at": attributes.get("started_at"),
        "completed_at": attributes.get("completed_at"),
        "totals": _totals([run], stats, usage),
    }


def _default_model_names(db: Session, run: models.TestRun) -> Dict[str, str | None]:
    """What the deployment would build for a run that names no model of its own.

    Read now rather than stored at run time: the names are for telling a reader
    what "Default" points at, and the model a run actually called shows up in
    its own usage once it has run.
    """
    from rhesis.backend.app.utils import user_model_utils

    owner = db.get(models.User, run.user_id) if run.user_id else None
    if owner is None:
        return {"execution": None, "evaluation": None}
    names = {}
    for purpose in ("execution", "evaluation"):
        try:
            names[purpose] = user_model_utils.model_name_for(db, owner, purpose)
        except Exception:  # noqa: BLE001 - a name is never worth failing the page for
            names[purpose] = None
    return names


def _settings(run: models.TestRun, defaults: Dict[str, str | None]) -> Dict[str, Any]:
    run_config = run.run_config or {}
    return {
        "default_execution_model": defaults.get("execution"),
        "default_evaluation_model": defaults.get("evaluation"),
        "execution_mode": run_config.get("execution_mode"),
        "metrics_source": run_config.get("metrics_source"),
        "metrics": [
            {"id": m["id"], "name": m.get("name")}
            for m in run_config.get("metrics") or []
            if m.get("id")
        ],
        "execution_model_id": run_config.get("execution_model_id"),
        "evaluation_model_id": run_config.get("evaluation_model_id"),
        "experiments": (run.attributes or {}).get("batch_experiments") or [],
    }


def _batch_test_set_ids(runs: Sequence[models.TestRun]) -> List[uuid.UUID]:
    """The test sets a batch ran, in no particular order and each once."""
    return list({run.test_set_id: None for run in runs if run.test_set_id is not None})


def rename_batch(
    db: Session, batch_id: str, name: str, organization_id: str
) -> Dict[str, Any] | None:
    """Give every run of the batch the new name, or ``None`` when no run carries the id."""
    if not test_run_crud.set_batch_name(db, batch_id, name):
        return None
    db.commit()
    return get_batch(db, batch_id, organization_id)


def get_batch(db: Session, batch_id: str, organization_id: str) -> Dict[str, Any] | None:
    """A batch with each run's results so far, or ``None`` when no run carries the id."""
    runs = test_run_crud.get_batch_runs(db, [batch_id])
    if not runs:
        return None
    created_at = min(run.created_at for run in runs)
    summaries, by_batch, stats, usage = _summaries(db, [(batch_id, created_at)], organization_id)
    summary = summaries[0]
    # A tag or a schedule names the series outright. Without one, the sets it ran
    # do: the comparison pairs runs by test set either way, so an earlier batch
    # over the same sets is just as comparable as one from the same tag.
    scope: Dict[str, Any] = {
        "test_set_tag": summary["test_set_tag"],
        "schedule_id": runs[0].schedule_id,
    }
    if not any(scope.values()):
        scope = {"test_set_ids": _batch_test_set_ids(runs)}
    earlier = (
        test_run_crud.list_batch_ids(db, before=created_at, limit=1, **scope)
        if any(scope.values())
        else []
    )
    previous = earlier[0][0] if earlier else None
    return summary | {
        "runs": [_run_item(run, stats, usage) for run in by_batch[batch_id]],
        "settings": _settings(runs[0], _default_model_names(db, runs[0])),
        "previous_batch_id": previous,
    }
