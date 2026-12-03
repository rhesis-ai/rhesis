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
from rhesis.backend.app.schemas.test_run_batch import (
    MAX_BATCH_RUNS,
    BatchExperiment,
    TestRunBatchCreate,
)
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest
from rhesis.backend.app.services.job_capacity import enforce_job_capacity
from rhesis.backend.app.services.run_config import (
    RunConfigKey,
    build_parameters_ref,
    build_run_config,
)
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.test_run_launch import (
    SUBMIT_FAILED_MESSAGE,
    RunTrigger,
    dispatch_run,
    prepare_run,
)
from rhesis.backend.app.services.test_set import (
    NothingToRun,
    count_test_set_tests,
    enforce_test_execution_quota,
    resolve_execution_targets,
    resolve_metrics_source,
    tagged_test_filter,
    tagged_test_match,
)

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
    size: int,
    index: int,
    request: TestRunBatchCreate,
    skipped: List[Tuple[str, str]] = (),
) -> Dict[str, Any]:
    attributes: Dict[str, Any] = {
        "batch_id": batch_id,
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
        reference_test_run_id=settings.reference_test_run_id,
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
    from rhesis.backend.app.services.test_set import validate_reference_test_run

    run_config = dict(shared)
    run_config[RunConfigKey.METRICS_SOURCE.value] = resolve_metrics_source(
        db, test_set.id, run_config.get(RunConfigKey.METRICS.value)
    )
    if experiment is not None:
        run_config[RunConfigKey.PARAMETERS_REF.value] = {
            **(shared.get(RunConfigKey.PARAMETERS_REF.value) or {}),
            **build_parameters_ref(experiment.experiment_id, experiment.version),
        }
    reference = run_config.get(RunConfigKey.REFERENCE_TEST_RUN_ID.value)
    if reference:
        validate_reference_test_run(
            db, uuid.UUID(reference), test_set, user, tagged_test_filter(run_config)
        )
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

    prepared = []
    # One SAVEPOINT for the whole batch: a member refused for its models or its experiment
    # takes every run back with it.
    savepoint = db.begin_nested()
    try:
        for index, (test_set, experiment) in enumerate(product(test_sets, experiments)):
            attributes = (
                _batch_attributes(batch_id, size, index, request, skipped) if batch_id else {}
            )
            test_run, celery_task_id = prepare_run(
                db,
                user,
                test_set=test_set,
                endpoint_id=request.endpoint_id,
                run_config=_member_run_config(db, user, shared, test_set, experiment),
                schedule_id=schedule_id,
                attributes=attributes,
                trigger=trigger,
                scheduled_for=scheduled_for,
            )
            prepared.append((test_set, experiment, test_run, celery_task_id))
    except Exception:
        if savepoint.is_active:
            savepoint.rollback()
        raise
    db.commit()

    _dispatch_all(db, user, prepared)
    logger.info("Started batch of %d runs (batch %s)", size, batch_id)
    return {
        "batch_id": batch_id,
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
            for test_set, experiment, test_run, _ in prepared
        ],
    }


def _dispatch_all(db: Session, user: models.User, prepared: list) -> None:
    """Queue every prepared run. If the broker refuses one, the runs not queued yet fail too,
    so none is left Queued without a job behind it."""
    from rhesis.backend.jobs.enums import RunStatus
    from rhesis.backend.jobs.execution.run import update_test_run_status

    for position, (_, _, test_run, celery_task_id) in enumerate(prepared):
        try:
            dispatch_run(db, test_run, user, celery_task_id)
        except Exception:
            for _, _, waiting, _ in prepared[position + 1 :]:
                update_test_run_status(
                    db, waiting, RunStatus.FAILED.value, error=SUBMIT_FAILED_MESSAGE
                )
            db.commit()
            raise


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
    db: Session, batch_rows: list[tuple[str, datetime]], organization_id: str
) -> tuple[list[Dict[str, Any]], Dict[str, list], dict, dict]:
    from rhesis.backend.jobs.execution.result_processor import get_test_statistics_for_runs

    runs = test_run_crud.get_batch_runs(db, [batch_id for batch_id, _ in batch_rows])
    run_ids = [run.id for run in runs]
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
                "created_at": created_at,
                "test_set_tag": attributes.get("batch_set_tag"),
                "skipped": attributes.get("batch_skipped") or [],
                "tests_tagged": tagged_test_filter(run_config),
                "tests_tagged_match": tagged_test_match(run_config).value,
                "status": batch_status(statuses),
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


def _run_item(run: models.TestRun, stats: dict, usage: dict) -> Dict[str, Any]:
    attributes = run.attributes or {}
    return {
        "id": run.id,
        "name": run.name,
        "status": run.status.name if run.status else None,
        "test_set": _named(run.test_set),
        "experiment_id": run.experiment_id,
        "version": attributes.get("parameter_version"),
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

    owner = run.user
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
