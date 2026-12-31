"""A code metric in an evaluation, with a stand-in for the code runner."""

from types import SimpleNamespace

import pytest

from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.services import audit_events
from rhesis.backend.app.services.code_metric import runner
from rhesis.backend.app.services.run_metrics import checked_run_targets
from rhesis.backend.metrics.evaluator import MetricEvaluator
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.sdk.metrics import MetricConfig

CODE = "def evaluate(output):\n    return True\n"
CALLS = [{"name": "a", "arguments": {}}, {"name": "b", "arguments": {}}]


@pytest.fixture
def answer(monkeypatch):
    """What the runner answers for every unit."""
    result = {"status": "ok", "score": True, "reason": "Fine", "details": {"n": 1}}
    monkeypatch.setattr(get_application_settings(), "code_runner_url", "http://runner")
    monkeypatch.setattr(runner, "_post", lambda url, body: {"results": [result]})
    return result


def _evaluate(on="turn"):
    metric = MetricConfig(
        id="m-1",
        name="Code",
        class_name="CodeMetric",
        backend="rhesis",
        score_type="numeric",
        threshold=1,
        threshold_operator=">=",
        parameters={"code": CODE, "min_score": 0, "max_score": 1},
        target={"on": on},
    )
    response = ResponseTrace(input="Hi", output="Hello", tool_calls=CALLS)
    return MetricEvaluator().evaluate([metric], response, None)["Code"]


@pytest.mark.parametrize("score", [True, False])
def test_it_passes_or_fails_with_its_reason(answer, score):
    answer["score"] = score
    result = _evaluate()
    assert result["is_successful"] is score
    assert result["reason"] == "Fine"
    assert not result.get("error")
    assert result["details"] == {"n": 1}


def test_an_error_in_the_code_says_what_and_where(answer):
    answer.update(status="error", error={"type": "KeyError", "message": "x", "line": 2})
    result = _evaluate()
    assert not result["is_successful"]
    assert "KeyError" in result["error"]


def test_without_a_runner_it_is_an_error(answer, monkeypatch):
    monkeypatch.setattr(get_application_settings(), "code_runner_url", None)
    result = _evaluate()
    assert not result["is_successful"]
    assert "not configured" in result["error"]


def test_a_crash_is_audited_with_the_metric(answer, monkeypatch):
    seen = []
    monkeypatch.setattr(runner, "record_code_crash", lambda org, metric: seen.append(metric))
    answer.update(status="crashed", error={"type": "Crash", "message": "x"})
    assert _evaluate()["error"]
    assert seen == ["m-1"]


def test_a_crash_is_recorded_once_a_minute(monkeypatch):
    seen = []
    monkeypatch.setattr(audit_events, "record_audit_event", lambda *a, **k: seen.append(a[0]))
    for _ in range(2):
        audit_events.record_code_crash("org-crash-test", "m-1")
    assert seen == [audit_events.METRIC_CODE_CRASHED]


def test_a_run_can_judge_it_on_another_target():
    metric = SimpleNamespace(
        id="m-1",
        name="Code",
        class_name="CodeMetric",
        config={"code": CODE, "target": {"on": "turn"}},
        ground_truth_required=False,
        evaluation_examples=None,
        score_type="numeric",
    )
    checked = checked_run_targets([metric], {"m-1": {"on": "tool_call"}})
    assert checked["m-1"]["on"] == "tool_call"
