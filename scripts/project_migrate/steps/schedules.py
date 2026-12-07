"""Test run schedules, matched by name within their test set.

A copy starts paused: endpoint secrets aren't copied, so it would run against an endpoint that
can't authenticate yet. Run settings are set on create only; models aren't copied, so a copy
uses the target's default models.
"""

from __future__ import annotations

from collections import Counter
from enum import Enum

from project_migrate.api import Abort, HttpError
from project_migrate.compare import changed_fields
from project_migrate.engine import Migration

KIND = "test run schedule"
PATH = "/test_run_schedules/"
SPEC_FIELDS = ("name", "cron", "run_at", "timezone", "ends_at", "max_runs", "notify")


class ScheduleStatus(str, Enum):
    SCHEDULED = "Scheduled"
    PAUSED = "Paused"
    FINISHED = "Finished"


def schedules(m: Migration) -> None:
    rows = m.snap.get("schedules")
    if not rows:
        return  # an older snapshot, a source without schedules, or none to copy
    if "ScheduleCreate" not in m.schema_names():
        m.report.notes.append("the target has no schedules API; schedules were skipped")
        return
    keys = Counter(((r.get("test_set") or {}).get("id"), r["name"]) for r in rows)
    dupes = sorted({name for (_, name), count in keys.items() if count > 1})
    if dupes:
        raise Abort(f"source has duplicate schedule names {dupes} in one test set")
    for src in rows:
        _sync(m, src)


def _skip_reason(src: dict, sid: str | None, eid: str | None) -> str | None:
    if src.get("status") == ScheduleStatus.FINISHED:
        return "it has finished"
    if not sid:
        return "its test set wasn't copied"
    if not eid:
        return "its endpoint wasn't copied"
    if (src.get("run_settings") or {}).get("tests_tagged"):
        return "it runs only tagged tests, and test tags aren't copied"
    return None


def _sync(m: Migration, src: dict) -> None:
    sid = m.mapped("test set", (src.get("test_set") or {}).get("id"))
    eid = m.mapped("endpoint", (src.get("endpoint") or {}).get("id"))
    reason = _skip_reason(src, sid, eid)
    if reason:
        m.report.add(KIND, "skipped")
        m.report.notes.append(f"schedule '{src['name']}' was not copied: {reason}")
        return
    key = f"schedule:{src['id']}"
    entry = m.state.get(key) or {}
    want = {**{k: src[k] for k in SPEC_FIELDS if src.get(k) is not None}, "endpoint_id": eid}
    target = _find(m, src, sid, entry)
    if target:
        _update(m, src, target, want)
        target_id = target["id"]
        # A run that died between the create and the pause pauses it now.
        pause = entry.get("status") == "pending"
    else:
        target_id = _create(m, src, sid, want, key)
        pause = target_id is not None
    if target_id is None:
        return
    if pause:
        _pause(m, target_id)
    m.state.put(key, status="done", target_id=target_id, name=src["name"])


def _target_rows(m: Migration, sid: str) -> list[dict]:
    return [] if m.is_placeholder(sid) else m.dst.get(PATH, test_set_id=sid)


def _find(m: Migration, src: dict, sid: str, entry: dict) -> dict | None:
    rows = _target_rows(m, sid)
    for row in rows:
        if row["id"] == entry.get("target_id"):
            return row
    named = [r for r in rows if r["name"] == src["name"]]
    if len(named) > 1:
        raise Abort(f"target has {len(named)} schedules named '{src['name']}'; resolve by hand")
    return named[0] if named else None


def _update(m: Migration, src: dict, target: dict, want: dict) -> None:
    have = {**target, "endpoint_id": (target.get("endpoint") or {}).get("id")}
    diff = changed_fields(want, have)
    if not diff:
        m.report.add(KIND, "unchanged")
        return
    m.log(f"  update schedule '{src['name']}': {diff}")
    try:
        m.send("PATCH", f"{PATH}{target['id']}", {k: want[k] for k in diff})
    except HttpError as e:
        if e.status != 422:
            raise
        _refused(m, src, e)
        return
    m.report.add(KIND, "update")


def _create(m: Migration, src: dict, sid: str, want: dict, key: str) -> str | None:
    run_settings = _run_settings(m, src)
    if run_settings is None:
        m.report.add(KIND, "skipped")
        m.report.notes.append(
            f"schedule '{src['name']}' was not copied: a metric it runs has no match on the target"
        )
        return None
    spec = {k: v for k, v in want.items() if k != "endpoint_id"}
    body = {
        "test_set_id": sid,
        "endpoint_id": want["endpoint_id"],
        "schedule": spec,
        "run_settings": run_settings,
    }
    m.log(f"  create schedule '{src['name']}'")
    m.state.put(key, status="pending", name=src["name"])

    def reconcile() -> dict | None:
        named = [r for r in _target_rows(m, sid) if r["name"] == src["name"]]
        return named[0] if named else None

    try:
        new_id = m.create(KIND, PATH, body, reconcile)
    except HttpError as e:
        if e.status != 422:
            raise
        _refused(m, src, e)
        return None
    m.report.add(KIND, "create")
    m.state.put(key, status="pending", target_id=new_id, name=src["name"])
    return new_id


def _pause(m: Migration, target_id: str) -> None:
    if m.is_placeholder(target_id):
        return

    def paused() -> bool:
        return m.dst.get(f"{PATH}{target_id}").get("status") == ScheduleStatus.PAUSED

    m.post_link(f"{PATH}{target_id}/pause", paused)


def _run_settings(m: Migration, src: dict) -> dict | None:
    """The source's run settings for the target, or None when a metric can't be matched."""
    settings = src.get("run_settings") or {}
    out: dict = {}
    if settings.get("execution_mode"):
        out["execution_options"] = {"execution_mode": settings["execution_mode"]}
    metrics = []
    for metric in settings.get("metrics") or []:
        mid = _metric_id(m, metric)
        if not mid:
            return None
        metrics.append({**metric, "id": mid})
    if metrics:
        out["metrics"] = metrics
    return out


def _metric_id(m: Migration, metric: dict) -> str | None:
    mapped = m.mapped("metric", metric["id"])
    if mapped:
        return mapped
    # A built-in the rest of the project doesn't link: match the target's copy by name.
    hits = [x for x in m.dst_metrics if not x.get("project_id") and x["name"] == metric["name"]]
    return hits[0]["id"] if len(hits) == 1 else None


def _refused(m: Migration, src: dict, e: HttpError) -> None:
    m.report.add(KIND, "refused")
    detail = (e.body or {}).get("detail") if isinstance(e.body, dict) else None
    m.report.notes.append(f"schedule '{src['name']}' was refused by the target: {detail}")
