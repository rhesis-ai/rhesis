"""Start a test run: one path for the execute routes, batches, schedules and "run again"."""

import logging
import uuid
from datetime import datetime
from typing import Any, Dict, Literal

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.user import User
from rhesis.backend.app.services.job_capacity import JobCapacityExceededError

logger = logging.getLogger(__name__)

RunTrigger = Literal["manual", "schedule"]

SUBMIT_FAILED_MESSAGE = "Failed to submit the test run for execution."


class RunSubmissionError(Exception):
    """The run was created but could not be handed to a worker; it is marked Failed."""


def prepare_run(
    db: Session,
    user: User,
    *,
    test_set: Any,
    endpoint_id: Any,
    run_config: Dict[str, Any],
    project_id: Any = None,
    schedule_id: uuid.UUID | None = None,
    attributes: Dict[str, Any] | None = None,
    trigger: RunTrigger | None = None,
    scheduled_for: datetime | None = None,
) -> tuple[TestRun, str]:
    """Check the run's models and create it Queued, without committing or dispatching.

    Returns the run and the Celery task id to dispatch it under. Raises the model check's
    errors, and the experiment resolution's when its parameters can't be resolved.
    """
    from rhesis.backend.jobs.execution.run import create_test_run, draft_run, plan_run_for_user

    draft = draft_run(
        organization_id=user.organization_id,
        user_id=user.id,
        endpoint_id=endpoint_id,
        test_set=test_set,
        run_config=run_config,
        schedule_id=schedule_id,
        project_id=project_id,
    )
    # Metrics are resolved here, so this is where the run's models can be checked.
    metric_plan = plan_run_for_user(db, draft, user)
    attributes = dict(attributes or {})
    if trigger is not None:
        attributes["trigger"] = trigger
        if scheduled_for is not None:
            attributes["scheduled_for"] = scheduled_for.isoformat()
    # Stored on the run before dispatch, so cancel can always revoke it.
    celery_task_id = str(uuid.uuid4())
    test_run = create_test_run(
        db, draft, task_id=celery_task_id, metric_plan=metric_plan, attributes=attributes
    )
    return test_run, celery_task_id


def start_run(
    db: Session, user: User, *, check_quota: bool = True, **run: Any
) -> tuple[Any, TestRun]:
    """Create a Queued run as ``user`` and dispatch it; ``run`` is what :func:`prepare_run` takes.

    Raises ``QuotaExceededError``, the model check's errors, ``JobCapacityExceededError`` or
    ``RunSubmissionError``.
    """
    from rhesis.backend.app.services.test_set import (
        count_tests_for,
        enforce_test_execution_quota,
        run_repeats,
    )

    if check_quota:
        enforce_test_execution_quota(
            db,
            str(user.organization_id),
            str(user.id),
            count_tests_for(db, run["test_set"].id, run["run_config"])
            * run_repeats(run["run_config"]),
        )
    test_run, celery_task_id = prepare_run(db, user, **run)
    db.commit()
    return dispatch_run(db, test_run, user, celery_task_id), test_run


def dispatch_run(db: Session, test_run: TestRun, user: User, celery_task_id: str):
    """Queue a committed run's job; on failure, mark the run Failed and raise."""
    from rhesis.backend.jobs import launch_job
    from rhesis.backend.jobs.enums import RunStatus
    from rhesis.backend.jobs.execution.run import update_test_run_status
    from rhesis.backend.jobs.test_run import execute_test_run

    try:
        return launch_job(
            execute_test_run,
            test_run_id=str(test_run.id),
            current_user=user,
            celery_task_id=celery_task_id,
            db=db,
            entity_type="TestRun",
            entity_id=str(test_run.id),
        )
    except Exception as exc:
        # The stored text is shown in the UI, and a broker error carries the connection
        # string with it, so the full text goes to the log only.
        logger.exception("Failed to submit test run %s for execution", test_run.id)
        update_test_run_status(db, test_run, RunStatus.FAILED.value, error=SUBMIT_FAILED_MESSAGE)
        db.commit()
        if isinstance(exc, JobCapacityExceededError):  # re-checked at dispatch
            raise
        raise RunSubmissionError(SUBMIT_FAILED_MESSAGE) from exc


def dispatch_runs(db: Session, user: User, prepared: list[tuple[TestRun, str]]) -> None:
    """Queue committed runs in order. If the broker refuses one, the runs not queued yet fail
    too, so none is left Queued without a job behind it."""
    from rhesis.backend.jobs.enums import RunStatus
    from rhesis.backend.jobs.execution.run import update_test_run_status

    for position, (test_run, celery_task_id) in enumerate(prepared):
        try:
            dispatch_run(db, test_run, user, celery_task_id)
        except Exception:
            for waiting, _ in prepared[position + 1 :]:
                update_test_run_status(
                    db, waiting, RunStatus.FAILED.value, error=SUBMIT_FAILED_MESSAGE
                )
            db.commit()
            raise


def launch_runs(db: Session, user: User, runs: list[Dict[str, Any]]) -> list[TestRun]:
    """Prepare every run (each what :func:`prepare_run` takes), commit, then queue them.

    One SAVEPOINT for them all: a run refused for its models or its experiment takes every
    run back with it.
    """
    prepared = []
    savepoint = db.begin_nested()
    try:
        for run in runs:
            prepared.append(prepare_run(db, user, **run))
    except Exception:
        if savepoint.is_active:
            savepoint.rollback()
        raise
    db.commit()
    dispatch_runs(db, user, prepared)
    return [test_run for test_run, _ in prepared]
