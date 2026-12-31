"""Read a source project into one JSON document. The only step that touches the source."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from rhesis.sdk.cli.migrate.api import Api, HttpError

FORMAT_VERSION = 1


def take_snapshot(src: Api, log: Callable[[str], None] = print) -> dict:
    pf = src.project_filter()
    project = src.get(f"/projects/{src.project_id}")
    log(f"Snapshot of '{project['name']}' from {src.base}")

    endpoints = [src.get(f"/endpoints/{e['id']}") for e in src.get_all("/endpoints/", **pf)]
    requirements = src.get_all("/requirements/", **pf)
    metrics = [src.get(f"/metrics/{m['id']}") for m in src.get_all("/metrics/", **pf)]
    tests = src.get_all("/tests/", **pf)
    # The prompt nested in a test has no language_code, so prompts are listed on their own.
    prompts = {p["id"]: p for p in src.get_all("/prompts/", **pf)}
    test_sets = src.get_all("/test_sets/", **pf)
    known_tests = {t["id"] for t in tests}
    for ts in test_sets:
        members = src.get_all(f"/test_sets/{ts['id']}/tests")
        ts["_test_ids"] = [t["id"] for t in members]
        ts["_metrics"] = src.get(f"/test_sets/{ts['id']}/metrics")
        # A set can hold tests with no project; they aren't in the project list but must move.
        for t in members:
            if t["id"] not in known_tests:
                tests.append(t)
                known_tests.add(t["id"])

    _add_referenced_requirements(src, tests, requirements, log)
    sources = _sources(src, requirements, log)
    base = f"/projects/{src.project_id}"
    parameter_schema = _optional(lambda: src.get(f"{base}/parameters/schema"))
    experiments = _experiments(src, log)
    environments = _optional(lambda: src.get(f"{base}/parameters/environments"))
    metrics += _referenced_project_metrics(src, requirements, test_sets, metrics)
    org_metrics = _referenced_org_metrics(src, requirements, test_sets)
    tests, test_sets, metrics, files = _leave_out_files(tests, test_sets, metrics, requirements)
    for t in tests:
        pid = t.get("prompt_id")
        t["_prompt"] = prompts.get(pid) or (src.get(f"/prompts/{pid}") if pid else None)

    return {
        "format_version": FORMAT_VERSION,
        "meta": {
            "taken_at": datetime.now(timezone.utc).isoformat(),
            "src_url": src.base,
            "src_project_id": src.project_id,
            "src_api_version": src.get("/openapi.json")["info"].get("version"),
        },
        "project": project,
        "endpoints": endpoints,
        "requirements": requirements,
        "metrics": metrics,
        "org_metrics": org_metrics,
        "sources": sources,
        "parameter_schema": parameter_schema,
        "experiments": experiments,
        "environments": environments,
        "tests": tests,
        "test_sets": test_sets,
        "file_test_sets": files,
    }


def _leave_out_files(
    tests: list[dict], test_sets: list[dict], metrics: list[dict], requirements: list[dict]
) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    """The tests, test sets and metrics to copy, and the test sets kept in a file. A sync makes
    those from the file: a copy would be a second one. A file's test or metric that something
    else uses too is copied for that."""
    in_files = {m["id"] for m in metrics if m.get("kept_in_file")}
    for r in requirements:
        # The sync links these; a copy would stay beside them for good.
        given = in_files.intersection(r.get("file_metric_ids") or [])
        r["metrics"] = [m for m in r.get("metrics") or [] if m["id"] not in given]
    files = [ts for ts in test_sets if ts.get("kept_in_file")]
    copied = [ts for ts in test_sets if not ts.get("kept_in_file")]
    used = {tid for ts in copied for tid in ts["_test_ids"]}
    used |= {m["id"] for m in _linked_metrics(requirements, copied)}

    def goes(row: dict) -> bool:
        return not row.get("kept_in_file") or row["id"] in used

    return (
        [t for t in tests if goes(t)],
        copied,
        [m for m in metrics if goes(m)],
        [{"name": ts["name"], **ts["kept_in_file"]} for ts in files],
    )


def _add_referenced_requirements(
    src: Api, tests: list[dict], requirements: list[dict], log: Callable[[str], None]
) -> None:
    """Tests can point at requirements outside the project list; they must exist on the target."""
    known = {r["id"]: r for r in requirements}
    for t in tests:
        rid = t.get("requirement_id")
        if rid in known and not t.get("requirement"):
            # Keep the embedded copy consistent; the test fingerprint reads its name.
            t["requirement"] = {"id": rid, "name": known[rid]["name"]}
        if not rid or rid in known:
            continue
        try:
            fetched = src.get(f"/requirements/{rid}")
            requirements.append(fetched)
            known[rid] = fetched
        except HttpError as e:
            if e.status != 410:
                raise
            # Soft-deleted on the source but still used: rebuild it from the copy in the test,
            # or from the name the 410 response carries when the test no longer embeds it.
            nested = t.get("requirement") or {
                "id": rid,
                "name": (e.body or {}).get("item_name") or f"Deleted requirement {rid}",
            }
            nested = {**nested, "_deleted_on_source": True}
            requirements.append(nested)
            known[rid] = nested
            t["requirement"] = {"id": rid, "name": nested["name"]}
            log(
                f"  note: requirement '{nested['name']}' is deleted on the source but still "
                "used by tests; it will be created on the target"
            )


def _sources(src: Api, requirements: list[dict], log: Callable[[str], None]) -> list[dict]:
    """The project's sources with their text, plus any source a requirement links from
    elsewhere."""
    ids = dict.fromkeys(x["id"] for x in src.get_all("/sources/", **src.project_filter()))
    for r in requirements:
        ids.update(dict.fromkeys(x["id"] for x in r.get("sources") or []))
    # The list route leaves out the text content and there is no bulk read, so one per source.
    if ids:
        log(f"  reading the text of {len(ids)} source(s)")
    return [src.get(f"/sources/{sid}/content") for sid in ids]


def _optional(fetch: Callable[[], Any]) -> Any:
    """A route newer instances have. None on an instance from before it."""
    try:
        return fetch()
    except HttpError as e:
        if e.status == 404:
            return None
        raise


def _experiments(src: Api, log: Callable[[str], None]) -> list[dict] | None:
    """Experiments with their full version history. Only the ones the key's user can see:
    shared ones, and that user's own private ones."""
    rows = _optional(
        lambda: src.get_all(f"/projects/{src.project_id}/experiments", until_empty=True)
    )
    if rows is None:
        return None
    if rows:
        log(f"  reading the version history of {len(rows)} experiment(s)")
    return [src.get(f"/experiments/{row['id']}") for row in rows]


def _linked_metrics(requirements: list[dict], test_sets: list[dict]) -> list[dict]:
    linked = [m for r in requirements for m in (r.get("metrics") or [])]
    return linked + [m for ts in test_sets for m in ts["_metrics"]]


def _referenced_project_metrics(
    src: Api, requirements: list[dict], test_sets: list[dict], metrics: list[dict]
) -> list[dict]:
    """Custom metrics from another project that are linked here."""
    known = {m["id"] for m in metrics}
    out: list[dict] = []
    for m in _linked_metrics(requirements, test_sets):
        if m["id"] not in known and m.get("project_id"):
            out.append(src.get(f"/metrics/{m['id']}"))
            known.add(m["id"])
    return out


def _referenced_org_metrics(
    src: Api, requirements: list[dict], test_sets: list[dict]
) -> list[dict]:
    """Linked metrics with no project: built-ins, or custom metrics made at org level. Kept in
    full, so the target can match a built-in or get a copy of a custom one."""
    out: dict[str, dict] = {}
    for m in _linked_metrics(requirements, test_sets):
        if not m.get("project_id") and m["id"] not in out:
            out[m["id"]] = src.get(f"/metrics/{m['id']}")
    return list(out.values())


def summary(snap: dict) -> str:
    in_sets = {tid for ts in snap["test_sets"] for tid in ts["_test_ids"]}
    return (
        f"endpoints={len(snap['endpoints'])} requirements={len(snap['requirements'])} "
        f"custom_metrics={len(snap['metrics'])} sources={len(snap.get('sources', []))} "
        f"experiments={len(snap.get('experiments') or [])} "
        f"tests={len(snap['tests'])} "
        f"(in sets: {len(in_sets)}) test_sets={len(snap['test_sets'])}"
    )
