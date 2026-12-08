"""Evaluate spans like this: a target proposed from one span.

The span's kind, name and the agent it runs in are proposed on. Other attributes its kind
commonly carries are offered off, and values different on every call (call ids, arguments,
results) are never offered: a condition on them would pick that one call.
"""

from typing import Any, Dict, List, Optional

from rhesis.telemetry import genai
from rhesis.telemetry.attributes import AIAttributes
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.schemas.saved_target import (
    ProposedCondition,
    ProposedPart,
    SpanTargetProposal,
)
from rhesis.backend.app.services.telemetry.span_attributes import get_attribute_catalogue

#: Keys whose value belongs to one call, whatever the catalogue says.
PER_CALL_KEYS = frozenset(
    {
        AIAttributes.TOOL_CALL_ID,
        AIAttributes.TOOL_INPUT_CONTENT,
        AIAttributes.TOOL_OUTPUT_CONTENT,
        AIAttributes.AGENT_INPUT_CONTENT,
        AIAttributes.AGENT_OUTPUT_CONTENT,
        AIAttributes.FUNCTION_ARGS,
        AIAttributes.FUNCTION_KWARGS,
        AIAttributes.FUNCTION_RESULT,
        AIAttributes.FUNCTION_RESULT_PREVIEW,
        genai.GEN_AI_TOOL_CALL_ID,
        genai.GEN_AI_TOOL_CALL_ARGS,
        genai.GEN_AI_TOOL_CALL_RESULT,
        genai.GEN_AI_INPUT_MESSAGES,
        genai.GEN_AI_OUTPUT_MESSAGES,
    }
)

#: OpenTelemetry GenAI keys as sent. Ingest copies them to their ``ai.*`` names, which are
#: the ones offered, so these would only repeat them.
GEN_AI_PREFIX = genai.GEN_AI_OPERATION_NAME.split(".")[0] + "."

#: The attribute that names a span of each kind, as a target's ``name`` reads it.
NAME_KEYS = {
    AIAttributes.OPERATION_TOOL_INVOKE: AIAttributes.TOOL_NAME,
    AIAttributes.OPERATION_AGENT_INVOKE: AIAttributes.AGENT_NAME,
    AIAttributes.OPERATION_LLM_INVOKE: AIAttributes.MODEL_NAME,
}

#: Most extra attributes offered (off) besides kind, name and agent.
MAX_OFFERED = 4
#: Offered only when at least this share of the kind's spans carries the key.
MIN_COVERAGE = 0.5
#: Longer values are content, not something spans share.
MAX_VALUE_LENGTH = 80
CATALOGUE_DAYS = 7
CATALOGUE_KEYS = 100


def _preset_for(span_type: str) -> Optional[Any]:
    from rhesis.sdk.metrics.targets import TARGETS

    for kind, preset in TARGETS.items():
        if preset.span_kind == span_type:
            return kind, preset
    return None


def _noun_label(label: str) -> str:
    """ "Each tool call" as "Tool call"."""
    noun = label.removeprefix("Each ")
    return noun[:1].upper() + noun[1:]


def _code(value: Any) -> str:
    return f"`{value}`"


def _shared_attributes(span: models.Trace, catalogue: Any, skip: set) -> List[ProposedCondition]:
    kind = catalogue.kinds.get(span.span_type)
    if kind is None:
        return []
    offered = []
    for summary in sorted(kind.attributes, key=lambda a: -a.coverage):
        key = summary.key
        value = (span.attributes or {}).get(key)
        if key in skip or key.startswith(GEN_AI_PREFIX):
            continue
        if summary.unique or summary.coverage < MIN_COVERAGE:
            continue
        if not isinstance(value, (str, int, float, bool)) or len(str(value)) > MAX_VALUE_LENGTH:
            continue
        everyone = summary.distinct == 1
        offered.append(
            ProposedCondition(
                part=ProposedPart.WHERE,
                label=f"{key} is {_code(value)}",
                field=key,
                op="==",
                value=value,
                checked=False,
                note="every span of this kind has it" if everyone else None,
            )
        )
        if len(offered) == MAX_OFFERED:
            break
    return offered


def compose_target(preset_on: Optional[str], conditions: List[ProposedCondition]) -> Dict[str, Any]:
    """The target the checked conditions make. Without the kind, it is a span target and the
    name becomes one of its conditions."""
    checked = [c for c in conditions if c.checked]
    by_part = {c.part: c for c in checked}
    where = [
        {"field": c.field, "op": c.op, "value": c.value}
        for c in checked
        if c.part == ProposedPart.WHERE
    ]
    target: Dict[str, Any] = {}
    if ProposedPart.KIND in by_part and preset_on:
        target["on"] = preset_on
        if ProposedPart.NAME in by_part:
            target["name"] = by_part[ProposedPart.NAME].value
    else:
        target["on"] = "span"
        if ProposedPart.NAME in by_part:
            where.insert(
                0, {"field": "name", "op": "==", "value": by_part[ProposedPart.NAME].value}
            )
    if ProposedPart.WITHIN in by_part:
        target["within"] = by_part[ProposedPart.WITHIN].value
    if where:
        target["where"] = where
    return target


def propose_target(
    db: Session, organization_id: str, project_id: Optional[str], span: models.Trace
) -> SpanTargetProposal:
    """Conditions that pick spans like ``span``, and the target the proposed ones make.
    Raises ImportError on a core install, which runs no metric."""
    from rhesis.sdk.metrics.conditions import SpanStatus, span_status
    from rhesis.sdk.metrics.targets import Target

    found = _preset_for(span.span_type)
    preset_on = found[0].value if found else None
    attributes = span.attributes or {}
    conditions: List[ProposedCondition] = []
    if found:
        conditions.append(
            ProposedCondition(
                part=ProposedPart.KIND,
                label=f"Kind is {_noun_label(found[1].label)}",
                field="kind",
                op="==",
                value=span.span_type,
                checked=True,
            )
        )
    else:
        # No preset for this kind: a span target on it, which needs the kind as a condition.
        conditions.append(
            ProposedCondition(
                part=ProposedPart.WHERE,
                label=f"Kind is {_code(span.span_type)}",
                field="kind",
                op="==",
                value=span.span_type,
                checked=True,
            )
        )
    name_key = NAME_KEYS.get(span.span_type)
    name = attributes.get(name_key) if name_key else None
    if isinstance(name, str) and name:
        conditions.append(
            ProposedCondition(
                part=ProposedPart.NAME,
                label=f"Name is {_code(name)}",
                field=name_key,
                op="==",
                value=name,
                checked=True,
            )
        )
    agent = (span.agent_path or [None])[-1]
    if agent:
        conditions.append(
            ProposedCondition(
                part=ProposedPart.WITHIN,
                label=f"Inside agent {_code(agent)}",
                value=agent,
                checked=True,
                note="from the agent span above it",
            )
        )

    left_out = sorted(key for key in attributes if key in PER_CALL_KEYS)
    skip = {AIAttributes.OPERATION_TYPE, *(k for k in [name_key] if k), *PER_CALL_KEYS}
    catalogue = get_attribute_catalogue(
        db, organization_id, project_id, span.span_type, CATALOGUE_DAYS, CATALOGUE_KEYS
    )
    kind = catalogue.kinds.get(span.span_type)
    unique = {a.key for a in (kind.attributes if kind else []) if a.unique}
    left_out = sorted({*left_out, *(key for key in attributes if key in unique)})
    conditions += _shared_attributes(span, catalogue, skip)
    if span_status(span.status_code) is SpanStatus.OK:
        conditions.append(
            ProposedCondition(
                part=ProposedPart.WHERE,
                label="Status is ok",
                field="status",
                op="==",
                value=SpanStatus.OK.value,
                checked=False,
                note="leave it off to judge failed calls too",
            )
        )

    target: Optional[Dict[str, Any]] = compose_target(preset_on, conditions)
    summary = None
    try:
        summary = Target.coerce(target).describe(pass_rule=False)
    except (ValueError, TypeError):
        target = None  # No condition picks anything yet.
    return SpanTargetProposal(
        span_id=span.span_id,
        preset=preset_on,
        conditions=conditions,
        left_out=left_out,
        target=target,
        target_summary=summary,
    )
