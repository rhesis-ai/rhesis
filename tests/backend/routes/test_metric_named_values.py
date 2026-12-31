"""Saving a judge that names expected values (``{{ expected.response }}``)."""

import uuid

import pytest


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
