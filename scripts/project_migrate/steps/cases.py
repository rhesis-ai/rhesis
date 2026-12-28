"""Tests, created one at a time.

The bulk routes don't fit: /tests/bulk returns no ids, and both bulk routes would duplicate a
test that sits in several sets.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from project_migrate.compare import changed_fields, name_of, spec_of, test_fingerprint
from project_migrate.engine import Migration
from project_migrate.steps.config import topic_of

PROGRESS_EVERY = 25


@dataclass
class TargetTests:
    """The target project's tests, indexed every way a source test can be matched."""

    by_id: dict[str, dict] = field(default_factory=dict)
    by_fingerprint: dict[str, list[dict]] = field(default_factory=dict)
    claimed: set[str] = field(default_factory=set)

    @classmethod
    def load(cls, m: Migration) -> TargetTests:
        idx = cls()
        for t in m.dst.get_all("/tests/", **m.dst.project_filter()):
            idx.by_id[t["id"]] = t
            idx.by_fingerprint.setdefault(test_fingerprint(t, None), []).append(t)
        idx.claimed = {
            e["target_id"] for e in m.state.entries("test:").values() if e.get("target_id")
        }
        return idx

    def match(self, m: Migration, src: dict, entry: dict) -> dict | None:
        target = self.by_id.get(entry.get("target_id", ""))
        if not target:
            # Identical source tests pair one-to-one with identical target tests.
            fp = source_fingerprint(m, src)
            free = [x for x in self.by_fingerprint.get(fp, []) if x["id"] not in self.claimed]
            target = free[0] if free else None
        if target:
            self.claimed.add(target["id"])
        return target


def source_fingerprint(m: Migration, src: dict) -> str:
    return test_fingerprint(src, src.get("_prompt"), topic=name_of(topic_of(m, src)))


def spec_payload(src: dict) -> dict:
    """The test's shape. Files aren't copied, so a message's file ids would point at nothing."""
    spec = spec_of(src, src.get("_prompt"))
    metrics = [_without_model(metric) for metric in src.get("metrics") or []]
    return {**spec, "metrics": metrics or None}


def _without_model(metric: dict) -> dict:
    # Model ids are per instance; like project metrics, the target's default model judges.
    parameters = metric.get("parameters") or {}
    if "model_id" not in parameters:
        return metric
    kept = {k: v for k, v in parameters.items() if k != "model_id"}
    return {**metric, "parameters": kept or None}


def _language(src: dict) -> str | None:
    # An older source keeps the language on the test's prompt.
    return src.get("language_code") or (src.get("_prompt") or {}).get("language_code")


def _attached(m: Migration, src: dict) -> list[str] | None:
    """The project metrics attached to the test, as the target's ids."""
    if src.get("attached_metric_ids") is None:
        return None
    metrics = {x["id"]: x for x in [*m.snap["metrics"], *m.snap.get("org_metrics", [])]}
    return [m.metric_target(metrics[mid]) for mid in src["attached_metric_ids"]]


def test_payload(m: Migration, src: dict) -> dict:
    payload = {
        "topic_id": m.mapped("topic", (topic_of(m, src) or {}).get("id")),
        "requirement_id": m.mapped("requirement", src.get("requirement_id")),
        "test_metadata": src.get("test_metadata"),
        "test_parameters": src.get("test_parameters"),
        # An older source marks a garak test in its metadata only.
        "origin": src.get("origin")
        or ("probe" if (src.get("test_metadata") or {}).get("source") == "garak" else None),
        "language_code": _language(src),
        "attached_metric_ids": _attached(m, src),
        **spec_payload(src),
    }
    return {k: v for k, v in payload.items() if v is not None}


def tests(m: Migration) -> None:
    src_tests = m.snap["tests"] if m.limit is None else m.snap["tests"][: m.limit]
    targets = TargetTests.load(m)
    files = 0
    for i, src in enumerate(src_tests, 1):
        key = f"test:{src['id']}"
        entry = m.state.get(key) or {}
        payload = test_payload(m, src)
        if not payload["messages"] and payload.get("simulation") is None:
            # An older source's multi-turn test without a goal: nothing it could run.
            m.report.add("test", "skipped")
            m.tests_skipped.add(src["id"])
            continue
        files += sum(len(t.get("files") or []) for t in src.get("messages") or [])
        target = targets.match(m, src, entry)
        if target:
            _update(m, src, target, payload)
            m.state.put(key, status="done", target_id=target["id"])
            m.remember("test", src["id"], target["id"])
        else:
            new_id = _create(m, src, payload, targets)
            targets.claimed.add(new_id)
            m.remember("test", src["id"], new_id)
        if i % PROGRESS_EVERY == 0:
            m.log(f"  tests: {i}/{len(src_tests)}")
    if files:
        m.report.notes.append(
            f"{files} file(s) on test messages were not copied; attach them by hand"
        )
    if m.tests_skipped:
        m.report.notes.append(
            f"{len(m.tests_skipped)} test(s) with no prompt and no goal were not copied"
        )


def _update(m: Migration, src: dict, target: dict, payload: dict) -> None:
    diff = changed_fields(payload, target)
    if not diff:
        m.report.add("test", "unchanged")
        return
    m.report.add("test", "update")
    m.log(f"  update test {src['id']}: {diff}")
    m.put(f"/tests/{target['id']}", {k: payload[k] for k in diff})


def _create(m: Migration, src: dict, payload: dict, targets: TargetTests) -> str:
    m.report.add("test", "create")
    new_id = m.create(
        "test",
        "/tests/",
        {**payload, "project_id": m.dst.project_id},
        lambda: _recent_unclaimed_test(m, src, targets),
    )
    m.state.put(f"test:{src['id']}", status="done", target_id=new_id)
    return new_id


def _recent_unclaimed_test(m: Migration, src: dict, targets: TargetTests) -> dict | None:
    want = source_fingerprint(m, src)
    recent = m.dst.get(
        "/tests/", limit=20, sort_by="created_at", sort_order="desc", **m.dst.project_filter()
    )
    for t in recent:
        if t["id"] not in targets.claimed and test_fingerprint(t, None) == want:
            return t
    return None
