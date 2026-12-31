"""Unit tests for Celery trace metrics evaluation tasks.

These tests mock ``SessionLocal`` and do not require a migrated database.
If Alembic session setup fails locally (e.g. multiple heads), run with::

    RHESIS_SKIP_MIGRATIONS=1 uv run pytest ../../tests/backend/jobs/test_trace_metrics_evaluation.py
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from celery.exceptions import Retry
from psycopg.errors import DeadlockDetected
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    DEFAULT_CONVERSATION_DEBOUNCE_SECONDS,
    ENDPOINT_ID_SPAN_ATTRIBUTE,
)
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.services.telemetry.evaluation_context import may_join_conversation
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config
from rhesis.backend.jobs.telemetry.evaluate import (
    CONVERSATION_INPUT_KEY,
    CONVERSATION_OUTPUT_KEY,
    _schedule_debounced_conversation_eval,
    _turn_trace_loader,
    _verdicts,
    evaluate_conversation_trace_metrics,
    evaluate_turn_trace_metrics,
)
from rhesis.backend.metrics.inputs import ResponseTrace
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.targets import Target, matching_units

LOAD_METRICS = "rhesis.backend.app.services.telemetry.evaluation_context.load_project_trace_metrics"
TRACE_ID = "trace-uuid-1"
PROJECT_ID = "project-uuid-1"
ORG_ID = "org-uuid-1"
SPAN_DB_ID = "span-db-id-1"


def _mock_project(trace_metrics_config: dict | None = None) -> MagicMock:
    project = MagicMock()
    project.attributes = {"trace_metrics": trace_metrics_config or {"metric_ids": ["m1-id"]}}
    return project


def _mock_root_span(
    *,
    conversation_id=None,
    attributes: dict | None = None,
    span_db_id: str = SPAN_DB_ID,
    trace_metrics_processed_at=None,
) -> MagicMock:
    span = MagicMock(spec=models.Trace)
    span.id = span_db_id
    span.trace_id = TRACE_ID
    span.span_id = "otel-span-1"
    span.parent_span_id = None
    span.conversation_id = conversation_id
    span.attributes = attributes or {
        CONVERSATION_INPUT_KEY: "user says hi",
        CONVERSATION_OUTPUT_KEY: "assistant replies",
    }
    span.trace_metrics_processed_at = trace_metrics_processed_at
    span.test_run_id = None
    span.test_result_id = None
    return span


def _stored_conversation() -> Trace:
    """A stored two-turn conversation, the first turn with a tool call."""
    return Trace.from_conversation(
        [
            {"role": "user", "content": "u1"},
            {
                "role": "assistant",
                "content": "a1",
                "tool_calls": [{"name": "lookup", "arguments": {"id": 1}}],
            },
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
        ]
    )


def _db_mock_turn(project, root_span, status_row) -> MagicMock:
    """Query order: Project, Trace (root), Status."""

    def query_fn(model):
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        if model is models.Project:
            q.first.return_value = project
        elif model is models.Trace:
            q.first.return_value = root_span
        elif model is models.Status:
            q.first.return_value = status_row
        elif model is models.Organization:
            q.first.return_value = MagicMock(deleted_at=None)
        return q

    db = MagicMock(spec=Session)
    db.query.side_effect = query_fn
    return db


def _db_mock_conversation(project, root_spans: list, status_row) -> MagicMock:
    """Query order: Project, Trace (roots .all()), Status."""

    def query_fn(model):
        q = MagicMock()
        q.filter.return_value = q
        q.order_by.return_value = q
        if model is models.Project:
            q.first.return_value = project
        elif model is models.Trace:
            q.all.return_value = root_spans
            q.first.return_value = root_spans[0] if root_spans else None
        elif model is models.Status:
            q.first.return_value = status_row
        return q

    db = MagicMock(spec=Session)
    db.query.side_effect = query_fn
    return db


def _mock_status_row(sid: str = "status-row-id") -> MagicMock:
    row = MagicMock()
    row.id = sid
    return row


def _mock_metric_model(name: str = "m1") -> MagicMock:
    m = MagicMock(spec=models.Metric)
    m.id = f"{name}-id"
    m.name = name
    m.class_name = "DummyMetric"
    m.backend_type = MagicMock()
    m.backend_type.name = "rhesis"
    m.score_type = "numeric"
    m.threshold = 0.5
    m.threshold_operator = "gte"
    m.evaluation_prompt = "prompt"
    m.evaluation_steps = None
    m.reasoning = None
    m.description = None
    m.min_score = 0.0
    m.max_score = 1.0
    m.categories = None
    m.passing_categories = None
    m.ground_truth_required = False
    m.context_required = False
    return m


@pytest.mark.unit
def test_each_metric_says_what_it_came_to_in_the_phase():
    judge = {"backend": "rhesis", "class_name": "NumericJudge"}
    judged = {
        "metrics": {
            "passed": {"is_successful": True, "score": 5.0},
            "failed": {"is_successful": False, "score": 0.0},
            "crashed": MetricResultBuilder.error(
                reason="boom", error="boom", name="crashed", **judge
            ),
            "timed out": MetricResultBuilder.timeout(name="timed out", **judge),
            "not applicable": {"is_successful": False, "not_applicable": True},
            "inconclusive": {"is_successful": None, "score": 3.0},
            "not a bool": {"is_successful": "false", "score": 0.0},
            "not an entry": "boom",
        }
    }

    assert _verdicts(judged) == {
        "passed": "passed",
        "failed": "failed",
        "crashed": "error",
        "timed out": "error",
        "not applicable": "not_applicable",
        "inconclusive": "inconclusive",
        "not a bool": "inconclusive",
    }


@pytest.mark.unit
class TestGetTraceMetricsConfig:
    """Tests for trace_metrics_config normalising different storage formats."""

    def test_dict_config_returned_as_is(self):
        project = _mock_project({"enabled": True, "sampling_rate": 0.5})
        config = trace_metrics_config(project)
        assert config == {"enabled": True, "sampling_rate": 0.5}

    def test_list_of_metric_ids_normalised_to_dict(self):
        project = MagicMock()
        project.attributes = {"trace_metrics": ["id-1", "id-2"]}
        config = trace_metrics_config(project)
        assert config == {"metric_ids": ["id-1", "id-2"]}

    def test_missing_trace_metrics_returns_empty_dict(self):
        project = MagicMock()
        project.attributes = {}
        config = trace_metrics_config(project)
        assert config == {}

    def test_none_attributes_returns_empty_dict(self):
        project = MagicMock()
        project.attributes = None
        config = trace_metrics_config(project)
        assert config == {}


@pytest.mark.unit
class TestEvaluateTurnTraceMetrics:
    def test_single_turn_no_conversation_id(self):
        project = _mock_project()
        root = _mock_root_span(conversation_id=None)
        status = _mock_status_row("pass-status-id")
        db = _db_mock_turn(project, root, status)
        mock_metric = _mock_metric_model()

        eval_results = {"m1": {"is_successful": True, "score": 1.0}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ) as mock_load,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results") as mock_turn,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out["status"] == "success"
        assert out["trace_id"] == TRACE_ID
        mock_load.assert_called_once()
        # With no conversation, the turn is the whole run.
        assert mock_load.call_args.kwargs.get("phase") == "trace"
        assert mock_load.call_args.args[0] is db
        assert mock_load.call_args.args[1] == ORG_ID
        mock_turn.assert_called_once()
        # The results and the verdict go on the turn's root span.
        rows_db, anchor, turn_metrics, configs, run_id = mock_turn.call_args.args
        # Live scoring, not a re-score's run.
        assert run_id is None
        assert (rows_db, anchor) == (db, root)
        assert turn_metrics["metrics"] == eval_results
        assert [c.id for c in configs] == [mock_metric.id]
        db.close.assert_called_once()

    def _run_turn(self):
        """Run the turn task, recording the order of commits and the judge call."""
        project = _mock_project()
        root = _mock_root_span(conversation_id=None)
        db = _db_mock_turn(project, root, _mock_status_row("pass-status-id"))
        order = []
        db.commit.side_effect = lambda: order.append("commit")

        def evaluate(metrics, trace, expectations=None):
            order.append(("evaluate", type(metrics[0]).__name__))
            return {"m1": {"is_successful": True, "score": 1.0}}

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[_mock_metric_model()],
            ) as load,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.side_effect = evaluate
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)
            second = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)
        return out, second, order, load

    def test_judges_run_after_the_commit_with_plain_configs(self):
        # An ORM metric read after the commit would reopen a transaction that then
        # stays open, holding a pooled connection, for the whole judge call.
        _, _, order, _ = self._run_turn()

        evaluate_at = next(i for i, step in enumerate(order) if isinstance(step, tuple))
        assert order[evaluate_at - 1] == "commit"
        assert order[evaluate_at] == ("evaluate", "MetricConfig")

    def test_a_projects_metrics_are_loaded_once_per_ttl(self):
        out, second, _, load = self._run_turn()

        assert out["status"] == second["status"] == "success"
        load.assert_called_once()

    def test_trace_metrics_as_list_of_ids(self):
        """Reproduce the production bug: trace_metrics stored as a plain list of IDs."""
        project = MagicMock()
        project.attributes = {"trace_metrics": ["metric-id-1", "metric-id-2"]}
        project.owner = None
        project.user = None
        root = _mock_root_span(conversation_id=None)
        status = _mock_status_row("pass-status-id")
        db = _db_mock_turn(project, root, status)
        mock_metric = _mock_metric_model()

        eval_results = {"m1": {"is_successful": True, "score": 1.0}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ) as mock_load,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out["status"] == "success"
        mock_load.assert_called_once()
        config_arg = mock_load.call_args.args[2]
        assert config_arg["metric_ids"] == ["metric-id-1", "metric-id-2"]

    def test_multi_turn_with_conversation_id(self):
        project = _mock_project()
        root = _mock_root_span(conversation_id="conv-1")
        status = _mock_status_row()
        db = _db_mock_turn(project, root, status)
        mock_metric = _mock_metric_model()

        eval_results = {"m1": {"is_successful": True}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ) as mock_load,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        # The conversation phase is read first, to see whether anything waits on it.
        assert [c.kwargs["phase"] for c in mock_load.call_args_list] == [
            "conversation",
            "turn",
        ]
        mock_schedule.assert_called_once_with(
            TRACE_ID, PROJECT_ID, ORG_ID, DEFAULT_CONVERSATION_DEBOUNCE_SECONDS
        )

    def test_a_first_turn_that_may_join_a_conversation_waits_for_it(self):
        """A stateful endpoint's first turn has no conversation id yet: its whole-trace
        metrics are left to the conversation's evaluation, so they're judged once."""
        project = _mock_project()
        root = _mock_root_span(conversation_id=None)
        db = _db_mock_turn(project, root, _mock_status_row())

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model()]) as mock_load,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.may_join_conversation", return_value=True
            ),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as mock_eval_cls,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
        ):
            mock_eval_cls.return_value.evaluate.return_value = {"m1": {"is_successful": True}}
            evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert mock_load.call_args.kwargs["phase"] == "turn"
        mock_schedule.assert_called_once()

    def test_no_conversation_metric_schedules_nothing(self):
        """A project whose metrics all judge a turn has nothing to run once the
        conversation goes quiet, so the trace must not be left saying it waits."""
        project = _mock_project()
        root = _mock_root_span(conversation_id="conv-1")
        status = _mock_status_row()
        db = _db_mock_turn(project, root, status)

        def by_phase(*_args, **kwargs):
            return [] if kwargs.get("phase") == "conversation" else [_mock_metric_model()]

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, side_effect=by_phase),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as mock_eval_cls,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
        ):
            mock_eval_cls.return_value.evaluate.return_value = {"m1": {"is_successful": True}}
            result = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        # The turn itself is still judged; only the wait is dropped.
        assert result["status"] == "success"
        mock_schedule.assert_not_called()

    def test_project_disabled(self):
        project = _mock_project({"enabled": False, "metric_ids": ["m1-id"]})
        db = _db_mock_turn(project, None, None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
            ) as mock_load,
        ):
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out == {"status": "skipped", "trace_id": TRACE_ID}
        mock_load.assert_not_called()

    def test_no_metrics_assigned(self):
        """A project that assigned no trace metrics evaluates nothing."""
        project = MagicMock()
        project.attributes = {}
        db = _db_mock_turn(project, None, None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
            ) as mock_load,
        ):
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out == {"status": "skipped", "trace_id": TRACE_ID}
        mock_load.assert_not_called()

    def test_a_trace_sampled_out_is_skipped(self):
        project = _mock_project()
        project.attributes["trace_sampling_rate"] = 0.5
        db = _db_mock_turn(project, None, None)

        with (
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_config.sampled_in",
                return_value=False,
            ),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
            ) as mock_load,
        ):
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out == {"status": "skipped", "trace_id": TRACE_ID}
        mock_load.assert_not_called()

    def test_no_root_span(self):
        project = _mock_project()
        db = _db_mock_turn(project, root_span=None, status_row=None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
        ):
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out == {"status": "no_root_span", "trace_id": TRACE_ID}

    def _run_direct_call(self, span_attributes: dict):
        """Run the turn task on a root span without the turn's input and output, as an
        endpoint called directly leaves it, with ``span_attributes`` on the stored span."""
        project = _mock_project()
        root = _mock_root_span(
            conversation_id=None,
            attributes={CONVERSATION_INPUT_KEY: "", CONVERSATION_OUTPUT_KEY: ""},
        )
        db = _db_mock_turn(project, root, _mock_status_row("pass-status-id"))
        stored = Trace.model_validate(
            {
                "trace_id": TRACE_ID,
                "root_spans": [
                    {
                        "span_id": "otel-span-1",
                        "span_name": "function.chat",
                        "attributes": span_attributes,
                    }
                ],
            }
        )
        stored._detail_loaded = True

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model()]),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace",
                return_value=stored,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results") as turn,
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.return_value = {"m1": {"is_successful": True}}
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)
        return out, mock_eval_cls.return_value.evaluate, turn

    def test_a_direct_call_is_judged_on_what_its_trace_recorded(self):
        out, evaluate, _ = self._run_direct_call(
            {"function.kwargs": '{"input": "hi"}', "function.result": "hello"}
        )

        assert out["status"] == "success"
        metrics, trace, _ = evaluate.call_args.args
        assert [m.name for m in metrics] == ["m1"]
        assert isinstance(trace, Trace)
        assert trace.output == "hello"

    def test_a_trace_without_any_text_leaves_judges_not_applicable(self):
        out, evaluate, turn = self._run_direct_call({})

        assert out["status"] == "success"
        evaluate.assert_not_called()
        result = turn.call_args.args[2]["metrics"]["m1"]
        assert result["not_applicable"] is True
        assert "no input or output" in result["reason"]

    def test_non_retryable_exception_propagates(self):
        """Programming errors (RuntimeError, TypeError, etc.) should propagate immediately."""
        project = _mock_project()
        root = _mock_root_span()
        db = _db_mock_turn(project, root, _mock_status_row())
        mock_metric = _mock_metric_model()

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.side_effect = RuntimeError("eval boom")
            with pytest.raises(RuntimeError, match="eval boom"):
                evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        db.close.assert_called_once()

    def test_transient_exception_retries(self):
        """Transient errors (IOError, ConnectionError) should trigger retry."""
        project = _mock_project()
        root = _mock_root_span()
        db = _db_mock_turn(project, root, _mock_status_row())
        mock_metric = _mock_metric_model()

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch.object(
                evaluate_turn_trace_metrics,
                "retry",
                side_effect=lambda exc=None: (_ for _ in ()).throw(Retry("retry")),
            ) as mock_retry,
        ):
            mock_eval_cls.return_value.evaluate.side_effect = ConnectionError("db gone")
            with pytest.raises(Retry):
                evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        mock_retry.assert_called_once()
        db.close.assert_called_once()

    def test_a_span_gone_before_the_write_is_not_a_success(self):
        project = _mock_project()
        root = _mock_root_span()
        db = _db_mock_turn(project, root, _mock_status_row())

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model()]),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator"),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results", return_value=False),
        ):
            out = evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out == {"status": "no_root_span", "trace_id": TRACE_ID}

    @pytest.mark.parametrize("deadlock,retried", [(True, True), (False, False)])
    def test_a_deadlock_retries(self, deadlock, retried):
        """Two writers taking the trace's spans in opposite orders: one is retried."""
        project = _mock_project()
        root = _mock_root_span()
        db = _db_mock_turn(project, root, _mock_status_row())
        orig = DeadlockDetected("deadlock detected") if deadlock else Exception("other")
        error = OperationalError("UPDATE trace", {}, orig)

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model()]),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator"),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results", side_effect=error),
            patch.object(
                evaluate_turn_trace_metrics,
                "retry",
                side_effect=lambda exc=None: (_ for _ in ()).throw(Retry("retry")),
            ) as mock_retry,
        ):
            with pytest.raises(Retry if retried else OperationalError):
                evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert mock_retry.called is retried


@pytest.mark.unit
class TestEvaluateTurnWithRootSpanId:
    """Tests for the root_span_id parameter that fixes multi-turn race conditions."""

    def test_root_span_id_queries_by_id(self):
        """When root_span_id is provided, the task queries by DB primary key."""
        project = _mock_project()
        root = _mock_root_span(conversation_id="conv-1")
        status = _mock_status_row()
        db = _db_mock_turn(project, root, status)
        mock_metric = _mock_metric_model()
        eval_results = {"m1": {"is_successful": True}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results") as mock_turn,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ),
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            out = evaluate_turn_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
                root_span_id=SPAN_DB_ID,
            )

        assert out["status"] == "success"
        mock_turn.assert_called_once()
        assert mock_turn.call_args.args[1] is root

    def test_root_span_id_none_falls_back(self):
        """When root_span_id is None, the legacy latest-root-span query is used."""
        project = _mock_project()
        root = _mock_root_span(conversation_id=None)
        status = _mock_status_row()
        db = _db_mock_turn(project, root, status)
        mock_metric = _mock_metric_model()
        eval_results = {"m1": {"is_successful": True}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results") as mock_turn,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            out = evaluate_turn_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
                root_span_id=None,
            )

        assert out["status"] == "success"
        mock_turn.assert_called_once()

    def test_root_span_id_not_found(self):
        """When root_span_id refers to a non-existent span, returns no_root_span."""
        project = _mock_project()
        db = _db_mock_turn(project, root_span=None, status_row=None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
        ):
            out = evaluate_turn_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
                root_span_id="nonexistent-id",
            )

        assert out == {"status": "no_root_span", "trace_id": TRACE_ID}


FETCH_METRICS = "rhesis.backend.app.services.telemetry.evaluation_context.get_metrics_by_ids"
RESCORE_RUN_ID = "7c3a1f0e-1d2b-4c5d-8e9f-0a1b2c3d4e5f"


@pytest.mark.unit
class TestRescoreEvaluation:
    """A re-score judges chosen metrics again, read fresh, as rows of its own run."""

    def _run(self, project, root, metrics):
        db = _db_mock_turn(project, root, _mock_status_row())

        def target(metric):
            config = metric.config if isinstance(metric.config, dict) else {}
            return config.get("target", {}).get("on", "turn")

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                "rhesis.backend.app.services.telemetry.evaluation_context.metric_target",
                side_effect=target,
            ),
            patch(LOAD_METRICS) as cached,
            patch(FETCH_METRICS, return_value=metrics) as fetched,
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results") as record,
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as evaluator,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval"
            ) as schedule,
        ):
            evaluator.return_value.evaluate.return_value = {"m1": {"is_successful": True}}
            out = evaluate_turn_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
                root_span_id=SPAN_DB_ID,
                rescore_run_id=RESCORE_RUN_ID,
                metric_ids=["m1-id"],
            )
        return out, cached, fetched, record, schedule

    def test_it_judges_an_evaluated_turn_again(self):
        root = _mock_root_span(
            conversation_id="conv-1",
            trace_metrics_processed_at="2026-11-30T00:00:00Z",
        )

        out, cached, fetched, record, schedule = self._run(
            _mock_project(), root, [_mock_metric_model()]
        )

        assert out["status"] == "success"
        # Fresh, not from the project's cache, so a target changed a moment ago counts.
        cached.assert_not_called()
        assert fetched.call_args.args[2] == ["m1-id"]
        assert str(record.call_args.args[4]) == RESCORE_RUN_ID
        # The re-score judges the conversation itself.
        schedule.assert_not_called()

    def test_it_runs_when_the_projects_evaluation_is_off(self):
        project = _mock_project({"metric_ids": ["m1-id"], "enabled": False})

        out, *_ = self._run(project, _mock_root_span(), [_mock_metric_model()])

        assert out["status"] == "success"

    def test_a_metric_judged_in_another_phase_is_left_out(self):
        moved = _mock_metric_model()
        moved.config = {"target": {"on": "conversation"}}

        out, _, _, record, _ = self._run(
            _mock_project(), _mock_root_span(conversation_id="conv-1"), [moved]
        )

        assert out["status"] == "no_metrics"
        record.assert_not_called()


@pytest.mark.unit
class TestEvaluateConversationTraceMetrics:
    def test_multi_turn_evaluation(self):
        project = _mock_project()
        span1 = _mock_root_span(
            span_db_id="s1",
            attributes={
                CONVERSATION_INPUT_KEY: "u1",
                CONVERSATION_OUTPUT_KEY: "a1",
            },
        )
        span2 = _mock_root_span(
            span_db_id="s2",
            attributes={
                CONVERSATION_INPUT_KEY: "u2",
                CONVERSATION_OUTPUT_KEY: "a2",
            },
        )
        status = _mock_status_row("conv-status-id")
        db = _db_mock_conversation(project, [span1, span2], status)
        mock_metric = _mock_metric_model("multi")

        eval_results = {"multi": {"is_successful": True}}

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.record_conversation_results"
            ) as mock_conv,
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace",
                return_value=_stored_conversation(),
            ),
        ):
            mock_eval_cls.return_value.evaluate.return_value = eval_results
            out = evaluate_conversation_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
            )

        assert out["status"] == "success"
        assert out["trace_id"] == TRACE_ID
        mock_conv.assert_called_once()
        _, anchor, conversation_metrics, _, _ = mock_conv.call_args.args
        # Written to the first root only, not copied onto every span.
        assert anchor is span1
        assert conversation_metrics["metrics"] == eval_results
        metrics, trace, _ = mock_eval_cls.return_value.evaluate.call_args.args
        # Plain configs, built before the commit so no lazy load reopens a transaction.
        assert [m.id for m in metrics] == [mock_metric.id]
        assert len(trace.turns()) == 2
        messages = trace.messages().to_dict_list()
        assert [(m["role"], m["content"]) for m in messages] == [
            ("user", "u1"),
            ("assistant", "a1"),
            ("user", "u2"),
            ("assistant", "a2"),
        ]
        # Each stored turn keeps the tool calls its spans recorded.
        assert [c["name"] for c in messages[1]["tool_calls"]] == ["lookup"]
        assert not messages[3].get("tool_calls")
        db.close.assert_called_once()

    def test_a_test_runs_conversation_is_left_to_the_run(self):
        project = _mock_project()
        root = _mock_root_span(span_db_id="s1")
        root.test_run_id = "run-1"
        db = _db_mock_conversation(project, [root], None)

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model("multi")]),
            patch("rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace") as load,
        ):
            out = evaluate_conversation_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        assert out["status"] == "test_run"
        load.assert_not_called()

    def test_no_multi_turn_metrics(self):
        project = _mock_project()
        db = _db_mock_conversation(project, [], None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[],
            ),
        ):
            out = evaluate_conversation_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
            )

        assert out == {"status": "no_metrics", "trace_id": TRACE_ID}

    def test_project_disabled(self):
        project = _mock_project({"enabled": False, "metric_ids": ["m1-id"]})
        db = _db_mock_conversation(project, [], None)

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
            ) as mock_load,
        ):
            out = evaluate_conversation_trace_metrics.run(
                TRACE_ID,
                PROJECT_ID,
                ORG_ID,
            )

        assert out == {"status": "skipped", "trace_id": TRACE_ID}
        mock_load.assert_not_called()

    def test_non_retryable_exception_propagates(self):
        """Programming errors should propagate, not retry."""
        project = _mock_project()
        span1 = _mock_root_span(
            attributes={
                CONVERSATION_INPUT_KEY: "u",
                CONVERSATION_OUTPUT_KEY: "a",
            },
        )
        db = _db_mock_conversation(project, [span1], _mock_status_row())
        mock_metric = _mock_metric_model()

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace",
                return_value=_stored_conversation(),
            ),
        ):
            mock_eval_cls.return_value.evaluate.side_effect = RuntimeError("conv eval")

            with pytest.raises(RuntimeError, match="conv eval"):
                evaluate_conversation_trace_metrics.run(
                    TRACE_ID,
                    PROJECT_ID,
                    ORG_ID,
                )

        db.close.assert_called_once()

    def test_transient_exception_retries(self):
        """Transient errors should trigger retry."""
        project = _mock_project()
        span1 = _mock_root_span(
            attributes={
                CONVERSATION_INPUT_KEY: "u",
                CONVERSATION_OUTPUT_KEY: "a",
            },
        )
        db = _db_mock_conversation(project, [span1], _mock_status_row())
        mock_metric = _mock_metric_model()

        with (
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.SessionLocal",
                return_value=db,
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[mock_metric],
            ),
            patch(
                "rhesis.backend.metrics.evaluator.MetricEvaluator",
            ) as mock_eval_cls,
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace",
                return_value=_stored_conversation(),
            ),
            patch.object(
                evaluate_conversation_trace_metrics,
                "retry",
                side_effect=lambda exc=None: (_ for _ in ()).throw(Retry("retry")),
            ) as mock_retry,
        ):
            mock_eval_cls.return_value.evaluate.side_effect = IOError("network gone")

            with pytest.raises(Retry):
                evaluate_conversation_trace_metrics.run(
                    TRACE_ID,
                    PROJECT_ID,
                    ORG_ID,
                )

        mock_retry.assert_called_once()
        db.close.assert_called_once()

    def test_a_changed_first_root_retries(self):
        """An earlier root arrived after the roots were read: the retry reads them again."""
        project = _mock_project()
        span1 = _mock_root_span()
        db = _db_mock_conversation(project, [span1], _mock_status_row())

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(LOAD_METRICS, return_value=[_mock_metric_model()]),
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator"),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace",
                return_value=_stored_conversation(),
            ),
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.record_conversation_results",
                side_effect=NotFirstRootError("not the first root"),
            ),
            patch.object(
                evaluate_conversation_trace_metrics,
                "retry",
                side_effect=lambda exc=None: (_ for _ in ()).throw(Retry("retry")),
            ) as mock_retry,
        ):
            with pytest.raises(Retry):
                evaluate_conversation_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        mock_retry.assert_called_once()
        assert isinstance(mock_retry.call_args.kwargs["exc"], NotFirstRootError)


@pytest.mark.unit
class TestScheduleDebounceSkipsWhenComplete:
    """_schedule_debounced_conversation_eval skips when conversation is complete."""

    def test_skips_when_conversation_complete(self):
        with (
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "is_conversation_complete",
                return_value=True,
            ) as mock_complete,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
        ):
            _schedule_debounced_conversation_eval(MagicMock(), TRACE_ID, PROJECT_ID, ORG_ID)

        mock_complete.assert_called_once_with(TRACE_ID, PROJECT_ID, ORG_ID)
        mock_schedule.assert_not_called()

    def test_schedules_when_not_complete(self):
        with (
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "is_conversation_complete",
                return_value=False,
            ) as mock_complete,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
            patch(
                "rhesis.backend.jobs.telemetry.evaluate.project_conversation_quiet_seconds",
                return_value=120,
            ),
        ):
            _schedule_debounced_conversation_eval(MagicMock(), TRACE_ID, PROJECT_ID, ORG_ID)

        mock_complete.assert_called_once_with(TRACE_ID, PROJECT_ID, ORG_ID)
        mock_schedule.assert_called_once_with(TRACE_ID, PROJECT_ID, ORG_ID, 120)

    def test_an_ended_conversation_is_judged_now(self):
        """The SDK's end_conversation marks the last turn; no quiet period is waited for."""
        with (
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "is_conversation_complete",
                return_value=False,
            ),
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "schedule_conversation_eval",
            ) as mock_schedule,
            patch(
                "rhesis.backend.app.services.telemetry.trace_metrics_cache."
                "signal_conversation_complete",
            ) as mock_complete_now,
        ):
            _schedule_debounced_conversation_eval(
                MagicMock(), TRACE_ID, PROJECT_ID, ORG_ID, ended=True
            )

        mock_complete_now.assert_called_once_with(TRACE_ID, PROJECT_ID, ORG_ID)
        mock_schedule.assert_not_called()


@pytest.mark.unit
class TestTurnTraceLoader:
    """The turns of a conversation share a trace id; a turn's metrics see only that turn."""

    def test_keeps_only_the_current_turns_root(self):
        stored = _stored_conversation()
        first, second = stored.root_spans

        with patch(
            "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace", return_value=stored
        ) as load:
            trace = _turn_trace_loader(TRACE_ID, second.span_id, ORG_ID, PROJECT_ID)()

        load.assert_called_once_with(TRACE_ID, ORG_ID, PROJECT_ID)
        assert [root.span_id for root in trace.root_spans] == [second.span_id]
        assert (trace.input, trace.output) == ("u2", "a2")
        assert trace.tool_calls == []

    def test_a_judge_of_the_turn_reads_the_turns_before_it(self):
        def judged(place):
            stored = _stored_conversation()
            root = stored.root_spans[place].span_id
            with patch(
                "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace", return_value=stored
            ):
                loader = _turn_trace_loader(TRACE_ID, root, ORG_ID, PROJECT_ID)
                return ResponseTrace(input="u", output="a", loader=loader).load()

        (second,) = matching_units(judged(1), Target.coerce("turn"))
        (first,) = matching_units(judged(0), Target.coerce("turn"))

        assert [(t.input, t.reply) for t in second.trace._turns_before] == [("u1", "a1")]
        assert first.trace._turns_before == []

    def test_nothing_stored_reads_as_none(self):
        with patch(
            "rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace", return_value=None
        ):
            assert _turn_trace_loader(TRACE_ID, "x" * 16, ORG_ID, PROJECT_ID)() is None

    def test_the_turn_phase_passes_a_lazy_trace_of_the_turn(self):
        """The evaluator gets the turn's input and output without reading the trace."""
        project = _mock_project()
        root = _mock_root_span()
        db = _db_mock_turn(project, root, _mock_status_row())

        with (
            patch("rhesis.backend.jobs.telemetry.evaluate.SessionLocal", return_value=db),
            patch("rhesis.backend.jobs.telemetry.evaluate.bind_scope_to_session"),
            patch(
                LOAD_METRICS,
                return_value=[_mock_metric_model()],
            ),
            patch("rhesis.backend.jobs.telemetry.evaluate.record_turn_results"),
            patch("rhesis.backend.jobs.telemetry.evaluate.load_evaluation_trace") as load,
            patch("rhesis.backend.metrics.evaluator.MetricEvaluator") as mock_eval_cls,
        ):
            mock_eval_cls.return_value.evaluate.return_value = {}
            evaluate_turn_trace_metrics.run(TRACE_ID, PROJECT_ID, ORG_ID)

        _, trace, _ = mock_eval_cls.return_value.evaluate.call_args.args
        assert (trace.input, trace.output) == ("user says hi", "assistant replies")
        load.assert_not_called()


@pytest.mark.unit
class TestEvaluationContext:
    def test_an_invalid_metric_gets_an_error_result_and_the_others_still_run(self):
        from rhesis.backend.app.services.telemetry.evaluation_context import (
            project_metric_configs,
        )

        broken = _mock_metric_model("broken")
        broken.score_type = "not-a-score-type"
        with patch(LOAD_METRICS, return_value=[_mock_metric_model("ok"), broken]):
            configs, invalid = project_metric_configs(
                MagicMock(), ORG_ID, PROJECT_ID, {"metric_ids": ["ok-id", "broken-id"]}, "turn"
            )

        assert [config.name for config in configs] == ["ok"]
        assert len(invalid) == 1
        assert next(iter(invalid.values()))["is_successful"] is False

    def test_a_failed_judge_lookup_is_not_cached(self):
        from rhesis.backend.app.services.telemetry.evaluation_context import (
            project_judge_models,
        )

        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = _mock_project()
        model = MagicMock()
        resolve = "rhesis.backend.app.utils.user_model_utils.resolve_model"
        text_model = "rhesis.backend.app.utils.user_model_utils.text_model_for"
        with (
            patch(resolve, side_effect=[RuntimeError("db blip"), model]),
            patch(text_model, return_value=None),
        ):
            first = project_judge_models(db, ORG_ID, PROJECT_ID, TRACE_ID)
            second = project_judge_models(db, ORG_ID, PROJECT_ID, TRACE_ID)

        assert first == (None, None)
        assert second == (model, None)


class TestMayJoinConversation:
    """Only a stateful endpoint's first turn waits: anything else is a lone trace."""

    def _root(self, endpoint_id):
        return _mock_root_span(attributes={ENDPOINT_ID_SPAN_ATTRIBUTE: endpoint_id})

    def test_an_endpoint_that_names_a_conversation_may_link_its_first_turn(self):
        db = MagicMock()
        db.get.return_value = SimpleNamespace(
            response_mapping={"conversation_id": "$.session"}, request_mapping={}
        )

        assert may_join_conversation(db, self._root(str(uuid.uuid4()))) is True

    def test_a_trace_from_no_endpoint_never_joins_one(self):
        db = MagicMock()

        assert may_join_conversation(db, _mock_root_span()) is False
        db.get.assert_not_called()
