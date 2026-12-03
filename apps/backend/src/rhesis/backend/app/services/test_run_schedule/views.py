"""What the schedule API returns: list items, the detail page, the calendar window, previews."""

from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.test_run import empty_usage, get_usage_statistics_for_runs
from rhesis.backend.app.crud.test_run_schedule import (
    count_schedule_runs,
    count_schedule_starts,
    list_schedule_run_ids,
    list_schedules,
    recent_schedule_runs,
)
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_run_schedule import ScheduleStatus, TestRunSchedule
from rhesis.backend.app.schemas.test_run_schedule import (
    OccurrenceOut,
    OccurrencesOut,
    ScheduleSpecIn,
)
from rhesis.backend.app.services.run_config import RunConfigKey
from rhesis.backend.app.services.test_run_batch import list_batches
from rhesis.backend.app.services.test_run_schedule import timing
from rhesis.backend.app.services.test_run_schedule.service import (
    schedule_of,
    timing_of,
)

# The calendar asks for at most six weeks at a time.
MAX_WINDOW = timedelta(days=42)
UPCOMING_COUNT = 5
# Hourly schedules go in a strip above the calendar instead of on every day.
HOURLY = timedelta(hours=1)
# "Expected per month" needs a few runs before it means anything.
MIN_RUNS_FOR_ESTIMATE = 3


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _named(obj, **extra) -> dict | None:
    return {"id": obj.id, "name": getattr(obj, "name", None), **extra} if obj else None


def _owner(config: TestRunSchedule) -> dict | None:
    user = config.user
    if user is None:
        return None
    return {"id": user.id, "name": user.display_name}


def _run_stats(db: Session, runs: list[TestRun], organization_id: str) -> dict[str, dict]:
    from rhesis.backend.jobs.execution.result_processor import get_test_statistics_for_runs

    return get_test_statistics_for_runs(db, [r.id for r in runs], organization_id=organization_id)


def _run_summary(run: TestRun, stats: dict | None, usage: dict | None) -> dict[str, Any]:
    attributes = run.attributes or {}
    started = timing.parse_instant(attributes.get("started_at"))
    completed = timing.parse_instant(attributes.get("completed_at"))
    total = (stats or {}).get("total") or 0
    return {
        "id": run.id,
        "name": run.name,
        "status": run.status.name if run.status else None,
        "pass_rate": (stats["passed"] / total) if total else None,
        "started_at": started or run.created_at,
        "duration_s": (completed - started).total_seconds() if started and completed else None,
        "total_cost_usd": (usage or {}).get("total_cost_usd"),
        "trigger": attributes.get("trigger", "manual"),
        "scheduled_for": timing.parse_instant(attributes.get("scheduled_for")),
    }


def _batch_summary(batch: dict) -> dict[str, Any]:
    """A batch a set tag schedule started, shaped like a run."""
    totals = batch["totals"]
    # Of the results that reached a verdict, as everywhere else the app shows a rate.
    judged = totals["passed"] + totals["failed"]
    return {
        "id": batch["batch_id"],
        "batch_id": batch["batch_id"],
        "run_count": batch["run_count"],
        "name": batch.get("test_set_tag"),
        "status": batch["status"],
        "pass_rate": (totals["passed"] / judged) if judged else None,
        "started_at": batch["created_at"],
        "duration_s": None,
        "total_cost_usd": totals["total_cost_usd"],
        "trigger": batch.get("trigger") or "manual",
        "scheduled_for": timing.parse_instant(batch.get("scheduled_for")),
    }


def _recent_batches(db: Session, config: TestRunSchedule, organization_id: str, limit, offset):
    batches = list_batches(db, organization_id, schedule_id=config.id, limit=limit, offset=offset)
    return [_batch_summary(batch) for batch in batches]


def schedule_item(
    config: TestRunSchedule, last_run: dict | None = None, now: datetime | None = None
) -> dict[str, Any]:
    """A schedule as a list row. ``overdue`` is worked out here, never stored."""
    schedule = schedule_of(config)
    next_run_at = timing.parse_instant(schedule.get("next_run_at"))
    status = config.status
    endpoint = config.endpoint
    return {
        "id": config.id,
        "name": schedule.get("name") or "",
        "status": status,
        "overdue": status == ScheduleStatus.SCHEDULED
        and timing.is_overdue(next_run_at, now or _now()),
        "repeats": timing.describe_schedule(timing_of(schedule)),
        "cron": schedule.get("cron"),
        "run_at": schedule.get("run_at"),
        "timezone": schedule.get("timezone") or "UTC",
        "next_run_at": next_run_at,
        "ends_at": schedule.get("ends_at"),
        "max_runs": schedule.get("max_runs"),
        "notify": schedule.get("notify") or "problems",
        "paused_reason": schedule.get("paused_reason"),
        "last_skip": schedule.get("last_skip"),
        "test_set": _named(config.test_set),
        "test_set_tag": config.test_set_tag,
        "endpoint": _named(endpoint, connection_type=getattr(endpoint, "connection_type", None)),
        "owner": _owner(config),
        "user_id": config.user_id,
        "created_at": config.created_at,
        "last_run": last_run,
    }


def list_items(
    db: Session, organization_id: str, *, test_set_id=None, status_names=None
) -> list[dict[str, Any]]:
    from rhesis.backend.app.services.test_run_batch import latest_batch_by_schedule

    configs = list_schedules(db, test_set_id=test_set_id, statuses=status_names)
    singles = [c for c in configs if not c.test_set_tag]
    last_runs = {c.id: (recent_schedule_runs(db, c.id, limit=1) or [None])[0] for c in singles}
    runs = [r for r in last_runs.values() if r is not None]
    stats = _run_stats(db, runs, organization_id) if runs else {}
    # Both halves of the page are read in one go: the single sets' last runs above, the
    # tag schedules' newest batches here, rather than a batch pipeline per schedule.
    batches = latest_batch_by_schedule(
        db, organization_id, [c.id for c in configs if c.test_set_tag]
    )
    items = []
    for config in configs:
        if config.test_set_tag:
            batch = batches.get(str(config.id))
            summary = _batch_summary(batch) if batch else None
        else:
            run = last_runs[config.id]
            summary = _run_summary(run, stats.get(str(run.id)), None) if run else None
        items.append(schedule_item(config, summary))
    return items


def _usage(db: Session, config: TestRunSchedule, organization_id: str) -> dict[str, Any]:
    """Totals over every run of the schedule, Run now included."""
    run_ids = list_schedule_run_ids(db, config.id)
    if not run_ids:
        return {"run_count": 0}
    per_run = get_usage_statistics_for_runs(db, run_ids, organization_id=organization_id)
    totals = empty_usage()
    for usage in per_run.values():
        for field in ("total_tokens", "total_input_tokens", "total_output_tokens"):
            totals[field] += usage.get(field) or 0
        totals["total_cost_usd"] += float(usage.get("total_cost_usd") or 0)
    oldest = recent_schedule_runs(db, config.id, limit=1, offset=len(run_ids) - 1)
    first_run_at = oldest[0].created_at if oldest else None
    # A set tag schedule starts a batch per run time; its cost is per batch.
    count = count_schedule_starts(db, config.id)
    return {
        "run_count": count,
        "first_run_at": first_run_at,
        "total_cost_usd": totals["total_cost_usd"],
        "total_tokens": totals["total_tokens"],
        "input_tokens": totals["total_input_tokens"],
        "output_tokens": totals["total_output_tokens"],
        "avg_cost_usd": totals["total_cost_usd"] / count,
        "expected_month_usd": _expected_month(config, totals["total_cost_usd"] / count),
    }


def _expected_month(config: TestRunSchedule, avg_cost: float) -> float | None:
    """Average cost per run times the runs planned in the next 30 days."""
    schedule = schedule_of(config)
    if config.status != ScheduleStatus.SCHEDULED:
        return None
    now = _now()
    planned = timing.occurrences(
        timing_of(schedule), now, now + timedelta(days=30), schedule.get("exceptions") or []
    )
    return round(avg_cost * len(planned), 2)


def _run_settings(config: TestRunSchedule) -> dict[str, Any]:
    run_config = config.run_config or {}
    return {
        key.value: run_config.get(key.value)
        for key in (
            RunConfigKey.METRICS_SOURCE,
            RunConfigKey.EXECUTION_MODEL_ID,
            RunConfigKey.EVALUATION_MODEL_ID,
            RunConfigKey.EXECUTION_MODE,
        )
    } | {
        RunConfigKey.METRICS.value: run_config.get(RunConfigKey.METRICS.value) or [],
        RunConfigKey.TESTS_TAGGED.value: run_config.get(RunConfigKey.TESTS_TAGGED.value) or [],
        RunConfigKey.TESTS_TAGGED_MATCH.value: run_config.get(RunConfigKey.TESTS_TAGGED_MATCH.value)
        or "any",
    }


def detail(
    db: Session, config: TestRunSchedule, organization_id: str, runs_limit=10, runs_offset=0
) -> dict[str, Any]:
    """Everything the schedule page shows."""
    if config.test_set_tag:
        summaries = _recent_batches(db, config, organization_id, runs_limit, runs_offset)
    else:
        runs = recent_schedule_runs(db, config.id, limit=runs_limit, offset=runs_offset)
        stats = _run_stats(db, runs, organization_id) if runs else {}
        usage = (
            get_usage_statistics_for_runs(db, [r.id for r in runs], organization_id=organization_id)
            if runs
            else {}
        )
        summaries = [_run_summary(r, stats.get(str(r.id)), usage.get(str(r.id))) for r in runs]
    totals = _usage(db, config, organization_id)
    if totals["run_count"] < MIN_RUNS_FOR_ESTIMATE:
        totals["expected_month_usd"] = None
    return schedule_item(config, summaries[0] if runs_offset == 0 and summaries else None) | {
        "upcoming": [o.at for o in upcoming(db, config, UPCOMING_COUNT)],
        "recent_runs": summaries,
        "usage": totals,
        "run_settings": _run_settings(config),
    }


def upcoming(db: Session, config: TestRunSchedule, count: int) -> list[timing.Occurrence]:
    if config.status != ScheduleStatus.SCHEDULED:
        return []
    schedule = schedule_of(config)
    limit = count
    if schedule.get("max_runs") is not None:
        limit = min(count, max(schedule["max_runs"] - count_schedule_runs(db, config.id), 0))
    now = _now()
    return timing.occurrences(
        timing_of(schedule),
        now,
        now + timedelta(days=400),
        schedule.get("exceptions") or [],
        limit=limit,
    )


def occurrence_window(db: Session, start: datetime, end: datetime) -> dict[str, Any]:
    """Runs of every active schedule in ``[start, end)``, for the calendar."""
    if end <= start or end - start > MAX_WINDOW:
        raise ValueError("Ask for a window of up to 42 days.")
    items, hourly = [], []
    for config in list_schedules(db, statuses=[ScheduleStatus.SCHEDULED]):
        schedule = schedule_of(config)
        schedule_timing = timing_of(schedule)
        if schedule_timing.cron and timing.min_gap(schedule_timing, sample=24) <= HOURLY:
            hourly.append({"id": config.id, "name": schedule.get("name")})
            continue
        now = _now()
        window_start = max(start, now)
        exceptions = schedule.get("exceptions") or []
        if schedule.get("max_runs") is not None:
            # Counted from now, like upcoming(): only the runs left under the limit.
            left = max(schedule["max_runs"] - count_schedule_runs(db, config.id), 0)
            window = [
                o
                for o in timing.occurrences(schedule_timing, now, end, exceptions, limit=left)
                if o.at >= window_start
            ]
        else:
            window = timing.occurrences(schedule_timing, window_start, end, exceptions)
        for occurrence in window:
            items.append(
                OccurrenceOut(
                    schedule_id=config.id,
                    name=schedule.get("name") or "",
                    occurrence=occurrence.original,
                    at=occurrence.at,
                    changed=occurrence.changed,
                )
            )
    items.sort(key=lambda item: item.at)
    return OccurrencesOut(items=items, hourly=hourly).model_dump()


def preview(spec: ScheduleSpecIn, count: int = 3) -> dict[str, Any]:
    now = _now()
    schedule_timing = spec.to_timing()
    upcoming_runs = timing.occurrences(schedule_timing, now, now + timedelta(days=400), limit=count)
    if spec.max_runs is not None:
        upcoming_runs = upcoming_runs[: spec.max_runs]
    return {
        "repeats": timing.describe_schedule(schedule_timing),
        "next": [o.at for o in upcoming_runs],
    }
