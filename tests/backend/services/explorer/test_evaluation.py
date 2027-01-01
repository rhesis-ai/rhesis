import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.schemas.explorer_metadata import parse_explorer_test_metadata
from rhesis.backend.app.services.explorer import (
    evaluate_tests_for_explorer_set,
    get_tree_nodes,
    get_tree_tests,
)
from rhesis.backend.app.services.explorer.evaluation import (
    MetricVerdict,
    _metric_label,
    aggregate_metric_verdict,
    run_metrics_on_text,
)
from rhesis.sdk.metrics import MetricConfig, MetricResult
from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric

_FACTORY_PATCH = "rhesis.sdk.metrics.factory.MetricFactory.create"
_RUN_METRICS_PATCH = "rhesis.backend.app.services.explorer.evaluation.run_metrics_on_text"


def _create_metric(db, name, organization_id, user_id):
    """Create a Metric row so it can be resolved by name."""
    metric = models.Metric(
        name=name,
        class_name="StubMetric",
        evaluation_prompt="stub prompt",
        score_type="binary",
        organization_id=organization_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


def _mock_evaluator_result(metric_name, label, score):
    """Build a MetricEvaluator.evaluate()-shaped return dict."""
    is_successful = label == "pass"
    return {metric_name: {"score": score, "is_successful": is_successful}}


@pytest.mark.unit
class TestMetricVerdict:
    """Test aggregate_metric_verdict and the MetricVerdict constructors."""

    def test_all_metrics_passing_gives_pass(self):
        results = {
            "A": {"score": 1.0, "is_successful": True},
            "B": {"score": 0.8, "is_successful": True},
        }
        verdict = aggregate_metric_verdict(results, ["A", "B"])

        assert verdict is not None
        assert verdict.label == "pass"

    def test_a_metric_with_nothing_to_judge_has_no_say(self):
        skipped = {"score": 0.0, "is_successful": None, "not_applicable": True, "reason": "None."}
        verdict = aggregate_metric_verdict(
            {"A": {"score": 0.8, "is_successful": True}, "B": skipped}, ["A", "B"]
        )
        assert (verdict.label, verdict.model_score) == ("pass", 0.8)
        assert verdict.metrics["B"]["not_applicable"] is True
        assert "is_successful" not in verdict.metrics["B"]

        alone = aggregate_metric_verdict({"B": skipped}, ["B"])
        assert (alone.label, alone.model_score) == ("", 0.0)
        assert alone.metrics["B"]["reason"] == "None."

    def test_an_inconclusive_metric_is_no_fail(self):
        undecided = {"score": 0.4, "is_successful": None, "reason": "No threshold."}
        passed = {"score": 0.8, "is_successful": True}
        verdict = aggregate_metric_verdict({"A": undecided, "B": passed}, ["A", "B"])
        assert verdict.label == ""
        assert "is_successful" not in verdict.metrics["A"]
        assert verdict.metrics["B"]["is_successful"] is True

        failed = {"score": 0.1, "is_successful": False}
        assert aggregate_metric_verdict({"A": undecided, "C": failed}, ["A", "C"]).label == "fail"

    @pytest.mark.parametrize(
        "result, label",
        [
            ({"is_successful": True}, "pass"),
            ({"is_successful": False}, "fail"),
            ({"is_successful": None}, ""),
            ({"is_successful": None, "error": "rate limited"}, "error"),
        ],
    )
    def test_each_metric_has_its_own_label(self, result, label):
        assert _metric_label(result) == label

    def test_any_metric_failing_gives_fail(self):
        results = {
            "A": {"score": 1.0, "is_successful": True},
            "B": {"score": 0.2, "is_successful": False},
        }
        verdict = aggregate_metric_verdict(results, ["A", "B"])

        assert verdict is not None
        assert verdict.label == "fail"

    def test_missing_is_successful_is_no_verdict(self):
        verdict = aggregate_metric_verdict({"A": {"score": 1.0}}, ["A"])

        assert verdict is not None
        assert verdict.label == ""

    def test_model_score_is_the_mean(self):
        results = {
            "A": {"score": 1.0, "is_successful": True},
            "B": {"score": 0.5, "is_successful": True},
        }
        verdict = aggregate_metric_verdict(results, ["A", "B"])

        assert verdict is not None
        assert verdict.model_score == pytest.approx(0.75)

    def test_missing_scores_default_to_zero(self):
        verdict = aggregate_metric_verdict({"A": {"is_successful": True}}, ["A"])

        assert verdict is not None
        assert verdict.model_score == 0.0

    def test_labeler_joins_metric_names_in_order(self):
        results = {"A": {"score": 1.0, "is_successful": True}}
        verdict = aggregate_metric_verdict(results, ["First", "Second"])

        assert verdict is not None
        assert verdict.labeler == "First, Second"

    def test_non_dict_results_are_ignored(self):
        results = {
            "A": {"score": 0.4, "is_successful": True},
            "B": "boom",
            "C": None,
        }
        verdict = aggregate_metric_verdict(results, ["A", "B", "C"])

        assert verdict is not None
        assert verdict.label == "pass"
        assert verdict.model_score == pytest.approx(0.4)
        assert set(verdict.per_metric) == {"A"}
        assert set(verdict.metrics or {}) == {"A"}

    def test_no_usable_results_returns_none(self):
        assert aggregate_metric_verdict({}, ["A"]) is None
        assert aggregate_metric_verdict({"A": "boom", "B": None}, ["A", "B"]) is None

    def test_metrics_summary_carries_score_and_reason(self):
        results = {"A": {"score": 0.9, "is_successful": True, "reason": "looks fine"}}
        verdict = aggregate_metric_verdict(results, ["A"])

        assert verdict is not None
        assert verdict.metrics == {
            "A": {"score": 0.9, "is_successful": True, "reason": "looks fine"}
        }

    def test_unlabeled_verdict(self):
        verdict = MetricVerdict.unlabeled()

        assert verdict.as_payload() == {
            "label": "",
            "labeler": "",
            "model_score": 0.0,
            "metrics": None,
        }
        assert verdict.per_metric == {}

    def test_error_verdict_names_the_metrics(self):
        verdict = MetricVerdict.error(["A", "B"])

        assert verdict.as_payload() == {
            "label": "error",
            "labeler": "A, B",
            "model_score": 0.0,
            "metrics": None,
        }

    def test_as_payload_exposes_only_the_four_written_fields(self):
        results = {"A": {"score": 1.0, "is_successful": True}}
        verdict = aggregate_metric_verdict(results, ["A"])

        assert verdict is not None
        assert set(verdict.as_payload()) == {"label", "labeler", "model_score", "metrics"}


@pytest.mark.asyncio
@pytest.mark.integration
class TestEvaluateTestsForExplorerSet:
    """Test evaluate_tests_for_explorer_set."""

    async def test_evaluate_returns_shape(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(test_db, "TestMetric", test_org_id, authenticated_user_id)
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("TestMetric", "pass", 0.9)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=True,
            )

        assert result.evaluated == 3
        assert len(result.results) == 3
        for item in result.results:
            assert item.metrics["TestMetric"].score == 0.9
            assert item.metrics["TestMetric"].is_successful is True
            assert item.label in ("pass", "fail")
            assert item.labeler == metric.name

    async def test_a_metric_with_nothing_to_judge_is_returned_and_kept(
        self, test_db: Session, explorer_test_set, test_org_id, authenticated_user_id
    ):
        metric = _create_metric(test_db, "Leaks", test_org_id, authenticated_user_id)
        test_db.commit()
        skipped = {"score": None, "is_successful": None, "not_applicable": True, "reason": "None."}

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(_RUN_METRICS_PATCH, new=AsyncMock(return_value={"Leaks": skipped})),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=True,
            )

        item = result.results[0]
        returned = item.metrics["Leaks"]
        assert (item.label, returned.is_successful, returned.not_applicable) == ("", None, True)
        stored = test_db.query(models.Test).filter(models.Test.id == item.test_id).one()
        kept = parse_explorer_test_metadata(stored.test_metadata).metrics["Leaks"]
        assert kept.reason == "None."

    async def test_evaluate_persists_metadata(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(
            test_db,
            "PersistMetric",
            test_org_id,
            authenticated_user_id,
        )
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("PersistMetric", "fail", 0.3)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=True,
            )

        for item in result.results:
            db_test = test_db.query(models.Test).filter(models.Test.id == item.test_id).first()
            meta = db_test.test_metadata or {}
            assert meta["label"] == "fail"
            assert meta["labeler"] == "PersistMetric"
            assert meta["model_score"] == 0.3
            assert meta["metrics"]["PersistMetric"]["score"] == 0.3
            assert meta["metrics"]["PersistMetric"]["is_successful"] is False

    async def test_evaluate_metric_does_not_exist_raises(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        with pytest.raises(ValueError, match="[Mm]etric.*does not exist"):
            await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=["NonExistentMetric"],
            )

    async def test_evaluate_test_set_not_found_raises(
        self,
        test_db: Session,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(test_db, "AnyMetric", test_org_id, authenticated_user_id)
        test_db.commit()
        with patch(_FACTORY_PATCH, return_value=MagicMock()):
            with pytest.raises(ValueError, match="[Tt]est set not found"):
                await evaluate_tests_for_explorer_set(
                    db=test_db,
                    test_set_identifier=str(uuid.uuid4()),
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                    metric_names=[metric.name],
                )

    async def test_evaluate_filter_by_test_ids(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(test_db, "FilterMetric", test_org_id, authenticated_user_id)
        test_db.commit()

        tests = get_tree_tests(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        one_id = tests[0].id

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("FilterMetric", "pass", 0.8)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                test_ids=[uuid.UUID(one_id)],
                overwrite=True,
            )

        assert result.evaluated == 1
        assert len(result.results) == 1
        assert result.results[0].test_id == one_id

    async def test_evaluate_filter_by_topic_include_subtopics(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(test_db, "TopicMetric", test_org_id, authenticated_user_id)
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("TopicMetric", "pass", 0.7)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                topic="Safety",
                include_subtopics=True,
                overwrite=True,
            )

        assert result.evaluated == 3

    async def test_evaluate_filter_by_topic_exclude_subtopics(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(
            test_db,
            "TopicNoSubMetric",
            test_org_id,
            authenticated_user_id,
        )
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("TopicNoSubMetric", "pass", 0.6)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                topic="Safety",
                include_subtopics=False,
                overwrite=True,
            )

        assert result.evaluated == 1

    async def test_evaluate_skips_topic_markers(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        metric = _create_metric(test_db, "SkipMarker", test_org_id, authenticated_user_id)
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("SkipMarker", "pass", 1.0)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=True,
            )

        result_ids = {r.test_id for r in result.results}
        tree = get_tree_nodes(
            db=test_db,
            test_set_id=explorer_test_set.id,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        marker_ids = {n.id for n in tree if n.label == "topic_marker"}
        assert result_ids.isdisjoint(marker_ids)

    async def test_evaluate_skips_already_labeled(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        """When overwrite=False, tests that already have labels are skipped."""
        metric = _create_metric(test_db, "SkipMetric", test_org_id, authenticated_user_id)
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("SkipMetric", "pass", 1.0)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=False,
            )

        # The fixture has 3 tests, but 2 already have labels ("pass" and "fail")
        assert result.evaluated == 1
        assert result.skipped == 2

    async def test_evaluate_overwrite_relabels(
        self,
        test_db: Session,
        explorer_test_set,
        test_org_id,
        authenticated_user_id,
    ):
        """When overwrite=True, tests are evaluated even if they have labels."""
        metric = _create_metric(test_db, "OverwriteMetric", test_org_id, authenticated_user_id)
        test_db.commit()

        with (
            patch(_FACTORY_PATCH, return_value=MagicMock()),
            patch(
                _RUN_METRICS_PATCH,
                new=AsyncMock(return_value=_mock_evaluator_result("OverwriteMetric", "pass", 1.0)),
            ),
        ):
            result = await evaluate_tests_for_explorer_set(
                db=test_db,
                test_set_identifier=str(explorer_test_set.id),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                metric_names=[metric.name],
                overwrite=True,
            )

        assert result.evaluated == 3
        assert result.skipped == 0


def _code_metric(result):
    # Built as resolve_sdk_metrics builds it: the target is on the metric too.
    metric = CodeMetric(code="def evaluate(output):\n    return True\n", name="Code", target="turn")
    metric.run_code = lambda code, unit: result
    config = MetricConfig(
        class_name="CodeMetric", threshold=1.0, threshold_operator=">=", target={"on": "turn"}
    )
    return metric, config


_RAN = {
    "status": "ok",
    "score": 1.0,
    "reason": "Fine",
    "details": None,
    "stdout": "",
    "error": None,
}


@pytest.mark.unit
@pytest.mark.asyncio
class TestRunMetricsOnText:
    async def test_a_metric_with_a_target_is_judged_on_it(self):
        results = await run_metrics_on_text([_code_metric(_RAN)], "Hi", "Hello")
        assert results["Code"]["is_successful"] is True
        assert "error" not in results["Code"]

    async def test_no_verdict_and_no_score_stays_out_of_the_mean(self):
        undecided = MagicMock()
        undecided.name = "Undecided"
        undecided.a_evaluate = AsyncMock(
            return_value=MetricResult(score=None, details={"is_successful": None})
        )
        results = await run_metrics_on_text(
            [_code_metric(_RAN), (undecided, MetricConfig(class_name="X"))], "Hi", "Hello"
        )
        verdict = aggregate_metric_verdict(results, ["Code", "Undecided"])

        assert verdict.label == ""
        assert verdict.model_score == 1.0
        assert verdict.metrics["Undecided"]["score"] == 0.0

    async def test_an_error_in_the_code_is_an_error(self):
        failed = {**_RAN, "status": "error", "score": None, "error": {"message": "boom"}}
        results = await run_metrics_on_text([_code_metric(failed)], "Hi", "Hello")
        assert results["Code"]["error"] and results["Code"]["is_successful"] is None

    async def test_a_metric_that_raises_is_an_error_not_left_out(self):
        broken = MagicMock(name="Broken")
        broken.name = "Broken"
        broken.a_evaluate = AsyncMock(side_effect=RuntimeError("down"))
        passing = _code_metric(_RAN)
        results = await run_metrics_on_text(
            [passing, (broken, MetricConfig(class_name="X"))], "Hi", "Hello"
        )
        assert results["Broken"]["error"] == "down"
        assert aggregate_metric_verdict(results, ["Code", "Broken"]).label == "error"
