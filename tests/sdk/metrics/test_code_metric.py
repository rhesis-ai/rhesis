"""CodeMetric: what is checked before code is stored, what the code gets, and what a runner's
result becomes. The code itself only ever runs in the platform's code runner."""

import asyncio
import json
import threading
from unittest.mock import patch

import pytest

from rhesis.sdk.config import METRIC_SAVE_TIMEOUT
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics import CodeMetric
from rhesis.sdk.metrics.providers.native.code_metric import MAX_CODE_BYTES, check_code
from rhesis.sdk.metrics.targets import evaluate_target
from rhesis.sdk.models.request_timeout import resolve_remaining_budget, scoped_request_timeout

CODE = "def evaluate(output):\n    return True\n"


def _metric(result):
    sent = []

    def run(code, unit):
        sent.append((code, unit))
        return {"status": "ok", "score": 1.0, "reason": None, "details": None, **result}

    metric = CodeMetric(code=CODE, name="Code")
    metric.run_code = run
    return metric, sent


def _trace():
    return Trace.from_response(
        "Where is my order?", "It ships today.", tool_calls=[{"name": "find", "arguments": {}}]
    )


@pytest.mark.parametrize(
    "code, problem",
    [
        ("", "code"),
        ("def nope(): pass", "evaluate"),
        ("async def evaluate(output): return 1", "evaluate"),
        ("def evaluate(:", "line 1"),
        (CODE + "\0", "^(?!line None)"),
        ("def evaluate(answer): return 1", "answer"),
        (CODE + "#" * MAX_CODE_BYTES, "20"),
    ],
)
def test_code_that_can_not_run_is_refused(code, problem):
    with pytest.raises(ValueError, match=problem):
        check_code(code)


def test_checking_code_never_runs_it(tmp_path):
    marker = tmp_path / "ran"
    check_code(f"open({str(marker)!r}, 'w')\n{CODE}")
    assert not marker.exists()


def test_the_code_gets_plain_json_with_every_field():
    metric, sent = _metric({})
    evaluate_target(metric, _trace(), "run")
    [(code, unit)] = sent
    assert code == CODE
    assert json.loads(json.dumps(unit)) == unit
    assert unit["input"] == "Where is my order?"
    assert unit["trace"]["tool_calls"][0]["name"] == "find"
    # Outside a test every expectation is there, and null.
    assert set(unit["expectations"].values()) == {None}


@pytest.mark.parametrize("score, passed", [(1.0, True), (0.0, False)])
def test_the_code_decides_what_passes(score, passed):
    metric, _ = _metric({"score": score})
    result = evaluate_target(metric, _trace(), "run")
    assert (result.score, result.details["is_successful"]) == (score, passed)


def test_details_and_reason_are_kept():
    metric, _ = _metric({"reason": "Short", "details": {"words": 3}})
    result = evaluate_target(metric, _trace(), "run")
    assert result.details["reason"] == "Short"
    assert result.details["details"] == {"words": 3}


@pytest.mark.parametrize(
    "answer, named",
    [
        ({"status": "error", "error": {"type": "KeyError", "message": "x", "line": 3}}, "line 3"),
        ({"status": "timeout", "error": {"type": "TimeoutError", "message": "slow"}}, "slow"),
        ({"score": 0.8}, "True or False"),
        ({"score": 7.0}, "True or False"),
        ({"score": float("nan")}, "True or False"),
    ],
)
def test_a_failure_is_an_error_not_a_score(answer, named):
    metric, _ = _metric(answer)
    result = evaluate_target(metric, _trace(), "run")
    assert result.score is None
    assert named in result.details["error"]


def test_without_a_runner_it_does_not_run_the_code():
    with pytest.raises(RuntimeError):
        CodeMetric(code=CODE, name="Code").evaluate(output="x")


def test_it_round_trips():
    stored, waits = [], []

    class Api:
        def send_request(self, endpoint, method, data=None, params=None, url_params=None, **kw):
            if method.value == "GET":
                return stored
            waits.append(kw.get("timeout"))
            stored.append({**data, "id": "m-1", "saved_target": None})
            return stored[-1]

    client = "rhesis.sdk.metrics.providers.native.serialization.APIClient"
    with patch(client, return_value=Api()):
        CodeMetric(code=CODE, name="Code").push()
        pulled = CodeMetric.pull(name="Code")
    assert (pulled.code, pulled.name) == (CODE, "Code")
    # A save waits for the code review, which takes longer than other calls.
    assert waits == [METRIC_SAVE_TIMEOUT]


def test_async_calls_wait_on_their_own_threads_with_the_callers_budget():
    seen = {}

    def run(code, unit):
        seen["thread"] = threading.current_thread().name
        seen["budget"] = resolve_remaining_budget()
        return {"status": "ok", "score": 1.0, "reason": None, "details": None}

    metric = CodeMetric(code=CODE, name="Code")
    metric.run_code = run

    async def call():
        with scoped_request_timeout(lambda: 5.0, remaining_budget=lambda: 7.0):
            return await metric.a_evaluate(output="Hi")

    assert asyncio.run(call()).score == 1.0
    assert seen == {"thread": seen["thread"], "budget": 7.0}
    assert seen["thread"].startswith("code-metric")
