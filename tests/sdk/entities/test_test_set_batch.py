"""Running several test sets, or every set carrying a tag, as one batch."""

import os
from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.test_run import TestRuns
from rhesis.sdk.entities.test_set import TestSet, TestSets

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


@pytest.fixture
def endpoint():
    return Endpoint(id="ep-1", name="GPT-4o", url="https://example.com")


@pytest.fixture
def sent():
    with patch("requests.request") as request:
        request.return_value = MagicMock(json=MagicMock(return_value={"batch_id": "b-1"}))
        yield request


def test_a_tag_starts_every_set_carrying_it(sent, endpoint):
    result = TestSets.execute_batch(endpoint, tag="nightly", tests_tagged=["smoke"])

    assert result == {"batch_id": "b-1"}
    assert sent.call_args.kwargs["url"].endswith("/test_runs/batches")
    body = sent.call_args.kwargs["json"]
    assert body["test_set_tag"] == "nightly"
    assert body["endpoint_id"] == "ep-1"
    assert body["run_settings"]["tests_tagged"] == ["smoke"]
    assert "test_set_ids" not in body


def test_sets_and_experiments_are_sent_by_id(sent, endpoint):
    experiment = MagicMock(id="exp-1", latest_version="v2")
    TestSets.execute_batch(
        endpoint,
        test_sets=[TestSet(id="ts-1", name="A"), "ts-2"],
        experiments=[experiment, {"experiment_id": "exp-2"}],
    )

    body = sent.call_args.kwargs["json"]
    assert body["test_set_ids"] == ["ts-1", "ts-2"]
    assert body["experiments"] == [
        {"experiment_id": "exp-1", "version": "v2"},
        {"experiment_id": "exp-2"},
    ]


def test_needs_exactly_one_target(endpoint):
    with pytest.raises(ValueError, match="not both"):
        TestSets.execute_batch(endpoint)
    with pytest.raises(ValueError, match="not both"):
        TestSets.execute_batch(endpoint, test_sets=["ts-1"], tag="nightly")


def test_reads_a_group(sent):
    TestRuns.get_batch("b-1")

    assert sent.call_args.kwargs["method"] == "GET"
    assert sent.call_args.kwargs["url"].endswith("/test_runs/batches/b-1")


def test_groups_are_listed_newest_first():
    rows = [
        {"batch_id": "b-2", "totals": {"passed": 9}},
        {"batch_id": "b-1", "totals": {"passed": 7}},
    ]
    with patch("requests.request") as request:
        request.return_value = MagicMock(json=MagicMock(return_value=rows))
        listed = TestRuns.list_batches(test_set_tag="nightly", schedule_id="sch-1", limit=5)

    assert [g["batch_id"] for g in listed] == ["b-2", "b-1"]
    assert request.call_args.kwargs["url"].endswith("/test_runs/batches")
    assert request.call_args.kwargs["params"] == {
        "limit": 5,
        "test_set_tag": "nightly",
        "schedule_id": "sch-1",
    }


def test_listing_groups_sends_only_the_filters_given():
    with patch("requests.request") as request:
        request.return_value = MagicMock(json=MagicMock(return_value=[]))
        assert TestRuns.list_batches() == []

    assert request.call_args.kwargs["params"] == {"limit": 20}
