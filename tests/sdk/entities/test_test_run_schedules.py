"""Scheduling a test set, several, or every set carrying a tag, from the SDK."""

import os
from unittest.mock import MagicMock, patch

import pytest

from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.test_run_schedule import Notify, TestRunSchedules
from rhesis.sdk.entities.test_set import TestSet

os.environ["RHESIS_BASE_URL"] = "http://test:8000"


@pytest.fixture
def endpoint():
    return Endpoint(id="ep-1", name="GPT-4o", url="https://example.com")


@pytest.fixture
def sent():
    with patch("requests.request") as request:
        request.return_value = MagicMock(
            json=MagicMock(
                return_value=[
                    {
                        "id": "sch-1",
                        "name": "Sets tagged nightly",
                        "status": "Scheduled",
                        "repeats": "Every day at 02:00",
                        "test_set_tag": "nightly",
                    }
                ]
            )
        )
        yield request


def test_a_tag_becomes_one_schedule(sent, endpoint):
    created = TestRunSchedules.create(
        endpoint, tag="nightly", cron="0 2 * * *", timezone="Europe/Berlin"
    )

    assert [s.id for s in created] == ["sch-1"]
    assert created[0].test_set_tag == "nightly"
    assert created[0].repeats == "Every day at 02:00"
    assert sent.call_args.kwargs["url"].endswith("/test_run_schedules")
    body = sent.call_args.kwargs["json"]
    assert body["test_set_tag"] == "nightly"
    assert body["endpoint_id"] == "ep-1"
    assert body["schedule"]["cron"] == "0 2 * * *"
    assert body["schedule"]["timezone"] == "Europe/Berlin"
    # The default, so a caller who says nothing is told about problems only.
    assert body["schedule"]["notify"] == Notify.PROBLEMS.value
    assert "test_set_id" not in body and "test_set_ids" not in body


def test_sets_are_sent_by_id(sent, endpoint):
    TestRunSchedules.create(
        endpoint, test_sets=[TestSet(id="ts-1", name="A"), "ts-2"], cron="0 9 * * 1-5"
    )

    assert sent.call_args.kwargs["json"]["test_set_ids"] == ["ts-1", "ts-2"]


def test_one_set_and_run_settings_go_through(sent, endpoint):
    TestRunSchedules.create(
        endpoint,
        test_set=TestSet(id="ts-1", name="A"),
        run_at="2026-12-24T09:00:00+01:00",
        run_settings={"tests_tagged": ["smoke"], "tests_tagged_match": "all"},
    )

    body = sent.call_args.kwargs["json"]
    assert body["test_set_id"] == "ts-1"
    assert body["schedule"]["run_at"] == "2026-12-24T09:00:00+01:00"
    assert "cron" not in body["schedule"]
    assert body["run_settings"]["tests_tagged_match"] == "all"


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cron": "0 9 * * *"},  # no target
        {"tag": "nightly", "test_set": "ts-1", "cron": "0 9 * * *"},  # two targets
    ],
)
def test_exactly_one_target_is_required(endpoint, kwargs):
    with pytest.raises(ValueError, match="exactly one of"):
        TestRunSchedules.create(endpoint, **kwargs)


def test_a_time_is_required_and_only_one(endpoint):
    with pytest.raises(ValueError, match="'cron' or 'run_at'"):
        TestRunSchedules.create(endpoint, tag="nightly")
    with pytest.raises(ValueError, match="'cron' or 'run_at'"):
        TestRunSchedules.create(
            endpoint, tag="nightly", cron="0 9 * * *", run_at="2026-12-24T09:00:00+01:00"
        )


@pytest.mark.parametrize(
    "action, path",
    [("pause", "pause"), ("resume", "resume"), ("run_now", "run_now"), ("skip_next", "skip_next")],
)
def test_each_action_posts_to_its_own_path(sent, action, path):
    getattr(TestRunSchedules, action)("sch-1")

    assert sent.call_args.kwargs["url"].endswith(f"/test_run_schedules/sch-1/{path}")
    assert sent.call_args.kwargs["method"] == "POST"


def test_only_the_fields_passed_are_changed(endpoint):
    # One schedule comes back, not a list, so this one answers for itself.
    with patch("requests.request") as request:
        request.return_value = MagicMock(
            json=MagicMock(
                return_value={"id": "sch-1", "name": "Nightly", "repeats": "Every day at 03:00"}
            )
        )
        changed = TestRunSchedules.update(
            "sch-1", cron="0 3 * * *", notify=Notify.NEVER, endpoint=endpoint
        )

    assert changed.repeats == "Every day at 03:00"
    assert request.call_args.kwargs["method"] == "PATCH"
    assert request.call_args.kwargs["url"].endswith("/test_run_schedules/sch-1")
    body = request.call_args.kwargs["json"]
    assert body == {"cron": "0 3 * * *", "notify": "never", "endpoint_id": "ep-1"}


def test_an_update_that_changes_nothing_is_refused():
    with pytest.raises(ValueError, match="at least one field"):
        TestRunSchedules.update("sch-1")


def test_delete_goes_to_the_schedule(sent):
    TestRunSchedules.delete("sch-1")

    assert sent.call_args.kwargs["method"] == "DELETE"
    assert sent.call_args.kwargs["url"].endswith("/test_run_schedules/sch-1")
