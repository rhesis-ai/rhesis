"""Rhesis-side model usage tallied per test run in Redis and priced at the end."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services.dev_run import run_usage
from rhesis.backend.app.usage_attribution import run_usage_attribution
from rhesis.backend.app.utils.usage_tracking import accrue_model_tokens


class _Pipeline:
    def __init__(self, client):
        self.client, self.ops = client, []

    def hincrby(self, key, field, amount):
        self.ops.append(lambda: self.client.hincrby(key, field, amount))

    def expire(self, key, ttl):
        self.ops.append(lambda: self.client.ttls.__setitem__(key, ttl))

    def hgetall(self, key):
        self.ops.append(lambda: dict(self.client.data.get(key, {})))

    def delete(self, key):
        self.ops.append(lambda: self.client.data.pop(key, None))

    def execute(self):
        return [op() for op in self.ops]


class _FakeRedis:
    def __init__(self):
        self.data, self.ttls = {}, {}

    def hincrby(self, key, field, amount):
        bucket = self.data.setdefault(key, {})
        bucket[field] = str(int(bucket.get(field, 0)) + amount)

    def pipeline(self):
        return _Pipeline(self)


class _Down:
    def pipeline(self):
        raise ConnectionError("redis is down")


@pytest.fixture
def fake_redis():
    client = _FakeRedis()
    with patch.object(run_usage, "store_client", return_value=client):
        yield client


def _prices(model, input_tokens, output_tokens):
    return None if model.startswith("unknown") else input_tokens * 0.001 + output_tokens * 0.002


def test_accumulates_and_prices(fake_redis):
    with run_usage_attribution("run-1"):
        run_usage.record_run_usage("openai/gpt-4o", 100, 10)
        run_usage.record_run_usage("openai/gpt-4o", 50, 5)
        run_usage.record_run_usage("unknown/x:y", 7, 3)
    run_usage.record_run_usage("openai/gpt-4o", 999, 999)  # no run bound: not tallied
    assert fake_redis.ttls["run_usage:run-1"] == run_usage.TTL_SECONDS

    with patch.object(run_usage, "listed_cost_usd", side_effect=_prices):
        usage = run_usage.take_run_usage("run-1")
    assert usage["input_tokens"] == 157 and usage["output_tokens"] == 18
    assert usage["models"]["openai/gpt-4o"] == {
        "input_tokens": 150,
        "output_tokens": 15,
        "cost_usd": 0.18,
    }
    assert usage["models"]["unknown/x:y"]["cost_usd"] is None
    assert usage["unpriced_models"] == ["unknown/x:y"]
    assert usage["cost_usd"] == 0.18


def test_take_deletes_the_tally(fake_redis):
    with run_usage_attribution("run-2"):
        run_usage.record_run_usage("openai/gpt-4o", 1, 1)
    assert run_usage.take_run_usage("run-2") is not None
    assert run_usage.take_run_usage("run-2")["cost_usd"] == 0


def test_redis_down_returns_none_and_never_raises():
    with patch.object(run_usage, "store_client", return_value=_Down()):
        with run_usage_attribution("run-3"):
            run_usage.record_run_usage("openai/gpt-4o", 1, 1)
        assert run_usage.take_run_usage("run-3") is None
    with patch.object(run_usage, "store_client", return_value=None):
        assert run_usage.take_run_usage("run-3") is None


class _Model:
    PROVIDER = "openai"
    model_name = "gpt-4o-mini"
    usage_metered = False


def test_sink_tallies_unmetered_calls_of_a_bound_run(fake_redis):
    usage = {"input_tokens": 12, "output_tokens": 3, "total_tokens": 15}
    with patch("rhesis.backend.app.utils.usage_tracking.usage_coalescer.add"):
        with run_usage_attribution("run-4"):
            accrue_model_tokens(usage, _Model())
    assert fake_redis.data["run_usage:run-4"] == {
        "openai/gpt-4o-mini:in": "12",
        "openai/gpt-4o-mini:out": "3",
    }


def test_a_model_call_does_not_wait_on_redis():
    with patch.object(run_usage, "store_client") as client:
        with patch.object(run_usage, "flush_run_usage"):
            with run_usage_attribution("run-5"):
                run_usage.record_run_usage("openai/gpt-4o", 1, 1)
    client.assert_not_called()
    run_usage._pending.pop("run-5", None)


def test_the_tally_is_in_redis_when_collection_is_queued(fake_redis):
    """Collection takes the tally and may start on another worker at once, so the tally
    can't wait for the run's binding to end."""
    from types import SimpleNamespace

    from rhesis.backend.jobs.execution import shared

    seen = {}

    def _queued(statuses):
        seen.update(fake_redis.data.get("run_usage:run-6", {}))
        return MagicMock()

    test_run = SimpleNamespace(id="run-6", organization_id=None, user_id=None, project_id=None)
    with patch.object(shared, "collect_results") as collect:
        collect.s.side_effect = _queued
        with run_usage_attribution("run-6"):
            run_usage.record_run_usage("openai/gpt-4o", 100, 10)
            shared.trigger_results_collection(test_run, [{"status": "succeeded"}])

    assert seen == {"openai/gpt-4o:in": "100", "openai/gpt-4o:out": "10"}
