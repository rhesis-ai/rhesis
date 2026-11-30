"""The cost estimate in POST /metrics/targets/preview.

The estimate's model calls per trace are checked against the calls a metric really makes when
it judges the same stored traces, through the path evaluation takes (``metric_model_to_config``,
``prepare_metrics``, ``evaluate_target``), with a model that counts its calls.
"""

import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List
from unittest.mock import AsyncMock

import litellm
import pytest
from fastapi import status

from rhesis.backend.app import models
from rhesis.backend.app.crud.telemetry import load_trace_spans
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.schemas.metric import (
    ESTIMATED_OUTPUT_TOKENS,
    ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS,
    MetricDraft,
)
from rhesis.backend.app.services.telemetry import target_estimate
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_trace
from rhesis.backend.metrics.metric_config import metric_model_to_config
from rhesis.backend.metrics.strategies.local import prepare_metrics
from rhesis.sdk.metrics.targets import MAX_JUDGED_SPANS, TargetKind, evaluate_target
from rhesis.sdk.models.base import BaseLLM
from tests.backend.routes.test_metric_target_preview import (
    MODEL_SPAN,
    TOOL_SPAN,
    _store,
    _tool,
)

PREVIEW = "/metrics/targets/preview"
METRICS = "/metrics/"
#: A model litellm's bundled price list has.
PRICED_MODEL = "openai/gpt-4o-mini"
UNPRICED_MODEL = "rhesis/rhesis"


class CountingModel(BaseLLM):
    """Answers every judge call with a passing score, and counts the calls."""

    def __init__(self):
        super().__init__("counting")
        self.a_generate = AsyncMock(return_value={"score": 1.0, "reason": "ok"})

    def load_model(self, *args, **kwargs):
        return None

    def generate_batch(self, *args, **kwargs):
        raise NotImplementedError


def _tool_call(index: int) -> tuple:
    return (TOOL_SPAN, _tool(f"tool_{index}", f'{{"step": {index}}}', "done"), {})


@pytest.fixture
def traces(authenticated_client, db_project) -> tuple:
    """Newest first: 30 tool calls (past the cap), two, none."""
    project_id = str(db_project.id)
    now = datetime.now(timezone.utc)
    many = _store(authenticated_client, project_id, now, [_tool_call(i) for i in range(30)])
    two = _store(
        authenticated_client,
        project_id,
        now - timedelta(minutes=1),
        [_tool_call(0), _tool_call(1)],
    )
    none = _store(
        authenticated_client,
        project_id,
        now - timedelta(minutes=2),
        [(MODEL_SPAN, {"ai.operation.type": "llm.invoke"}, {})],
    )
    return project_id, [many, two, none]


def _create_metric(client, target: Any, **fields: Any) -> Dict[str, Any]:
    body = {
        "name": f"Tool use {uuid.uuid4().hex[:6]}",
        "evaluation_prompt": "The tool was used well.",
        "score_type": "numeric",
        "min_score": 0,
        "max_score": 1,
        "threshold": 0.5,
        "config": {"target": target},
        **fields,
    }
    response = client.post(METRICS, json=body)
    assert response.status_code == status.HTTP_200_OK, response.text
    return response.json()


def _preview(client, project_id: str, **body: Any):
    return client.post(PREVIEW, json={"project_id": project_id, **body})


@pytest.fixture
def priced(monkeypatch):
    monkeypatch.setattr(target_estimate, "model_name_for", lambda *_a, **_k: PRICED_MODEL)


def _real_run_calls(db, organization_id, user_id, metric_id, project_id, trace_ids) -> List[int]:
    """The judge calls a metric makes on each stored trace, as evaluation builds and runs it."""
    with temporary_project_scope(db, organization_id, user_id, project_id):
        row = db.get(models.Metric, uuid.UUID(metric_id))
        rows: Dict[str, list] = defaultdict(list)
        for span in load_trace_spans(db, trace_ids, project_id):
            rows[span.trace_id].append(span)
        config = metric_model_to_config(row)
        calls = []
        for trace_id in trace_ids:
            model = CountingModel()
            [(_, metric, _, _)] = prepare_metrics([config], model=model)
            trace = stored_trace(trace_id, project_id, rows[trace_id])
            evaluate_target(metric, trace, config.target)
            calls.append(model.a_generate.await_count)
    return calls


@pytest.mark.integration
class TestEstimate:
    def test_calls_per_trace_match_a_real_run_on_the_same_traces(
        self, authenticated_client, traces, test_db, test_org_id, authenticated_user_id, priced
    ):
        project_id, trace_ids = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        real = _real_run_calls(
            test_db, test_org_id, authenticated_user_id, metric["id"], project_id, trace_ids
        )
        assert real == [MAX_JUDGED_SPANS, 2, 0]
        assert estimate["model_calls_per_trace"] == round(sum(real) / len(real), 2)
        assert estimate["judged_units_per_trace"] == round((MAX_JUDGED_SPANS + 2) / 3, 2)
        assert estimate["model_calls_per_unit"] == 1
        assert estimate["capped_traces"] == 1

    def test_cost_comes_from_the_rendered_prompt_and_the_price_list(
        self, authenticated_client, traces, priced
    ):
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        assert estimate["model"] == PRICED_MODEL
        assert estimate["output_tokens_per_call"] == ESTIMATED_OUTPUT_TOKENS
        # The prompt holds the criteria and the unit's text: far more than a few tokens.
        assert estimate["input_tokens_per_call"] > 50
        prompt_cost, completion_cost = litellm.cost_per_token(
            model=PRICED_MODEL,
            prompt_tokens=estimate["input_tokens_per_call"],
            completion_tokens=ESTIMATED_OUTPUT_TOKENS,
        )
        per_trace = (prompt_cost + completion_cost) * estimate["model_calls_per_trace"]
        assert estimate["cost_usd_per_trace"] == pytest.approx(per_trace, rel=1e-3)
        assert estimate["cost_usd_per_1000_traces"] == pytest.approx(per_trace * 1000, rel=1e-3)

    def test_a_judge_reading_the_trace_cites_spans_and_writes_more(
        self, authenticated_client, traces, priced
    ):
        project_id, _ = traces
        metric = _create_metric(
            authenticated_client,
            {"on": TargetKind.RUN},
            config={"target": {"on": TargetKind.RUN}, "judge_input": "trace"},
        )

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        assert estimate["output_tokens_per_call"] == ESTIMATED_OUTPUT_TOKENS_WITH_CITATIONS
        assert estimate["model_calls_per_trace"] == 1

    def test_without_a_target_the_metric_s_own_is_previewed(
        self, authenticated_client, traces, priced
    ):
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        body = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()

        assert body["units"] == 32
        assert body["target_summary"] == "each tool call"

    def test_a_sent_target_wins_over_the_metric_s(self, authenticated_client, traces, priced):
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(
            authenticated_client, project_id, metric_id=metric["id"], target="run"
        ).json()["estimate"]

        assert estimate["model_calls_per_trace"] == 1
        assert estimate["capped_traces"] == 0

    def test_a_model_without_a_price_still_counts_calls_and_tokens(
        self, authenticated_client, traces, monkeypatch
    ):
        monkeypatch.setattr(target_estimate, "model_name_for", lambda *_a, **_k: UNPRICED_MODEL)
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        assert estimate["model"] == UNPRICED_MODEL
        assert estimate["input_tokens_per_call"] > 0
        assert estimate["cost_usd_per_trace"] is None
        assert estimate["cost_usd_per_1000_traces"] is None

    def test_a_rule_makes_no_model_calls(self, authenticated_client, traces):
        project_id, _ = traces
        metric = _create_metric(
            authenticated_client,
            {"on": TargetKind.TOOL_CALL},
            class_name="FieldRule",
            config={
                "target": {"on": TargetKind.TOOL_CALL},
                "field": "duration_ms",
                "op": "<",
                "value": 1000,
            },
        )

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        assert estimate["model_calls_per_unit"] == 0
        assert estimate["model_calls_per_trace"] == 0
        assert estimate["cost_usd_per_trace"] == 0
        assert estimate["model"] is None

    def test_a_draft_judge_is_estimated_before_it_is_saved(
        self, authenticated_client, traces, priced
    ):
        project_id, _ = traces
        # The metric form writes its judges under the "custom" backend.
        draft = MetricDraft(
            backend_type="custom",
            evaluation_prompt="The tool was used well.",
            score_type="numeric",
            min_score=0,
            max_score=1,
            threshold=0.5,
        ).model_dump(mode="json")

        estimate = _preview(
            authenticated_client, project_id, target="tool_call", metric=draft
        ).json()["estimate"]

        assert estimate["model_calls_per_unit"] == 1
        assert estimate["input_tokens_per_call"] > 50
        assert estimate["cost_usd_per_trace"] > 0

    def test_a_framework_metric_can_t_be_estimated(self, authenticated_client, traces):
        project_id, _ = traces
        draft = {"class_name": "DeepEvalAnswerRelevancy", "backend_type": "deepeval"}

        estimate = _preview(authenticated_client, project_id, target="turn", metric=draft).json()[
            "estimate"
        ]

        assert estimate["judged_units_per_trace"] == 1
        assert estimate["model_calls_per_unit"] is None
        assert estimate["model_calls_per_trace"] is None
        assert estimate["cost_usd_per_trace"] is None

    def test_a_code_metric_can_t_be_estimated(self, authenticated_client, traces):
        project_id, _ = traces
        # An SDK function records its parameters; its name says nothing about its calls.
        connection = {"sdk_connection": {"accepted_params": ["output"]}}
        draft = {
            "class_name": "NumericJudge",
            "backend_type": "custom",
            "evaluation_examples": json.dumps(connection),
        }

        estimate = _preview(authenticated_client, project_id, target="turn", metric=draft).json()[
            "estimate"
        ]

        assert estimate["model_calls_per_unit"] is None

    def test_without_a_metric_there_is_no_estimate(self, authenticated_client, traces):
        project_id, _ = traces

        body = _preview(authenticated_client, project_id, target="tool_call").json()

        assert body["estimate"] is None


@pytest.mark.integration
class TestEstimateRefusals:
    def test_an_unknown_metric_is_404(self, authenticated_client, db_project):
        response = _preview(authenticated_client, str(db_project.id), metric_id=str(uuid.uuid4()))

        assert response.status_code == status.HTTP_404_NOT_FOUND

    def test_metric_id_and_a_draft_together_are_refused(self, authenticated_client, db_project):
        response = _preview(
            authenticated_client,
            str(db_project.id),
            target="run",
            metric_id=str(uuid.uuid4()),
            metric={"score_type": "numeric"},
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_a_target_is_needed_without_a_saved_metric(self, authenticated_client, db_project):
        response = _preview(authenticated_client, str(db_project.id), metric={})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
