"""Re-scoring stored production traces with their metrics' saved targets.

A re-score overwrites stored results, so it judges each metric on its saved target only:
change the target, then re-score. It covers at most ``MAX_RESCORE_TRACES`` traces, picked
when it is asked for, and a project runs one at a time. The work is the
``telemetry.rescore.rescore_traces`` job.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, List, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import JobType
from rhesis.backend.app.crud.job import count_active_jobs, get_job_by_celery_task_id
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.crud.telemetry import newest_trace_ids, root_span_counts
from rhesis.backend.app.database import advisory_xact_lock
from rhesis.backend.app.schemas.telemetry import (
    RescoredMetric,
    TraceRescoreRequest,
    TraceRescoreResponse,
)
from rhesis.backend.app.services.job_capacity import enforce_job_capacity
from rhesis.backend.app.services.job_deadlines import QUEUED_JOB_WINDOW, running_job_window
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config

#: Traces judged together; the job checks its time limit between batches.
RESCORE_BATCH_SIZE = 50
#: Traces judged at once within a batch.
RESCORE_CONCURRENCY = 5


class InvalidRescore(ValueError):
    """A re-score that can't run as asked (422)."""


class RescoreRunning(Exception):
    """The project already has a re-score queued or running (409)."""


@dataclass
class RescorePlan:
    """The traces and metrics a re-score covers."""

    project_id: str
    trace_ids: List[str]
    matched: int
    turns: int
    conversations: int
    metrics: List[RescoredMetric]

    def response(self, job_id: Any = None, task_id: Optional[str] = None) -> TraceRescoreResponse:
        return TraceRescoreResponse(
            traces=len(self.trace_ids),
            matched=self.matched,
            turns=self.turns,
            conversations=self.conversations,
            metrics=self.metrics,
            job_id=job_id,
            task_id=task_id,
        )


def _rescored_metrics(
    db: Session, organization_id: str, project: models.Project, request: TraceRescoreRequest
) -> List[RescoredMetric]:
    """The project's trace metrics the re-score judges: those asked for, else every one."""
    assigned = [str(i) for i in trace_metrics_config(project).get("metric_ids") or []]
    wanted = [str(i) for i in request.metric_ids] if request.metric_ids else assigned
    if not wanted:
        raise InvalidRescore("This project has no trace metrics to re-score.")
    outside = [i for i in wanted if i not in assigned]
    if outside:
        raise InvalidRescore(
            f"Not trace metrics of this project: {', '.join(outside)}. Add them to the "
            "project's trace metrics first."
        )
    found = {str(m.id): m for m in get_metrics_by_ids(db, organization_id, wanted)}
    missing = [i for i in wanted if i not in found]
    if missing:
        raise InvalidRescore(f"Metrics not found: {', '.join(missing)}")
    return [
        RescoredMetric(id=found[i].id, name=found[i].name or found[i].class_name) for i in wanted
    ]


def plan_rescore(db: Session, organization_id: str, request: TraceRescoreRequest) -> RescorePlan:
    """What ``request`` would re-score. ``db`` is scoped to its project.

    Raises:
        InvalidRescore: the project is missing, or a metric isn't one of its trace metrics.
    """
    project_id = str(request.project_id)
    project = find_project(db, project_id)
    if project is None:
        raise InvalidRescore(f"Project {project_id} not found")
    metrics = _rescored_metrics(db, organization_id, project, request)
    trace_ids, matched = newest_trace_ids(
        db,
        project_id,
        request.limit,
        trace_ids=request.trace_ids,
        since=request.since,
        until=request.until,
        environment=request.environment,
        test_run_id=request.test_run_id,
    )
    turns, conversations = root_span_counts(db, project_id, trace_ids)
    return RescorePlan(project_id, trace_ids, matched, turns, conversations, metrics)


def _running(db: Session, organization_id: str, project_id: str) -> bool:
    now = datetime.now(timezone.utc)
    job_type = JobType.TRACE_RESCORE.value
    return (
        count_active_jobs(
            db,
            organization_id,
            uuid.UUID(project_id),
            now - QUEUED_JOB_WINDOW,
            {job_type: now - running_job_window(job_type)},
        )
        > 0
    )


def start_rescore(db: Session, user: Any, plan: RescorePlan) -> Tuple[Any, str]:
    """Queue the re-score job; returns ``(job id, task id)``.

    Raises:
        InvalidRescore: no stored trace matches.
        RescoreRunning: the project has a re-score queued or running.
    """
    from rhesis.backend.jobs import launch_job
    from rhesis.backend.jobs.telemetry.rescore import rescore_traces

    if not plan.trace_ids:
        raise InvalidRescore("No stored traces match.")
    organization_id = str(user.organization_id)
    # Here rather than on the route, so a dry run doesn't count against the cap.
    enforce_job_capacity(db, organization_id, str(user.id))
    # Held until launch_job commits the job row, so a second request sees it.
    advisory_xact_lock(db, f"{JobType.TRACE_RESCORE.value}:{plan.project_id}")
    if _running(db, organization_id, plan.project_id):
        raise RescoreRunning(
            "This project is already re-scoring traces. Wait for that job to finish."
        )
    task_id = str(uuid.uuid4())
    launch_job(
        rescore_traces,
        plan.trace_ids,
        [str(m.id) for m in plan.metrics],
        current_user=user,
        db=db,
        celery_task_id=task_id,
        job_metadata={"traces": len(plan.trace_ids), "metrics": [m.name for m in plan.metrics]},
    )
    job = get_job_by_celery_task_id(db, task_id, organization_id)
    return (job.id if job else None), task_id
