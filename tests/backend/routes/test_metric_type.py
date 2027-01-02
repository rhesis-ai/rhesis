"""The server sets a metric's type from what it runs, whatever the caller sends."""

import json
import uuid
from pathlib import Path

import pytest

from rhesis.backend.app.schemas.metric import metric_type_of
from rhesis.backend.app.services import organization


def _body(**fields):
    return {
        "name": f"Typed {uuid.uuid4().hex[:8]}",
        "evaluation_prompt": "Is it good?",
        "score_type": "numeric",
        "min_score": 0,
        "max_score": 1,
        "threshold": 0.5,
        "backend_type": "custom",
        **fields,
    }


RULE = {
    "class_name": "FieldRule",
    "backend_type": "rhesis",
    "config": {"field": "output", "op": "is_json"},
}


def _stored_type(client, metric_id):
    return client.get(f"/metrics/{metric_id}").json()["metric_type"]["type_value"]


@pytest.mark.integration
class TestMetricType:
    @pytest.mark.parametrize(
        "fields, expected",
        [
            ({}, "judge"),
            ({"class_name": "Judge"}, "judge"),
            ({"class_name": "GoalAchievementJudge"}, "judge"),
            (RULE, "rule"),
            ({"class_name": "my_check", "backend_type": "sdk"}, "code"),
            ({"class_name": "DeepEvalBias", "backend_type": "deepeval"}, "framework"),
        ],
    )
    @pytest.mark.parametrize("sent", [None, "rag", "framework", "code"])
    def test_a_create_ignores_the_type_it_is_sent(
        self, authenticated_client, fields, expected, sent
    ):
        created = authenticated_client.post("/metrics/", json=_body(metric_type=sent, **fields))

        assert created.status_code == 200, created.text
        assert _stored_type(authenticated_client, created.json()["id"]) == expected

    def test_an_update_follows_the_class_and_not_the_type_sent(self, authenticated_client):
        metric = authenticated_client.post("/metrics/", json=_body()).json()

        def put(**fields):
            sent = authenticated_client.put(f"/metrics/{metric['id']}", json=fields)
            assert sent.status_code == 200, sent.text
            return _stored_type(authenticated_client, metric["id"])

        assert put(metric_type="rule") == "judge"
        assert put(metric_type_id=metric["backend_type"]["id"]) == "judge"
        assert put(name=f"Renamed {uuid.uuid4().hex[:8]}") == "judge"
        assert put(**RULE) == "rule"
        assert put(class_name="Judge", backend_type="custom", config={}) == "judge"

    @pytest.mark.parametrize("name", ["NumericJudge", "CategoricalJudge", "ConversationalJudge"])
    def test_the_old_judge_classes_are_refused(self, authenticated_client, name):
        metric = authenticated_client.post("/metrics/", json=_body()).json()

        created = authenticated_client.post("/metrics/", json=_body(class_name=name))
        updated = authenticated_client.put(f"/metrics/{metric['id']}", json={"class_name": name})

        for response in (created, updated):
            assert response.status_code == 422
            assert f'{name} was replaced by class_name \\"Judge\\"' in response.text


@pytest.mark.unit
def test_the_seeded_metrics_have_the_type_the_server_would_set():
    data = json.loads(Path(organization.__file__).with_name("initial_data.json").read_text())

    wrong = [
        metric["name"]
        for metric in data["metric"]
        if metric["metric_type"] != metric_type_of(metric["class_name"], metric["backend_type"])
    ]

    assert data["metric"] and wrong == []
