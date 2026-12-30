"""A run's surface (system prompts, tools, model settings) read from its LLM spans."""

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from rhesis.backend.app.models.code_version import AgentSurface
from rhesis.backend.app.models.trace import Trace
from rhesis.backend.app.services.dev_run.compare import _surface
from rhesis.backend.app.services.dev_run.surface import (
    MAX_PROMPT_BYTES,
    OBSERVED_CALLS_ONLY,
    attach_surface,
    build_surface,
    surface_hashes,
    upsert_surface,
)


def _span(span_id, op=None, parent=None, events=None, **attributes):
    if op:
        attributes["ai.operation.type"] = op
    return SimpleNamespace(
        span_id=span_id, parent_span_id=parent, attributes=attributes, events=events or []
    )


def _system(text):
    return [
        {
            "name": "ai.prompt",
            "attributes": {"ai.prompt.role": "system", "ai.prompt.content": text},
        },
        {"name": "ai.prompt", "attributes": {"ai.prompt.role": "user", "ai.prompt.content": "hi"}},
    ]


def _sdk_spans():
    return [
        _span("a1", "agent.invoke", **{"ai.agent.name": "support"}),
        _span(
            "l1",
            "llm.invoke",
            parent="a1",
            events=_system("You are support."),
            **{"ai.model.name": "gpt-4o-mini", "ai.llm.temperature": 0.2},
        ),
        _span("a2", "agent.invoke", **{"ai.agent.name": "billing"}),
        _span(
            "l2",
            "llm.invoke",
            parent="a2",
            events=_system("You handle refunds."),
            **{"ai.model.name": "gpt-4o", "ai.llm.max_tokens": 500},
        ),
        _span(
            "t1",
            "tool.invoke",
            parent="a2",
            **{"ai.tool.name": "issue_refund", "ai.tool.description": "Refund an order"},
        ),
        _span("t2", "tool.invoke", parent="a2", **{"ai.tool.name": "issue_refund"}),
    ]


def test_prompt_per_agent_and_models():
    content = build_surface(_sdk_spans())
    assert content["prompts"] == [
        {"agent": "billing", "text": "You handle refunds."},
        {"agent": "support", "text": "You are support."},
    ]
    assert {m["name"] for m in content["models"]} == {"gpt-4o", "gpt-4o-mini"}
    assert {"name": "gpt-4o", "temperature": None, "max_tokens": 500} in content["models"]


def test_tools_from_calls_when_no_definitions():
    content = build_surface(_sdk_spans())
    assert content[OBSERVED_CALLS_ONLY] is True
    assert {"name": "issue_refund", "description": "Refund an order"} in content["tools"]


def test_span_order_does_not_change_the_surface():
    spans = _sdk_spans()
    assert surface_hashes(build_surface(spans)) == surface_hashes(build_surface(spans[::-1]))


def test_otlp_attributes():
    definitions = [
        {"type": "function", "name": "lookup", "description": "Find", "parameters": {"a": 1}},
        {"type": "function", "function": {"name": "refund", "parameters": {}}},
    ]
    span = _span(
        "l1",
        "llm.invoke",
        **{
            "gen_ai.agent.name": "assistant",
            "gen_ai.system_instructions": json.dumps([{"type": "text", "content": "Be kind."}]),
            "gen_ai.tool.definitions": json.dumps(definitions),
            "ai.model.name": "claude",
        },
    )
    content = build_surface([span])
    assert content["prompts"] == [{"agent": "assistant", "text": "Be kind."}]
    assert [t["name"] for t in content["tools"]] == ["lookup", "refund"]
    assert OBSERVED_CALLS_ONLY not in content


def test_prompt_is_capped():
    span = _span("l1", "llm.invoke", events=_system("x" * (MAX_PROMPT_BYTES + 10)))
    assert len(build_surface([span])["prompts"][0]["text"]) == MAX_PROMPT_BYTES


def test_hashes_change_per_component():
    base = build_surface(_sdk_spans())
    changed = json.loads(json.dumps(base))
    changed["prompts"][0]["text"] = "Other."
    a, b = surface_hashes(base), surface_hashes(changed)
    assert a[0] != b[0] and a[1] == b[1] and a[2] == b[2] and a[3] != b[3]
    assert all(len(h) == 64 for h in a)


def _trace_row(run, span):
    now = datetime.now(timezone.utc)
    return Trace(
        trace_id=uuid.uuid4().hex,
        span_id=span.span_id.ljust(16, "0"),
        parent_span_id=span.parent_span_id.ljust(16, "0") if span.parent_span_id else None,
        project_id=run.project_id,
        organization_id=run.organization_id,
        environment="local",
        test_run_id=run.id,
        span_name="ai.llm.invoke",
        span_kind="CLIENT",
        start_time=now,
        end_time=now,
        duration_ms=1.0,
        status_code="OK",
        attributes=span.attributes,
        events=span.events,
    )


@pytest.mark.integration
def test_attach_surface_reuses_a_row(test_db, db_test_run, db_project):
    db_test_run.project_id = db_project.id
    for span in _sdk_spans()[:2]:
        test_db.add(_trace_row(db_test_run, span))
    test_db.flush()

    first = attach_surface(test_db, db_test_run)
    assert first is not None and db_test_run.surface_id == first.id
    db_test_run.surface_id = None
    second = attach_surface(test_db, db_test_run)
    assert second.id == first.id
    count = test_db.query(AgentSurface).filter(AgentSurface.project_id == db_project.id).count()
    assert count == 1


@pytest.mark.integration
def test_attach_surface_without_llm_spans(test_db, db_test_run):
    assert attach_surface(test_db, db_test_run) is None
    assert db_test_run.surface_id is None


def test_a_part_no_trace_recorded_is_not_called_the_same(test_db, db_test_run):
    def content(model):
        return {"prompts": [], "tools": [{"name": "refund"}], "models": [{"name": model}]}

    old, new = (
        upsert_surface(test_db, db_test_run.organization_id, db_test_run.project_id, content(model))
        for model in ("a", "b")
    )
    before, after = SimpleNamespace(surface_id=old.id), SimpleNamespace(surface_id=new.id)

    assert _surface(test_db, before, after) == {"tools": "same", "model": "changed"}
