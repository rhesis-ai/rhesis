"""Rhesis-side model usage per test run (Penelope and the judges), tallied in Redis.

The usage sink adds each call's tokens to an in-memory tally while a run is bound with
``run_usage_attribution``, so a model call never waits on Redis. :func:`flush_run_usage`
moves it to ``run_usage:{test_run_id}`` before the run's completion step is queued, and
again when the binding ends; that step prices it with :func:`take_run_usage` and stores it
on the run. A crashed worker loses at most that run's tally.
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, Optional, Union
from uuid import UUID

from rhesis.backend.app.quota.hosted_pricing import listed_cost_usd, priced_as
from rhesis.backend.app.services.cache import RedisBackedCache
from rhesis.backend.app.services.redis_constants import RedisDatabase
from rhesis.backend.app.usage_attribution import current_usage_run

logger = logging.getLogger(__name__)

KEY_PREFIX = "run_usage:"
TTL_SECONDS = 24 * 60 * 60
_INPUT = "in"
_OUTPUT = "out"


class _RunUsageStore(RedisBackedCache):
    """Only the connection handling of the base: without Redis nothing is tallied. Also holds
    the code states of a run's tests (``code_version``)."""

    def __init__(self) -> None:
        super().__init__(redis_db=RedisDatabase.RUN_USAGE, cache_name="RunUsage")

    def client(self) -> Optional[Any]:
        self.initialize()
        return self._redis


_store: Optional[_RunUsageStore] = None
_store_lock = threading.Lock()


def store_client() -> Optional[Any]:
    global _store
    if _store is None:
        with _store_lock:
            if _store is None:
                _store = _RunUsageStore()
    return _store.client()


def _key(test_run_id: str) -> str:
    return f"{KEY_PREFIX}{test_run_id}"


_pending: Dict[str, Dict[str, int]] = {}
_pending_lock = threading.Lock()


def record_run_usage(model_name: str, input_tokens: int, output_tokens: int) -> None:
    """Add one call's tokens to the bound run's tally, in memory. Never raises."""
    test_run_id = current_usage_run()
    if not test_run_id or not model_name:
        return
    with _pending_lock:
        tally = _pending.setdefault(test_run_id, {})
        for side, tokens in ((_INPUT, input_tokens), (_OUTPUT, output_tokens)):
            field = f"{model_name}:{side}"
            tally[field] = tally.get(field, 0) + int(tokens or 0)


def flush_run_usage(test_run_id: Union[str, UUID]) -> None:
    """Add the run's tally so far to Redis, where its completion step reads it. Best
    effort: without Redis the tally is dropped, as a call's would have been."""
    with _pending_lock:
        tally = _pending.pop(str(test_run_id), None)
    if not tally:
        return
    try:
        client = store_client()
        if client is None:
            return
        key = _key(str(test_run_id))
        pipe = client.pipeline()
        for field, tokens in tally.items():
            pipe.hincrby(key, field, tokens)
        pipe.expire(key, TTL_SECONDS)
        pipe.execute()
    except Exception:
        logger.warning("Could not tally run usage for %s", test_run_id, exc_info=True)


def _tokens_by_model(raw: Dict[str, str]) -> Dict[str, Dict[str, int]]:
    models: Dict[str, Dict[str, int]] = {}
    for field, value in raw.items():
        # The model name may itself contain colons, so split on the last one.
        model, _, side = field.rpartition(":")
        if not model or side not in (_INPUT, _OUTPUT):
            continue
        counts = models.setdefault(model, {"input_tokens": 0, "output_tokens": 0})
        counts["input_tokens" if side == _INPUT else "output_tokens"] += int(value)
    return models


def price_usage(models: Dict[str, Dict[str, int]]) -> Dict[str, Any]:
    """Totals and USD cost per model; a model with no listed price counts as 0 and is named."""
    priced: Dict[str, Dict[str, Any]] = {}
    unpriced = []
    total_in = total_out = 0
    total_cost = 0.0
    for model in sorted(models):
        counts = models[model]
        cost = listed_cost_usd(priced_as(model), counts["input_tokens"], counts["output_tokens"])
        if cost is None:
            unpriced.append(model)
        priced[model] = {**counts, "cost_usd": round(cost, 6) if cost is not None else None}
        total_in += counts["input_tokens"]
        total_out += counts["output_tokens"]
        total_cost += cost or 0.0
    usage: Dict[str, Any] = {
        "input_tokens": total_in,
        "output_tokens": total_out,
        "cost_usd": round(total_cost, 6),
        "models": priced,
    }
    if unpriced:
        usage["unpriced_models"] = unpriced
    return usage


def take_run_usage(test_run_id: Union[str, UUID]) -> Optional[Dict[str, Any]]:
    """The run's priced tally, removed from Redis; zero when the run made no model calls,
    None when Redis is down."""
    try:
        client = store_client()
        if client is None:
            return None
        key = _key(str(test_run_id))
        pipe = client.pipeline()
        pipe.hgetall(key)
        pipe.delete(key)
        raw, _ = pipe.execute()
    except Exception:
        logger.warning("Could not read run usage for %s", test_run_id, exc_info=True)
        return None
    models = _tokens_by_model(raw or {})
    return price_usage(models)
