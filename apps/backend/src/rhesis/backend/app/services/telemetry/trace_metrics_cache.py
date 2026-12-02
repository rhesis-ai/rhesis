"""Debounce cache for conversation-level trace metrics evaluation.

When a multi-turn conversation is active, each turn triggers a turn-level
evaluation immediately. For conversation-level metrics, we schedule a
delayed Celery task that fires after an inactivity timeout. Each new turn
resets the timer by revoking the previous scheduled task and scheduling
a new one.

This module manages the pending task IDs in Redis (or in-memory fallback)
so that any worker can look up and revoke a previously scheduled task.
"""

import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Tuple

from rhesis.backend.app.constants import DEFAULT_CONVERSATION_DEBOUNCE_SECONDS
from rhesis.backend.app.services.cache import RedisBackedCache
from rhesis.backend.app.services.redis_constants import RedisDatabase

logger = logging.getLogger(__name__)

# Keys carry org and project so two tenants with the same trace id never revoke or
# complete each other's evaluation. "v2" keeps them apart from older un-scoped keys.
_PREFIX = "tracemetrics:v2:pending:"
_COMPLETE_PREFIX = "tracemetrics:v2:complete:"
_DUE_PREFIX = "tracemetrics:v2:due:"
# Kept past the due time, so a key outlives any quiet period it times.
_KEY_MARGIN_SECONDS = 600


def _key(prefix: str, organization_id: str, project_id: str, trace_id: str) -> str:
    return f"{prefix}{organization_id}:{project_id}:{trace_id}"


class TraceMetricsDebounceCache(RedisBackedCache):
    """Tracks pending conversation-level evaluation task IDs per trace."""

    def __init__(self) -> None:
        super().__init__(
            redis_db=RedisDatabase.TRACE_METRICS_DEBOUNCE,
            cache_name="trace-metrics-debounce",
            ttl=600,
        )

    def register_pending_eval(
        self,
        organization_id: str,
        project_id: str,
        trace_id: str,
        task_id: str,
        due: Optional[datetime] = None,
    ) -> Optional[str]:
        """Store the Celery task ID for a scheduled conversation eval, and when it is due.

        Returns the previous task ID if one existed (caller should revoke it).
        """
        key = _key(_PREFIX, organization_id, project_id, trace_id)
        ttl = self._ttl
        if due is not None:
            wait = (due - datetime.now(timezone.utc)).total_seconds()
            ttl = max(ttl, int(wait) + _KEY_MARGIN_SECONDS)
            due_key = _key(_DUE_PREFIX, organization_id, project_id, trace_id)
            self._set(due_key, due.isoformat(), ttl=ttl)
        previous = self._getdel(key)
        self._set(key, task_id, ttl=ttl)
        return previous

    def pop_pending_eval(
        self, organization_id: str, project_id: str, trace_id: str
    ) -> Optional[str]:
        """Retrieve and delete the pending task ID for a trace."""
        self._delete(_key(_DUE_PREFIX, organization_id, project_id, trace_id))
        return self._getdel(_key(_PREFIX, organization_id, project_id, trace_id))

    def clear_due(self, organization_id: str, project_id: str, trace_id: str) -> None:
        """The scheduled evaluation ran: the conversation no longer waits. The pending task id
        stays, so a newer turn still revokes the task it replaces."""
        self._delete(_key(_DUE_PREFIX, organization_id, project_id, trace_id))

    def due_times(self, traces: List[Tuple[str, str, str]]) -> List[Optional[str]]:
        """When each (organization, project, trace) conversation eval is due, if pending."""
        return self._mget([_key(_DUE_PREFIX, *trace) for trace in traces])

    def mark_complete(self, organization_id: str, project_id: str, trace_id: str) -> None:
        """Mark a conversation as complete to prevent further debounce scheduling."""
        self._set(_key(_COMPLETE_PREFIX, organization_id, project_id, trace_id), "1")

    def is_complete(self, organization_id: str, project_id: str, trace_id: str) -> bool:
        """Check if a conversation has been marked complete."""
        return self._get(_key(_COMPLETE_PREFIX, organization_id, project_id, trace_id)) == "1"

    def _on_reconnect(self) -> None:
        # Reads go to Redis now; pending task IDs left here would never be revoked.
        with self._lock:
            self._evict_stale()
            entries = dict(self._memory)
            self._memory.clear()
            self._memory_timestamps.clear()
        self._pipeline_set(entries)


# ---------------------------------------------------------------
# Module-level singleton and public API
# ---------------------------------------------------------------

_cache = TraceMetricsDebounceCache()


def initialize_cache() -> None:
    """Initialize the trace metrics debounce cache (call at app startup)."""
    _cache.initialize()


def _get_cache() -> TraceMetricsDebounceCache:
    _cache._reconnect_if_due()
    return _cache


def schedule_conversation_eval(
    trace_id: str,
    project_id: str,
    organization_id: str,
    debounce_seconds: int = DEFAULT_CONVERSATION_DEBOUNCE_SECONDS,
) -> None:
    """Schedule or reset a debounced conversation-level evaluation.

    If a previous evaluation was already scheduled for this trace_id,
    it is revoked before scheduling a new one.
    """
    from rhesis.backend.celery.core import app as celery_app
    from rhesis.backend.jobs.telemetry.evaluate import (
        evaluate_conversation_trace_metrics,
    )

    # Schedule new delayed task first to get the task ID
    result = evaluate_conversation_trace_metrics.apply_async(
        args=[trace_id, project_id, organization_id],
        countdown=debounce_seconds,
    )

    # Register and get previous task ID (if any)
    due = datetime.now(timezone.utc) + timedelta(seconds=debounce_seconds)
    previous_task_id = _get_cache().register_pending_eval(
        organization_id, project_id, trace_id, result.id, due
    )
    if previous_task_id:
        celery_app.control.revoke(previous_task_id)
        logger.debug(
            f"[TRACE_METRICS] Revoked previous conversation eval "
            f"task {previous_task_id} for trace {trace_id}"
        )

    logger.debug(
        f"[TRACE_METRICS] Scheduled conversation eval "
        f"task {result.id} for trace {trace_id} "
        f"(countdown={debounce_seconds}s)"
    )


def signal_conversation_complete(
    trace_id: str,
    project_id: str,
    organization_id: str,
) -> None:
    """Bypass debounce and evaluate conversation metrics immediately.

    Called when Penelope finishes a multi-turn test execution. The
    conversation is definitively over so there is no need to wait for
    the inactivity timeout.

    Steps:
      1. Dispatch immediate conversation evaluation (if this fails,
         the pending debounce remains as a safety net).
      2. Mark the trace as complete so future turns (still in the
         enrichment pipeline) skip debounce scheduling.
      3. Revoke any pending debounced task.
    """
    from rhesis.backend.celery.core import app as celery_app
    from rhesis.backend.jobs.telemetry.evaluate import (
        evaluate_conversation_trace_metrics,
    )

    # Dispatch first: if this fails the debounce stays as a safety net.
    evaluate_conversation_trace_metrics.delay(trace_id, project_id, organization_id)
    logger.debug(
        f"[TRACE_METRICS] Dispatched immediate conversation eval "
        f"for trace {trace_id} (conversation complete)"
    )

    # Mark complete so in-flight turns skip debounce scheduling.
    _get_cache().mark_complete(organization_id, project_id, trace_id)

    # Revoke the pending debounced task (no longer needed).
    previous_task_id = _get_cache().pop_pending_eval(organization_id, project_id, trace_id)
    if previous_task_id:
        celery_app.control.revoke(previous_task_id)
        logger.debug(
            f"[TRACE_METRICS] Revoked debounced conversation eval "
            f"task {previous_task_id} for trace {trace_id} "
            f"(conversation marked complete)"
        )


def is_conversation_complete(trace_id: str, project_id: str, organization_id: str) -> bool:
    """Check whether a conversation has been marked complete."""
    return _get_cache().is_complete(organization_id, project_id, trace_id)


def conversation_due_times(traces: List[Tuple[str, str, str]]) -> Dict[str, datetime]:
    """For each (organization, project, trace) whose conversation evaluation waits for the
    conversation to go quiet, when it runs, by trace id. Empty when the cache can't say."""
    if not traces:
        return {}
    try:
        values = _get_cache().due_times(traces)
    except Exception:
        logger.debug("[TRACE_METRICS] Could not read conversation due times", exc_info=True)
        return {}
    due: Dict[str, datetime] = {}
    now = datetime.now(timezone.utc)
    for (_, _, trace_id), value in zip(traces, values, strict=True):
        # A past time means the evaluation is running or its key outlived it.
        when = datetime.fromisoformat(value) if value else None
        if when and when > now:
            due[trace_id] = when
    return due


def conversation_judged(trace_id: str, project_id: str, organization_id: str) -> None:
    """Forget the scheduled evaluation of a conversation that is being judged now."""
    try:
        _get_cache().clear_due(organization_id, project_id, trace_id)
    except Exception:
        logger.debug("[TRACE_METRICS] Could not clear the due time", exc_info=True)
