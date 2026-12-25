"""CRUD operations for background jobs and their activity log.

Reads, the cancel-request write, and markers set on finished jobs. Jobs are created by
``rhesis.backend.jobs.launch_job`` and advanced by ``BaseJob``'s lifecycle
hooks, not through here -- there is no create/update endpoint to back, and the
row is a record of what happened rather than something a user edits.

``get_job_by_celery_task_id`` is what replaced a lookup that loaded 100 test
runs and scanned a JSONB field in Python. It is a single indexed row read, and
unlike its predecessor it covers every job type rather than only test runs.
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy import and_, func, or_, type_coerce, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session, joinedload

from rhesis.backend.app import models
from rhesis.backend.app.models.enums import JobStatus
from rhesis.backend.app.utils.crud_utils import bulk_update, get_item_detail, get_items_detail
from rhesis.backend.app.utils.query_utils import include

logger = logging.getLogger(__name__)

_JOB_RELATED_FIELDS = (include(models.Job.user),)


def get_jobs(
    db: Session,
    skip: int = 0,
    limit: int = 50,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: Optional[str] = None,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> List[models.Job]:
    return get_items_detail(
        db,
        models.Job,
        skip,
        limit,
        sort_by,
        sort_order,
        filter,
        related_fields=_JOB_RELATED_FIELDS,
        organization_id=organization_id,
        user_id=user_id,
    )


def get_job(
    db: Session,
    job_id,
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
    with_related: bool = True,
) -> Optional[models.Job]:
    """``with_related=False`` loads the row alone, for callers that read no relations."""
    return get_item_detail(
        db,
        models.Job,
        job_id,
        related_fields=_JOB_RELATED_FIELDS if with_related else (),
        organization_id=organization_id,
        user_id=user_id,
        derived_fields=with_related,
    )


def get_job_by_celery_task_id(
    db: Session,
    celery_task_id: str,
    organization_id: Optional[str] = None,
) -> Optional[models.Job]:
    """Find a job by the Celery task id it was dispatched under.

    ``organization_id`` is passed through to the query rather than left to the
    session's ambient scope, so this is a real ownership check when it backs a
    status endpoint.
    """
    query = (
        db.query(models.Job)
        .options(joinedload(models.Job.user))
        .filter(models.Job.celery_task_id == celery_task_id)
    )
    if organization_id:
        query = query.filter(models.Job.organization_id == organization_id)
    return query.first()


def get_job_activity(
    db: Session,
    job_id,
    after_sequence: Optional[int] = None,
    limit: int = 200,
) -> List[models.ActivityLog]:
    """Return a job's log entries in order, optionally after a cursor.

    Ordered by ``sequence`` rather than ``created_at``: entries written in the
    same instant would otherwise come back in an arbitrary order, and the
    cursor needs a total order to page through without gaps or repeats.
    """
    query = (
        db.query(models.ActivityLog)
        .filter(models.ActivityLog.job_id == job_id)
        .order_by(models.ActivityLog.sequence.asc(), models.ActivityLog.created_at.asc())
    )
    if after_sequence is not None:
        query = query.filter(models.ActivityLog.sequence > after_sequence)
    return query.limit(limit).all()


def get_finished_jobs_without_marker(
    db: Session,
    organization_id,
    job_type: str,
    finished_before: datetime,
    marker: str,
    limit: int,
) -> List[models.Job]:
    """The org's ``job_type`` jobs that finished before ``finished_before`` and whose
    ``job_metadata`` has no ``marker`` key, oldest first. A job that never recorded
    a finish (a crashed worker) counts from its creation."""
    finished = func.coalesce(models.Job.finished_at, models.Job.created_at)
    return (
        db.query(models.Job)
        .filter(
            models.Job.organization_id == organization_id,
            models.Job.job_type == job_type,
            finished < finished_before,
            or_(models.Job.job_metadata.is_(None), ~models.Job.job_metadata.has_key(marker)),
        )
        .order_by(finished, models.Job.id)
        .limit(limit)
        .all()
    )


def mark_jobs(db: Session, organization_id, job_ids: List[UUID], marker: str, value) -> List[UUID]:
    """Set ``job_metadata[marker] = value`` on the org's ``job_ids``, in one statement."""
    if not job_ids:
        return []
    merged = func.coalesce(models.Job.job_metadata, type_coerce({}, JSONB)).op("||")(
        type_coerce({marker: value}, JSONB)
    )
    return bulk_update(
        db,
        models.Job,
        [models.Job.organization_id == organization_id, models.Job.id.in_(job_ids)],
        {models.Job.job_metadata: merged},
        synchronize_session=False,
    )


def request_cancel(db: Session, job: models.Job) -> models.Job:
    """Move a job to ``cancelling`` and record the request.

    Not ``cancelled``: on a thread pool Celery cannot stop a running task, so
    the job is only actually stopped once it notices the request and exits.
    Recording the intermediate state is what lets the UI say "cancelling"
    honestly instead of claiming the work has stopped when it has not.
    """
    job.status = JobStatus.CANCELLING.value
    db.add(job)
    db.flush()
    return job


def count_active_jobs(
    db: Session,
    organization_id: str,
    project_id: Optional[UUID],
    queued_since: datetime,
    started_since: Dict[str, datetime],
) -> int:
    """Jobs of the types in *started_since* in one project that are queued or running.

    A queued job counts while it was queued after *queued_since*, a running one while
    it started after its type's entry in *started_since*. ``project_id=None`` counts the
    org's project-less jobs. Project RLS still applies underneath, so the session must
    be scoped to *project_id*.
    """
    from rhesis.backend.app.scope import bypass_tenant_filter

    job = models.Job
    with bypass_tenant_filter():
        return (
            db.query(func.count(job.id))
            .filter(*_active_job_filters(organization_id, project_id, queued_since, started_since))
            .scalar()
        ) or 0


def _active_job_filters(
    organization_id: str,
    project_id: Optional[UUID],
    queued_since: datetime,
    started_since: Dict[str, datetime],
) -> list:
    """What makes a job queued or running, shared by the count and the lookup so they agree."""
    job = models.Job
    project_filter = (
        job.project_id.is_(None) if project_id is None else job.project_id == project_id
    )
    running = [JobStatus.RUNNING.value, JobStatus.CANCELLING.value]
    started = func.coalesce(job.started_at, job.queued_at)
    return [
        job.organization_id == UUID(str(organization_id)),
        project_filter,
        job.job_type.in_(list(started_since)),
        or_(
            and_(job.status == JobStatus.QUEUED.value, job.queued_at >= queued_since),
            *(
                and_(job.job_type == job_type, job.status.in_(running), started >= since)
                for job_type, since in started_since.items()
            ),
        ),
    ]


def newest_active_job(
    db: Session,
    organization_id: str,
    project_id: Optional[UUID],
    queued_since: datetime,
    started_since: Dict[str, datetime],
    entity_ids: Any,
) -> Optional[models.Job]:
    """The most recently queued job of those types, on one of *entity_ids* (ids or a query
    for them), still queued or running, if any.

    Counted the same way as ``count_active_jobs``: a screen that is refused a second job
    shows this one instead of leaving the person with nothing to look at.
    """
    from rhesis.backend.app.scope import bypass_tenant_filter

    job = models.Job
    with bypass_tenant_filter():
        return (
            db.query(job)
            .filter(
                *_active_job_filters(organization_id, project_id, queued_since, started_since),
                job.entity_id.in_(entity_ids),
            )
            .order_by(job.queued_at.desc())
            .first()
        )


# A row failed at its time limit, by the sweep or by the job itself, has had its quota
# reservation given back; a job that still runs later charges it again
# (reclaim_swept_reservation). JobTimeLimitExceeded's class name, as mark_failed records it.
OVERDUE_ERROR_TYPE = "JobTimeLimitExceeded"


def fail_overdue_jobs_in_scope(
    db: Session,
    organization_id: str,
    project_id: Optional[UUID],
    started_before: Dict[str, datetime],
    queued_before: datetime,
    now: datetime,
) -> List[tuple]:
    """Fail one project's jobs that outlived their limit, in one statement.

    Returns ``(celery_task_id, entity_type, entity_id)`` of each failed row, so the
    caller can close out what the job left open.

    Running (or cancelling) jobs of the types in *started_before* that started before
    their type's entry, and queued jobs of any type queued before *queued_before*.
    ``project_id=None`` covers the org's project-less jobs; the session must be scoped
    to *project_id*, as for :func:`count_active_jobs`.
    """
    from rhesis.backend.app.scope import bypass_tenant_filter

    job = models.Job
    project_filter = (
        job.project_id.is_(None) if project_id is None else job.project_id == project_id
    )
    running = [JobStatus.RUNNING.value, JobStatus.CANCELLING.value]
    started = func.coalesce(job.started_at, job.queued_at, job.created_at)
    queued = func.coalesce(job.queued_at, job.created_at)
    overdue = or_(
        and_(job.status == JobStatus.QUEUED.value, queued < queued_before),
        *(
            and_(job.job_type == job_type, job.status.in_(running), started < before)
            for job_type, before in started_before.items()
        ),
    )
    with bypass_tenant_filter():
        result = db.execute(
            update(job)
            .where(job.organization_id == UUID(str(organization_id)), project_filter, overdue)
            .values(
                status=JobStatus.FAILED.value,
                finished_at=now,
                error_type=OVERDUE_ERROR_TYPE,
                error_message="The job did not finish within its time limit.",
            )
            .returning(job.celery_task_id, job.entity_type, job.entity_id)
            .execution_options(synchronize_session=False)
        )
    return list(result.all())


def claim_quota_reservation(db: Session, celery_task_id: str) -> Optional[dict]:
    """Mark this task's quota reservation settled and return it, or None if there is none left.

    One guarded update, so only one caller ever gets it back. Does not commit: the
    caller settles the reservation in the same transaction.
    """
    job = models.Job
    return db.execute(
        update(job)
        .where(
            job.celery_task_id == celery_task_id,
            job.quota_reservation.isnot(None),
            job.quota_settled_at.is_(None),
        )
        .values(quota_settled_at=func.now())
        .returning(job.quota_reservation)
    ).scalar()


def reclaim_swept_reservation(db: Session, celery_task_id: str) -> Optional[dict]:
    """Take back a reservation the overdue sweep released, once, for a job that ran anyway.

    Returns the reservation so the caller can charge what the job used, or None. Clears the
    sweep's error mark in the same guarded update, so it is returned at most once. Does not
    commit.
    """
    job = models.Job
    return db.execute(
        update(job)
        .where(
            job.celery_task_id == celery_task_id,
            job.error_type == OVERDUE_ERROR_TYPE,
            job.quota_reservation.isnot(None),
        )
        .values(error_type=None, error_message=None)
        .returning(job.quota_reservation)
    ).scalar()


def has_quota_reservation(db: Session, celery_task_id: str) -> bool:
    """Whether this task's job row holds a quota reservation, settled or not."""
    return (
        db.query(models.Job.id)
        .filter(
            models.Job.celery_task_id == celery_task_id,
            models.Job.quota_reservation.isnot(None),
        )
        .first()
        is not None
    )
