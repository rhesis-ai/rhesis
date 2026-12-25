"""Run a test run, or a batch of runs, again with the same settings."""

import logging
import uuid
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.schemas.test_run import ParameterVersions
from rhesis.backend.app.schemas.test_run_batch import TestRunBatchCreate
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest
from rhesis.backend.app.services.job_capacity import enforce_job_capacity
from rhesis.backend.app.services.rescore import InvalidRescore, rescore_again, rescore_of
from rhesis.backend.app.services.run_config import (
    RESOLVED_PARAMETER_KEYS,
    RunConfigKey,
    build_parameters_ref,
    run_config_of,
)
from rhesis.backend.app.services.test_run_batch import MAX_BATCH_RUNS, resolve_batch_test_sets
from rhesis.backend.app.services.test_run_launch import launch_runs, start_run
from rhesis.backend.app.utils.name_generator import generate_memorable_name

logger = logging.getLogger(__name__)


class NothingToRunAgain(ValueError):
    """The run has nothing the request asks to run again."""


def failed_test_ids(db: Session, test_run_id: uuid.UUID) -> List[str]:
    """The tests of the run that failed or errored."""
    rows = (
        db.query(models.TestResult.test_id)
        .filter(
            models.TestResult.test_run_id == test_run_id,
            models.TestResult.deleted_at.is_(None),
            models.TestResult.test_id.isnot(None),
            (models.TestResult.verdict == Verdict.FAIL.value)
            | (models.TestResult.execution == Execution.ERROR.value),
        )
        .distinct()
        .all()
    )
    return sorted(str(row.test_id) for row in rows)


def _parameters_ref(run_config: Dict[str, Any], versions: ParameterVersions) -> Dict[str, Any]:
    experiment_id = run_config.get(RunConfigKey.PARAMETER_EXPERIMENT_ID.value)
    if versions is ParameterVersions.RUN:
        return build_parameters_ref(
            experiment_id, run_config.get(RunConfigKey.PARAMETER_VERSION.value)
        )
    ref = dict(run_config.get(RunConfigKey.PARAMETERS_REF.value) or {})
    ref.pop("version", None)
    return ref or build_parameters_ref(experiment_id)


def run_again_config(
    db: Session, test_run: models.TestRun, *, failures_only: bool, versions: ParameterVersions
) -> Optional[Dict[str, Any]]:
    """The new run's settings; None when only failures are asked for and there are none."""
    stored = run_config_of(test_run)
    run_config = {k: v for k, v in stored.items() if k not in RESOLVED_PARAMETER_KEYS}
    if stored.get(RunConfigKey.PARAMETER_EXPERIMENT_ID.value):
        run_config[RunConfigKey.PARAMETERS_REF.value] = _parameters_ref(stored, versions)
    if failures_only:
        from rhesis.backend.app.services.test_set import count_tests_for

        test_ids = failed_test_ids(db, test_run.id)
        if not test_ids:
            return None
        run_config[RunConfigKey.ONLY_TEST_IDS.value] = test_ids
        # The failed tests may have left the set since.
        if not count_tests_for(db, test_run.test_set_id, run_config):
            return None
    return run_config


class _Member(NamedTuple):
    test_set: models.TestSet
    endpoint_id: uuid.UUID
    run_config: Dict[str, Any]


def _members_of_tag(
    db: Session,
    user: models.User,
    runs: List[models.TestRun],
    tag: str,
    versions: ParameterVersions,
) -> Tuple[List[_Member], List[Tuple[str, str]]]:
    """A run for each set carrying ``tag`` now, with the batch's settings, and the sets left
    out with the reason. The batch ran each set once per experiment, so its first set's runs
    hold every setting it used."""
    from rhesis.backend.app.services.test_set import (
        resolve_metrics_source,
        tagged_test_filter,
        tagged_test_match,
    )

    first = runs[0]
    if first.endpoint is None or first.endpoint.deleted_at is not None:
        raise NothingToRunAgain("This batch's endpoint has been deleted.")
    configs = [
        run_again_config(db, run, failures_only=False, versions=versions) or {}
        for run in runs
        if run.test_set_id == first.test_set_id
    ]
    request = TestRunBatchCreate(
        test_set_tag=tag,
        endpoint_id=first.endpoint_id,
        run_settings=TestSetExecutionRequest(
            tests_tagged=tagged_test_filter(configs[0]),
            tests_tagged_match=tagged_test_match(configs[0]),
        ),
    )
    try:
        test_sets, skipped = resolve_batch_test_sets(db, user, request)
    except ValueError as e:
        raise NothingToRunAgain(str(e)) from e
    size = len(test_sets) * len(configs)
    if size > MAX_BATCH_RUNS:
        raise NothingToRunAgain(
            f"This batch would start {size} runs; a batch can start at most {MAX_BATCH_RUNS}."
        )
    source, metrics = RunConfigKey.METRICS_SOURCE.value, RunConfigKey.METRICS.value
    members = [
        _Member(
            test_set,
            first.endpoint_id,
            {**config, source: resolve_metrics_source(db, test_set.id, config.get(metrics))},
        )
        for test_set in test_sets
        for config in configs
    ]
    return members, skipped


def _batch_tag(runs: List[models.TestRun]) -> Optional[str]:
    """The set tag the batch ran, unless it ran picked tests of its sets."""
    if any(run_config_of(run).get(RunConfigKey.ONLY_TEST_IDS.value) for run in runs):
        return None
    return (runs[0].attributes or {}).get("batch_set_tag")


def _check_not_rescore(test_run: models.TestRun) -> None:
    if rescore_of(test_run) is not None:
        raise NothingToRunAgain("A batch can't hold a re-score; run the re-score again on its own.")


def _check_runnable(test_run: models.TestRun) -> None:
    _check_not_rescore(test_run)
    if not test_run.test_set_id or not test_run.endpoint_id:
        raise NothingToRunAgain("This run has no test set and endpoint to run again.")
    if any(
        row is None or row.deleted_at is not None for row in (test_run.test_set, test_run.endpoint)
    ):
        raise NothingToRunAgain("This run's test set or endpoint has been deleted.")


def run_again(
    db: Session,
    user: models.User,
    test_run: models.TestRun,
    *,
    failures_only: bool = False,
    versions: ParameterVersions = ParameterVersions.RUN,
) -> Dict[str, Any]:
    """Start a new run with ``test_run``'s settings. A re-score judges the same traces again;
    ``failures_only`` and ``versions`` don't apply to it."""
    if rescore_of(test_run) is not None:
        try:
            result, new_run = rescore_again(db, user, test_run)
        except InvalidRescore as e:
            raise NothingToRunAgain(str(e)) from e
        return {"test_run_id": new_run.id, "test_run_name": new_run.name, "task_id": result.id}
    _check_runnable(test_run)
    run_config = run_again_config(db, test_run, failures_only=failures_only, versions=versions)
    if run_config is None:
        raise NothingToRunAgain("This run has no failed or errored tests left to run.")
    result, new_run = start_run(
        db,
        user,
        test_set=test_run.test_set,
        endpoint_id=test_run.endpoint_id,
        run_config=run_config,
    )
    logger.info("Run %s started again as %s", test_run.id, new_run.id)
    return {"test_run_id": new_run.id, "test_run_name": new_run.name, "task_id": result.id}


def run_batch_again(
    db: Session,
    user: models.User,
    runs: List[models.TestRun],
    *,
    failures_only: bool = False,
    versions: ParameterVersions = ParameterVersions.RUN,
) -> Dict[str, Any]:
    """Start a new batch with each run's settings. A batch of a set tag runs the sets carrying
    it now. With ``failures_only``, each run repeats its failed or errored tests, and one with
    none is left out."""
    from rhesis.backend.app.services.test_set import count_plays_for, enforce_test_execution_quota

    for run in runs:
        _check_not_rescore(run)
    skipped: List[Tuple[str, str]] = []
    tag = None if failures_only else _batch_tag(runs)
    if tag:
        members, skipped = _members_of_tag(db, user, runs, tag, versions)
    else:
        for run in runs:
            _check_runnable(run)
        members = [
            _Member(run.test_set, run.endpoint_id, config)
            for run in runs
            if (config := run_again_config(db, run, failures_only=failures_only, versions=versions))
            is not None
        ]
    if not members:
        raise NothingToRunAgain("No run in this batch has failed or errored tests left to run.")

    organization_id, user_id = str(user.organization_id), str(user.id)
    enforce_test_execution_quota(
        db,
        organization_id,
        user_id,
        sum(count_plays_for(db, m.test_set.id, m.run_config) for m in members),
    )
    enforce_job_capacity(db, organization_id, user_id, slots=len(members))

    batch_id = str(uuid.uuid4())
    old = runs[0].attributes or {}
    shared = {
        "batch_id": batch_id,
        "batch_name": generate_memorable_name(db, organization_id),
        "batch_size": len(members),
        **{key: old[key] for key in ("batch_set_tag", "batch_experiments") if key in old},
    }
    if skipped:
        shared["batch_skipped"] = [{"test_set": name, "reason": why} for name, why in skipped]
    test_runs = launch_runs(
        db,
        user,
        [
            {**member._asdict(), "attributes": {**shared, "batch_index": index}}
            for index, member in enumerate(members)
        ],
    )
    logger.info("Batch started again as %s with %d runs", batch_id, len(test_runs))
    return {
        "batch_id": batch_id,
        "members": [{"test_run_id": r.id, "test_run_name": r.name} for r in test_runs],
    }
