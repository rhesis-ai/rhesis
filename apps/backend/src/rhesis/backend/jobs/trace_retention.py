"""Hard-deletes trace (span) rows past each project's retention window.

The window comes from ``app/services/telemetry/trace_settings.py``: the project's
own ``trace_retention_days``, else its organization's ``traces.retention_days``,
held to the plan's ``QuotaPolicy.retention_days`` (or ``TRACE_RETENTION_DAYS``,
which replaces the plan's value for every org when set).

A window someone chose in the UI is always applied, for real. Without one, the
plan's window applies only when the deployment turns the sweep on
(``TRACE_RETENTION_ENABLED``), and starts in dry-run (``TRACE_RETENTION_DRY_RUN``)
so the blast radius is visible in logs before anything is deleted. With
``USAGE_QUOTAS_ENABLED`` false (the default off Rhesis cloud) the plan has no
window, so only a chosen one or ``TRACE_RETENTION_DAYS`` deletes anything.

Each project is swept in its own scope, same pattern as ``jobs/retention.py``.
See that module's docstring for the rationale on explicit ``organization_id``
filters, ``bind_scope_to_session`` for RLS GUCs, and per-org error isolation.
"""

import logging
from datetime import datetime, timedelta, timezone

from rhesis.backend.app.config.settings import get_trace_retention_settings
from rhesis.backend.app.crud.trace_usage import refresh_trace_usage_isolated
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.services.telemetry.trace_settings import (
    org_retention_days,
    sweep_scopes,
)
from rhesis.backend.celery.core import app

logger = logging.getLogger(__name__)

#: Rows deleted per transaction. The first live run on an org with a long
#: ingest history would otherwise delete its whole backlog in one statement,
#: holding row locks and writing one large WAL burst for as long as that
#: takes. Batching bounds both, at the cost of the sweep no longer being
#: atomic per org -- which is fine here: a partial sweep just leaves rows for
#: the next run, and the cutoff is recomputed from scratch each time.
DELETE_BATCH_SIZE = 5_000


def _expired_traces(db, org: Organization, cutoff: datetime, project_id):
    """Query for *org*'s trace rows older than *cutoff* within one project.

    A ``project_id`` of ``None`` selects the traces that carry no project.

    The explicit ``organization_id`` predicate is what keeps the sweep
    inside this org -- do not remove it. It is load-bearing rather than
    belt-and-braces because callers run this under
    :func:`~rhesis.backend.app.scope.bypass_tenant_filter`, so the ORM
    auto-filter adds nothing of its own.
    """
    query = db.query(Trace).filter(
        Trace.organization_id == str(org.id),
        Trace.created_at < cutoff,
    )
    if project_id is None:
        return query.filter(Trace.project_id.is_(None))
    return query.filter(Trace.project_id == project_id)


def _delete_in_batches(db, org: Organization, cutoff: datetime, project_id) -> int:
    """Delete *org*'s expired traces in :data:`DELETE_BATCH_SIZE` chunks.

    Returns the total number of rows deleted. Commits per batch, so a
    failure part-way leaves the batches that already landed deleted and
    the rest for the next run.

    Selects primary keys first, then deletes by id: Postgres has no
    ``DELETE ... LIMIT``, and this keeps each statement's row count bounded
    without a correlated subquery.
    """
    total = 0
    while True:
        batch = (
            _expired_traces(db, org, cutoff, project_id)
            .with_entities(Trace.id, Trace.trace_id)
            .limit(DELETE_BATCH_SIZE)
            .all()
        )
        ids = [row.id for row in batch]
        if not ids:
            break

        db.query(Trace).filter(Trace.id.in_(ids)).delete(synchronize_session=False)
        # A trace can lose only its older spans, so its usage row is rolled up again.
        refresh_trace_usage_isolated(db, org.id, {row.trace_id for row in batch})
        db.commit()
        total += len(ids)

        # A short batch means the table had fewer than a full batch left,
        # so there is nothing to come back for.
        if len(ids) < DELETE_BATCH_SIZE:
            break
    return total


def _sweep_project(db, org: Organization, now: datetime, project_id, days: int, dry_run: bool):
    cutoff = now - timedelta(days=days)
    if dry_run:
        count = _expired_traces(db, org, cutoff, project_id).count()
    else:
        count = _delete_in_batches(db, org, cutoff, project_id)
    if count:
        logger.info(
            "Trace retention %s: org=%s project=%s retention=%dd cutoff=%s rows=%d",
            "dry-run" if dry_run else "deleted",
            org.id,
            project_id,
            days,
            cutoff.isoformat(),
            count,
        )
    return count


def _sweep_organization(org: Organization, now: datetime, settings) -> int | None:
    """Delete (or, in dry-run, count) this org's trace rows past each project's window.

    A window someone chose is never a dry run. Returns ``None`` rather than ``0`` when
    the sweep failed, so a run where every org errored doesn't look clean.

    Runs under ``bypass_tenant_filter``: the session's scope has no project, so the
    ORM auto-filter would otherwise add ``project_id IS NULL`` and match nothing.
    """
    db = SessionLocal()
    try:
        bind_scope_to_session(db, str(org.id))
        with bypass_tenant_filter():
            return sum(
                _sweep_project(db, org, now, project_id, days, settings.dry_run and not chosen)
                for project_id, days, chosen in sweep_scopes(
                    db, org, org_days=org_retention_days(org), settings=settings
                )
            )
    except Exception:
        db.rollback()
        logger.exception("Trace retention sweep failed for organization %s", org.id)
        return None
    finally:
        db.close()


@app.task(bind=True)
def sweep_expired_traces(self) -> dict:
    """Delete trace rows past each project's retention window, org by org."""
    settings = get_trace_retention_settings()
    now = datetime.now(timezone.utc)
    total_deleted = 0
    orgs_swept = 0
    orgs_failed = 0

    db = SessionLocal()
    try:
        all_orgs = db.query(Organization).all()
    finally:
        db.close()

    for org in all_orgs:
        try:
            count = _sweep_organization(org, now, settings)
        except Exception:
            logger.exception("Unexpected error sweeping organization %s", org.id)
            count = None
        if count is None:
            orgs_failed += 1
        elif count > 0:
            total_deleted += count
            orgs_swept += 1

    logger.info(
        "Trace retention sweep complete: %d row(s) across %d org(s), %d failed",
        total_deleted,
        orgs_swept,
        orgs_failed,
    )
    return {
        "enabled": settings.enabled,
        "dry_run": settings.dry_run,
        "traces_affected": total_deleted,
        "orgs_swept": orgs_swept,
        "orgs_failed": orgs_failed,
    }
