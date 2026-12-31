"""FieldRule push and pull: push checks a rule as the API does on save; pull loads a stored
rule as it is, so rules saved under older checks still load and run."""

import json
from typing import Any, Dict, List
from unittest.mock import MagicMock, patch

import pytest
import requests

from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.metrics import FieldRule
from rhesis.sdk.metrics.conditions import check_portable_pattern

CLIENT = "rhesis.sdk.metrics.providers.native.serialization.APIClient"
WORD_BOUNDARY = r"\brefund\b"


class StoredMetrics:
    """The metric routes: a push stores the body, a pull by name returns it."""

    def __init__(self):
        self.stored: List[Dict[str, Any]] = []

    def send_request(self, endpoint, method, data=None, params=None, url_params=None, **_):
        if method.value == "GET":
            name = params["$filter"].split("eq '")[1].rstrip("'")
            return [m for m in self.stored if m["name"] == name]
        metric = {**data, "id": url_params or f"m-{len(self.stored) + 1}", "saved_target": None}
        self.stored = [m for m in self.stored if m["id"] != metric["id"]] + [metric]
        return metric


@pytest.fixture
def api():
    metrics = StoredMetrics()
    with patch(CLIENT, return_value=metrics):
        yield metrics


def _stored_rule(**settings: Any) -> Dict[str, Any]:
    return {
        "id": "m-1",
        "name": "Mentions refunds",
        "description": None,
        "class_name": "FieldRule",
        "config": {**settings, "target": {"on": "turn"}},
        "saved_target": None,
    }


def _same(a: FieldRule, b: FieldRule) -> bool:
    keys = ("field", "op", "value", "negate", "span_kind", "span_name", "name", "target")
    return all(getattr(a, key) == getattr(b, key) for key in keys)


def test_a_rule_round_trips(api):
    rule = FieldRule(
        field="span_count",
        op="<=",
        value=3,
        span_kind="tool_call",
        span_name="issue_refund",
        name="Few refunds",
        target={"on": "turn"},
    )

    rule.push()
    pulled = FieldRule.pull(name="Few refunds")

    assert rule.id == pulled.id == "m-1"
    assert _same(rule, pulled)
    body = api.stored[0]
    assert body["class_name"] == "FieldRule"
    assert body["metric_type"] == "rule"
    assert body["evaluation_prompt"] == "span_count(tool.invoke, issue_refund) <= 3"
    assert body["config"] == {
        "field": "span_count",
        "op": "<=",
        "value": 3,
        "span_kind": "tool.invoke",
        "span_name": "issue_refund",
        "target": {"on": "turn"},
    }


def test_a_pushed_rule_updates_the_stored_one(api):
    rule = FieldRule(field="duration_ms", op="<=", value=5000, name="Fast turns")
    rule.push()
    rule.value = 3000
    rule.push()

    assert len(api.stored) == 1
    assert FieldRule.pull(name="Fast turns").value == 3000


def test_a_stored_non_portable_pattern_pulls_and_evaluates(api):
    api.stored.append(_stored_rule(field="output", op="matches", value=WORD_BOUNDARY))

    rule = FieldRule.pull(name="Mentions refunds")

    assert rule.value == WORD_BOUNDARY
    assert rule.evaluate(output="We sent your refund today.").score == 1.0
    assert rule.evaluate(output="Refunding is not possible.").score == 0.0


def test_push_refuses_a_non_portable_pattern_with_the_api_message(api):
    api.stored.append(_stored_rule(field="output", op="matches", value=WORD_BOUNDARY))
    rule = FieldRule.pull(name="Mentions refunds")
    with pytest.raises(ValueError) as expected:
        check_portable_pattern(WORD_BOUNDARY)

    with pytest.raises(ValueError) as refused:
        rule.push()

    # The API runs the same check on save and answers with this text.
    assert str(refused.value) == str(expected.value)
    assert "word boundary" in str(refused.value)
    assert len(api.stored) == 1 and api.stored[0]["config"]["value"] == WORD_BOUNDARY


def test_push_refuses_a_nested_repeat_and_a_value_of_the_wrong_type(api):
    api.stored.append(_stored_rule(field="output", op="matches", value="(a+)+$"))
    with pytest.raises(ValueError, match="repeat"):
        FieldRule.pull(name="Mentions refunds").push()

    api.stored = [_stored_rule(field="duration_ms", op="<=", value="fast")]
    with pytest.raises(ValueError, match="compares with a number"):
        FieldRule.pull(name="Mentions refunds").push()


def _refusal(detail: Any) -> requests.exceptions.HTTPError:
    response = MagicMock(status_code=422, content=json.dumps({"detail": detail}).encode())
    response.request = MagicMock(url="http://test/metrics", method="POST", headers={})
    return requests.exceptions.HTTPError("422 Client Error", response=response)


def test_an_api_refusal_raises_with_its_message():
    problem = {"msg": "Value error, x", "ctx": {"error": "Invalid target: no span carries it"}}
    client = MagicMock()
    client.send_request.side_effect = _refusal([problem])

    with patch(CLIENT, return_value=client):
        with pytest.raises(RhesisAPIError, match="Invalid target: no span carries it"):
            FieldRule(field="duration_ms", op="<=", value=5000).push()
