"""Re-scoring from the SDK: a run's own target per metric, and production traces."""

import os
from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.entities.trace import TraceRescore, Traces
from rhesis.sdk.metrics.targets import Target

os.environ["RHESIS_BASE_URL"] = "http://test:8000"

METRIC_ID = "5f0c9a52-0f6b-4f8e-9d55-7d3e1b0f6a11"
RUN_ID = "0c5b8f5e-2a3f-4a5d-8f26-1b2c3d4e5f60"


def _response(body):
    response = MagicMock()
    response.json.return_value = body
    return response


def _bodies(mock_request):
    return [c.kwargs.get("json") for c in mock_request.call_args_list]


@pytest.fixture
def test_set():
    return TestSet(id="ts-1", name="Support", description="d", short_description="s")


@pytest.fixture
def endpoint():
    return Endpoint(id="ep-1", name="Support API", connection_type="REST", url="http://x")


class TestRunTargets:
    @patch("requests.request")
    def test_a_metric_by_name_keeps_its_run_target(self, mock_request, test_set, endpoint):
        mock_request.side_effect = [
            _response([{"id": METRIC_ID, "name": "Answer Relevancy"}]),
            _response({"status": "submitted"}),
        ]

        test_set.rescore(
            endpoint, RUN_ID, metrics=[{"name": "Answer Relevancy", "target": "retrieval"}]
        )

        body = _bodies(mock_request)[-1]
        assert body["metrics"] == [
            {"id": METRIC_ID, "name": "Answer Relevancy", "target": "retrieval"}
        ]
        assert mock_request.call_args.kwargs["url"].endswith(f"/test_runs/{RUN_ID}/rescore")

    @patch("requests.request")
    def test_a_target_object_is_sent_as_its_config(self, mock_request, test_set, endpoint):
        mock_request.return_value = _response({"status": "submitted"})
        target = Target(on="tool_call", name="issue_refund")

        test_set.rescore(endpoint, RUN_ID, metrics=[{"id": METRIC_ID, "target": target}])

        [entry] = _bodies(mock_request)[-1]["metrics"]
        assert entry["target"] == {"on": "tool_call", "name": "issue_refund"}

    @patch("requests.request")
    def test_a_metric_without_a_target_sends_none(self, mock_request, test_set, endpoint):
        mock_request.return_value = _response({"status": "submitted"})

        test_set.rescore(endpoint, RUN_ID, metrics=[METRIC_ID])

        assert _bodies(mock_request)[-1]["metrics"] == [{"id": METRIC_ID, "name": METRIC_ID}]

    def test_a_dict_needs_an_id_or_a_name(self, test_set, endpoint):
        with pytest.raises(ValueError, match="'id' or a 'name'"):
            test_set.rescore(endpoint, RUN_ID, metrics=[{"target": "turn"}])


class TestTracesRescore:
    RESPONSE = {
        "traces": 2,
        "matched": 7,
        "turns": 3,
        "conversations": 1,
        "metrics": [{"id": METRIC_ID, "name": "Answer Relevancy"}],
        "job_id": None,
        "task_id": None,
    }

    @patch("requests.request")
    def test_a_dry_run_with_filters(self, mock_request):
        mock_request.return_value = _response(self.RESPONSE)

        found = Traces.rescore(
            project_id="p-1", since="2026-11-01", environment="production", dry_run=True
        )

        assert isinstance(found, TraceRescore)
        assert (found.traces, found.matched, found.turns, found.conversations) == (2, 7, 3, 1)
        assert found.metrics[0].name == "Answer Relevancy"
        call = mock_request.call_args
        assert call.kwargs["url"].endswith("/telemetry/rescore")
        assert call.kwargs["json"] == {
            "project_id": "p-1",
            "limit": 500,
            "dry_run": True,
            "since": "2026-11-01",
            "environment": "production",
        }

    @patch("requests.request")
    def test_metrics_by_name_and_chosen_traces(self, mock_request):
        mock_request.side_effect = [
            _response([{"id": METRIC_ID, "name": "Answer Relevancy"}]),
            _response({**self.RESPONSE, "job_id": "j-1", "task_id": "t-1", "test_run_id": "r-1"}),
        ]

        found = Traces.rescore(project_id="p-1", trace_ids=["abc"], metrics=["Answer Relevancy"])

        assert (found.job_id, found.task_id, found.test_run_id) == ("j-1", "t-1", "r-1")
        body = _bodies(mock_request)[-1]
        assert body["metric_ids"] == [METRIC_ID]
        assert body["trace_ids"] == ["abc"]
        assert "since" not in body

    def test_one_metric_name_must_be_in_a_list(self):
        with pytest.raises(TypeError, match="list"):
            Traces.rescore(project_id="p-1", metrics="Answer Relevancy")

    @patch("requests.request")
    def test_a_test_run(self, mock_request):
        mock_request.return_value = _response(self.RESPONSE)

        Traces.rescore(project_id="p-1", test_run_id="run-1", dry_run=True)

        assert mock_request.call_args.kwargs["json"]["test_run_id"] == "run-1"

    @patch("requests.request")
    def test_a_judge_model(self, mock_request):
        mock_request.return_value = _response(self.RESPONSE)

        Traces.rescore(project_id="p-1", since="2026-11-01", evaluation_model_id="model-1")

        assert mock_request.call_args.kwargs["json"]["evaluation_model_id"] == "model-1"
