"""What an Architect turn is waiting for, and what ends the wait.

A turn that starts background work finishes early and asks to be woken when
that work is done. The agent names what it waits for with whatever id it was
handed, which for a test run may be the run's id or the id of the Celery task
that started it.

Those are not interchangeable. A run is a chord of many jobs, and the job that
was launched is not the job that finishes last: ``execute_test_configuration``
only fans the chord out and is over within seconds. So an id is resolved once,
here, against committed rows, and the wait is recorded against the thing that
actually ends. A job that is not about a run waits on itself.

Nothing reads a Celery result or infers an ending from the shape of a return
value. ``TestRunFinished`` and the job lifecycle events say when something
ended, and :mod:`rhesis.backend.events.sinks.architect_wait` brings them here.

Redis keys (2-hour TTL):

* ``arch:task:<id>``  — the session context for an id the agent named, plus
  the run that id resolved to. Also read by ``jobs/architect/progress.py`` to
  address live progress at the session watching it.
* ``arch:run:<run_id>``  — the id the agent named. This indirection is what
  lets the agent name either id.
* ``arch:count:<session_id>``  — how many waits are still outstanding.
* ``arch:result:<session_id>:<id>``  — what to tell the agent about one.
"""

import json
import logging
from typing import Any, Dict, List, Optional, Tuple
from uuid import UUID

import redis as _redis_lib

from rhesis.backend.app.constants import ARCHITECT_RESUME_PREFIX

logger = logging.getLogger(__name__)

_KEY_TTL = 7200  # 2 hours

#: Run statuses a run never leaves. Mirrors ``jobs.enums.RunStatus``, which
#: cannot be imported here: it would build the Celery app inside whatever
#: process ended the run, including a web request that cancelled it.
_TERMINAL_RUN_STATUSES = frozenset({"Completed", "Partial", "Failed", "Cancelled"})

#: Of those, the ones whose counts are worth giving the agent. The others are
#: their own answer, and only a run that ran to the end finishes in a worker
#: where reading them costs nothing.
_COUNTED = frozenset({"Completed", "Partial"})

_redis_pool: Optional[_redis_lib.ConnectionPool] = None


def get_redis() -> _redis_lib.Redis:
    """A Redis client reusing a shared connection pool."""
    global _redis_pool
    if _redis_pool is None:
        from rhesis.backend.app.config.settings import get_redis_settings

        _redis_pool = _redis_lib.ConnectionPool.from_url(get_redis_settings().broker_url)
    return _redis_lib.Redis(connection_pool=_redis_pool)


def _text(value: Any) -> str:
    return value.decode() if isinstance(value, bytes) else str(value)


def _as_uuid(value: Any) -> Optional[UUID]:
    try:
        return UUID(str(value))
    except (ValueError, AttributeError, TypeError):
        return None


# ------------------------------------------------------------------
# What an id refers to
# ------------------------------------------------------------------


def _run_status(db, run_id: UUID) -> Optional[str]:
    """A run's status name, or None when there is no such run."""
    from rhesis.backend.app.models.test_run import TestRun

    run = db.query(TestRun).filter(TestRun.id == run_id).first()
    if run is None:
        return None
    return run.status.name if run.status else ""


def _subject_of(db, raw_id: str) -> Tuple[Optional[str], Optional[str]]:
    """What an id really waits on, as ``(run_id, job_status)``.

    A run id means wait for that run. A job status means the id named a job
    that is not about a run, so it waits on itself. Both None means the id
    matches nothing on record, which also waits as a job: an id we cannot
    place is no reason to resume a turn.
    """
    from rhesis.backend.app.crud.job import get_job_by_celery_task_id

    job = None
    try:
        job = get_job_by_celery_task_id(db, raw_id)
    except Exception:
        logger.debug("Could not read the job for %s", raw_id, exc_info=True)

    if job is not None and job.entity_type == "TestRun" and job.entity_id:
        return str(job.entity_id), None
    if job is not None:
        return None, job.status

    run_id = _as_uuid(raw_id)
    if run_id is not None and _run_status(db, run_id) is not None:
        return str(run_id), None
    return None, None


def _is_over(db, run_id: Optional[str], job_status: Optional[str]) -> bool:
    """Whether the thing a wait is about has already ended."""
    if run_id is not None:
        run_uuid = _as_uuid(run_id)
        status = _run_status(db, run_uuid) if run_uuid else None
        return status in _TERMINAL_RUN_STATUSES
    if job_status is not None:
        from rhesis.backend.app.models.enums import JobStatus

        return job_status in {s.value for s in JobStatus.terminal()}
    return False


# ------------------------------------------------------------------
# Starting a wait
# ------------------------------------------------------------------


def register(
    session_id: str,
    task_ids: List[str],
    org_id: str,
    user_id: str,
    auto_approve: bool = False,
    project_id: Optional[str] = None,
) -> None:
    """Record what a turn waits for, and settle anything already over.

    The agent may name a run by its own id or by the id of the task that
    started it. Either is resolved here, against rows committed before the
    agent ever saw the id, so nothing downstream has to know which it was.
    """
    from rhesis.backend.app.database import get_db_with_tenant_variables

    r = get_redis()
    shared = {
        "session_id": session_id,
        "org_id": org_id,
        "user_id": user_id,
        "auto_approve": auto_approve,
        "project_id": project_id,
    }

    db_gen = get_db_with_tenant_variables(
        organization_id=org_id, user_id=user_id, project_id=project_id
    )
    db = next(db_gen)
    try:
        waits = [(str(tid), *_subject_of(db, str(tid))) for tid in task_ids]

        pipe = r.pipeline()
        for task_id, run_id, _ in waits:
            pipe.set(f"arch:task:{task_id}", json.dumps({**shared, "run_id": run_id}), ex=_KEY_TTL)
            if run_id:
                pipe.set(f"arch:run:{run_id}", task_id, ex=_KEY_TTL)
        pipe.set(f"arch:count:{session_id}", len(waits), ex=_KEY_TTL)
        pipe.execute()

        logger.info(
            "Session %s is waiting for %d: %s",
            session_id,
            len(waits),
            [f"{t} (run {run})" if run else t for t, run, _ in waits],
        )

        # Only now, with somewhere for an ending to land. Work that finished
        # while the turn was still running is announced to nobody, and asking
        # first would lose anything that ended in between. ``_settle`` claims
        # each wait once, so an ending arriving here too is harmless.
        for task_id, run_id, job_status in waits:
            if _is_over(db, run_id, job_status):
                logger.info("Wait %s was already over when it was made", task_id)
                _settle(r, task_id, _over_line(db, task_id, run_id, job_status))
    finally:
        db_gen.close()


def _over_line(db, task_id: str, run_id: Optional[str], job_status: Optional[str]) -> str:
    """What to say about a wait that had already ended before it was made."""
    if run_id is None:
        return _job_line(task_id, job_status or "finished")
    run_uuid = _as_uuid(run_id)
    status = (_run_status(db, run_uuid) if run_uuid else None) or ""
    return _run_line(db, run_id, status)


# ------------------------------------------------------------------
# Ending a wait
# ------------------------------------------------------------------


def on_test_run_finished(run_id: str, status: str, org_id: str, user_id: str) -> None:
    """A run ended. Settle the wait that named it, if any."""
    from rhesis.backend.app.database import get_db_with_tenant_variables

    r = get_redis()
    named = r.get(f"arch:run:{run_id}")
    if named is None:
        return
    r.delete(f"arch:run:{run_id}")

    # Only once there is someone to tell: most runs have nobody waiting.
    db_gen = get_db_with_tenant_variables(organization_id=org_id, user_id=user_id)
    db = next(db_gen)
    try:
        line = _run_line(db, run_id, status)
    finally:
        db_gen.close()
    _settle(r, _text(named), line)


def on_job_finished(celery_task_id: str, outcome: str) -> None:
    """A job ended. Settle the wait that named it, unless it names a run.

    The job that starts a run ends long before the run does, and the run says
    when it is over itself.
    """
    r = get_redis()
    raw = r.get(f"arch:task:{celery_task_id}")
    if raw is None:
        return
    if json.loads(_text(raw)).get("run_id"):
        return
    _settle(r, str(celery_task_id), _job_line(celery_task_id, outcome))


def _settle(r: _redis_lib.Redis, task_id: str, line: str) -> None:
    """Record one wait's answer, and resume the session once none are left."""
    raw = r.get(f"arch:task:{task_id}")
    if raw is None:
        return
    # Claim it first, so two events about one wait cannot both count.
    if not r.delete(f"arch:task:{task_id}"):
        return

    context = json.loads(_text(raw))
    if context.get("run_id"):
        r.delete(f"arch:run:{context['run_id']}")
    session_id = context["session_id"]
    r.set(f"arch:result:{session_id}:{task_id}", line, ex=_KEY_TTL)

    remaining = r.decr(f"arch:count:{session_id}")
    logger.info("Wait %s settled, %d left for session %s", task_id, max(remaining, 0), session_id)
    if remaining <= 0:
        _resume(r, session_id, context)


# ------------------------------------------------------------------
# What the agent is told
# ------------------------------------------------------------------


def _job_line(task_id: str, outcome: str) -> str:
    return f"Task {task_id} {outcome}."


def _run_line(db, run_id: str, status: str) -> str:
    """One line about a finished run, with its counts where they are useful.

    Counts are read from the run rather than carried on the event. A run is a
    chord of many jobs and none of them is "the run", so the run itself is the
    only honest source, and it is committed by the time this is called.
    """
    plain = f"Test run {run_id} ended: {status}."
    if status not in _COUNTED:
        return plain

    try:
        from rhesis.backend.app.models.test_run import TestRun
        from rhesis.backend.jobs.execution.result_processor import get_test_statistics

        run = db.query(TestRun).filter(TestRun.id == _as_uuid(run_id)).first()
        if run is None:
            return plain
        total, passed, failed, errors, _ = get_test_statistics(run, db)
    except Exception:
        logger.warning("Could not count the results of run %s", run_id, exc_info=True)
        return plain

    detail = f"{passed} passed, {failed} failed"
    if errors:
        detail += f", {errors} could not run"
    return f"Test run {run_id} ended: {status} ({detail} out of {total}). test_run_id={run_id}"


# ------------------------------------------------------------------
# Waking the session
# ------------------------------------------------------------------


def _resume(r: _redis_lib.Redis, session_id: str, context: Dict[str, Any]) -> None:
    """Gather what every wait answered and start the next turn."""
    lines: List[str] = []
    for key in list(r.scan_iter(f"arch:result:{session_id}:*", count=100)):
        value = r.get(key)
        if value:
            lines.append(_text(value))
        r.delete(key)
    r.delete(f"arch:count:{session_id}")

    message = (
        f"{ARCHITECT_RESUME_PREFIX} The background work you were waiting for has "
        "finished. Here is how it went:\n"
        + "\n".join(f"- {line}" for line in lines)
        + "\nPlease continue with the next steps in the plan."
    )

    logger.info("Nothing left to wait for, resuming session %s", session_id)

    from rhesis.backend.jobs.architect.chat import architect_chat_task

    architect_chat_task.apply_async(
        kwargs={
            "session_id": session_id,
            "user_message": message,
            "auto_approve": context.get("auto_approve"),
        },
        headers={
            "organization_id": context.get("org_id") or "",
            "user_id": context.get("user_id") or "",
            "project_id": context.get("project_id") or "",
        },
    )


def session_for(task_id: str) -> Optional[str]:
    """The session waiting on ``task_id``, for addressing live progress."""
    try:
        raw = get_redis().get(f"arch:task:{task_id}")
    except Exception:
        logger.debug("Could not look up the session waiting on %s", task_id, exc_info=True)
        return None
    if raw is None:
        return None
    try:
        context = json.loads(_text(raw))
    except (json.JSONDecodeError, TypeError):
        return None
    session_id = context.get("session_id") if isinstance(context, dict) else None
    return str(session_id) if session_id else None
