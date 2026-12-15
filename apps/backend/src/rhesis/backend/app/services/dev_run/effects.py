"""Effects: what a test changed, from probe reads before and after it (contract 8).

A probe is an SDK function the connector calls through the connection that serves it.
The difference between its two reads becomes an ``ai.effect`` span with one
``ai.effect.change`` child per changed key, stored in the test's trace before metrics run,
so rules and judges can target them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import ProbePhase
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from rhesis.backend.app.services.invokers.tracing import generate_span_id, generate_trace_id
from rhesis.dev_cycle import MAX_PROBE_STATE_BYTES
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import TestExecutionContext
from rhesis.telemetry.schemas import AIOperationType, SpanKind, StatusCode

logger = logging.getLogger(__name__)

#: test_configuration.attributes key with the names of the probes a run reads.
PROBES_KEY = "probes"
MAX_CHANGE_SPANS = 50
MAX_VALUE_CHARS = 2000
MAX_KEYS = 1000
MAX_ERROR_CHARS = 1000
#: Marks spans the backend made from probe reads.
SPAN_SOURCE_ATTRIBUTE = "rhesis.span.source"
SPAN_SOURCE_PROBE = "probe"
_SPAN_ATTRIBUTES = TestExecutionContext.SpanAttributes


class ChangeKind(str, Enum):
    ADDED = "added"
    REMOVED = "removed"
    CHANGED = "changed"


# --- The difference -----------------------------------------------------------------------


def flatten(state: Dict[str, Any], prefix: str = "") -> Dict[str, Any]:
    """Nested objects become dotted keys (``orders/A17.refunds``); lists stay whole."""
    flat: Dict[str, Any] = {}
    for key, value in state.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict) and value:
            flat.update(flatten(value, path))
        else:
            flat[path] = value
    return flat


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


@dataclass(frozen=True)
class Change:
    key: str
    kind: str
    before: Any = None
    after: Any = None

    @property
    def delta(self) -> Optional[float]:
        """After minus before when both are numbers. A partitioned probe usually starts
        empty, so a number that appears counts from 0 and one that goes counts to 0."""
        before = 0 if self.kind == ChangeKind.ADDED else self.before
        after = 0 if self.kind == ChangeKind.REMOVED else self.after
        if _is_number(before) and _is_number(after):
            return after - before
        return None


def diff(before: Dict[str, Any], after: Dict[str, Any]) -> List[Change]:
    """Changed keys of two flattened states, sorted by key."""
    changes = []
    for key in sorted(set(before) | set(after)):
        if key not in before:
            changes.append(Change(key, ChangeKind.ADDED, after=after[key]))
        elif key not in after:
            changes.append(Change(key, ChangeKind.REMOVED, before=before[key]))
        elif before[key] != after[key]:
            changes.append(Change(key, ChangeKind.CHANGED, before[key], after[key]))
    return changes


def _json_text(value: Any) -> str:
    return json.dumps(value, default=str, sort_keys=True)[:MAX_VALUE_CHARS]


def state_hash(state: Optional[Dict[str, Any]]) -> Optional[str]:
    if state is None:
        return None
    canonical = json.dumps(state, default=str, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


# --- One read -----------------------------------------------------------------------------


@dataclass
class ProbeRead:
    """One probe's read in one phase, as it will be stored."""

    name: str
    phase: ProbePhase
    at: datetime
    state: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    duration_ms: Optional[int] = None
    flat: Dict[str, Any] = field(default_factory=dict)


def _checked(read: ProbeRead) -> ProbeRead:
    """Apply the size limits; an oversize state is a failed read."""
    if read.state is None:
        return read
    size = len(json.dumps(read.state, default=str).encode())
    flat = flatten(read.state)
    if size > MAX_PROBE_STATE_BYTES:
        read.error = (
            f"state is {size // 1024} KB, over the {MAX_PROBE_STATE_BYTES // 1024} KB limit"
        )
    elif len(flat) > MAX_KEYS:
        read.error = f"state has {len(flat)} keys, over the {MAX_KEYS} key limit"
    else:
        read.flat = flat
        return read
    read.state = None
    return read


def _from_result(name: str, phase: ProbePhase, at: datetime, result: Dict[str, Any]) -> ProbeRead:
    duration = result.get("duration_ms")
    read = ProbeRead(name, phase, at, duration_ms=int(duration) if duration is not None else None)
    if result.get("status") == "success" and isinstance(result.get("state"), dict):
        read.state = result["state"]
        return _checked(read)
    error = result.get("error") or "no answer"
    if error == "timeout":
        error = f"TimeoutError: no answer in {get_job_limit_settings().probe_timeout_s:.0f} s"
    elif error in ("sdk_disconnected", "send_failed", "connection_lost"):
        error = f"ConnectionError: {result.get('details') or error}"
    read.error = str(error)[:MAX_ERROR_CHARS]
    return read


@dataclass(frozen=True)
class ProbeTarget:
    """Where a test's probes are read: the run's probes, through project:env."""

    probes: List[str]
    project_id: str
    environment: str
    organization_id: str
    user_id: str


def probe_target(
    test_configuration: Any,
    project_id: Optional[str],
    environment: Optional[str],
    organization_id: Optional[str],
    user_id: Optional[str],
) -> Optional[ProbeTarget]:
    """The run's probes, or None when it reads none."""
    attributes = getattr(test_configuration, "attributes", None) or {}
    probes = [str(name) for name in attributes.get(PROBES_KEY) or []]
    if not probes or not (project_id and environment and organization_id):
        return None
    return ProbeTarget(probes, project_id, environment, organization_id, user_id or "")


async def _read_one(target: ProbeTarget, name: str, phase: ProbePhase, context: Dict[str, Any]):
    from rhesis.backend.app.services.connector.rpc_client import get_rpc_client

    at = datetime.now(timezone.utc)
    try:
        rpc = await get_rpc_client()
        result = await rpc.send_and_await_probe_result(
            project_id=target.project_id,
            environment=target.environment,
            probe_run_id=str(uuid.uuid4()),
            probe_name=name,
            phase=phase.value,
            context=context,
            timeout=get_job_limit_settings().probe_timeout_s,
        )
    except Exception as e:
        result = {"error": f"{type(e).__name__}: {e}"}
    return _from_result(name, phase, at, result)


# --- A test's effects ---------------------------------------------------------------------


@dataclass
class EffectReads:
    """The probe reads of one test and repeat; ``finish`` stores them and their spans."""

    target: ProbeTarget
    context: Dict[str, Any]
    before: List[ProbeRead] = field(default_factory=list)

    @property
    def probe_context(self) -> Dict[str, Any]:
        test_run_id = str(self.context.get("test_run_id"))
        test_id = str(self.context.get("test_id"))
        repeat = int(self.context.get("repeat_index") or 0)
        return {
            "test_run_id": test_run_id,
            "test_id": test_id,
            "repeat_index": repeat,
            "tag": f"{test_run_id}:{test_id}:{repeat}",
        }

    async def read(self, phase: ProbePhase) -> List[ProbeRead]:
        return list(
            await asyncio.gather(
                *(_read_one(self.target, n, phase, self.probe_context) for n in self.target.probes)
            )
        )

    async def finish(self, output: Any) -> None:
        """Read after, then store the reads and the effect spans. Never raises."""
        try:
            after = await self.read(ProbePhase.AFTER)
            trace_id = output.get("trace_id") if isinstance(output, dict) else None
            await asyncio.to_thread(store_effects, self, after, trace_id)
        except Exception:
            logger.warning("Could not store the effects of %s", self.context, exc_info=True)


async def start_effects(
    target: Optional[ProbeTarget], context: Optional[Dict[str, Any]]
) -> Optional[EffectReads]:
    """Read every probe before the test's calls; None when the run reads no probes."""
    if target is None or not context:
        return None
    effects = EffectReads(target, context)
    try:
        effects.before = await effects.read(ProbePhase.BEFORE)
    except Exception:
        logger.warning("Probe reads before %s failed", context, exc_info=True)
    return effects


async def finish_effects(effects: Optional[EffectReads], output: Any) -> None:
    if effects is not None:
        await effects.finish(output)


# --- Spans ----------------------------------------------------------------------------------


def _test_attributes(context: Dict[str, Any]) -> Dict[str, Any]:
    attributes = {
        _SPAN_ATTRIBUTES.TEST_RUN_ID: str(context.get("test_run_id")),
        _SPAN_ATTRIBUTES.TEST_ID: str(context.get("test_id")),
        _SPAN_ATTRIBUTES.REPEAT_INDEX: int(context.get("repeat_index") or 0),
    }
    if context.get("test_configuration_id"):
        attributes[_SPAN_ATTRIBUTES.TEST_CONFIGURATION_ID] = str(context["test_configuration_id"])
    return attributes


def _change_attributes(probe: str, change: Change) -> Dict[str, Any]:
    attributes = {
        AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_EFFECT_CHANGE,
        AIAttributes.EFFECT_PROBE: probe,
        AIAttributes.EFFECT_KEY: change.key[:MAX_VALUE_CHARS],
        AIAttributes.EFFECT_KIND: change.kind.value,
        SPAN_SOURCE_ATTRIBUTE: SPAN_SOURCE_PROBE,
    }
    if change.kind != ChangeKind.ADDED:
        attributes[AIAttributes.EFFECT_BEFORE] = _json_text(change.before)
    if change.kind != ChangeKind.REMOVED:
        attributes[AIAttributes.EFFECT_AFTER] = _json_text(change.after)
    if change.delta is not None:
        attributes[AIAttributes.EFFECT_DELTA] = change.delta
    return attributes


@dataclass(frozen=True)
class SpanPlace:
    trace_id: str
    parent_span_id: Optional[str]
    project_id: str
    environment: str


def effect_spans(
    place: SpanPlace,
    probe: str,
    changes: List[Change],
    started: datetime,
    ended: datetime,
    context: Dict[str, Any],
) -> List[OTELSpanCreate]:
    """The ``ai.effect`` span of one probe and its change spans, at most MAX_CHANGE_SPANS."""
    test_attributes = _test_attributes(context)
    counts = Counter(change.kind for change in changes)
    effect_id = generate_span_id()
    ended = max(ended, started)
    common = {
        "trace_id": place.trace_id,
        "project_id": place.project_id,
        "environment": place.environment,
        "start_time": started,
        "end_time": ended,
        "status_code": StatusCode.OK,
        "span_kind": SpanKind.INTERNAL,
    }
    spans = [
        OTELSpanCreate(
            **common,
            span_id=effect_id,
            parent_span_id=place.parent_span_id,
            span_name=AIOperationType.EFFECT.value,
            attributes={
                AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_EFFECT,
                AIAttributes.EFFECT_PROBE: probe,
                AIAttributes.EFFECT_CHANGES: len(changes),
                AIAttributes.EFFECT_ADDED: counts.get(ChangeKind.ADDED, 0),
                AIAttributes.EFFECT_REMOVED: counts.get(ChangeKind.REMOVED, 0),
                AIAttributes.EFFECT_CHANGED: counts.get(ChangeKind.CHANGED, 0),
                AIAttributes.EFFECT_TRUNCATED: len(changes) > MAX_CHANGE_SPANS,
                SPAN_SOURCE_ATTRIBUTE: SPAN_SOURCE_PROBE,
                **test_attributes,
            },
        )
    ]
    for change in changes[:MAX_CHANGE_SPANS]:
        spans.append(
            OTELSpanCreate(
                **common,
                span_id=generate_span_id(),
                parent_span_id=effect_id,
                span_name=AIOperationType.EFFECT_CHANGE.value,
                attributes={**_change_attributes(probe, change), **test_attributes},
            )
        )
    return spans


# --- Storing ----------------------------------------------------------------------------------


def _anchor(db, trace_id: Optional[str], target: ProbeTarget) -> tuple:
    """The trace to put the effect spans in and the span to hang them under: the test's
    first root span. A test with no trace gets a trace of its own."""
    from rhesis.backend.app.crud.telemetry import get_first_root_id
    from rhesis.backend.app.models.trace import Trace
    from rhesis.backend.app.services.telemetry.ingest_pending import wait_until_stored

    if not trace_id:
        return generate_trace_id(), None
    wait_until_stored(target.organization_id, target.project_id, trace_id)
    return trace_id, get_first_root_id(db, trace_id, Trace.span_id)


def store_effects(effects: EffectReads, after: List[ProbeRead], trace_id: Optional[str]) -> None:
    """Write the probe reads and, for each probe read well both times, its effect spans."""
    from rhesis.backend.app.crud.probe_read import add_probe_reads
    from rhesis.backend.app.database import get_db_with_tenant_variables
    from rhesis.backend.app.models.probe_read import ProbeRead as ProbeReadRow
    from rhesis.backend.app.services.telemetry.span_storage import store_spans

    target, context = effects.target, effects.probe_context
    before = {read.name: read for read in effects.before}
    with get_db_with_tenant_variables(
        target.organization_id, target.user_id, target.project_id
    ) as db:
        rows = [
            ProbeReadRow(
                organization_id=target.organization_id,
                project_id=target.project_id,
                test_run_id=context["test_run_id"],
                test_id=context["test_id"],
                repeat_index=context["repeat_index"],
                probe_name=read.name[:128],
                phase=read.phase.value,
                state=read.state,
                state_hash=state_hash(read.state),
                error=read.error,
                duration_ms=read.duration_ms,
            )
            for read in [*effects.before, *after]
        ]
        add_probe_reads(db, rows)
        spans: List[OTELSpanCreate] = []
        place = None
        for read in after:
            first = before.get(read.name)
            if first is None or first.state is None or read.state is None:
                continue
            if place is None:
                trace, parent = _anchor(db, trace_id, target)
                place = SpanPlace(trace, parent, target.project_id, target.environment)
            changes = diff(first.flat, read.flat)
            spans += effect_spans(place, read.name, changes, first.at, read.at, effects.context)
        if spans:
            store_spans(db, spans, target.organization_id)
        else:
            db.commit()
