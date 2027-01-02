"""check_agent and get_run_summary stay inside contract 14's limits,
measured with o200k_base as the MCP server sends them; and the summary's own rules."""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import FailureKind, RunOrigin, RunWarning
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.services.dev_run import check as check_module
from rhesis.backend.app.services.dev_run import summary as summary_module
from rhesis.backend.app.services.dev_run.failures import Failure, Group, group_view
from rhesis.backend.app.services.instance_readiness import no_model_problem

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _seeded_ids(monkeypatch):
    """Random ids tokenize to a different count each run, enough to move a summary at its
    caps across the limit. Seeded ids keep each measurement the same."""
    import random

    rng = random.Random(14)
    monkeypatch.setattr(uuid, "uuid4", lambda: uuid.UUID(int=rng.getrandbits(128), version=4))


def _failing_check():
    project = Project(id=uuid.uuid4(), name="support-agent")
    problems = check_module._connection_problems(
        project, "local", False, [], {"arriving": False, "last_seen_s": None, "source": None}, True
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
        dev_work_id=uuid.uuid4(),
        attributes={
            "status": "Completed",
            "trials": 3,
            "tests": 10,
            "total_tests": 30,
            "started_at": "2026-12-07T10:00:00+00:00",
            "completed_at": "2026-12-07T10:03:30+00:00",
            "run_warnings": ["code_changed_during_run"],
        },
    )
    code = {"sha": "4f2c1a9", "dirty": ["prompts/support.md"], "surface": "9be1c3"}
    monkeypatch.setattr(summary_module, "_results", lambda db, test_run: results)
    monkeypatch.setattr(summary_module, "_costs", lambda db, test_run: (0.41, 0.3))
    monkeypatch.setattr(summary_module, "_code", lambda db, test_run: code)
    monkeypatch.setattr(summary_module, "_effects", lambda *_: list(effects))
    monkeypatch.setattr(summary_module, "_probe_warnings", lambda *_: list(probe_warnings))
    monkeypatch.setattr(summary_module, "_failures", lambda db, test_run: _capped_groups())
    # Every warning the summary can carry, so the cap holds with all of them.
    steps = summary_module._WARNING_FIXES[RunWarning.AGENT_STEPS_MISSING]
    steps_warning = {"code": RunWarning.AGENT_STEPS_MISSING.value, "count": 30, "fix": steps}
    monkeypatch.setattr(summary_module, "_steps_warnings", lambda db, test_run: [steps_warning])
    return summary_module.run_summary(SimpleNamespace(), run)


def _capped_groups():
    """Five groups as the summary shows them, each at the longest what and where."""
    groups = []
    for i in range(summary_module.MAX_GROUPS + 2):
        failure = Failure(
            kind=FailureKind.METRIC,
            test_id=str(uuid.uuid4()),
            trial=2,
            test_result_id=str(uuid.uuid4()),
            metric=f"Metric number {i} with a fairly long descriptive name",
            target="tool_call",
            span_name="issue_refund_after_lookup",
            reason="The agent issued two refunds for the order; " * 10,
            trace_id=uuid.uuid4().hex,
            span_id=uuid.uuid4().hex[:16],
            error="TimeoutError",
            where="app/tools/payments/refunds.py:141 issue_refund_after_lookup",
        )
        groups.append(Group(failure.key(), [failure] * 7))
    shown = groups[: summary_module.MAX_GROUPS]
    views = [
        group_view(g, None, samples=1, what_chars=summary_module.GROUP_WHAT_CHARS) for g in shown
    ]
    return views, len(groups) - len(shown)


@pytest.mark.parametrize(("mixed", "limit"), [(0, 1500), (summary_module.MAX_MIXED_TESTS, 1650)])
def test_the_summary_at_its_caps_stays_small(count, monkeypatch, mixed, limit):
    names = [f"Metric number {i} with a fairly long descriptive name" for i in range(12)]
    label = "Can you refund the second order I placed last week, please? It never arrived at all."[
        :80
    ]
    line = "20 of 30 tests passed every check (70 of 90 trials)"
    flaky = {"count": 9, "tests": [{"test": label, "failed": 1, "of": 3}] * mixed}
    monkeypatch.setattr(summary_module, "_mixed_tests", lambda *_: flaky if mixed else None)
    monkeypatch.setattr(summary_module, "_tests_line", lambda _: line if mixed else None)
    summary = _completed_summary(
        monkeypatch, names, effects=EFFECTS, probe_warnings=[PROBE_WARNING]
    )
    assert len(summary["metrics"]) == summary_module.MAX_METRICS
    assert summary["more_metrics"] == 4
    assert len(summary["failures"]) == summary_module.MAX_GROUPS
    assert summary["more_groups"] == 2
    assert count(summary) < limit


def test_the_summary_counts_and_names(monkeypatch):
    summary = _completed_summary(monkeypatch, ["Refund policy"])
    assert summary["run"]["minutes"] == 3.5 and summary["run"]["trials"] == 3
    assert summary["metrics"] == [{"name": "Refund policy", "passed": 20, "of": 30}]
    assert summary["verdict"] == "0 of 30 conversations passed every check"
    assert [w["code"] for w in summary["warnings"]] == [
        "code_changed_during_run",
        "no_code_version",
        "rhesis_usage_missing",
        "agent_steps_missing",
    ]
    assert "/test-runs/" in summary["url"]
    assert "errors" in summary and "more_metrics" not in summary


def _trials(*verdicts):
    test_id = uuid.uuid4()
    return [
        models.TestResult(test_id=test_id, trial_index=i, execution="ok", verdict=verdict)
        for i, verdict in enumerate(verdicts)
    ]


def test_mixed_tests_passed_in_some_trials_and_failed_in_others(monkeypatch):
    monkeypatch.setattr(
        summary_module, "test_labels", lambda db, ids: dict.fromkeys(ids, "Where is my order?")
    )
    wrong, steady = _trials("fail", "fail", "fail"), _trials("pass", "pass", "pass")
    flaky = _trials("pass", "fail", "pass")

    assert summary_module._mixed_tests(None, wrong + flaky + steady) == {
        "count": 1,
        "tests": [{"test": "Where is my order?", "failed": 1, "of": 3}],
    }
    assert summary_module._mixed_tests(None, wrong + steady) == {"count": 0}
    rewritten = _trials("pass", "fail", "pass")
    rewritten[2].trial_index = 1  # a retried write: the newest result counts
    assert summary_module._mixed_tests(None, rewritten + steady) == {"count": 0}
    assert summary_module._mixed_tests(None, _trials("fail")) is None


def test_a_running_summary_reports_progress(monkeypatch):
    run = models.TestRun(id=uuid.uuid4(), attributes={"status": "Progress", "total_tests": 30})
    monkeypatch.setattr(summary_module, "_results", lambda db, test_run: [_result({})] * 12)
    summary = summary_module.run_summary(SimpleNamespace(), run)
    assert summary["run"]["status"] == "progress"
    assert (summary["run"]["done"], summary["run"]["of"]) == (12, 30)


def _verdict_of(results):
    return summary_module._verdict(results)


class TestNothingJudged:
    def test_says_nothing_was_judged_and_why(self):
        results = [
            models.TestResult(execution="ok", verdict="inconclusive", test_metrics={}),
            models.TestResult(
                execution="ok", verdict="inconclusive", test_metrics={"no_metrics_applied": True}
            ),
            models.TestResult(execution="error", verdict=None, test_metrics={}),
        ]
        assert _verdict_of(results) == (
            "Nothing was judged: of 3 conversations, 1 errored, 1 had no metric to judge "
            "them, 1 got only not applicable or inconclusive results. Add metrics to the "
            "test set and run again."
        )

    def test_all_errored(self):
        results = [models.TestResult(execution="error", test_metrics={})] * 3
        assert _verdict_of(results) == "Nothing was judged: of 3 conversations, 3 errored."

    def test_one_judged_result_gives_the_count(self):
        results = [
            models.TestResult(execution="ok", verdict="pass", test_metrics={}),
            models.TestResult(execution="error", test_metrics={}),
        ]
        assert _verdict_of(results) == "1 of 2 conversations passed every check"
