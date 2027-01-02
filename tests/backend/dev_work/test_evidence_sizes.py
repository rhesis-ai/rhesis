"""compare_runs and get_trace_compact stay inside contract 14's limits at their caps, measured
with o200k_base on the JSON the MCP server sends."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import BaselineKind
from rhesis.backend.app.services.dev_run import compact_trace, explain_model
from rhesis.backend.app.services.dev_run import compare as compare_module
from rhesis.backend.app.services.dev_run.explain import MAX_DIFFERENCES, Difference
from rhesis.backend.app.services.telemetry.evaluation_trace import _node, _trace

pytestmark = pytest.mark.unit


def _side(passing_share, tests, metrics, repeats=3):
    side = compare_module.Side(
        run=models.TestRun(id=uuid.uuid4(), attributes={"repeats": repeats}), repeats=repeats
    )
    for m in range(metrics):
        key = f"metric-{m}"
        side.names[key] = f"Metric number {m} with a fairly long descriptive name"
        side.effect_failing[key] = int(tests * (1 - passing_share))
        for t in range(tests):
            passed = repeats if (t / tests) < passing_share else 0
            side.rates[key][f"test-{t}"] = [passed, repeats]
    for t in range(tests):
        test = f"test-{t}"
        side.all_tests.add(test)
        side.tests[test] = [repeats if (t / tests) < passing_share else 0, repeats]
        side.seconds[test] = [20.0 + t] * repeats
        side.cost[test] = [0.014] * repeats
        side.checks[test]["result"] = {"metric-0": True}
        side.failing_samples[test]["metric-0"] = (uuid.uuid4().hex, uuid.uuid4().hex[:16])
    return side


def test_compare_at_its_caps_is_under_1500_tokens(count, monkeypatch):
    label = "Scenario with a long name: refund during a payment gateway outage"
    monkeypatch.setattr(
        compare_module, "test_labels", lambda db, ids: {test: label for test in ids}
    )
    code = {"sha": "4f2c1a9", "dirty": ["app/tools.py", "prompts/support.md"]}
    monkeypatch.setattr(compare_module, "_code", lambda db, run: dict(code))
    monkeypatch.setattr(
        compare_module, "_surface", lambda db, a, b: {"prompt": "same", "tools": "changed"}
    )
    # Before passes the first 90% of tests and after the last 90%: some flip each way.
    before, after = _side(0.9, 30, 12), _side(0.1, 30, 12)
    after.tests = {t: [3 - v[0], 3] for t, v in before.tests.items()}
    verdict, result = compare_module.comparison_result(
        SimpleNamespace(), before, after, BaselineKind.PREVIOUS
    )
    result = {"comparison_id": str(uuid.uuid4()), **result, "url": "https://app/s?c=1"}
    assert len(result["metrics"]) == compare_module.MAX_METRICS
    assert result["more_metrics"] == 5
    assert len(result["flipped"]["to_fail"]) <= compare_module.MAX_FLIPPED
    assert count(result) < 1500


def test_an_explanation_at_its_caps_is_under_450_tokens(count):
    """On top of the comparison, and only when tests now fail."""
    what = ("The tool call leaves out the currency. " * 9)[: explain_model.WHAT_CHARS]
    line = Difference(what, 50, 50, 50, 50, example=str(uuid.UUID(int=7 << 90))).view()
    summary = ("The agent skips the lookup. " * 20)[: explain_model.SUMMARY_CHARS]
    noticed = [line] * explain_model.MAX_NOTICED
    model = {"summary": summary, "differences": noticed}
    assert count({"differences": [line] * MAX_DIFFERENCES, "model": model}) < 450


PROSE = (
    "The customer says the order never arrived and asks for the money back; the agent "
    "looks the order up, sees it was paid and not delivered, and issues a refund of 40 EUR. "
)


def _big_trace(spans=120):
    start = datetime(2026, 12, 7, tzinfo=timezone.utc)
    root = uuid.uuid4().hex[:16]
    nodes = [
        _node(
            row_id=None,
            span_id=root,
            parent_span_id=None,
            span_name="function.handle",
            span_kind="INTERNAL",
            span_type="function",
            start_time=start,
            end_time=start + timedelta(seconds=30),
            status_code="OK",
            status_message=None,
            attributes={"code.file.path": "app/agent.py", "code.function.name": "handle"},
            events=[],
            cost_usd=0.0,
        )
    ]
    for i in range(spans):
        nodes.append(
            _node(
                row_id=None,
                span_id=uuid.uuid4().hex[:16],
                parent_span_id=root,
                span_name="ai.tool.invoke",
                span_kind="INTERNAL",
                span_type="tool.invoke",
                start_time=start + timedelta(milliseconds=i),
                end_time=start + timedelta(milliseconds=i + 5),
                status_code="OK",
                status_message=None,
                attributes={
                    "ai.operation.type": "tool.invoke",
                    "ai.tool.name": f"lookup_order_{i}",
                    "ai.tool.input": json.dumps({"order_id": f"A{i}", "note": PROSE}),
                    "ai.tool.output": json.dumps({"id": uuid.uuid4().hex, "text": PROSE * 3}),
                    "code.file.path": "app/tools.py",
                    "code.line.number": 10 + i,
                    "code.function.name": f"lookup_order_{i}",
                },
                events=[],
                cost_usd=0.0,
            )
        )
    return _trace("a" * 32, "p", nodes)


def test_a_huge_trace_stays_under_its_token_limit(count, monkeypatch):
    trace = _big_trace()
    failing = trace.root_spans[0].children[5].span_id
    row = SimpleNamespace(
        level="unit",
        unit_span_id=failing,
        is_successful=False,
        not_applicable=False,
        metric_name="Refund policy",
        reason="Refunded twice. " * 40,
        relevant_spans=None,
        score=0.0,
    )
    monkeypatch.setattr(compact_trace, "stored_evaluation_trace", lambda *a: trace)
    monkeypatch.setattr(compact_trace, "results_for_trace", lambda *a: [row])
    monkeypatch.setattr(compact_trace, "_header", lambda *a: ["trace " + "a" * 32])
    for tokens in (compact_trace.MIN_TOKENS, compact_trace.DEFAULT_TOKENS):
        body = compact_trace.compact_trace(None, "a" * 32, "o", "p", max_tokens=tokens)
        assert count(body) < tokens
        assert body["cut"] is True
