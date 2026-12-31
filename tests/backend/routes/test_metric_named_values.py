"""Saving a judge that names expected values (``{{ expected.response }}``)."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.schemas.metric import JUDGE_TEXTS, MetricUpdate
from rhesis.backend.app.services.saved_target import _class_of, linked_config
from rhesis.sdk.metrics.mentions import MENTIONING_TEXT


def _judge(prompt, target="turn", **extra):
    return {
        "name": f"Judge {uuid.uuid4().hex[:8]}",
        "class_name": "CategoricalJudge",
        "evaluation_prompt": prompt,
        "score_type": "categorical",
        "categories": ["yes", "no"],
        "passing_categories": ["yes"],
        "config": {"target": {"on": target}},
        **extra,
    }


@pytest.fixture
def create(authenticated_client):
    return lambda *args, **kwargs: authenticated_client.post(
        "/metrics/", json=_judge(*args, **kwargs)
    )


@pytest.mark.integration
class TestSaving:
    def test_a_named_value_is_kept_and_decides_the_targets(self, create):
        response = create("Same as {{ expected.response }}?")

        assert response.status_code == 200, response.text
        assert response.json()["evaluation_prompt"] == "Same as {{ expected.response }}?"
        assert "conversation" not in response.json()["supported_targets"]

    def test_a_conversation_judge_can_name_the_goal(self, create):
        assert create("Reached {{ expected.goal }}?", "conversation").status_code == 200

    def test_a_misspelled_name_is_refused(self, create):
        response = create("Same as {{ expected.respons }}?")

        assert response.status_code == 422
        assert "expected.response" in response.text

    def test_a_value_the_target_has_none_of_is_refused(self, create):
        assert create("Same as {{ expected.response }}?", "conversation").status_code == 422

    def test_other_braces_are_still_text(self, create):
        assert create("Is {{ response }} fine, given {{ context }}?").status_code == 200

    def test_an_edit_to_the_text_is_held_to_the_stored_target(self, create, authenticated_client):
        metric = create("Is it polite?", "conversation").json()
        url = f"/metrics/{metric['id']}"

        refused = authenticated_client.put(
            url, json={"evaluation_prompt": "Same as {{ expected.response }}?"}
        )
        allowed = authenticated_client.put(
            url, json={"evaluation_prompt": "Reached {{ expected.goal }}?"}
        )

        assert refused.status_code == 422
        assert allowed.status_code == 200, allowed.text

    def test_text_that_was_already_wrong_does_not_stop_other_edits(
        self, create, authenticated_client, test_db
    ):
        metric = create("Is it polite?").json()
        stored = test_db.get(models.Metric, uuid.UUID(metric["id"]))
        stored.evaluation_prompt = "Compare with {{ expected }}"
        test_db.flush()
        url = f"/metrics/{metric['id']}"

        same = {"evaluation_prompt": "Compare with {{ expected }}", "reasoning": "Quote it"}
        assert authenticated_client.put(url, json=same).status_code == 200
        worse = {"evaluation_prompt": "Compare with {{ expected.answer }}"}
        assert authenticated_client.put(url, json=worse).status_code == 422


@pytest.mark.unit
def test_the_backend_reads_the_texts_the_sdk_reads():
    assert JUDGE_TEXTS == MENTIONING_TEXT


@pytest.mark.unit
def test_a_linked_target_is_held_to_what_the_stored_text_names():
    """An update that only links a saved target sends no text."""
    stored = models.Metric(
        class_name="CategoricalJudge", evaluation_prompt="{{ expected.response }}"
    )
    checked = _class_of(MetricUpdate(), stored)

    assert linked_config(checked, {"on": "turn"}, None)["target"]["on"] == "turn"
    with pytest.raises(ValueError):
        linked_config(checked, {"on": "tool_call"}, None)
