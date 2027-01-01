from unittest.mock import patch

from rhesis.sdk.entities import TestResults, TestRun

RESULTS = [
    {"id": str(n), "test_run_id": "run-1", "execution": "ok", "verdict": "fail" if n else "pass"}
    for n in range(250)
]


def _page(self, endpoint, method, params):
    assert params["$filter"] == "test_run_id eq 'run-1'"
    return RESULTS[params["skip"] : params["skip"] + params["limit"]]


@patch("rhesis.sdk.entities.base_collection.APIClient.send_request", _page)
def test_a_run_returns_all_its_results():
    assert TestRun(id="run-1").get_test_results() == RESULTS


@patch("rhesis.sdk.entities.base_collection.APIClient.send_request", _page)
def test_a_result_tells_its_outcome():
    passed = [r for r in TestResults.all("test_run_id eq 'run-1'") if r.verdict == "pass"]
    assert [(r.id, r.execution) for r in passed] == [("0", "ok")]


def test_a_cancelled_run_can_be_read():
    assert TestRun(id="run-1", status={"name": "Cancelled"}).status == "Cancelled"
