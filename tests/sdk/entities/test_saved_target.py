"""Saved targets from the SDK: push, pull and list them, and use them in a metric's target."""

import json
import os
import re
from typing import Any, Dict, List
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import urlparse

import pytest
import requests

from rhesis.sdk.entities import SavedTarget, SavedTargets
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.metrics.providers.native import NumericJudge
from rhesis.sdk.metrics.saved_targets import PASS_RULE_REFUSED, SavedTargetReference
from rhesis.sdk.metrics.targets import Target

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

REFUNDS = Target.spans(kind="tool_call", name="issue_refund", within="billing_agent")
_NAME_FILTER = re.compile(r"tolower\(name\) eq '(.*)'")


def _response(status: int, body: Any, method: str, url: str) -> MagicMock:
    response = MagicMock(status_code=status, content=json.dumps(body).encode())
    response.json.return_value = body
    response.request = MagicMock(url=url, method=method, headers={})
    if status >= 400:
        response.raise_for_status.side_effect = requests.exceptions.HTTPError(
            f"{status} Client Error", response=response
        )
    return response


class FakeAPI:
    """The saved target and metric routes, kept in memory."""

    def __init__(self):
        self.saved: Dict[str, Dict[str, Any]] = {}
        self.metrics: List[Dict[str, Any]] = []
        self.sent: List[Dict[str, Any]] = []

    def __call__(self, method, url, headers=None, json=None, params=None, timeout=None):
        self.sent.append({"method": method, "url": url, "json": json, "params": params})
        parts = urlparse(url).path.strip("/").split("/")
        status, body = self._route(method, parts, json, params or {})
        return _response(status, body, method, url)

    def _route(self, method, parts, body, params):
        if parts[0] == "saved_targets":
            return self._saved_targets(method, parts[1:], body, params)
        return self._metrics(method, body)

    def _saved_targets(self, method, rest, body, params):
        if method == "POST":
            saved_id = f"st-{len(self.saved) + 1}"
            self.saved[saved_id] = {"id": saved_id, **body}
            return 200, self._read(saved_id)
        if method == "GET" and not rest:
            match = _NAME_FILTER.match(params.get("$filter", ""))
            found = [
                self._read(i)
                for i, s in self.saved.items()
                if not match or s["name"].lower() == match.group(1)
            ]
            return 200, found
        if method == "GET" and rest[1:] == ["metrics"]:
            return 200, [
                {"id": m["id"], "name": m["name"], "pass_rule_summary": None}
                for m in self.metrics
                if m.get("saved_target_id") == rest[0]
            ]
        return 200, self._read(rest[0])

    def _read(self, saved_id: str) -> Dict[str, Any]:
        saved = self.saved[saved_id]
        return {
            **saved,
            "target_summary": Target.coerce(saved["target"]).describe(pass_rule=False),
            "metric_count": sum(1 for m in self.metrics if m.get("saved_target_id") == saved_id),
        }

    def _metrics(self, method, body):
        if method == "GET":  # whether the name is taken
            return 200, []
        stored = dict(body)
        name = stored.pop("saved_target_name", None)
        saved = next((s for s in self.saved.values() if s["name"] == name), None)
        if name and saved is None:
            return 422, {"detail": f"No saved target “{name}” in this project"}
        if saved is not None:
            stored["saved_target_id"] = saved["id"]
        stored["id"] = f"m-{len(self.metrics) + 1}"
        self.metrics.append(stored)
        followed = self.saved.get(stored.get("saved_target_id"))
        if followed is None:
            return 200, stored
        # As the API answers: the reference, and the definition in config.target.
        config = dict(stored.get("config") or {})
        config["target"] = {**(config.get("target") or {}), **followed["target"]}
        return 200, {
            **stored,
            "config": config,
            "saved_target": {"id": followed["id"], "name": followed["name"]},
        }

    def last(self, method: str) -> Dict[str, Any]:
        return next(s for s in reversed(self.sent) if s["method"] == method)


@pytest.fixture
def api():
    fake = FakeAPI()
    with patch("requests.request", side_effect=fake):
        yield fake


def _judge(target: Any) -> NumericJudge:
    with patch("rhesis.sdk.models.factory.get_model", return_value=Mock()):
        return NumericJudge(name="Refund policy", evaluation_prompt="Follows policy", target=target)


class TestSavedTarget:
    def test_push_pull_and_list_round_trip(self, api):
        saved = SavedTarget(name="Refund tool calls", description="Refunds", target=REFUNDS)
        saved.push()

        sent = api.last("POST")
        assert sent["url"].endswith("/saved_targets")
        assert sent["json"] == {
            "name": "Refund tool calls",
            "description": "Refunds",
            "target": REFUNDS.to_config(),
        }
        assert saved.id == "st-1"
        assert saved.target_summary == REFUNDS.describe(pass_rule=False)
        assert saved.metric_count == 0

        by_id = SavedTargets.pull(id="st-1")
        by_name = SavedTargets.pull(name="Refund tool calls")
        listed = SavedTargets.all()

        for pulled in (by_id, by_name):
            assert pulled.name == "Refund tool calls"
            assert pulled.target == REFUNDS
        assert [s.name for s in listed] == ["Refund tool calls"]

    def test_a_preset_name_and_a_dict_are_targets_too(self):
        assert SavedTarget(name="a", target="tool_call").target == Target(on="tool_call")
        assert SavedTarget(name="b", target={"on": "retrieval"}).target == Target(on="retrieval")

    @pytest.mark.parametrize(
        "target",
        [
            {"on": "tool_call", "aggregate": "any"},
            {"on": "tool_call", "aggregate": "share", "min_share": 0.9},
            Target(on="tool_call", aggregate="any"),
        ],
    )
    def test_a_pass_rule_is_refused_with_the_api_message(self, target):
        with pytest.raises(ValueError) as refused:
            SavedTarget(name="Refunds", target=target)

        assert PASS_RULE_REFUSED in str(refused.value)

    def test_metrics_lists_the_metrics_using_it(self, api):
        saved = SavedTarget(name="Refund tool calls", target=REFUNDS)
        saved.push()
        _judge(saved).push()

        assert [m["name"] for m in saved.metrics()] == ["Refund policy"]
        assert api.last("GET")["url"].endswith("/saved_targets/st-1/metrics")


class TestMetricTarget:
    def test_a_saved_target_name_is_sent_as_saved_target_name(self, api):
        SavedTarget(name="Refund tool calls", target=REFUNDS).push()

        metric = _judge("Refund tool calls")
        metric.push()

        body = api.last("POST")["json"]
        assert body["saved_target_name"] == "Refund tool calls"
        assert "saved_target_id" not in body
        # The platform fills in the definition, so no target of its own goes with it.
        assert "target" not in body["config"]
        assert metric.saved_target.name == "Refund tool calls"

    def test_a_metric_pushed_by_name_can_evaluate_locally(self, api):
        SavedTarget(name="Refund tool calls", target=REFUNDS).push()

        metric = _judge("Refund tool calls")
        metric.push()

        assert metric.saved_target.definition == REFUNDS
        assert metric.target == metric.config.target == REFUNDS.to_config()

    def test_a_saved_target_is_sent_by_id_with_its_definition(self, api):
        saved = SavedTarget(name="Refund tool calls", target=REFUNDS)
        saved.push()

        _judge(saved).push()

        body = api.last("POST")["json"]
        assert body["saved_target_id"] == "st-1"
        assert "saved_target_name" not in body
        assert body["config"]["target"] == REFUNDS.to_config()

    def test_the_metric_keeps_its_own_pass_rule(self, api):
        saved = SavedTarget(name="Refund tool calls", target=REFUNDS)
        saved.push()

        _judge(saved.reference(aggregate="share", min_share=0.9)).push()

        target = api.last("POST")["json"]["config"]["target"]
        assert target == {**REFUNDS.to_config(), "aggregate": "share", "min_share": 0.9}

    def test_a_name_with_a_pass_rule_reads_the_definition_first(self, api):
        SavedTarget(name="Refund tool calls", target=REFUNDS).push()

        _judge(SavedTargetReference(name="Refund tool calls", aggregate="any")).push()

        body = api.last("POST")["json"]
        assert body["saved_target_id"] == "st-1"
        assert body["config"]["target"] == {**REFUNDS.to_config(), "aggregate": "any"}

    def test_a_preset_string_stays_a_preset(self, api):
        metric = _judge("tool_call")
        metric.push()

        body = api.last("POST")["json"]
        assert body["config"]["target"] == {"on": "tool_call"}
        assert "saved_target_id" not in body and "saved_target_name" not in body
        assert metric.saved_target is None

    def test_an_unknown_name_gives_the_api_message(self, api):
        with pytest.raises(RhesisAPIError, match="No saved target “Nope” in this project"):
            _judge("Nope").push()

    def test_a_pulled_metric_shows_the_saved_target_it_follows(self):
        stored = {
            "id": "m-1",
            "name": "Refund policy",
            "evaluation_prompt": "Follows policy",
            "score_type": "numeric",
            "class_name": "NumericJudge",
            "backend_type": "rhesis",
            "config": {"target": {**REFUNDS.to_config(), "aggregate": "any"}},
            "saved_target_id": "st-1",
            "saved_target": {"id": "st-1", "name": "Refund tool calls"},
        }
        with (
            patch("rhesis.sdk.metrics.providers.native.serialization.APIClient") as client,
            patch("rhesis.sdk.models.factory.get_model", return_value=Mock()),
        ):
            client.return_value.send_request.return_value = [stored]
            metric = NumericJudge.pull(name="Refund policy")

        assert metric.saved_target.id == "st-1"
        assert metric.saved_target.name == "Refund tool calls"
        assert metric.saved_target.definition == REFUNDS
        assert metric.target == {**REFUNDS.to_config(), "aggregate": "any"}

    def test_a_pulled_metric_without_one_has_none(self):
        stored = {
            "name": "Refund policy",
            "evaluation_prompt": "Follows policy",
            "score_type": "numeric",
            "class_name": "NumericJudge",
            "backend_type": "rhesis",
            "config": {"target": {"on": "turn"}},
            "saved_target": None,
        }
        with (
            patch("rhesis.sdk.metrics.providers.native.serialization.APIClient") as client,
            patch("rhesis.sdk.models.factory.get_model", return_value=Mock()),
        ):
            client.return_value.send_request.return_value = [stored]
            metric = NumericJudge.pull(name="Refund policy")

        assert metric.saved_target is None
        # Saved before targets were named after messages: read in today's name.
        assert metric.target == {"on": "turn"}

    def test_an_own_target_on_update_detaches_it(self, api):
        metric = _judge("tool_call")
        metric.id = "m-9"
        with patch("rhesis.sdk.metrics.providers.native.serialization.APIClient") as client:
            metric.push()

        body = client.return_value.send_request.call_args[0][2]
        assert body["saved_target_id"] is None


class TestSuggestedName:
    @pytest.mark.parametrize(
        "target, name",
        [
            (
                {"on": "tool_call", "name": "issue_refund", "within": "billing_agent"},
                "issue_refund tool calls in billing_agent",
            ),
            ("tool_call", "Tool calls"),
            ("conversation", "The conversation"),
            (
                Target.spans(
                    kind="tool_call",
                    name="issue_refund",
                    where=[("ai.tool.status", "==", "ok"), ("app.channel", "!=", "internal")],
                ),
                "issue_refund tool calls where ai.tool.status is ok and 1 more",
            ),
            (
                Target.spans(where=[("app.channel", "!=", "internal")]),
                "Spans where app.channel is not internal",
            ),
        ],
        ids=["name and within", "bare kind", "conversation", "extra conditions", "span"],
    )
    def test_suggested_name(self, target, name):
        assert Target.coerce(target).suggested_name() == name

    def test_the_pass_rule_is_never_part_of_it(self):
        target = Target(on="tool_call", aggregate="share", min_share=0.5)
        assert target.suggested_name() == "Tool calls"


def test_a_metric_named_by_saved_target_alone_refuses_to_evaluate_locally():
    judge = NumericJudge(
        name="Refund policy", evaluation_prompt="Follows policy", target="Refund tool calls"
    )

    with pytest.raises(ValueError, match="definition isn't loaded"):
        judge.evaluate(input="Refund me", output="Done")
