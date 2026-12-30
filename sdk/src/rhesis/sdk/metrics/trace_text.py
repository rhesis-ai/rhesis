"""A trace as text a judge can read: numbered spans, with every size capped.

    [1] endpoint.invoke support-api  1.84 s  ok
        input: Where is my refund for order ORD-123456?
        output: Your refund of 40 EUR was issued today.
      [2] tool.invoke lookup_order  0.12 s  ok
          arguments: {"order_id": "ORD-123456"}
          result: {"status": "refund_pending"}

Spans are numbered depth first over the whole trace, from 1. A subtree's spans are
contiguous in that order, so a unit's text numbers its spans from its root's number
(``Trace._span_index_base``) and ``[7]`` names the same span in every unit.

The caps are in characters, not tokens: they need no tokenizer and don't depend on the model.
Every rendered span keeps its header line; field text is what gets cut.
"""

import json
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from pydantic import BaseModel, Field

from rhesis.sdk.entities.trace import _REPORTED, _SPAN_SOURCE, Span, Trace
from rhesis.sdk.metrics.targets import TARGETS, _name
from rhesis.sdk.telemetry.reported_spans import REPORTED_METADATA_PREFIX, UNSTORED_ATTRIBUTE
from rhesis.telemetry.attributes import AIAttributes, code_location

#: The most characters of a whole trace's text, about 10k tokens.
TRACE_TEXT_MAX_CHARS = 40_000
#: The smallest and largest total a judge's ``trace_text_max_chars`` may set.
TRACE_TEXT_MIN_LIMIT = 1_000
TRACE_TEXT_MAX_LIMIT = 200_000
#: The most characters of one input or output.
FIELD_MAX_CHARS = 2_000
#: The most spans rendered; beyond it the first and last spans in tree order are kept.
MAX_RENDERED_SPANS = 150
_KEEP_FIRST_SHARE = 2 / 3
#: The unit root's input and output get this many times a field's share: they hold the
#: request and the final answer.
ROOT_FIELD_SHARE = 2
#: The cap shared by the invocation span's reported metadata keys.
METADATA_MAX_CHARS = 1_000
#: A cut field keeps its head and tail: 1,500 and 400 of 2,000 characters.
_HEAD_SHARE = 0.75
_TAIL_SHARE = 0.2
#: The most characters of one attribute value, name or status message shown in a header.
_ATTRIBUTE_MAX_CHARS = 200
_INDENT = "  "
#: Spans deeper than this are indented no further, so indentation stays within the cap.
MAX_INDENT_DEPTH = 10
_ELLIPSIS = "…"

#: How each kind's input and output are labelled.
_FIELD_LABELS: Dict[str, Tuple[str, str]] = {
    AIAttributes.OPERATION_LLM_INVOKE: ("prompt", "completion"),
    AIAttributes.OPERATION_TOOL_INVOKE: ("arguments", "result"),
    AIAttributes.OPERATION_RETRIEVAL: ("query", "documents"),
    AIAttributes.OPERATION_GUARDRAIL: ("checked", "decision"),
}
_DEFAULT_LABELS = ("input", "output")

#: The attributes shown beside a span of each kind, besides its name, timing and tokens.
_SHOWN_ATTRIBUTES: Dict[str, Tuple[str, ...]] = {
    AIAttributes.OPERATION_RETRIEVAL: (
        AIAttributes.RETRIEVAL_BACKEND,
        AIAttributes.RETRIEVAL_TOP_K,
    ),
    AIAttributes.OPERATION_GUARDRAIL: (
        AIAttributes.GUARDRAIL_TYPE,
        AIAttributes.GUARDRAIL_RESULT,
    ),
}

#: Notes on spans by span id, such as "fail Refund policy". Given, even empty, it turns on the
#: compact view for coding agents: code locations, and effects as one line per change.
Marks = Mapping[str, Sequence[str]]
_MISSING = "(none)"

_STATUS_OK = "OK"
_STATUS_ERROR = "ERROR"


class RenderedSpan(BaseModel):
    """A span shown in a trace text, by its number there."""

    index: int
    span_id: Optional[str] = None
    kind: str
    name: Optional[str] = None


class TraceText(BaseModel):
    """A trace rendered for a judge."""

    text: str
    spans: List[RenderedSpan] = Field(default_factory=list)
    """The spans shown, in order: only these numbers can be cited."""
    left_out: int = 0
    """Spans not shown, past ``MAX_RENDERED_SPANS``."""
    cut: bool = False
    """Whether any span was left out or any field shortened."""

    def by_index(self) -> Dict[int, RenderedSpan]:
        return {span.index: span for span in self.spans}


@dataclass(frozen=True)
class NumberedSpan:
    index: int
    span: Span
    depth: int
    turn: Optional[int]
    """The 1-based turn the span sits in, for a trace with turns."""
    is_root: bool


def numbered_spans(trace: Trace) -> List[NumberedSpan]:
    """Every span of ``trace`` with its number, depth first from the trace's first number."""
    turn_roots = {id(root): place + 1 for place, root in trace._turn_places()}
    found: List[NumberedSpan] = []

    def walk(span: Span, depth: int, turn: Optional[int]) -> None:
        index = trace._span_index_base + len(found)
        found.append(NumberedSpan(index, span, depth, turn, depth == 0))
        for child in span.children:
            walk(child, depth + 1, turn)

    for root in trace.root_spans:
        walk(root, 0, turn_roots.get(id(root)))
    return found


def keep_root(trace: Trace, span_id: str) -> Trace:
    """Keep only the root span ``span_id`` (one turn of a conversation), numbered as it is in
    the whole trace. The turns before it are remembered, for a judge to read what led to it."""
    place = next((p for p, root in trace._turn_places() if root.span_id == span_id), None)
    if place is not None:
        trace._turns_before = [turn for turn in trace.turns() if turn.place < place]
    numbers = {n.span.span_id: n.index for n in numbered_spans(trace) if n.is_root}
    trace.root_spans = [root for root in trace.root_spans if root.span_id == span_id]
    trace._span_index_base = numbers.get(span_id, trace._span_index_base)
    return trace


# ---------------------------------------------------------------------------
# Field text
# ---------------------------------------------------------------------------


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _cut_marker(count: int) -> str:
    return f"[… {count:,} characters cut …]"


def cut_text(text: str, limit: int) -> Tuple[str, bool]:
    """``text`` within ``limit`` characters, never more: its head and tail around a note of
    what was cut, or only its head when the note doesn't fit."""
    limit = max(limit, 0)
    if len(text) <= limit:
        return text, False
    marker_room = len(_cut_marker(len(text))) + 2
    if limit < marker_room + len(_ELLIPSIS) * 2:
        return (text[: limit - len(_ELLIPSIS)] + _ELLIPSIS) if limit else "", True
    tail = int(limit * _TAIL_SHARE)
    head = max(1, min(int(limit * _HEAD_SHARE), limit - marker_room - tail))
    tail = min(tail, limit - marker_room - head)
    kept_tail = text[len(text) - tail :] if tail > 0 else ""
    marker = _cut_marker(len(text) - head - len(kept_tail))
    return " ".join(part for part in (text[:head], marker, kept_tail) if part), True


def _one_line(text: str, limit: int = _ATTRIBUTE_MAX_CHARS) -> str:
    """Header-level text on one line, so a name or message can't pass as a span of its own."""
    return cut_text(" ".join(text.split()), limit)[0]


def _indent(depth: int) -> str:
    return _INDENT * min(depth, MAX_INDENT_DEPTH)


def _message_text(message: Any) -> str:
    content = message.get("content") if isinstance(message, dict) else message
    if isinstance(content, list):
        parts = [p.get("text") if isinstance(p, dict) else p for p in content]
        return " ".join(_as_text(p) for p in parts if p not in (None, ""))
    return _as_text(content)


def _prompt(value: Any) -> Tuple[str, str]:
    """A model call's label and prompt: only the last message of a message list, since the
    whole list repeats the conversation."""
    parsed = value
    if isinstance(value, str) and value[:1] == "[":
        try:
            parsed = json.loads(value)
        except ValueError:
            parsed = value
    if isinstance(parsed, list) and parsed and all(isinstance(m, dict) for m in parsed):
        label = "prompt" if len(parsed) == 1 else f"prompt (last of {len(parsed)} messages)"
        return label, _message_text(parsed[-1])
    return "prompt", _as_text(value)


def _fields(span: Span) -> List[Tuple[str, str]]:
    """The labelled input and output of a span, those it recorded."""
    input_label, output_label = _FIELD_LABELS.get(span.kind, _DEFAULT_LABELS)
    fields: List[Tuple[str, str]] = []
    if span.input not in (None, ""):
        if span.kind == AIAttributes.OPERATION_LLM_INVOKE:
            fields.append(_prompt(span.input))
        else:
            fields.append((input_label, _as_text(span.input)))
    if span.output not in (None, ""):
        fields.append((output_label, _as_text(span.output)))
    return fields


# ---------------------------------------------------------------------------
# Header lines
# ---------------------------------------------------------------------------


def _reported(span: Span) -> bool:
    return span.attributes.get(_SPAN_SOURCE) == _REPORTED


def _duration(span: Span) -> str:
    if _reported(span):
        return "reported, no timing"
    if span.duration_ms is None:
        return "no timing"
    return f"{span.duration_ms / 1000:.2f} s"


def _status(span: Span) -> Optional[str]:
    status = (span.status_code or "").upper()
    if status == _STATUS_OK:
        return "ok"
    if status == _STATUS_ERROR:
        message = (span.status_message or "").strip()
        return f"error: {_one_line(message)}" if message else "error"
    return None


def _tokens(span: Span) -> Optional[str]:
    tokens_in = span.attributes.get(AIAttributes.LLM_TOKENS_INPUT)
    tokens_out = span.attributes.get(AIAttributes.LLM_TOKENS_OUTPUT)
    if tokens_in is None and tokens_out is None:
        return None
    parts = [f"{tokens_in} in" if tokens_in is not None else None]
    parts.append(f"{tokens_out} out" if tokens_out is not None else None)
    return "tokens " + ", ".join(p for p in parts if p)


def _header(numbered: NumberedSpan, marks: Optional[Marks] = None) -> str:
    span = numbered.span
    if marks is not None and span.kind in _EFFECT_KINDS:
        parts = [_effect_header(numbered)]
    else:
        kind, name = _one_line(span.kind), _one_line(_name(span) or "")
        parts = [f"[{numbered.index}] {kind}" + (f" {name}" if name and name != kind else "")]
        parts += [p for p in (_duration(span), _status(span), _one_line(_tokens(span) or "")) if p]
        if marks is not None:
            parts.append(_one_line(code_location(span.attributes) or ""))
    if marks is not None and span.span_id in marks:
        parts.append("<< " + _one_line("; ".join(marks[span.span_id])))
    return _indent(numbered.depth) + "  ".join(p for p in parts if p)


_EFFECT_KINDS = (AIAttributes.OPERATION_EFFECT, AIAttributes.OPERATION_EFFECT_CHANGE)


def _effect_value(span: Span, key: str) -> str:
    value = span.attributes.get(key)
    return _one_line(_as_text(value)) if value not in (None, "") else _MISSING


def _effect_header(numbered: NumberedSpan) -> str:
    """An effect as "[6] effect refunds  2 changes", a change as one line of its key and
    values: "[7] orders/A17.refunds: 0 -> 2"."""
    span, index = numbered.span, numbered.index
    if span.kind == AIAttributes.OPERATION_EFFECT:
        changes = span.attributes.get(AIAttributes.EFFECT_CHANGES) or 0
        name = _one_line(_name(span) or "")
        return f"[{index}] effect {name}  {changes} change{'' if changes == 1 else 's'}"
    key = _effect_value(span, AIAttributes.EFFECT_KEY)
    before = _effect_value(span, AIAttributes.EFFECT_BEFORE)
    after = _effect_value(span, AIAttributes.EFFECT_AFTER)
    return f"[{index}] {key}: {before} -> {after}"


def _metadata(span: Span) -> Optional[str]:
    if _reported(span):
        # A reported child repeats its turn's metadata, which the turn's own line shows.
        return None
    reported = {
        key[len(REPORTED_METADATA_PREFIX) :]: value
        for key, value in span.attributes.items()
        if key.startswith(REPORTED_METADATA_PREFIX)
    }
    if not reported:
        return None
    text = ", ".join(f"{key}={_as_text(value)}" for key, value in sorted(reported.items()))
    return _one_line(text, METADATA_MAX_CHARS)


def _attribute_lines(span: Span) -> List[Tuple[str, str]]:
    lines = []
    for key in _SHOWN_ATTRIBUTES.get(span.kind, ()):
        value = span.attributes.get(key)
        if value not in (None, ""):
            lines.append((key.rsplit(".", 1)[-1], _one_line(_as_text(value))))
    metadata = _metadata(span)
    if metadata:
        lines.append(("metadata", metadata))
    return lines


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


@dataclass
class _Block:
    numbered: NumberedSpan
    header: List[str]
    fields: List[Tuple[str, str]]

    @property
    def prefix(self) -> str:
        return _indent(self.numbered.depth) + _INDENT * 2


def _block(numbered: NumberedSpan, marks: Optional[Marks] = None) -> _Block:
    # In the compact view an effect's header says all its fields would.
    compact_effect = marks is not None and numbered.span.kind in _EFFECT_KINDS
    fields = [] if compact_effect else _fields(numbered.span)
    block = _Block(numbered, [_header(numbered, marks)], fields)
    block.header += [f"{block.prefix}{k}: {v}" for k, v in _attribute_lines(numbered.span)]
    return block


def _fixed_size(blocks: Sequence[_Block], gap: str) -> int:
    """Characters every rendered span costs before its field text: headers, attribute lines
    and each field's label."""
    size = len(gap) + 1 if gap else 0
    for block in blocks:
        size += sum(len(line) + 1 for line in block.header)
        size += sum(len(block.prefix) + len(label) + 3 for label, _ in block.fields)
    return size


def _plural(kind: str, count: int) -> str:
    preset = next((p for p in TARGETS.values() if p.span_kind == kind), None)
    if preset is not None:
        singular, plural = preset.noun
        return f"{count} {singular if count == 1 else plural}"
    return f"{count} {kind} span{'' if count == 1 else 's'}"


def _gap_line(left_out: Sequence[NumberedSpan]) -> str:
    if not left_out:
        return ""
    counts: Dict[str, int] = {}
    for numbered in left_out:
        counts[numbered.span.kind] = counts.get(numbered.span.kind, 0) + 1
    by_kind = ", ".join(_plural(kind, n) for kind, n in sorted(counts.items(), key=lambda c: -c[1]))
    return f"[spans {left_out[0].index} to {left_out[-1].index} left out: {by_kind}]"


def _kept(numbered: List[NumberedSpan], keep: int) -> Tuple[List, List, List]:
    """The first and last spans in tree order that make ``keep``, and those between."""
    if len(numbered) <= keep:
        return numbered, [], []
    first = max(1, round(keep * _KEEP_FIRST_SHARE))
    tail_start = len(numbered) - (keep - first)
    return numbered[:first], numbered[first:tail_start], numbered[tail_start:]


def _choose_spans(
    numbered: List[NumberedSpan], max_chars: int, marks: Optional[Marks] = None
) -> Tuple[List[_Block], List[_Block], List[NumberedSpan]]:
    """The spans shown before and after the gap, and those left out. Fewer are shown when
    their headers alone would pass ``max_chars``."""
    keep = min(len(numbered), MAX_RENDERED_SPANS)
    blocks = {id(n): _block(n, marks) for n in numbered}
    while True:
        head, gap, tail = _kept(numbered, keep)
        before, after = [blocks[id(n)] for n in head], [blocks[id(n)] for n in tail]
        if keep <= 1 or _fixed_size(before + after, _gap_line(gap)) <= max_chars:
            return before, after, gap
        keep = max(1, keep * 3 // 4)


def _shared_out(blocks: Sequence[_Block], budget: int) -> Dict[Tuple[int, int], Tuple[str, bool]]:
    """Each field's text within its share of ``budget``, in tree order: a field gets at most
    ``FIELD_MAX_CHARS`` (twice that on the unit's first root), and no more than its share of
    what is left. Text is indented before it is cut, so the indentation counts too."""
    first = blocks[0].numbered if blocks else None
    weighted = [
        (
            position,
            slot,
            _indented(text, block.prefix),
            ROOT_FIELD_SHARE if block.numbered is first and first.is_root else 1,
        )
        for position, block in enumerate(blocks)
        for slot, (_, text) in enumerate(block.fields)
    ]
    weights_left = sum(weight for *_, weight in weighted)
    shared: Dict[Tuple[int, int], Tuple[str, bool]] = {}
    for position, slot, text, weight in weighted:
        share = int(max(budget, 0) * weight / weights_left) if weights_left else 0
        allowance = min(FIELD_MAX_CHARS * weight, share)
        kept, cut = cut_text(text, allowance)
        shared[(position, slot)] = (kept, cut)
        budget -= len(kept)
        weights_left -= weight
    return shared


def _indented(text: str, prefix: str) -> str:
    return text.replace("\n", "\n" + prefix + _INDENT)


def render_trace(
    trace: Trace, max_chars: int = TRACE_TEXT_MAX_CHARS, marks: Optional[Marks] = None
) -> TraceText:
    """``trace`` as numbered text for a judge, within ``max_chars`` characters. With
    ``marks``, the compact view for a coding agent: the same numbers, plus code locations,
    effects one line per change, and each marked span's notes after ``<<``."""
    numbered = numbered_spans(trace)
    before, after, gap = _choose_spans(numbered, max_chars, marks)
    gap_line = _gap_line(gap)
    blocks = before + after
    shared = _shared_out(blocks, max_chars - _fixed_size(blocks, gap_line))

    lines: List[str] = []
    for position, block in enumerate(blocks):
        if gap_line and position == len(before):
            lines.append(gap_line)
        lines.extend(block.header)
        for slot, (label, _) in enumerate(block.fields):
            lines.append(f"{block.prefix}{label}: {shared[(position, slot)][0]}")
    if gap_line and not after:
        lines.append(gap_line)
    # Headers alone can pass a small cap; the cap holds whatever the trace holds.
    text, overran = cut_text("\n".join(lines), max_chars)
    return TraceText(
        text=text,
        spans=[_rendered(trace, b.numbered.span, b.numbered.index) for b in blocks],
        left_out=len(gap),
        cut=bool(gap) or overran or any(cut for _, cut in shared.values()),
    )


def _rendered(trace: Trace, span: Span, index: int) -> RenderedSpan:
    """A shown span. A span of a trace built in memory, or one added to a stored trace in
    memory, has a made-up id that names nothing stored, so it is left out. A reported span
    is stored with its id, and keeps it."""
    stored = not trace._built_in_memory and not span.attributes.get(UNSTORED_ATTRIBUTE)
    return RenderedSpan(
        index=index, span_id=span.span_id if stored else None, kind=span.kind, name=_name(span)
    )


def unit_span(trace: Trace) -> Optional[Dict[str, Any]]:
    """The typed view of the span a unit judges, with a root field's cap; None for a unit of
    the whole trace (a conversation or a run)."""
    if not trace._is_unit or not trace.root_spans:
        return None
    root = trace.root_spans[0]
    limit = FIELD_MAX_CHARS * ROOT_FIELD_SHARE
    return {
        "index": trace._span_index_base,
        "kind": root.kind,
        "name": _name(root),
        "input": cut_text(_as_text(root.input), limit)[0],
        "output": cut_text(_as_text(root.output), limit)[0],
        "duration_ms": root.duration_ms,
        "status": _status(root),
    }


def turns_of(trace: Trace, indexes: Sequence[int]) -> List[int]:
    """The 1-based turns the spans numbered ``indexes`` sit in, in order, each once."""
    turn_by_index = {n.index: n.turn for n in numbered_spans(trace)}
    turns = {turn_by_index.get(index) for index in indexes}
    return sorted(turn for turn in turns if turn is not None)
