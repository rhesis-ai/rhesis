"""Metric routes apply the score-field rules to what they save."""

from unittest.mock import patch

import pytest
from fastapi import status

from rhesis.backend.app.models.metric import Metric

from .fixtures.data_factories import MetricDataFactory

NUMERIC = {"score_type": "numeric", "min_score": 0, "max_score": 10, "threshold": 5}


def _numeric_metric(metric_factory) -> dict:
    return metric_factory.create({**MetricDataFactory.sample_data(), **NUMERIC})


@pytest.mark.integration
class TestUpdateChecksTheStoredFields:
    def test_a_threshold_sent_alone_must_fit_the_stored_range(self, metric_factory):
        metric = _numeric_metric(metric_factory)

        response = metric_factory.client.put(f"/metrics/{metric['id']}", json={"threshold": 15})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "threshold must lie between" in response.json()["detail"]

    def test_a_threshold_inside_the_stored_range_saves(self, metric_factory):
        metric = _numeric_metric(metric_factory)

        response = metric_factory.client.put(f"/metrics/{metric['id']}", json={"threshold": 7})

        assert response.status_code == status.HTTP_200_OK
        assert response.json()["threshold"] == 7

    def test_an_update_without_score_fields_is_not_checked(self, metric_factory):
        metric = _numeric_metric(metric_factory)

        response = metric_factory.client.put(
            f"/metrics/{metric['id']}", json={"description": "Clearer wording"}
        )

        assert response.status_code == status.HTTP_200_OK


CATEGORICAL = {
    "score_type": "categorical",
    "categories": ["Pass", "Fail"],
    "passing_categories": ["Pass"],
}


@pytest.mark.integration
class TestNamesAndCategories:
    @pytest.mark.parametrize(
        "fields, reason",
        [
            ({"name": " "}, "name can't be empty"),
            ({"categories": ["Pass", "Fail", "pass"]}, "is listed twice"),
            ({"categories": ["Pass", "Fail", ""]}, "a category can't be empty"),
        ],
    )
    def test_refused_when_creating_and_when_changing(self, metric_factory, fields, reason):
        client = metric_factory.client
        valid = {**MetricDataFactory.sample_data(), **CATEGORICAL}
        created = client.post("/metrics/", json={**valid, **fields})
        metric = metric_factory.create(valid)
        changed = client.put(f"/metrics/{metric['id']}", json=fields)

        for response in (created, changed):
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert reason in response.text

    def test_categories_saved_before_the_rule_do_not_stop_other_changes(
        self, metric_factory, test_db
    ):
        metric = metric_factory.create({**MetricDataFactory.sample_data(), **CATEGORICAL})
        doubled = ["Pass", "Fail", "Pass"]
        test_db.query(Metric).filter(Metric.id == metric["id"]).update({"categories": doubled})
        test_db.commit()

        response = metric_factory.client.put(
            f"/metrics/{metric['id']}", json={"description": "Clearer", "categories": doubled}
        )

        assert response.status_code == status.HTTP_200_OK


@pytest.mark.integration
class TestGenerateRejection:
    @patch("rhesis.sdk.metrics.synthesizer.MetricSynthesizer.generate")
    def test_a_metric_the_model_got_wrong_twice_is_a_422_with_the_reason(
        self, mock_generate, metric_factory
    ):
        from rhesis.sdk.metrics.synthesizer import GeneratedMetricRejected

        mock_generate.side_effect = GeneratedMetricRejected("- metric: max_score required")

        response = metric_factory.client.post(
            "/metrics/generate", json={"prompt": "Fail on legal advice"}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
        assert "max_score required" in response.json()["detail"]


JUDGE = {**CATEGORICAL, "class_name": "CategoricalJudge"}


@pytest.mark.integration
class TestNamesInAQuestion:
    """``{{ names }}`` a judge can't be given are refused in the SDK's words."""

    @staticmethod
    def body(question, **fields):
        return {
            **MetricDataFactory.sample_data(),
            **JUDGE,
            "evaluation_prompt": question,
            "config": {"target": {"on": "turn"}},
            **fields,
        }

    @pytest.mark.parametrize(
        "question, target, reason",
        [
            ("Is it {{ expected.respons }}?", "turn", "is not something a judge can be given"),
            ("Is {{ input }} clear?", "conversation", "belongs to one turn"),
            ("Is it {{ expected }}?", "tool_call", "expects nothing of a single step"),
        ],
    )
    def test_refused_when_creating_and_when_changing(
        self, metric_factory, question, target, reason
    ):
        config = {"config": {"target": {"on": target}}}
        created = metric_factory.client.post("/metrics/", json=self.body(question, **config))
        metric = metric_factory.create(self.body("Is it right?", **config))
        changed = metric_factory.client.put(
            f"/metrics/{metric['id']}", json={"evaluation_prompt": question}
        )

        for response in (created, changed):
            assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
            assert reason in str(response.json())

    def test_a_known_name_saves(self, metric_factory):
        question = "Does it match {{ expected.response }}?"
        assert metric_factory.create(self.body(question))["evaluation_prompt"] == question

    def test_a_target_the_question_does_not_fit_is_refused(self, metric_factory):
        metric = metric_factory.create(self.body("Is {{ input }} clear?"))

        response = metric_factory.client.put(
            f"/metrics/{metric['id']}", json={"config": {"target": {"on": "conversation"}}}
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY

    def test_an_older_metric_with_other_braces_can_still_be_edited(self, metric_factory, test_db):
        metric = metric_factory.create(self.body("Is it right?"))
        row = test_db.query(Metric).filter(Metric.id == metric["id"]).one()
        row.evaluation_prompt = "Is {{ customer }} happy?"
        test_db.commit()

        response = metric_factory.client.put(
            f"/metrics/{metric['id']}",
            json={"evaluation_prompt": "Is {{ customer }} really happy?"},
        )

        assert response.status_code == status.HTTP_200_OK
