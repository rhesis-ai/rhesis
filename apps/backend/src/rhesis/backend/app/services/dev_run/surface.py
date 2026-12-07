"""What the agent's models were sent in a run, read from the run's own LLM spans.

Three components, each hashed on its own so a comparison can say whether a difference
came with a prompt, tool or model change: the system prompt per agent, the tool
definitions, and the model settings. Stored once per fingerprint in ``agent_surface``.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.code_version import find_by_fingerprint, insert_once
from rhesis.backend.app.models.code_version import AgentSurface
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.trace import Trace
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.genai import (
    GEN_AI_AGENT_NAME,
    GEN_AI_SYSTEM_INSTRUCTIONS,
    GEN_AI_TOOL_DEFINITIONS,
    coerce_message_list,
    join_message_parts,
)

logger = logging.getLogger(__name__)

MAX_PROMPT_BYTES = 64 * 1024
#: Set by framework integrations that see the tool definitions an LLM call was given.
LLM_TOOLS_ATTRIBUTE = "ai.llm.tools"
#: ``content`` flag: no definitions were recorded, so tools are the ones that were called.
OBSERVED_CALLS_ONLY = "observed_calls_only"
_SYSTEM_ROLE = "system"


def _operation(span: Any) -> Optional[str]:
    return (span.attributes or {}).get(AIAttributes.OPERATION_TYPE)


def _agent_name(span: Any, by_id: Mapping[str, Any]) -> Optional[str]:
    """The nearest agent span's name, the span itself included."""
    seen = set()
    current = span
    while current is not None and current.span_id not in seen:
        seen.add(current.span_id)
        attributes = current.attributes or {}
        name = attributes.get(AIAttributes.AGENT_NAME) or attributes.get(GEN_AI_AGENT_NAME)
        if name:
            return str(name)
        current = by_id.get(current.parent_span_id) if current.parent_span_id else None
    return None


def _cap(text: str) -> str:
    data = text.encode("utf-8")
    if len(data) <= MAX_PROMPT_BYTES:
        return text
    return data[:MAX_PROMPT_BYTES].decode("utf-8", errors="ignore")


def _system_prompt(span: Any) -> Optional[str]:
    for event in span.events or []:
        if not isinstance(event, Mapping) or event.get("name") != AIEvents.PROMPT:
            continue
        attributes = event.get("attributes") or {}
        if attributes.get(AIAttributes.PROMPT_ROLE) == _SYSTEM_ROLE:
            content = attributes.get(AIAttributes.PROMPT_CONTENT)
            if content:
                return str(content)
    instructions = coerce_message_list((span.attributes or {}).get(GEN_AI_SYSTEM_INSTRUCTIONS))
    if instructions:
        return join_message_parts(instructions) or None
    return None


def _decode(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def _tool_definition(raw: Any) -> Optional[Dict[str, Any]]:
    """One definition in either the flat GenAI shape or OpenAI's ``{"function": {...}}``."""
    if not isinstance(raw, Mapping):
        return None
    function = raw.get("function") if isinstance(raw.get("function"), Mapping) else raw
    name = function.get("name")
    if not name:
        return None
    return {
        "name": str(name),
        "description": function.get("description"),
        "parameters": function.get("parameters"),
    }


def _declared_tools(span: Any) -> List[Dict[str, Any]]:
    attributes = span.attributes or {}
    for key in (GEN_AI_TOOL_DEFINITIONS, LLM_TOOLS_ATTRIBUTE):
        value = _decode(attributes.get(key))
        if isinstance(value, list):
            return [t for t in (_tool_definition(v) for v in value) if t]
    return []


def _model(span: Any) -> Optional[Dict[str, Any]]:
    attributes = span.attributes or {}
    name = attributes.get(AIAttributes.MODEL_NAME)
    if not name:
        return None
    return {
        "name": str(name),
        "temperature": attributes.get(AIAttributes.LLM_TEMPERATURE),
        "max_tokens": attributes.get(AIAttributes.LLM_MAX_TOKENS),
    }


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _distinct_sorted(items: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    unique = {_canonical(item): item for item in items}
    return [unique[key] for key in sorted(unique)]


def _called_tools(spans: Iterable[Any]) -> List[Dict[str, Any]]:
    tools = []
    for span in spans:
        if _operation(span) != AIAttributes.OPERATION_TOOL_INVOKE:
            continue
        attributes = span.attributes or {}
        name = attributes.get(AIAttributes.TOOL_NAME)
        if name:
            tools.append(
                {"name": str(name), "description": attributes.get(AIAttributes.TOOL_DESCRIPTION)}
            )
    return _distinct_sorted(tools)


def build_surface(spans: Iterable[Any]) -> Dict[str, Any]:
    """Prompts, tools and models from a run's spans; empty lists when it has no LLM spans."""
    spans = list(spans)
    by_id = {span.span_id: span for span in spans}
    llm_spans = [s for s in spans if _operation(s) == AIAttributes.OPERATION_LLM_INVOKE]

    prompts, declared, models = [], [], []
    for span in llm_spans:
        text = _system_prompt(span)
        if text:
            prompts.append({"agent": _agent_name(span, by_id), "text": _cap(text)})
        declared.extend(_declared_tools(span))
        model = _model(span)
        if model:
            models.append(model)

    content: Dict[str, Any] = {
        "prompts": _distinct_sorted(prompts),
        "tools": _distinct_sorted(declared),
        "models": _distinct_sorted(models),
    }
    if not declared:
        content["tools"] = _called_tools(spans)
        content[OBSERVED_CALLS_ONLY] = True
    return content


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def surface_hashes(content: Mapping[str, Any]) -> Tuple[str, str, str, str]:
    """``(prompt_hash, tools_hash, model_hash, fingerprint)`` over canonical JSON."""
    prompt_hash = _sha256(_canonical(content.get("prompts", [])))
    tools_hash = _sha256(
        _canonical(
            {
                "tools": content.get("tools", []),
                OBSERVED_CALLS_ONLY: content.get(OBSERVED_CALLS_ONLY),
            }
        )
    )
    model_hash = _sha256(_canonical(content.get("models", [])))
    fingerprint = _sha256(f"{prompt_hash}:{tools_hash}:{model_hash}")
    return prompt_hash, tools_hash, model_hash, fingerprint


def upsert_surface(
    db: Session, organization_id: Any, project_id: Any, content: Dict[str, Any]
) -> AgentSurface:
    prompt_hash, tools_hash, model_hash, fingerprint = surface_hashes(content)
    existing = find_by_fingerprint(db, AgentSurface, project_id, fingerprint)
    if existing is not None:
        return existing
    surface = AgentSurface(
        organization_id=organization_id,
        project_id=project_id,
        fingerprint=fingerprint,
        prompt_hash=prompt_hash,
        tools_hash=tools_hash,
        model_hash=model_hash,
        content=content,
    )
    return insert_once(db, surface)


def attach_surface(db: Session, test_run: TestRun) -> Optional[AgentSurface]:
    """Build the run's surface from its spans and link it. No commit."""
    spans = db.query(Trace).filter(Trace.test_run_id == test_run.id).all()
    if not any(_operation(s) == AIAttributes.OPERATION_LLM_INVOKE for s in spans):
        return None
    surface = upsert_surface(
        db, test_run.organization_id, test_run.project_id, build_surface(spans)
    )
    test_run.surface_id = surface.id
    return surface
