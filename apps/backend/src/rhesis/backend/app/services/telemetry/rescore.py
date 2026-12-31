"""Re-scoring stored production traces with their metrics' saved targets.

A re-score overwrites stored results, so it judges each metric on its saved target only:
change the target, then re-score. It covers at most ``MAX_RESCORE_TRACES`` traces, picked
when it is asked for, and a project runs one at a time. The work is the
``telemetry.rescore.rescore_traces`` job.
"""

import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import JobType
from rhesis.backend.app.crud.job import (
    count_active_jobs,
    get_job_by_celery_task_id,
    newest_active_job,
)
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.crud.telemetry import newest_trace_ids, root_span_counts
from rhesis.backend.app.database import advisory_xact_lock
from rhesis.backend.app.schemas.rescore_metadata import RescoreMetadata
from rhesis.backend.app.schemas.telemetry import (
    RescoredMetric,
    TraceRescoreRequest,
    TraceRescoreResponse,
)
from rhesis.backend.app.services.job_capacity import enforce_job_capacity
from rhesis.backend.app.services.job_deadlines import QUEUED_JOB_WINDOW, running_job_window
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config
from rhesis.backend.metrics.applicability import required_expectations

#: Traces open at once.
RESCORE_CONCURRENCY = 5
#: Turns judged at once across the whole job, whichever traces they belong to.
#:
#: Each turn judges its metrics a few at a time, so this is what caps the judge calls in
#: flight. It matches the traces open on purpose: a trace used to judge its turns one after
#: another, so the ceiling is the same as before, but one long conversation can now use
#: several slots instead of holding a trace open for its whole length.
RESCORE_TURN_CONCURRENCY = RESCORE_CONCURRENCY
#: Traces submitted at a time, enough over the workers to keep them fed as results land.
RESCORE_IN_FLIGHT = RESCORE_CONCURRENCY * 2
#: Traces between writes of the job's per-metric counts, which the drawer polls.
RESCORE_REPORT_EVERY = 10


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
    warnings: List[str] = field(default_factory=list)

    def response(
        self,
        job_id: Any = None,
        task_id: Optional[str] = None,
        running_job_id: Any = None,
    ) -> TraceRescoreResponse:
        return TraceRescoreResponse(
            traces=len(self.trace_ids),
            matched=self.matched,
            turns=self.turns,
            conversations=self.conversations,
            metrics=self.metrics,
            job_id=job_id,
            task_id=task_id,
            running_job_id=running_job_id,
            warnings=self.warnings,
        )


def _rescored_metric_rows(
    db: Session, organization_id: str, project: models.Project, request: TraceRescoreRequest
) -> List[models.Metric]:
    """The metrics the re-score judges: those asked for, else the project's own trace metrics.

    Any metric available in the project may be asked for: its own, plus the organization's
    that belong to no project. Judging one here does not add it to the project's trace
    metrics, so what judges new traces afterwards is unchanged.

    Empty when a project with no trace metrics of its own is asked for none: the plan still
    counts the traces, so the drawer can show them and offer a metric to add. ``start_rescore``
    is what refuses to queue a job with nothing to judge with.
    """
    assigned = [str(i) for i in trace_metrics_config(project).get("metric_ids") or []]
    wanted = [str(i) for i in request.metric_ids] if request.metric_ids else assigned
    if not wanted:
        return []
    found = {str(m.id): m for m in get_metrics_by_ids(db, organization_id, wanted)}
    missing = [i for i in wanted if i not in found]
    if missing:
        raise InvalidRescore(f"Metrics not found: {', '.join(missing)}")
    return [found[i] for i in wanted]


def _needed(required: Sequence[str]) -> str:
    if "response" in required:
        return "an expected response"
    return f"the test's {required[0].replace('_', ' ')}"


def _metric_warnings(rows: List[models.Metric]) -> List[str]:
    """One line per chosen metric a stored trace cannot feed, as preflight does for a run.

    A trace carries nothing a test expects, so a metric comparing with it gives no verdict.
    These are warnings, not refusals: the other metrics still judge the traces.
    """
    return [
        f"{row.name or row.class_name} needs {_needed(required)} to compare against, which a "
        "stored trace does not carry. Its result will be not applicable."
        for row in rows
        if (required := required_expectations(row))
    ]


def plan_rescore(db: Session, organization_id: str, request: TraceRescoreRequest) -> RescorePlan:
    """What ``request`` would re-score. ``db`` is scoped to its project.

    Raises:
        InvalidRescore: the project is missing, or a metric was not found.
    """
    project_id = str(request.project_id)
    project = find_project(db, project_id)
    if project is None:
        raise InvalidRescore(f"Project {project_id} not found")
    rows = _rescored_metric_rows(db, organization_id, project, request)
    metrics = [RescoredMetric(id=row.id, name=row.name or row.class_name) for row in rows]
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
    return RescorePlan(
        project_id, trace_ids, matched, turns, conversations, metrics, _metric_warnings(rows)
    )


def _windows(now: datetime) -> Tuple[datetime, Dict[str, datetime]]:
    job_type = JobType.TRACE_RESCORE.value
    return now - QUEUED_JOB_WINDOW, {job_type: now - running_job_window(job_type)}


def _running(db: Session, organization_id: str, project_id: str) -> bool:
    queued_since, started_since = _windows(datetime.now(timezone.utc))
    return (
        count_active_jobs(db, organization_id, uuid.UUID(project_id), queued_since, started_since)
        > 0
    )


def running_rescore(db: Session, organization_id: str, project_id: str) -> Optional[models.Job]:
    """The project's re-score that is still queued or running, if it has one.

    A job outlives the drawer that started it, so reopening the drawer finds it here
    instead of offering a second one the start would refuse.
    """
    queued_since, started_since = _windows(datetime.now(timezone.utc))
    return newest_active_job(
        db, organization_id, uuid.UUID(project_id), queued_since, started_since
    )


def start_rescore(db: Session, user: Any, plan: RescorePlan) -> Tuple[Any, str]:
    """Queue the re-score job; returns ``(job id, task id)``.

    Raises:
        InvalidRescore: no stored trace matches, or no metric to judge with.
        RescoreRunning: the project has a re-score queued or running.
    """
    from rhesis.backend.jobs import launch_job
    from rhesis.backend.jobs.telemetry.rescore import rescore_traces

    if not plan.trace_ids:
        raise InvalidRescore("No stored traces match.")
    if not plan.metrics:
        raise InvalidRescore(
            "This project has no trace metrics of its own. Choose the metrics to re-score with."
        )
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
        # Through the schema, so what the job writes later and what the drawer reads
        # back have one definition.
        job_metadata=RescoreMetadata(
            traces=len(plan.trace_ids), metrics=[m.name for m in plan.metrics]
        ).model_dump(mode="json", include={"traces", "metrics"}),
    )
    job = get_job_by_celery_task_id(db, task_id, organization_id)
    return (job.id if job else None), task_id
