"""POST /metrics/targets/words: a target in words, with nothing read.

An editor shows these words the moment a target is picked, and the preview's words once it
has read the traces, so the two must say the same thing. They are compared here, and both
against the SDK that words them.
"""

from typing import Any

import pytest
from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app.schemas.metric import TARGET_WORDS_LIMIT
from rhesis.sdk.metrics.conditions import ConditionOp
from rhesis.sdk.metrics.targets import Aggregation, Target, TargetKind

WORDS = "/metrics/targets/words"
PREVIEW = "/metrics/targets/preview"


def _words(client: TestClient, *targets: Any):
    return client.post(WORDS, json={"targets": list(targets)})


@pytest.mark.integration
class TestTargetWords:
    def test_a_preset_is_worded_with_no_project_and_no_traces(self, authenticated_client):
        response = _words(authenticated_client, {"on": TargetKind.TOOL_CALL})

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json() == [
            {
                "target_summary": "each tool call",
                "target_summary_short": "each tool call",
                "pass_rule_summary": "All tool calls must pass.",
                "suggested_name": Target.coerce({"on": TargetKind.TOOL_CALL}).suggested_name(),
            }
        ]

    def test_every_target_asked_about_comes_back_in_the_order_asked(self, authenticated_client):
        body = _words(
            authenticated_client,
            {"on": TargetKind.TURN},
            {"on": TargetKind.RETRIEVAL},
            TargetKind.RUN.value,
        ).json()

        assert [words["target_summary"] for words in body] == [
            "each turn",
            "each retrieval",
            "the whole run",
        ]

    def test_the_pass_rule_comes_apart_from_the_summary(self, authenticated_client):
        target = {
            "on": TargetKind.TOOL_CALL,
            "name": "issue_refund",
            "aggregate": Aggregation.SHARE,
            "min_share": 0.9,
        }

        [body] = _words(authenticated_client, target).json()

        assert body["target_summary"] == "each tool call named `issue_refund`"
        assert body["pass_rule_summary"] == "At least 90% of tool calls must pass."

    def test_a_target_judged_once_has_no_pass_rule(self, authenticated_client):
        [body] = _words(authenticated_client, {"on": TargetKind.RUN}).json()

        assert body["target_summary"] == "the whole run"
        assert body["pass_rule_summary"] is None

    def test_the_words_are_the_ones_the_preview_gives_for_the_same_target(
        self, authenticated_client, db_project
    ):
        target = {
            "on": TargetKind.TOOL_CALL,
            "name": "issue_refund",
            "where": [{"field": "app.channel", "op": ConditionOp.NE, "value": "internal"}],
        }

        [words] = _words(authenticated_client, target).json()
        preview = authenticated_client.post(
            PREVIEW, json={"project_id": str(db_project.id), "target": target}
        )

        assert preview.status_code == status.HTTP_200_OK, preview.text
        assert words == {
            field: preview.json()[field]
            for field in (
                "target_summary",
                "target_summary_short",
                "pass_rule_summary",
                "suggested_name",
            )
        }

    def test_every_target_the_editor_offers_is_worded_in_one_request(self, authenticated_client):
        offered = authenticated_client.get("/metrics/targets")
        assert offered.status_code == status.HTTP_200_OK, offered.text
        presets = [choice["on"] for choice in offered.json()["targets"]]
        assert len(presets) <= TARGET_WORDS_LIMIT

        response = _words(authenticated_client, *({"on": on} for on in presets))

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [bool(words["target_summary"]) for words in response.json()] == [
            True for _ in presets
        ]

    def test_a_target_it_cannot_read_is_refused(self, authenticated_client):
        response = _words(authenticated_client, {"on": "not_a_target"})

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.text

    def test_more_targets_than_it_words_at_once_are_refused(self, authenticated_client):
        response = _words(
            authenticated_client, *[{"on": TargetKind.TURN}] * (TARGET_WORDS_LIMIT + 1)
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_ENTITY, response.text

    def test_no_targets_at_all_is_refused(self, authenticated_client):
        assert _words(authenticated_client).status_code == status.HTTP_422_UNPROCESSABLE_ENTITY
