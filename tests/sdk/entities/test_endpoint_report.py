"""The endpoint report and capabilities in the SDK."""

import os
from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.entities.endpoint import ConnectionType, Endpoint
from rhesis.sdk.entities.endpoint_report import (
    EndpointReport,
    EndpointTraceTier,
    TargetAvailability,
)
from rhesis.sdk.metrics.targets import TARGETS, TargetKind

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

REPORT = {
    "endpoint_id": "e-1",
    "since": "2026-11-23T00:00:00Z",
    "traces": 42,
    "partial": False,
    "tier": "traced",
    "kinds": [
        {
            "kind": "tool.invoke",
            "target": "tool_call",
            "spans": 96,
            "traces": 30,
            "reported_share": 0.0,
            "timed_share": 1.0,
            "names": [{"name": "lookup_order", "count": 30}],
            "added_later": True,
        }
    ],
    "fields": {"duration": True, "status": True, "tokens": True, "cost": True},
    "reported_keys": ["rhesis.reported.metadata.channel"],
    "targets": [
        {"on": "tool_call", "availability": "seen", "traces": 30, "hint": None},
        {
            "on": "retrieval",
            "availability": "not_possible",
            "traces": 0,
            "hint": "Map context in the response mapping, or turn on trace context.",
        },
    ],
    "summary": "a field a newer backend sends",
}


def _response(payload):
    response = MagicMock()
    response.json.return_value = payload
    return response


class TestReport:
    def test_parses_and_ignores_unknown_fields(self):
        report = EndpointReport.model_validate(REPORT)

        assert report.tier == EndpointTraceTier.TRACED
        assert report.kinds[0].names[0].name == "lookup_order"
        assert report.target(TargetKind.TOOL_CALL).availability == TargetAvailability.SEEN
        assert report.target("retrieval").hint.startswith("Map context")
        assert report.target("agent") is None

    @patch("requests.request")
    def test_endpoint_reads_its_report(self, mock_request):
        mock_request.return_value = _response(REPORT)

        report = Endpoint(id="e-1").report(days=3)

        assert report.traces == 42
        _, kwargs = mock_request.call_args
        assert kwargs["url"].endswith("/endpoints/e-1/report")
        assert kwargs["params"] == {"days": 3}

    def test_needs_an_id(self):
        with pytest.raises(ValueError):
            Endpoint().report()


class TestCapabilities:
    def test_typed_and_never_pushed(self):
        endpoint = Endpoint.model_validate(
            {
                "id": "e-1",
                "name": "Support API",
                "connection_type": "REST",
                "project_id": "p-1",
                "capabilities": {
                    "tracing": True,
                    "trace_context": False,
                    "connection_type": "REST",
                    "mapped": ["output", "tool_calls"],
                    "multi_turn": False,
                },
            }
        )
        assert endpoint.capabilities.trace_context is False
        assert endpoint.connection_type == ConnectionType.REST

        with patch("requests.request", return_value=_response({"id": "e-1"})) as request:
            endpoint.push()
        assert "capabilities" not in request.call_args.kwargs["json"]


def test_presets_name_the_field_that_reports_them():
    fields = {kind: preset.mapping_field for kind, preset in TARGETS.items()}
    assert fields[TargetKind.TOOL_CALL] == "tool_calls"
    assert fields[TargetKind.RETRIEVAL] == "context"
    # A mapped usage span holds token counts, not a model call to judge.
    assert fields[TargetKind.MODEL_CALL] is None
    assert fields[TargetKind.AGENT] is None
