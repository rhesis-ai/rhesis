"""Schedules for a set tag: each run time starts a group of runs, one per set carrying it."""

import contextlib
import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_configuration import (
    count_schedule_runs,
    list_schedules,
    set_schedule,
)
from rhesis.backend.app.database import bind_scope_to_session
from rhesis.backend.app.schemas.test_run_schedule import ScheduleSpecIn
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest
from rhesis.backend.app.services.test_run_batch import (
    GROUP_TAG_KEY,
    get_batch,
    latest_batch_by_schedule,
    list_batches,
    start_group_run,
)
from rhesis.backend.app.services.test_run_schedule import dispatch, outcomes, service, views
from rhesis.backend.app.services.test_run_schedule.errors import (
    ScheduleConflict,
    ScheduleValidationError,
)
from rhesis.backend.app.utils.crud_utils import get_or_create_status

_DISPATCH = "rhesis.backend.app.services.test_run_schedule.dispatch"
_BATCH_SCHEMAS = "rhesis.backend.app.schemas.test_run_batch"
_BATCH = "rhesis.backend.app.services.test_run_batch"


@pytest.fixture(autouse=True)
def sessions(test_db):
    """The dispatcher's own sessions become the test session, bound as it asks."""

    @contextlib.contextmanager
    def _session(organization_id="", user_id="", project_id=""):
        bind_scope_to_session(test_db, organization_id, user_id, project_id)
        yield test_db

    with patch(f"{_DISPATCH}.get_db_with_tenant_variables", _session):
        yield


@pytest.fixture
def launched():
    with (
        patch("rhesis.backend.jobs.execution.run.plan_run_for_user", return_value=None),
        patch("rhesis.backend.jobs.launch_job", return_value=MagicMock(id="task")) as launch,
    ):
        yield launch


@pytest.fixture
def tag(test_db, test_org_id, authenticated_user_id, make_test_set):
    """A fresh tag on two test sets."""
    name = f"nightly-{uuid.uuid4().hex[:6]}"
    created = models.Tag(name=name, organization_id=test_org_id, user_id=authenticated_user_id)
    test_db.add(created)
    test_db.flush()
    for set_name in ("Alpha checks", "Beta checks"):
        test_set = make_test_set(set_name)
        test_db.add(
            models.TaggedItem(
                tag_id=created.id,
                entity_id=test_set.id,
                entity_type="TestSet",
                organization_id=test_org_id,
                user_id=authenticated_user_id,
            )
        )
    test_db.commit()
    return created


@pytest.fixture
def make(test_db, authenticated_user, schedule_endpoint, schedule_project, tag):
    def _make(due_minutes_ago=1, **kwargs):
        config = service.create_group_schedule(
            test_db,
            authenticated_user,
            test_set_tag=kwargs.pop("test_set_tag", tag.name),
            endpoint_id=schedule_endpoint.id,
            spec=kwargs.pop("spec", ScheduleSpecIn(name="", cron="0 9 * * *")),
            **kwargs,
        )
        # A request fills this from its project; firing binds it to find the endpoint.
        config.project_id = schedule_project.id
        due = datetime.now(timezone.utc) - timedelta(minutes=due_minutes_ago)
        set_schedule(
            test_db,
            config,
            service.schedule_of(config) | {"next_run_at": due.isoformat()},
            service.SCHEDULED,
        )
        test_db.commit()
        return config

    return _make


def _fire(config):
    return dispatch.fire_due_schedule(
        config.id,
        str(config.organization_id),
        str(config.project_id) if config.project_id else None,
        datetime.now(timezone.utc),
    )


def _group_runs(test_db, config):
    test_db.expire_all()
    return (
        test_db.query(models.TestRun)
        .filter(models.TestRun.attributes["schedule_id"].astext == str(config.id))
        .all()
    )


def _set_status(test_db, run, name):
    run.status = get_or_create_status(
        test_db, name, "TestRun", organization_id=str(run.organization_id), commit=False
    )
    test_db.commit()


class TestCreate:
    def test_one_schedule_for_the_tag_with_no_test_set(self, make, tag):
        config = make()

        assert config.test_set_id is None
        assert service.schedule_of(config)["name"] == f"Sets tagged {tag.name}"
        item = views.schedule_item(config)
        assert item["test_set_tag"] == tag.name
        assert item["test_set"] is None

    def test_it_shows_on_the_pages_of_every_set_the_tag_carries(self, test_db, make, tag):
        """The schedule names no test set, so a set it runs would otherwise look
        unscheduled while the tag sweeps it up every run time."""
        config = make()
        carrying = (
            test_db.query(models.TestSet)
            .join(
                models.TaggedItem,
                (models.TaggedItem.entity_id == models.TestSet.id)
                & (models.TaggedItem.entity_type == "TestSet"),
            )
            .filter(models.TaggedItem.tag_id == tag.id)
            .all()
        )
        assert len(carrying) == 2

        for test_set in carrying:
            listed = list_schedules(test_db, test_set_id=test_set.id)
            assert [c.id for c in listed] == [config.id]

    def test_it_stays_off_the_pages_of_sets_without_the_tag(self, test_db, make, make_test_set):
        make()
        other = make_test_set("Unrelated checks")

        assert list_schedules(test_db, test_set_id=other.id) == []

    def test_a_tag_no_set_carries_is_refused(self, make):
        with pytest.raises(ScheduleValidationError, match="No test sets carry the tag"):
            make(test_set_tag="nobody-has-this")

    def test_a_tag_on_too_many_sets_is_refused(self, make):
        with patch(f"{_BATCH_SCHEMAS}.MAX_BATCH_RUNS", 1):
            with pytest.raises(ScheduleValidationError, match="at most 1"):
                make()

    def test_tests_tagged_must_match_in_every_set(self, make):
        settings = TestSetExecutionRequest(tests_tagged=["smoke"])
        with pytest.raises(ScheduleValidationError, match="carry the tags: smoke"):
            make(run_settings=settings)

    def test_a_tag_schedule_cannot_move_to_one_test_set(self, test_db, make, schedule_test_set):
        from rhesis.backend.app.schemas.test_run_schedule import ScheduleUpdate

        with pytest.raises(ScheduleValidationError, match="can't move to one test set"):
            service.update_schedule(
                test_db, make(), ScheduleUpdate(test_set_id=schedule_test_set.id)
            )


class TestFire:
    def test_each_run_time_starts_one_group(self, test_db, make, launched):
        config = make()

        assert _fire(config) == dispatch.FireResult.FIRED

        runs = _group_runs(test_db, config)
        assert len(runs) == 2
        assert len({run.attributes["batch_id"] for run in runs}) == 1
        assert {run.attributes["trigger"] for run in runs} == {"schedule"}
        assert count_schedule_runs(test_db, config.id) == 1

    def test_a_group_still_going_skips_the_next_run_time(self, test_db, make, launched):
        config = make()
        assert _fire(config) == dispatch.FireResult.FIRED
        set_schedule(
            test_db,
            config,
            service.schedule_of(config)
            | {"next_run_at": (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()},
            service.SCHEDULED,
        )
        test_db.commit()

        assert _fire(config) == dispatch.FireResult.OVERLAP

    def test_no_set_carrying_the_tag_pauses(self, test_db, make, tag, launched):
        config = make()
        test_db.query(models.TaggedItem).filter(models.TaggedItem.tag_id == tag.id).delete()
        test_db.commit()

        with patch(f"{_DISPATCH}.outcomes.notify_paused"):
            assert _fire(config) == dispatch.FireResult.PAUSED

        test_db.expire_all()
        config = service.load_schedule(test_db, config.id)
        assert service.schedule_of(config)["paused_reason"] == "no_tagged_sets"
        assert _group_runs(test_db, config) == []

    def test_a_tag_on_more_sets_than_a_group_can_start_pauses(self, test_db, make, launched):
        """The tag grew past the limit; it won't shrink by itself, so erring every run time
        would loop forever. Pause with a reason instead."""
        config = make()

        with (
            patch(f"{_BATCH_SCHEMAS}.MAX_BATCH_RUNS", 1),
            patch(f"{_DISPATCH}.outcomes.notify_paused"),
        ):
            assert _fire(config) == dispatch.FireResult.PAUSED

        test_db.expire_all()
        config = service.load_schedule(test_db, config.id)
        assert service.schedule_of(config)["paused_reason"] == "too_many_sets"
        assert _group_runs(test_db, config) == []

    def test_a_schedule_with_no_tag_is_refused(self, test_db, make, authenticated_user):
        config = make()
        config.attributes = {k: v for k, v in config.attributes.items() if k != GROUP_TAG_KEY}
        test_db.commit()

        with pytest.raises(ValueError, match="no set tag"):
            start_group_run(test_db, config, authenticated_user, trigger="schedule")


class TestRunNow:
    def test_starts_a_group_and_refuses_a_second_while_it_runs(
        self, test_db, make, authenticated_user, launched
    ):
        config = make()

        started = service.run_now(test_db, config, authenticated_user)

        assert started["batch_id"]
        assert {r.attributes["trigger"] for r in _group_runs(test_db, config)} == {"manual"}
        with pytest.raises(ScheduleConflict):
            service.run_now(test_db, config, authenticated_user)


class TestOutcome:
    def test_recorded_once_when_the_last_run_of_the_group_ends(self, test_db, make, launched):
        config = make()
        _fire(config)
        first, second = _group_runs(test_db, config)
        summary = {"tests_passed": 1, "total_tests": 1}

        _set_status(test_db, first, "Completed")
        assert outcomes.record_run_outcome(test_db, first, summary) is None

        _set_status(test_db, second, "Failed")
        outcome = outcomes.record_run_outcome(test_db, second, summary)
        assert outcome is not None
        assert outcome["schedule_problem"] is True
        test_db.expire_all()
        recorded = service.schedule_of(service.load_schedule(test_db, config.id))
        assert recorded["last_batch_id"] == first.attributes["batch_id"]
        # Partial, not Failed: one run of the group still completed.
        assert recorded["failure_streak"] == 0

        assert outcomes.record_run_outcome(test_db, second, summary) is None


class TestReadGroups:
    def test_the_group_page_and_the_schedule_list_its_runs(self, test_db, make, tag, launched):
        config = make()
        _fire(config)
        batch_id = _group_runs(test_db, config)[0].attributes["batch_id"]
        org = str(config.organization_id)

        batch = get_batch(test_db, batch_id, org)
        assert [run["test_set"]["name"] for run in batch["runs"]] == [
            "Alpha checks",
            "Beta checks",
        ]
        assert batch["test_set_tag"] == tag.name
        assert batch["status"] == "Queued"
        assert batch["schedule"]["id"] == config.id
        assert batch["trigger"] == "schedule"
        assert batch["totals"]["total_tests"] == 2
        assert batch["previous_batch_id"] is None

        assert [b["batch_id"] for b in list_batches(test_db, org, test_set_tag=tag.name)] == [
            batch_id
        ]
        detail = views.detail(test_db, config, org)
        assert [(r["batch_id"], r["run_count"]) for r in detail["recent_runs"]] == [(batch_id, 2)]

    def test_the_schedules_list_reads_every_group_in_one_pass(self, test_db, make, tag, launched):
        """Each tag schedule's newest group is picked in one query for the whole page,
        rather than running the group pipeline once per schedule."""
        first, second = make(), make()
        _fire(first)
        _fire(second)
        org = str(first.organization_id)

        with patch(f"{_BATCH}.latest_batch_by_schedule", wraps=latest_batch_by_schedule) as batched:
            items = views.list_items(test_db, org)

        assert batched.call_count == 1
        listed = {item["id"]: item for item in items}
        for config in (first, second):
            summary = listed[config.id]["last_run"]
            assert summary is not None
            assert summary["run_count"] == 2
            assert summary["name"] == tag.name

    def test_a_tag_schedule_that_never_ran_lists_without_a_group(self, test_db, make):
        config = make()

        items = views.list_items(test_db, str(config.organization_id))

        assert [item["last_run"] for item in items if item["id"] == config.id] == [None]

    def test_an_unknown_group_is_none(self, test_db, test_org_id):
        assert get_batch(test_db, str(uuid.uuid4()), test_org_id) is None
