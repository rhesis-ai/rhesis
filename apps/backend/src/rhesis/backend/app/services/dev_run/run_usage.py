"""Rhesis-side model usage per test run (Penelope and the judges), tallied in Redis.

The usage sink adds each call's tokens to ``run_usage:{test_run_id}`` while a run is
bound with ``run_usage_attribution``; the run's completion step prices the tally with
:func:`take_run_usage` and stores it on the run. A crashed worker loses at most that
run's tally.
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
_SHOWN = "shown"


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


def record_run_usage(
    model_name: str, input_tokens: int, output_tokens: int, shown_as: Optional[str] = None
) -> None:
    """Add one call's tokens to the bound run's tally. Best effort, never raises.
    ``model_name`` prices the tokens; the stored usage calls the model ``shown_as``."""
    test_run_id = current_usage_run()
    if not test_run_id or not model_name:
        return
    try:
        client = store_client()
        if client is None:
            return
        key = _key(test_run_id)
        pipe = client.pipeline()
        pipe.hincrby(key, f"{model_name}:{_INPUT}", int(input_tokens or 0))
        pipe.hincrby(key, f"{model_name}:{_OUTPUT}", int(output_tokens or 0))
        if shown_as and shown_as != model_name:
            pipe.hset(key, f"{model_name}:{_SHOWN}", shown_as)
        pipe.expire(key, TTL_SECONDS)
        pipe.execute()
    except Exception:
        logger.debug("Could not tally run usage for %s", test_run_id, exc_info=True)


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


def _shown_names(raw: Dict[str, str]) -> Dict[str, str]:
    """What to call each model that isn't shown by its own name."""
    suffix = f":{_SHOWN}"
    return {field[: -len(suffix)]: name for field, name in raw.items() if field.endswith(suffix)}


def _add_priced(
    priced: Dict[str, Dict[str, Any]], name: str, counts: Dict[str, int], cost: Optional[float]
) -> None:
    entry = priced.setdefault(name, {"input_tokens": 0, "output_tokens": 0, "cost_usd": None})
    entry["input_tokens"] += counts["input_tokens"]
    entry["output_tokens"] += counts["output_tokens"]
    if cost is not None:
        entry["cost_usd"] = round((entry["cost_usd"] or 0.0) + cost, 6)


def price_usage(
    models: Dict[str, Dict[str, int]], shown: Optional[Dict[str, str]] = None
) -> Dict[str, Any]:
    """Totals and USD cost per model; a model with no listed price counts as 0 and is named.
    Models ``shown`` under one name are added up under it."""
    shown = shown or {}
    priced: Dict[str, Dict[str, Any]] = {}
    unpriced = []
    total_in = total_out = 0
    total_cost = 0.0
    for model in sorted(models):
        counts = models[model]
        cost = listed_cost_usd(priced_as(model), counts["input_tokens"], counts["output_tokens"])
        name = shown.get(model, model)
        if cost is None and name not in unpriced:
            unpriced.append(name)
        _add_priced(priced, name, counts, cost)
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
    raw = raw or {}
    return price_usage(_tokens_by_model(raw), _shown_names(raw))
