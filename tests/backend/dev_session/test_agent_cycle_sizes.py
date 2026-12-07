"""check_agent, run_agent's estimate and get_run_summary stay inside contract 14's limits,
measured with o200k_base as the MCP server sends them; and the summary's own rules."""

import json
import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import RunOrigin
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.schemas.dev_run import BudgetFit, CostRange, Range, RunEstimate
from rhesis.backend.app.services.dev_run import check as check_module
from rhesis.backend.app.services.dev_run import summary as summary_module
from rhesis.backend.app.services.instance_readiness import no_model_problem

pytestmark = pytest.mark.unit


@pytest.fixture(scope="module")
def count():
    tiktoken = pytest.importorskip("tiktoken")
    try:
        encoding = tiktoken.get_encoding("o200k_base")
    except Exception as error:  # the encoding is downloaded on first use
        pytest.skip(f"o200k_base unavailable: {error}")
    return lambda payload: len(encoding.encode(json.dumps(payload, default=str)))


def _failing_check():
    project = Project(id=uuid.uuid4(), name="support-agent")
    problems = check_module._connection_problems(
        project, "local", False, [], {"arriving": False, "last_seen_s": None, "source": None}
    )
    return {
        "state": "not_connected",
        "instance": {"kind": "local", "model_ready": False},
        "project": {"id": str(project.id), "name": project.name},
        "environment": "local",
        "functions": [],
        "probes": [],
        "traces": {"arriving": False, "last_seen_s": None, "source": None},
        "code": None,
        "problems": [*problems, no_model_problem()],
    }


def test_a_failing_check_is_under_500_tokens(count):
    assert count(_failing_check()) < 500


def test_the_estimate_is_small(count):
    estimate = RunEstimate(
        dry_run=True,
        conversations=30,
        tests=10,
        repeats=3,
        cost_usd=CostRange(
            low=0.3, high=0.55, agent=Range(low=0.25, high=0.42), rhesis=Range(low=0.05, high=0.13)
        ),
        minutes=Range(low=3, high=6),
        basis="last run of handle: 0.014 USD and 21 s per conversation",
        budget=BudgetFit(limit_usd=5.0, spent_usd=0.41, left_usd=4.59, fits=True),
        execution="parallel, up to 10 conversations at a time",
    )
    assert count(estimate.model_dump()) < 300


def _result(metrics, verdict="fail", execution="ok"):
    return models.TestResult(
        test_id=uuid.uuid4(),
        execution=execution,
        verdict=verdict if execution == "ok" else None,
        test_metrics={"metrics": metrics},
    )


EFFECTS = [
    {"probe": "refunds", "tests_changed": 10, "keys_changed": 17},
    {"probe": "outbound_emails", "tests_changed": 4, "keys_changed": 4},
]
PROBE_WARNING = {
    "code": "probe_failed",
    "probe": "outbound_emails",
    "count": 3,
    "error": "ConnectionError: No connection serves probe outbound_emails in p:local",
    "fix": summary_module._PROBE_FIX,
}


def _completed_summary(
    monkeypatch, metric_names, results_per_metric=30, effects=(), probe_warnings=()
):
    results = [
        _result({name: {"is_successful": i % 3 != 0} for name in metric_names})
        for i in range(results_per_metric)
    ]
    run = models.TestRun(
        id=uuid.uuid4(),
        origin=RunOrigin.LOCAL.value,
        dev_session_id=uuid.uuid4(),
        attributes={
            "status": "Completed",
            "repeats": 3,
            "tests": 10,
            "total_tests": 30,
            "started_at": "2026-12-07T10:00:00+00:00",
            "completed_at": "2026-12-07T10:03:30+00:00",
            "run_warnings": ["code_changed_during_run"],
        },
    )
    code = {"sha": "4f2c1a9", "dirty": ["prompts/support.md"], "surface": "9be1c3"}
    monkeypatch.setattr(summary_module, "_results", lambda db, test_run: results)
    monkeypatch.setattr(summary_module, "_cost", lambda db, test_run: 0.41)
    monkeypatch.setattr(summary_module, "_code", lambda db, test_run: code)
    monkeypatch.setattr(summary_module, "_effects", lambda db, test_run: list(effects))
    monkeypatch.setattr(
        summary_module, "_probe_warnings", lambda db, test_run: list(probe_warnings)
    )
    return summary_module.run_summary(SimpleNamespace(), run)


def test_the_summary_at_its_caps_is_under_1500_tokens(count, monkeypatch):
    names = [f"Metric number {i} with a fairly long descriptive name" for i in range(12)]
    summary = _completed_summary(
        monkeypatch, names, effects=EFFECTS, probe_warnings=[PROBE_WARNING]
    )
    assert len(summary["metrics"]) == summary_module.MAX_METRICS
    assert summary["more_metrics"] == 4
    assert count(summary) < 1500


def test_the_summary_counts_and_names(monkeypatch):
    summary = _completed_summary(monkeypatch, ["Refund policy"])
    assert summary["run"]["minutes"] == 3.5 and summary["run"]["repeats"] == 3
    assert summary["metrics"] == [{"name": "Refund policy", "passed": 20, "of": 30}]
    assert summary["verdict"] == "0 of 30 conversations passed every check"
    assert [w["code"] for w in summary["warnings"]] == [
        "code_changed_during_run",
        "no_code_version",
        "rhesis_usage_missing",
    ]
    assert "?run=" in summary["url"]
    assert "errors" in summary and "more_metrics" not in summary


def test_a_running_summary_reports_progress(monkeypatch):
    run = models.TestRun(id=uuid.uuid4(), attributes={"status": "Progress", "total_tests": 30})
    monkeypatch.setattr(summary_module, "_results", lambda db, test_run: [_result({})] * 12)
    summary = summary_module.run_summary(SimpleNamespace(), run)
    assert summary["run"]["status"] == "progress"
    assert (summary["run"]["done"], summary["run"]["of"]) == (12, 30)
