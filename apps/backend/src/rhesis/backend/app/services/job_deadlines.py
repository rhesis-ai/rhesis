"""How long each kind of job may run, and failing the job rows that outlived it.

Long jobs stop themselves at their limit (see ``app/utils/deadline.py``); the CPU-bound
ones get Celery time limits, which the prefork pool enforces by killing the child.
A job whose worker died, or whose child was killed, never writes a terminal status,
so :func:`fail_overdue_jobs` marks its row failed once it is past its limit plus
:data:`RUNNING_JOB_MARGIN`, gives back its quota reservation and fails its open test
run. Job capacity (``job_capacity.py``) stops counting a row at the same point.

Only jobs started through ``launch_job`` have a row; the CPU-bound jobs dispatched with
``.delay`` still need their limits here for Celery and the broker visibility timeout.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import JobType

logger = logging.getLogger(__name__)

# A queued job may wait behind a backlog, so it is given a day, like the test-run
# quota's in-flight window.
QUEUED_JOB_WINDOW = timedelta(hours=24)
# Room for a job that stopped at its limit to write its result and status.
RUNNING_JOB_MARGIN = timedelta(minutes=30)

# (soft, hard) seconds for jobs that compute rather than wait. Enforced by the prefork
# pool only; on the thread pool the row is still failed by the sweep.
CPU_JOB_TIME_LIMITS: Dict[str, tuple[int, int]] = {
    "embedding.compute_graph_test_set": (600, 660),
    "embedding.compute_graph_source": (600, 660),
    "file.extract_text": (1800, 1860),
    "import_garak_probes": (1800, 1860),
}


# A production re-score stops itself here (500 traces, a few judges each).
TRACE_RESCORE_TIME_LIMIT = 2 * 60 * 60


def job_time_limits() -> Dict[str, int]:
    """Seconds each job type with a time limit may run, keyed by job type."""
    limits = get_job_limit_settings()
    return {
        "execute_test_configuration": limits.execution_time_limit,
        "endpoint.explore.run_exploration_task": limits.exploration_time_limit,
        "generate_and_save_test_set": limits.generation_time_limit,
        "generate_and_save_owasp_test_set": limits.generation_time_limit,
        "run_metric_tuning": limits.metric_tuning_time_limit,
        JobType.TRACE_RESCORE.value: TRACE_RESCORE_TIME_LIMIT,
        "sync_garak_test_set": limits.garak_sync_time_limit,
        **{job_type: hard for job_type, (_, hard) in CPU_JOB_TIME_LIMITS.items()},
    }


def running_job_window(job_type: str) -> Optional[timedelta]:
    """How long a running *job_type* job is believed to be alive, or None if unbounded."""
    seconds = job_time_limits().get(job_type)
    return None if seconds is None else timedelta(seconds=seconds) + RUNNING_JOB_MARGIN


def fail_overdue_jobs(db: Session, organization_id: str, now: Optional[datetime] = None) -> int:
    """Mark the org's job rows that outlived their limit as failed. Returns how many.

    A running job counts from its start, a queued one from when it was queued. Does
    not commit.
    """
    # Here, not at the top: celery/config.py reads the limits above and must not need a database.
    from rhesis.backend.app.crud.job import fail_overdue_jobs_in_scope
    from rhesis.backend.app.database import sum_over_org_projects

    now = now or datetime.now(timezone.utc)
    started_before = {
        job_type: now - timedelta(seconds=seconds) - RUNNING_JOB_MARGIN
        for job_type, seconds in job_time_limits().items()
    }
    queued_before = now - QUEUED_JOB_WINDOW

    def fail_in_scope(project_id) -> int:
        rows = fail_overdue_jobs_in_scope(
            db, organization_id, project_id, started_before, queued_before, now
        )
        for celery_task_id, entity_type, entity_id in rows:
            # Each step in its own savepoint, so one that fails undoes neither the sweep
            # nor the other step.
            _in_savepoint(db, celery_task_id, _release_quota, db, celery_task_id)
            if entity_type == "TestRun" and entity_id is not None:
                _in_savepoint(db, celery_task_id, _fail_test_run, db, entity_id)
        return len(rows)

    return sum_over_org_projects(db, organization_id, "", fail_in_scope)


def _in_savepoint(db: Session, celery_task_id, step, *args) -> None:
    try:
        with db.begin_nested():
            step(*args)
    except Exception:
        logger.exception("Could not close out overdue job %s", celery_task_id)


def _release_quota(db: Session, celery_task_id) -> None:
    """Give back the quota reservation a dead job still holds."""
    from rhesis.backend.app.crud.job import claim_quota_reservation
    from rhesis.backend.app.quota.enforcement import QuotaReservation

    if not celery_task_id:
        return
    claimed = claim_quota_reservation(db, celery_task_id)
    if claimed is not None:
        QuotaReservation.from_wire(claimed).apply(db, 0)


def _fail_test_run(db: Session, test_run_id) -> None:
    """Fail the test run a dead job left queued or in progress."""
    from rhesis.backend.app import models
    from rhesis.backend.jobs.enums import RunStatus
    from rhesis.backend.jobs.execution.run import update_test_run_status

    test_run = db.get(models.TestRun, test_run_id)
    if test_run is None:
        return
    status = db.query(models.Status.name).filter(models.Status.id == test_run.status_id).scalar()
    if status in (RunStatus.QUEUED.value, RunStatus.PROGRESS.value):
        update_test_run_status(
            db, test_run, RunStatus.FAILED.value, "The run did not finish within its time limit."
        )
