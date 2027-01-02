"""Probe reads and effect spans (contract 8): the difference, its limits, and storing it."""

import asyncio
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from rhesis.backend.app.constants import ProbePhase, RunWarning
from rhesis.backend.app.crud.probe_read import failed_reads, link_probe_reads
from rhesis.backend.app.crud.telemetry import effect_totals
from rhesis.backend.app.models.probe_read import ProbeRead as ProbeReadRow
from rhesis.backend.app.models.test_result import TestResult
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.services.dev_run import effects as effects_module
from rhesis.backend.app.services.dev_run.effects import (
    MAX_CHANGE_SPANS,
    MAX_KEYS,
    MAX_VALUE_CHARS,
    PROBES_KEY,
    Change,
    ChangeKind,
    EffectReads,
    ProbeTarget,
    SpanPlace,
    diff,
    effect_spans,
    flatten,
    probe_target,
    start_effects,
    store_effects,
)
from rhesis.backend.app.services.dev_run.summary import _effects, _probe_warnings

NOW = datetime(2026, 12, 7, 12, 0, tzinfo=timezone.utc)
CONTEXT = {
    "test_run_id": str(uuid.uuid4()),
    "test_id": str(uuid.uuid4()),
    "test_configuration_id": str(uuid.uuid4()),
    "trial_index": 1,
}
PLACE = SpanPlace("a" * 32, "b" * 16, str(uuid.uuid4()), "local")


class TestDifference:
    def test_nested_objects_flatten_and_lists_stay_whole(self):
        state = {"orders/A17": {"refunds": 1, "items": [1, 2], "meta": {}}, "total": 3}
        assert flatten(state) == {
            "orders/A17.refunds": 1,
            "orders/A17.items": [1, 2],
            "orders/A17.meta": {},
            "total": 3,
        }

    def test_added_removed_and_changed_with_a_delta(self):
        before = flatten({"orders/A17": {"refunds": 0, "status": "paid"}, "gone": 1})
        after = flatten({"orders/A17": {"refunds": 2, "status": "refunded"}, "new": [1]})
        changes = {c.key: c for c in diff(before, after)}

        assert changes["orders/A17.refunds"].delta == 2
        assert changes["orders/A17.status"].kind == ChangeKind.CHANGED
        assert changes["orders/A17.status"].delta is None
        assert changes["gone"].kind == ChangeKind.REMOVED
        assert changes["new"].kind == ChangeKind.ADDED
        assert diff(before, before) == []

    def test_booleans_have_no_delta(self):
        assert Change("k", ChangeKind.CHANGED, False, True).delta is None

    def test_a_number_that_appears_or_goes_counts_from_or_to_zero(self):
        assert Change("k", ChangeKind.ADDED, after=2).delta == 2
        assert Change("k", ChangeKind.REMOVED, before=3).delta == -3
        assert Change("k", ChangeKind.ADDED, after=[1]).delta is None


class TestReads:
    def test_failed_and_timed_out_reads_name_the_error(self):
        timeout = effects_module._from_result(
            "refunds", ProbePhase.AFTER, NOW, {"error": "timeout"}
        )
        gone = effects_module._from_result(
            "refunds", ProbePhase.AFTER, NOW, {"error": "sdk_disconnected", "details": "no conn"}
        )
        raised = effects_module._from_result(
            "refunds", ProbePhase.AFTER, NOW, {"status": "error", "error": "KeyError: 'x'"}
        )
        assert timeout.error.startswith("TimeoutError") and timeout.state is None
        assert gone.error == "ConnectionError: no conn"
        assert raised.error == "KeyError: 'x'"

    def test_too_many_keys_is_a_failed_read(self):
        state = {f"k{i}": i for i in range(MAX_KEYS + 1)}
        read = effects_module._from_result(
            "big", ProbePhase.BEFORE, NOW, {"status": "success", "state": state}
        )
        assert read.state is None and "key limit" in read.error

    def test_the_context_names_the_trial_for_agents_on_0_24_too(self):
        context = EffectReads(target=None, context=CONTEXT).probe_context
        assert context["trial_index"] == context["repeat_index"] == 1

    def test_a_run_without_probes_reads_nothing(self):
        class Config:
            attributes = {}

        assert probe_target(Config(), "p", "local", "o", "u") is None
        Config.attributes = {PROBES_KEY: ["refunds"]}
        assert probe_target(Config(), "p", "local", "o", "u").probes == ["refunds"]
        assert asyncio.run(start_effects(None, CONTEXT)) is None


class TestSpans:
    def test_one_effect_span_with_a_child_per_change(self):
        changes = diff({"a": 0, "b": "x"}, {"a": 2, "b": "y" * (MAX_VALUE_CHARS + 50)})
        spans = effect_spans(PLACE, "refunds", changes, NOW, NOW + timedelta(seconds=1), CONTEXT)

        effect, *children = spans
        assert effect.span_name == "ai.effect" and effect.parent_span_id == PLACE.parent_span_id
        assert effect.attributes["ai.effect.changes"] == 2
        assert effect.attributes["ai.effect.changed"] == 2
        assert effect.attributes["ai.effect.truncated"] is False
        assert effect.attributes["rhesis.test.trial"] == 1
        assert effect.attributes["rhesis.test.configuration_id"] == CONTEXT["test_configuration_id"]
        assert [c.span_name for c in children] == ["ai.effect.change"] * 2
        assert {c.parent_span_id for c in children} == {effect.span_id}
        by_key = {c.attributes["ai.effect.key"]: c.attributes for c in children}
        assert by_key["a"]["ai.effect.delta"] == 2
        assert by_key["a"]["ai.effect.before"] == "0" and by_key["a"]["ai.effect.after"] == "2"
        assert len(by_key["b"]["ai.effect.after"]) == MAX_VALUE_CHARS
        assert by_key["b"]["ai.operation.type"] == "effect.change"

    def test_at_most_fifty_change_spans(self):
        changes = diff({}, {f"k{i:03}": i for i in range(MAX_CHANGE_SPANS + 7)})
        spans = effect_spans(PLACE, "refunds", changes, NOW, NOW, CONTEXT)

        assert len(spans) == 1 + MAX_CHANGE_SPANS
        assert spans[0].attributes["ai.effect.changes"] == MAX_CHANGE_SPANS + 7
        assert spans[0].attributes["ai.effect.truncated"] is True


def _read(name, phase, state=None, error=None):
    read = effects_module.ProbeRead(name, phase, NOW, state=state, error=error)
    return effects_module._checked(read)


@pytest.fixture
def stored(test_db, db_test_run, db_project, monkeypatch):
    """store_effects on the test's session, with the spans it would store captured."""
    from rhesis.backend.app import database
    from rhesis.backend.app.crud import telemetry
    from rhesis.backend.app.services.telemetry import ingest_pending, span_storage
    from tests.backend.fixtures.rls import scope_to_project

    db_test_run.project_id = db_project.id
    test_db.flush()
    scope_to_project(test_db, db_project.id)
    captured = []

    @contextmanager
    def same_session(*_args, **_kwargs):
        yield test_db

    monkeypatch.setattr(database, "get_db_with_tenant_variables", same_session)
    monkeypatch.setattr(span_storage, "store_spans", lambda db, spans, org: captured.extend(spans))
    monkeypatch.setattr(test_db, "commit", test_db.flush)
    monkeypatch.setattr(ingest_pending, "wait_until_stored", lambda *a, **k: True)
    monkeypatch.setattr(telemetry, "get_first_root_id", lambda db, trace_id, column: "c" * 16)
    target = ProbeTarget(
        ["refunds"],
        str(db_project.id),
        "local",
        str(db_test_run.organization_id),
        str(db_test_run.user_id),
    )
    context = {**CONTEXT, "test_run_id": str(db_test_run.id)}
    return captured, target, context


@pytest.mark.integration
class TestStoring:
    def test_reads_are_stored_and_the_difference_becomes_spans(self, test_db, stored):
        captured, target, context = stored
        effects = EffectReads(target, context, [_read("refunds", ProbePhase.BEFORE, {"a": 0})])

        store_effects(effects, [_read("refunds", ProbePhase.AFTER, {"a": 2})], "d" * 32)

        rows = test_db.query(ProbeReadRow).filter_by(test_run_id=context["test_run_id"]).all()
        assert sorted(r.phase for r in rows) == ["after", "before"]
        assert all(r.state_hash and r.trial_index == 1 for r in rows)
        assert [s.span_name for s in captured] == ["ai.effect", "ai.effect.change"]
        assert captured[0].trace_id == "d" * 32 and captured[0].parent_span_id == "c" * 16

    def test_a_failed_read_writes_no_span_and_warns(self, test_db, stored, db_test_run):
        captured, target, context = stored
        effects = EffectReads(
            target, context, [_read("refunds", ProbePhase.BEFORE, error="ConnectionError: gone")]
        )

        store_effects(effects, [_read("refunds", ProbePhase.AFTER, {"a": 1})], "d" * 32)

        assert captured == []
        assert failed_reads(test_db, db_test_run.id) == [
            {"probe": "refunds", "tests": 1, "error": "ConnectionError: gone"}
        ]
        [warning] = _probe_warnings(test_db, db_test_run)
        assert warning["code"] == RunWarning.PROBE_FAILED.value
        assert warning["probe"] == "refunds" and warning["count"] == 1
        assert "ctx.tag" in warning["fix"]

    def test_reads_are_linked_to_their_result(self, test_db, stored, db_test_run, db_test):
        captured, target, context = stored
        context = {**context, "test_id": str(db_test.id)}
        effects = EffectReads(target, context, [_read("refunds", ProbePhase.BEFORE, {"a": 0})])
        store_effects(effects, [_read("refunds", ProbePhase.AFTER, {"a": 0})], None)
        result = TestResult(
            test_run_id=db_test_run.id,
            test_id=db_test.id,
            trial_index=1,
            organization_id=db_test_run.organization_id,
        )
        test_db.add(result)
        test_db.flush()

        link_probe_reads(test_db, db_test_run.id)
        test_db.expire_all()

        rows = test_db.query(ProbeReadRow).filter_by(test_run_id=db_test_run.id).all()
        assert {r.test_result_id for r in rows} == {result.id}
        # No change still gets an effect span, in a trace of its own when the test had none.
        assert captured[0].attributes["ai.effect.changes"] == 0
        assert captured[0].parent_span_id is None


@pytest.mark.integration
def test_summary_counts_tests_and_changes_per_probe(test_db, db_test_run, db_project):
    def span(changes, probe="refunds"):
        return Trace(
            trace_id=uuid.uuid4().hex,
            span_id=uuid.uuid4().hex[:16],
            project_id=db_project.id,
            organization_id=db_test_run.organization_id,
            environment="local",
            test_run_id=db_test_run.id,
            span_name="ai.effect",
            span_kind="INTERNAL",
            span_type="effect",
            start_time=NOW,
            end_time=NOW,
            duration_ms=0.0,
            status_code="OK",
            attributes={"ai.effect.probe": probe, "ai.effect.changes": changes},
        )

    test_db.add_all([span(2), span(0), span(3), span(1, probe="emails")])
    test_db.flush()

    assert effect_totals(test_db, db_test_run.id) == [("emails", 1, 1), ("refunds", 2, 5)]
    assert _effects(test_db, db_test_run) == [
        {"probe": "emails", "tests_changed": 1, "keys_changed": 1},
        {"probe": "refunds", "tests_changed": 2, "keys_changed": 5},
    ]
