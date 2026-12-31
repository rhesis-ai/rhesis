"""The cost estimate in POST /metrics/targets/preview.

The estimate's model calls per trace are checked against the calls a metric really makes when
it judges the same stored traces, through the path production evaluation takes
(``metric_model_to_config``, ``prepare_metrics``, then ``evaluate_target`` on each root span's
trace as ``_turn_trace_loader`` keeps it), with a model that counts its calls.
"""

import json
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Tuple
from unittest.mock import AsyncMock, Mock

import litellm
import pytest
from fastapi import status
from fastapi.testclient import TestClient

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
from rhesis.sdk.metrics.targets import (
    MAX_JUDGED_SPANS,
    PER_UNIT,
    Target,
    TargetKind,
    evaluate_target,
)
from rhesis.sdk.metrics.trace_text import keep_root
from rhesis.sdk.models.base import BaseLLM
from tests.backend.routes.test_metric_target_preview import (
    CONVERSATION_INPUT,
    CONVERSATION_OUTPUT,
    MODEL_SPAN,
    ROOT_SPAN,
    TOOL_SPAN,
    TRACES,
    _span,
    _store,
    _tool,
)

PREVIEW = "/metrics/targets/preview"
METRICS = "/metrics/"
#: A model litellm's bundled price list has.
PRICED_MODEL = "openai/gpt-4o-mini"
UNPRICED_MODEL = "rhesis/rhesis"


class NamedModel(BaseLLM):
    """A model known only by its name, as ``project_judge_models`` returns one."""

    def __init__(self, name: str = "counting", metered: bool = False):
        super().__init__(name)
        self.usage_metered = metered

    def load_model(self, *args, **kwargs):
        return None

    def generate_batch(self, *args, **kwargs):
        raise NotImplementedError


class CountingModel(NamedModel):
    """Answers every judge call with a passing score, and counts the calls."""

    def __init__(self):
        super().__init__()
        self.a_generate = AsyncMock(return_value={"score": 1.0, "reason": "ok"})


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


def _judged_with(monkeypatch, name: str) -> None:
    """The project's evaluation model, as ``project_judge_models`` would build it."""
    monkeypatch.setattr(
        target_estimate, "project_judge_models", lambda *_a, **_k: (NamedModel(name), None)
    )


@pytest.fixture
def priced(monkeypatch):
    _judged_with(monkeypatch, PRICED_MODEL)


def _run_on_roots(config, project_id: str, rows: list) -> int:
    """The judge calls on one stored trace as production makes them: a per-unit target on each
    root span's trace (``_turn_trace_loader``), a whole-trace target once."""
    target = Target.coerce(config.target)
    trace = stored_trace(rows[0].trace_id, project_id, rows)
    roots = [root.span_id for root in trace.root_spans] if target.on in PER_UNIT else [None]
    calls = 0
    for root in roots:
        model = CountingModel()
        [(_, metric, _, _)] = prepare_metrics([config], model=model)
        judged = stored_trace(rows[0].trace_id, project_id, rows)
        evaluate_target(metric, keep_root(judged, root) if root else judged, target)
        calls += model.a_generate.await_count
    return calls


def _real_run_calls(db, organization_id, user_id, metric_id, project_id, trace_ids) -> List[int]:
    """The judge calls a metric makes on each stored trace, as production evaluation makes
    them."""
    with temporary_project_scope(db, organization_id, user_id, project_id):
        row = db.get(models.Metric, uuid.UUID(metric_id))
        rows: Dict[str, list] = defaultdict(list)
        for span in load_trace_spans(db, trace_ids, project_id):
            rows[span.trace_id].append(span)
        config = metric_model_to_config(row)
        return [_run_on_roots(config, project_id, rows[trace_id]) for trace_id in trace_ids]


def _conversation(client, project_id: str, turns: List[int], started: datetime) -> str:
    """A conversation trace: one root per turn, with that many tool calls under it."""
    trace_id = uuid.uuid4().hex
    spans = []
    for turn, tools in enumerate(turns):
        at = started + timedelta(seconds=turn)
        root = _span(
            project_id,
            trace_id,
            ROOT_SPAN,
            at,
            {CONVERSATION_INPUT: f"Turn {turn}", CONVERSATION_OUTPUT: "Done"},
        )
        spans.append(root)
        for i in range(tools):
            name, attributes, _ = _tool_call(i)
            spans.append(_span(project_id, trace_id, name, at, attributes, parent=root["span_id"]))
    response = client.post(TRACES, json={"spans": spans})
    assert response.status_code == status.HTTP_200_OK, response.text
    return trace_id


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
        _judged_with(monkeypatch, UNPRICED_MODEL)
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

    def test_a_conversation_is_capped_per_turn_as_production_judges_it(
        self, authenticated_client, db_project, test_db, test_org_id, authenticated_user_id, priced
    ):
        project_id = str(db_project.id)
        # 70 tool calls, more than the cap in all, but the cap holds per turn: 20 + 20 + 25.
        trace_id = _conversation(
            authenticated_client, project_id, [20, 20, 30], datetime.now(timezone.utc)
        )
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        real = _real_run_calls(
            test_db, test_org_id, authenticated_user_id, metric["id"], project_id, [trace_id]
        )
        assert real == [20 + 20 + MAX_JUDGED_SPANS]
        assert estimate["judged_units_per_trace"] == real[0]
        assert estimate["model_calls_per_trace"] == real[0]
        assert estimate["capped_traces"] == 1

    def test_units_the_metric_judges_without_a_prompt_count_no_call(
        self, authenticated_client, db_project, test_db, test_org_id, authenticated_user_id, priced
    ):
        project_id = str(db_project.id)
        now = datetime.now(timezone.utc)
        steps = _store(authenticated_client, project_id, now, [_tool_call(0)])
        bare = _store(authenticated_client, project_id, now - timedelta(minutes=1), [])
        # The Trajectory Judge finds no path in a turn with no steps, and calls no model.
        metric = _create_metric(
            authenticated_client,
            {"on": TargetKind.TURN},
            class_name="TrajectoryJudge",
            config={"target": {"on": TargetKind.TURN}, "judge_input": "trace"},
        )

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        real = _real_run_calls(
            test_db, test_org_id, authenticated_user_id, metric["id"], project_id, [steps, bare]
        )
        assert real == [1, 0]
        assert estimate["model_calls_per_trace"] == 0.5
        assert (estimate["sampled_units"], estimate["not_applicable_units"]) == (2, 1)
        assert estimate["failed_units"] == 0

    def test_nothing_to_judge_costs_nothing(self, authenticated_client, traces, priced):
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(
            authenticated_client, project_id, metric_id=metric["id"], target="retrieval"
        ).json()["estimate"]

        assert estimate["model_calls_per_trace"] == 0
        assert estimate["cost_usd_per_trace"] == 0
        assert estimate["cost_usd_per_1000_traces"] == 0
        assert estimate["model"] == PRICED_MODEL

    def test_a_metric_that_cant_be_built_yet_is_counted_and_reported(
        self, authenticated_client, traces, priced
    ):
        project_id, _ = traces
        # A categorical judge needs its categories before it can be built.
        draft = {"score_type": "categorical", "evaluation_prompt": "Is it polite?"}

        estimate = _preview(
            authenticated_client, project_id, target="tool_call", metric=draft
        ).json()["estimate"]

        assert estimate["failed_units"] == estimate["sampled_units"] > 0
        assert estimate["model_calls_per_trace"] > 0
        assert estimate["input_tokens_per_call"] is None
        assert estimate["cost_usd_per_trace"] is None

    def test_a_metric_without_a_stored_target_uses_its_class_default(
        self, authenticated_client, traces, test_db, priced
    ):
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})
        row = test_db.get(models.Metric, uuid.UUID(metric["id"]))
        row.config = {}
        test_db.commit()

        body = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()

        assert body["target_summary"] == "each turn"
        assert body["estimate"]["model_calls_per_trace"] == 1

    def test_the_project_owner_s_model_is_priced_not_the_caller_s(
        self, authenticated_client, traces, test_db, test_org_id
    ):
        from rhesis.backend.app.services.telemetry import evaluation_context
        from tests.backend.fixtures.test_setup import create_test_user

        project_id, _ = traces
        organization_id = uuid.UUID(test_org_id)
        openai = (
            test_db.query(models.TypeLookup)
            .filter_by(
                type_name="ProviderType", type_value="openai", organization_id=organization_id
            )
            .first()
        )
        owner = create_test_user(
            test_db, organization_id, f"owner-{uuid.uuid4().hex[:8]}@rhesis-test.com", "Owner"
        )
        model = models.Model(
            name="Owner's GPT-4o",
            model_name="gpt-4o",
            provider_type_id=openai.id,
            key="sk-test",
            organization_id=organization_id,
            user_id=owner.id,
        )
        test_db.add(model)
        test_db.flush()
        owner.user_settings = {"models": {"evaluation": {"model_id": str(model.id)}}}
        test_db.get(models.Project, uuid.UUID(project_id)).owner_id = owner.id
        test_db.commit()
        evaluation_context._judge_models._values.clear()
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        # The caller set no evaluation model; the owner's is what production judges with.
        assert estimate["model"] == "openai/gpt-4o"
        assert estimate["cost_usd_per_trace"] > 0

    def test_rendering_prompts_spends_no_tokens(self, authenticated_client, traces, monkeypatch):
        from rhesis.backend.app.quota.hosted_spend import hosted_spend
        from rhesis.backend.app.services import usage_coalescer

        _judged_with(monkeypatch, PRICED_MODEL)
        added, admitted = Mock(), Mock()
        monkeypatch.setattr(usage_coalescer, "add", added)
        monkeypatch.setattr(hosted_spend, "admit", admitted)
        project_id, _ = traces
        metric = _create_metric(authenticated_client, {"on": TargetKind.TOOL_CALL})

        estimate = _preview(authenticated_client, project_id, metric_id=metric["id"]).json()[
            "estimate"
        ]

        assert estimate["input_tokens_per_call"] > 0
        added.assert_not_called()
        admitted.assert_not_called()


@pytest.mark.unit
class TestProductionModel:
    """The model priced is the one ``project_judge_models`` gives production evaluation."""

    def _model(
        self, monkeypatch, class_name: str, score_type: str = "numeric", metered: bool = False
    ) -> Tuple[str, str]:
        from rhesis.sdk.models.base import BaseDecisionModel

        decision = Mock(spec=BaseDecisionModel)
        decision.model_name = "jev/decider"
        decision.usage_metered = metered
        monkeypatch.setattr(
            target_estimate,
            "project_judge_models",
            lambda *_a, **_k: (decision, NamedModel("openai/gpt-4o-mini", metered)),
        )
        row = models.Metric(name="m", class_name=class_name, score_type=score_type)
        subject = target_estimate.EstimateSubject(row, "rhesis", None, None)
        return target_estimate._production_model(None, None, "org", "project", subject)

    def test_a_judge_that_needs_text_is_priced_on_the_text_model(self, monkeypatch):
        name = "openai/gpt-4o-mini"
        assert self._model(monkeypatch, "NumericJudge") == (name, name)

    def test_the_platform_s_model_prices_the_estimate_without_being_named(self, monkeypatch):
        priced, shown = self._model(monkeypatch, "NumericJudge", metered=True)
        assert (priced, shown) == ("openai/gpt-4o-mini", "Rhesis")

    def test_a_categorical_judge_is_priced_on_the_decision_model(self, monkeypatch):
        name = "jev/decider"
        assert self._model(monkeypatch, "CategoricalJudge", "categorical") == (name, name)


@pytest.mark.integration
class TestEstimateRefusals:
    def test_a_target_the_metric_cant_take_is_refused(self, authenticated_client, db_project):
        metric = _create_metric(
            authenticated_client,
            {"on": TargetKind.TURN},
            class_name="ResponseRule",
            config={"target": {"on": TargetKind.TURN}, "match": "exact"},
        )

        response = _preview(
            authenticated_client, str(db_project.id), metric_id=metric["id"], target="tool_call"
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "can't judge 'tool_call'" in response.json()["detail"]

    def test_a_saved_metric_needs_metric_read(self, authenticated_client, db_project, monkeypatch):
        from rhesis.backend.app.auth.capabilities import Permission
        from rhesis.backend.app.routers import metric as metric_routes

        asked = []

        def authorize(_principal, permission, **_kwargs):
            asked.append(permission)
            return False

        monkeypatch.setattr(metric_routes, "authorize", authorize)
        metric = _create_metric(authenticated_client, {"on": TargetKind.TURN})

        response = _preview(authenticated_client, str(db_project.id), metric_id=metric["id"])

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert asked == [Permission.Metric.READ]

    def test_project_access_is_checked_before_the_metric(
        self, test_db, client, test_org_id, db_project, db_draft_project
    ):
        from rhesis.backend.app.models.project_membership import ProjectMembership
        from tests.backend.fixtures.test_setup import create_test_api_token, create_test_user

        member = create_test_user(
            test_db,
            uuid.UUID(test_org_id),
            f"estimate-member-{uuid.uuid4().hex[:8]}@rhesis-test.com",
            "Estimate Member",
        )
        test_db.add(
            ProjectMembership(
                project_id=db_project.id, user_id=member.id, organization_id=uuid.UUID(test_org_id)
            )
        )
        token = create_test_api_token(test_db, member, name="Estimate member token")
        test_db.commit()
        member_client = TestClient(client.app)
        member_client.headers.update({"Authorization": f"Bearer {token.token}"})

        response = _preview(member_client, str(db_draft_project.id), metric_id=str(uuid.uuid4()))

        # Not 404: a project the caller can't see says nothing about a metric id.
        assert response.status_code == status.HTTP_403_FORBIDDEN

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


def test_a_judge_needing_a_reference_answer_asks_no_model():
    """A live trace has none, so evaluation reports the metric as not applicable."""
    from rhesis.backend.app.services.telemetry.target_estimate import EstimatedMetric, _render
    from rhesis.sdk.metrics import MetricConfig, Target

    config = MetricConfig(
        name="Matches", class_name="NumericJudge", backend="rhesis", requires_ground_truth=True
    )
    rendered = _render(EstimatedMetric(config, 1, "m"), Target(on="turn"), [None, None])

    assert rendered.not_applicable == 2
    assert not rendered.prompts
