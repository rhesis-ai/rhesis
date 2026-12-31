"""A run's own target for a metric: checked when the run is asked for, stored with the run's
metrics, read in place of the saved target when the run loads them, never written back."""

import uuid
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient

from rhesis.backend.app import models
from rhesis.backend.app.constants import RunMetricKey
from rhesis.backend.app.schemas.test_set import ExecutionMetric
from rhesis.backend.app.services.metric_scope import MetricScopes
from rhesis.backend.app.services.run_metrics import (
    InvalidRunTarget,
    apply_run_targets,
    run_metric_entries,
    run_targets,
)
from rhesis.backend.metrics.applicability import metric_target
from rhesis.backend.metrics.metric_config import metric_model_to_config

SAVED = {"target": {"on": "turn"}, "judge_input": "trace"}


def _metric(db, organization_id, user_id, *, class_name="NumericJudge", config=None):
    metric = models.Metric(
        name=f"Relevance {uuid.uuid4().hex[:6]}",
        class_name=class_name,
        evaluation_prompt="Is it relevant?",
        score_type="numeric",
        threshold=0.5,
        config=dict(config if config is not None else SAVED),
        organization_id=organization_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


@pytest.fixture
def judge(test_db, test_organization, db_user):
    return _metric(test_db, test_organization.id, db_user.id)


@pytest.mark.integration
class TestTheRequestIsChecked:
    def test_a_preset_is_stored_as_a_target(self, test_db, test_organization, judge):
        entries = run_metric_entries(
            test_db,
            test_organization.id,
            [ExecutionMetric(id=judge.id, name=judge.name, target="retrieval")],
        )

        assert entries == [
            {
                RunMetricKey.ID.value: str(judge.id),
                RunMetricKey.NAME.value: judge.name,
                RunMetricKey.TARGET.value: {"on": "retrieval"},
            }
        ]

    def test_a_target_object_is_kept_whole(self, test_db, test_organization, judge):
        target = {"on": "tool_call", "name": "issue_refund"}

        [entry] = run_metric_entries(
            test_db,
            test_organization.id,
            [ExecutionMetric(id=judge.id, name=judge.name, target=target)],
        )

        assert entry[RunMetricKey.TARGET.value] == target

    def test_a_metric_without_a_target_needs_no_lookup(self, test_db, test_organization):
        metric_id = uuid.uuid4()

        entries = run_metric_entries(
            test_db, test_organization.id, [ExecutionMetric(id=metric_id, name="Gone")]
        )

        assert entries == [{"id": str(metric_id), "name": "Gone"}]

    def test_no_metrics_is_none(self, test_db, test_organization):
        assert run_metric_entries(test_db, test_organization.id, []) is None

    def test_a_target_the_metric_cant_take_names_the_choices(
        self, test_db, test_organization, db_user
    ):
        rule = _metric(
            test_db,
            test_organization.id,
            db_user.id,
            class_name="GoalAchievementJudge",
            config={},
        )

        with pytest.raises(InvalidRunTarget, match="Choices: .*conversation"):
            run_metric_entries(
                test_db,
                test_organization.id,
                [ExecutionMetric(id=rule.id, name=rule.name, target="retrieval")],
            )

    def test_an_unknown_target_is_refused(self, test_db, test_organization, judge):
        with pytest.raises(InvalidRunTarget, match="not a target"):
            run_metric_entries(
                test_db,
                test_organization.id,
                [ExecutionMetric(id=judge.id, name=judge.name, target="paragraph")],
            )

    def test_a_missing_metric_is_refused(self, test_db, test_organization):
        with pytest.raises(InvalidRunTarget, match="not found"):
            run_metric_entries(
                test_db,
                test_organization.id,
                [ExecutionMetric(id=uuid.uuid4(), name="Gone", target="turn")],
            )


@pytest.mark.integration
class TestTheRunReadsItsTarget:
    def test_the_loaded_metric_takes_the_run_target(self, test_db, judge):
        apply_run_targets([judge], {str(judge.id): {"on": "retrieval"}})

        assert metric_target(judge) == "retrieval"
        config = metric_model_to_config(judge)
        assert config.target == {"on": "retrieval"}
        # The metric's other settings stay.
        assert config.parameters["judge_input"] == "trace"

    def test_the_saved_target_is_never_written_back(self, test_db, judge):
        apply_run_targets([judge], {str(judge.id): "retrieval"})

        assert judge not in test_db.dirty
        test_db.flush()
        stored = test_db.execute(
            models.Metric.__table__.select().where(models.Metric.id == judge.id)
        ).one()
        assert stored.config == SAVED

    def test_execution_time_metrics_load_with_the_run_target(
        self, test_db, test_organization, db_user, judge
    ):
        other = _metric(test_db, test_organization.id, db_user.id)
        entries = [
            {"id": str(judge.id), "name": judge.name, "target": {"on": "retrieval"}},
            {"id": str(other.id), "name": other.name},
        ]
        test_run = MagicMock(run_config={"metrics": entries}, project_id=None)
        test = MagicMock(id=uuid.uuid4(), project_id=None, requirement_id=None, metrics=[])
        scopes = MetricScopes(
            test_db, str(test_organization.id), str(db_user.id), test_run=test_run
        )

        loaded = {s.ref: s.row for s in scopes.for_test(test)}

        assert metric_target(loaded[str(judge.id)]) == "retrieval"
        assert metric_target(loaded[str(other.id)]) == "turn"

    def test_preflight_checks_the_run_target(self, test_db, test_organization, judge):
        from rhesis.backend.app.schemas.preflight import PreflightMetricRef
        from rhesis.backend.app.services.preflight.checks import _resolve_check_metrics

        [checked] = _resolve_check_metrics(
            test_db,
            uuid.uuid4(),
            "define_custom",
            [PreflightMetricRef(id=judge.id, name=judge.name, target="retrieval")],
            str(test_organization.id),
        )

        assert metric_target(checked) == "retrieval"

    def test_preflight_refuses_a_target_the_run_would_refuse(
        self, test_db, test_organization, db_user
    ):
        from rhesis.backend.app.schemas.preflight import PreflightMetricRef
        from rhesis.backend.app.services.preflight.checks import _metric_functionality_metrics

        rule = _metric(
            test_db, test_organization.id, db_user.id, class_name="GoalAchievementJudge", config={}
        )
        user = MagicMock(organization_id=test_organization.id)

        fitting, result = _metric_functionality_metrics(
            test_db,
            user,
            uuid.uuid4(),
            "define_custom",
            [PreflightMetricRef(id=rule.id, name=rule.name, target="tool_call")],
        )

        assert fitting is None
        assert result.status == "failed"
        assert "Choices" in result.detail

    def test_run_targets_reads_only_entries_with_one(self):
        assert run_targets(
            [
                {"id": "a", "name": "A", "target": {"on": "run"}},
                {"id": "b", "name": "B"},
                "not an entry",
            ]
        ) == {"a": {"on": "run"}}


@pytest.mark.integration
class TestTheRoutesRefuseATargetTheMetricCantTake:
    def test_rescore(self, authenticated_client: TestClient, test_db, test_organization, db_user):
        rule = _metric(
            test_db, test_organization.id, db_user.id, class_name="GoalAchievementJudge", config={}
        )
        test_db.commit()

        response = authenticated_client.post(
            f"/test_runs/{uuid.uuid4()}/rescore",
            json={"metrics": [{"id": str(rule.id), "name": rule.name, "target": "tool_call"}]},
        )

        assert response.status_code == 422
        assert "Choices" in response.json()["detail"]


def test_a_run_cant_judge_a_step_by_what_the_test_expects(
    test_db, test_org_id, authenticated_user_id
):
    metric = _metric(test_db, test_org_id, authenticated_user_id)
    metric.evaluation_prompt = "Same as {{ expected.response }}?"
    test_db.flush()
    picked = ExecutionMetric(id=metric.id, name=metric.name, target={"on": "tool_call"})

    with pytest.raises(InvalidRunTarget, match="expects nothing of a single step"):
        run_metric_entries(test_db, test_org_id, [picked])
