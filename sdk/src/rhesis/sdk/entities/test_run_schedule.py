"""Schedules: run a test set later, once or over and over, without a run now.

A schedule names one test set, several (one schedule each), or a set tag. A tag
schedule looks the tag up at each run time and starts a batch with the sets
carrying it then, so a set tagged later joins without the schedule changing.
"""

from enum import Enum
from typing import Any, ClassVar, Dict, List, Optional, Union

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.endpoint import Endpoint
from rhesis.sdk.entities.test_set import TestSet

ENDPOINT = Endpoints.TEST_RUN_SCHEDULES


class ScheduleStatus(str, Enum):
    """Where a schedule stands."""

    SCHEDULED = "Scheduled"
    PAUSED = "Paused"
    FINISHED = "Finished"


class Notify(str, Enum):
    """When a schedule's runs are notified about."""

    PROBLEMS = "problems"
    ALWAYS = "always"
    NEVER = "never"


class TestRunSchedule(BaseEntity):
    __test__ = False
    endpoint: ClassVar[Endpoints] = ENDPOINT
    id: Optional[str] = None
    name: Optional[str] = None
    status: Optional[ScheduleStatus] = None
    #: Plain words, e.g. "Every weekday at 09:00". Say this, not the cron expression.
    repeats: Optional[str] = None
    next_run_at: Optional[str] = None
    timezone: Optional[str] = None
    #: Set when the schedule runs every set carrying a tag rather than one named set.
    test_set_tag: Optional[str] = None
    test_set: Optional[Dict[str, Any]] = None
    endpoint_ref: Optional[Dict[str, Any]] = None
    overdue: Optional[bool] = None
    paused_reason: Optional[str] = None


def _spec(
    *,
    name: Optional[str],
    cron: Optional[str],
    run_at: Optional[str],
    timezone: str,
    ends_at: Optional[str],
    max_runs: Optional[int],
    notify: Union[str, Notify],
) -> Dict[str, Any]:
    if (cron is None) == (run_at is None):
        raise ValueError("Pass 'cron' or 'run_at', not both")
    spec: Dict[str, Any] = {"timezone": timezone, "notify": Notify(notify).value}
    if name is not None:
        spec["name"] = name
    if cron is not None:
        spec["cron"] = cron
    if run_at is not None:
        spec["run_at"] = run_at
    if ends_at is not None:
        spec["ends_at"] = ends_at
    if max_runs is not None:
        spec["max_runs"] = max_runs
    return spec


def _action(schedule_id: str, action: str) -> Optional[Dict[str, Any]]:
    return APIClient().send_request(
        endpoint=ENDPOINT, method=Methods.POST, url_params=f"{schedule_id}/{action}"
    )


class TestRunSchedules(BaseCollection):
    endpoint = ENDPOINT
    entity_class = TestRunSchedule

    @classmethod
    @handle_http_errors
    def create(
        cls,
        endpoint: Endpoint,
        *,
        test_set: Optional[Union[TestSet, str]] = None,
        test_sets: Optional[List[Union[TestSet, str]]] = None,
        tag: Optional[str] = None,
        name: Optional[str] = None,
        cron: Optional[str] = None,
        run_at: Optional[str] = None,
        timezone: str = "UTC",
        ends_at: Optional[str] = None,
        max_runs: Optional[int] = None,
        notify: Union[str, Notify] = Notify.PROBLEMS,
        run_settings: Optional[Dict[str, Any]] = None,
    ) -> List[TestRunSchedule]:
        """Schedule a test set, several, or every set carrying a tag. Nothing runs now.

        Pass exactly one of ``test_set``, ``test_sets`` or ``tag``, and exactly one of
        ``cron`` (5 fields, read in ``timezone``) or ``run_at`` (ISO 8601 with offset).

        Args:
            endpoint: The endpoint each run calls.
            test_set: One ``TestSet`` or its id.
            test_sets: Several, which become one schedule each.
            tag: Run every set carrying this tag, looked up at each run time, as one
                batch of runs. One schedule, however many sets carry the tag.
            name: Left empty, a set's schedule is named after the set and a tag's
                after the tag.
            cron: Five fields, e.g. ``"0 9 * * 1-5"`` for weekdays at 09:00.
            run_at: A single moment, instead of ``cron``.
            timezone: IANA name the cron fields are read in, e.g. ``"Europe/Berlin"``.
            ends_at: Stop after this moment.
            max_runs: Stop after this many runs. A batch counts once.
            notify: ``"problems"`` (default), ``"always"`` or ``"never"``.
            run_settings: The options ``TestSet.execute`` takes, e.g.
                ``{"tests_tagged": ["smoke"], "tests_tagged_match": "all"}``.

        Returns:
            The schedules created: one per test set, or one for a tag.

        Example:
            >>> TestRunSchedules.create(
            ...     endpoint, tag="nightly", cron="0 2 * * *", timezone="Europe/Berlin"
            ... )
        """
        chosen = [x is not None for x in (test_set, test_sets, tag)]
        if sum(chosen) != 1:
            raise ValueError("Pass exactly one of 'test_set', 'test_sets' or 'tag'")

        body: Dict[str, Any] = {
            "endpoint_id": str(endpoint.id),
            "schedule": _spec(
                name=name,
                cron=cron,
                run_at=run_at,
                timezone=timezone,
                ends_at=ends_at,
                max_runs=max_runs,
                notify=notify,
            ),
        }
        if tag is not None:
            body["test_set_tag"] = tag
        elif test_sets is not None:
            body["test_set_ids"] = [str(getattr(t, "id", None) or t) for t in test_sets]
        else:
            body["test_set_id"] = str(getattr(test_set, "id", None) or test_set)
        if run_settings:
            body["run_settings"] = run_settings

        response = APIClient().send_request(endpoint=ENDPOINT, method=Methods.POST, data=body)
        return [TestRunSchedule.model_validate(item) for item in response or []]

    @classmethod
    @handle_http_errors
    def update(
        cls,
        schedule_id: str,
        *,
        name: Optional[str] = None,
        cron: Optional[str] = None,
        run_at: Optional[str] = None,
        timezone: Optional[str] = None,
        ends_at: Optional[str] = None,
        max_runs: Optional[int] = None,
        notify: Optional[Union[str, Notify]] = None,
        endpoint: Optional[Union[Endpoint, str]] = None,
        run_settings: Optional[Dict[str, Any]] = None,
    ) -> TestRunSchedule:
        """Change a schedule from now on. Only the fields passed change.

        Runs that already happened keep the settings they ran with. A schedule
        cannot move to another test set; make a new one instead. Giving a
        run-once schedule that has finished a new future ``run_at`` sets it
        going again.

        Args:
            schedule_id: The schedule to change.
            name: What the schedule is called.
            cron: Five fields, read in the schedule's timezone.
            run_at: A single moment, ISO 8601 with offset, instead of ``cron``.
            timezone: IANA name the cron fields are read in.
            ends_at: Stop after this moment.
            max_runs: Stop after this many runs. A batch counts once.
            notify: ``"problems"``, ``"always"`` or ``"never"``.
            endpoint: The endpoint each run calls, as an ``Endpoint`` or its id.
            run_settings: The options ``TestSet.execute`` takes.

        Returns:
            The schedule as it now stands.

        Raises:
            ValueError: If nothing was passed to change.
            RhesisAPIError: If the API request fails.
        """
        body: Dict[str, Any] = {}
        for key, value in (
            ("name", name),
            ("cron", cron),
            ("run_at", run_at),
            ("timezone", timezone),
            ("ends_at", ends_at),
            ("max_runs", max_runs),
        ):
            if value is not None:
                body[key] = value
        if notify is not None:
            body["notify"] = Notify(notify).value
        if endpoint is not None:
            body["endpoint_id"] = str(getattr(endpoint, "id", None) or endpoint)
        if run_settings is not None:
            body["run_settings"] = run_settings
        if not body:
            raise ValueError("Pass at least one field to change")

        response = APIClient().send_request(
            endpoint=ENDPOINT, method=Methods.PATCH, url_params=schedule_id, data=body
        )
        return TestRunSchedule.model_validate(response)

    @classmethod
    @handle_http_errors
    def delete(cls, schedule_id: str) -> Optional[Dict[str, Any]]:
        """Stop and remove a schedule. Its past runs are kept."""
        return APIClient().send_request(
            endpoint=ENDPOINT, method=Methods.DELETE, url_params=schedule_id
        )

    @classmethod
    @handle_http_errors
    def pause(cls, schedule_id: str) -> Optional[Dict[str, Any]]:
        """Stop starting runs, keeping the schedule and its history."""
        return _action(schedule_id, "pause")

    @classmethod
    @handle_http_errors
    def resume(cls, schedule_id: str) -> Optional[Dict[str, Any]]:
        """Start again from the next run time. Past run times are not caught up."""
        return _action(schedule_id, "resume")

    @classmethod
    @handle_http_errors
    def run_now(cls, schedule_id: str) -> Optional[Dict[str, Any]]:
        """Run what the schedule would run, now, without moving its next run time."""
        return _action(schedule_id, "run_now")

    @classmethod
    @handle_http_errors
    def skip_next(cls, schedule_id: str) -> Optional[Dict[str, Any]]:
        """Pass over the next run time only."""
        return _action(schedule_id, "skip_next")
