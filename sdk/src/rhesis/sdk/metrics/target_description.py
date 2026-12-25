"""A target read from a description, against what recent traces carry.

A model reads the description phrase by phrase and maps each phrase onto a target's
conditions, seeing only the span kinds, names, attribute keys and values the traces hold (the
catalogue). Code then checks every condition against the same catalogue: a phrase whose key or
value no judged span carries is reported as not mapped, never kept as a guess. What is left is
an ordinary ``Target``, so it stays editable.

    description = describe_target("each refund the billing agent makes", traces, model)
"""

import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from rhesis.sdk.entities.trace import Span, Trace
from rhesis.sdk.metrics.conditions import (
    ATTRIBUTE_PREFIX,
    CHOICE_OPS,
    NUMERIC_OPS,
    VALUELESS_OPS,
    Condition,
    ConditionOp,
    SpecialField,
    number,
)
from rhesis.sdk.metrics.targets import (
    _OWN_NAME_KEY,
    PER_SPAN,
    PER_UNIT,
    TARGETS,
    Target,
    TargetKind,
    _numbered,
    field_value,
    preset_of,
    span_kind_value,
)
from rhesis.sdk.telemetry.reported_spans import REPORTED_METADATA_PREFIX
from rhesis.telemetry.attributes import AIAttributes

logger = logging.getLogger(__name__)

_ASSETS_DIR = Path(__file__).parent / "assets"

#: The longest description a target is read from.
DESCRIPTION_MAX_LENGTH = 1000
#: Values of one field the prompt lists, most frequent first.
PROMPT_VALUES = 15
#: A longer value is text, not a choice: its key is listed, the value never is.
VALUE_MAX_LENGTH = 100
#: A key is an id when this share of the spans carrying it have their own value...
UNIQUE_RATIO = 0.9
#: ...and enough spans carry it for that to say something.
UNIQUE_MIN_SPANS = 5

#: The operators a description may map onto: those that pick by a value the catalogue holds,
#: compare a number, or ask whether a key is set. A pattern or a substring is no value the
#: traces hold, so ``matches`` and ``contains`` stay with the person editing the target.
DESCRIBE_OPS = (
    ConditionOp.EQ,
    ConditionOp.NE,
    ConditionOp.IN,
    ConditionOp.NOT_IN,
    ConditionOp.LT,
    ConditionOp.LE,
    ConditionOp.GT,
    ConditionOp.GE,
    ConditionOp.EXISTS,
    ConditionOp.NOT_EXISTS,
)
#: Operators whose values must be values the catalogue holds.
_PICK_OPS = (ConditionOp.EQ, ConditionOp.NE, ConditionOp.IN, ConditionOp.NOT_IN)
#: Of those, the ones that take one value.
_ONE_VALUE_OPS = (ConditionOp.EQ, ConditionOp.NE)

DescribeOp = StrEnum("DescribeOp", {op.name: op.value for op in DESCRIBE_OPS})
"""``DESCRIBE_OPS`` as the enum the model's answer is held to."""

#: Special fields a catalogue records per kind; ``kind`` is the catalogue's own key.
_SPECIAL_KEYS = tuple(f for f in SpecialField if f is not SpecialField.KIND)
_SPECIAL_VALUES = frozenset(f.value for f in _SPECIAL_KEYS)
#: The most fields of one kind, and the most kinds, the prompt lists; the busiest first.
PROMPT_FIELDS = 60
PROMPT_KINDS = 20
#: What ``merged`` reads as the exchange roots, which a reply target's conditions read.
TURNS = "turn"


class NoTracesToRead(ValueError):
    """There are no traces to read a description against."""


class DescriptionRejected(Exception):
    """The model's answer broke the answer's rules twice; the message says which."""


# ---------------------------------------------------------------------------
# The catalogue: what the traces carry, per span kind
# ---------------------------------------------------------------------------


def _value_text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, str):
        return value
    return json.dumps(value)


@dataclass
class _Field:
    """One field over the spans of one kind that carry it."""

    spans: int = 0
    values: Counter = field(default_factory=Counter)
    raw: Dict[str, Any] = field(default_factory=dict)
    numbers: List[float] = field(default_factory=list)
    text: bool = False
    """Some value is long text or a structure: not a value to pick by."""
    special: bool = False
    """A special field, such as the name: its values are never ids, however varied."""

    def add(self, value: Any) -> None:
        self.spans += 1
        if isinstance(value, (dict, list)) or (
            isinstance(value, str) and len(value) > VALUE_MAX_LENGTH
        ):
            self.text = True
            return
        shown = _value_text(value)
        self.values[shown] += 1
        self.raw.setdefault(shown, value)
        measured = number(value)
        if measured is not None:
            self.numbers.append(measured)

    @property
    def unique(self) -> bool:
        if self.special:
            return False
        return self.spans >= UNIQUE_MIN_SPANS and len(self.values) >= UNIQUE_RATIO * self.spans

    @property
    def numeric(self) -> bool:
        return bool(self.numbers) and len(self.numbers) == sum(self.values.values())

    @property
    def choices(self) -> bool:
        """Its values name things to pick by: short, not ids, not all numbers."""
        return not self.text and not self.unique and not self.numeric

    def merge(self, other: "_Field") -> None:
        self.spans += other.spans
        self.values.update(other.values)
        for shown, value in other.raw.items():
            self.raw.setdefault(shown, value)
        self.numbers.extend(other.numbers)
        self.text = self.text or other.text


@dataclass
class _Kind:
    spans: int = 0
    traces: set = field(default_factory=set)
    fields: Dict[str, _Field] = field(default_factory=dict)

    def add(self, trace_id: str, span: Span) -> None:
        self.spans += 1
        self.traces.add(trace_id)
        for special in _SPECIAL_KEYS:
            value = field_value(span, special)
            if value is not None:
                self.fields.setdefault(special.value, _Field(special=True)).add(value)
        for key, value in span.attributes.items():
            if value is not None:
                self.fields.setdefault(_catalogue_key(key), _Field()).add(value)


def _catalogue_key(key: str) -> str:
    """An attribute key as a condition names it: ``attributes.<key>`` when a special field
    has the same name."""
    return f"{ATTRIBUTE_PREFIX}{key}" if key in set(SpecialField) else key


def _field_key(name: str) -> str:
    """A condition's field as the catalogue keys it."""
    if name.startswith(ATTRIBUTE_PREFIX) and name[len(ATTRIBUTE_PREFIX) :] not in set(SpecialField):
        return name[len(ATTRIBUTE_PREFIX) :]
    return name


class TraceCatalogue:
    """The span kinds, names, attribute keys and values of a set of traces, as conditions
    read them (``field_value``), so a key or value is in the catalogue exactly when a
    condition on it can match."""

    def __init__(self, traces: Sequence[Trace]):
        self.traces = len(traces)
        self.kinds: Dict[str, _Kind] = {}
        self.turns = _Kind()
        """The turn roots alone: what a turn target's conditions read."""
        self.agents: Counter = Counter()
        for trace in traces:
            for _number, span, _root, _agents in _numbered(trace):
                self._add(trace.trace_id, span)
            for root in trace._turn_roots():
                self.turns.add(trace.trace_id, root)

    def _add(self, trace_id: str, span: Span) -> None:
        self.kinds.setdefault(span.kind, _Kind()).add(trace_id, span)
        if span.kind == AIAttributes.OPERATION_AGENT_INVOKE:
            name = field_value(span, SpecialField.NAME)
            if name:
                self.agents[name] += 1

    @property
    def empty(self) -> bool:
        return not self.kinds

    def merged(self, kinds: Iterable[str], key: str) -> Optional[_Field]:
        """``key`` over the spans of ``kinds`` together (``TURNS`` for the turn roots); None
        when none of them carries it."""
        found: Optional[_Field] = None
        for kind in kinds:
            entry = self.turns if kind == TURNS else self.kinds.get(kind)
            if entry is None or key not in entry.fields:
                continue
            if found is None:
                found = _Field(special=key in _SPECIAL_VALUES)
            found.merge(entry.fields[key])
        return found

    def carriers(self, key: str) -> List[str]:
        return [kind for kind, entry in self.kinds.items() if key in entry.fields]

    def for_prompt(self) -> Dict[str, Any]:
        """The catalogue as the prompt shows it."""
        kinds = sorted(self.kinds.items(), key=lambda kv: -kv[1].spans)[:PROMPT_KINDS]
        return {
            "traces": self.traces,
            "agents": [name for name, _ in self.agents.most_common(PROMPT_VALUES)],
            "replies": _fields_for_prompt(self.turns),
            "kinds": [self._kind_for_prompt(kind, entry) for kind, entry in kinds],
        }

    def _kind_for_prompt(self, kind: str, entry: _Kind) -> Dict[str, Any]:
        target = next((k.value for k, p in TARGETS.items() if p.span_kind == kind), None)
        return {
            "kind": kind,
            "target": target,
            "spans": entry.spans,
            "in_traces": len(entry.traces),
            "fields": _fields_for_prompt(entry),
        }


def _fields_for_prompt(entry: _Kind) -> List[Dict[str, Any]]:
    busiest = sorted(entry.fields.items(), key=lambda kv: -kv[1].spans)[:PROMPT_FIELDS]
    return [_field_for_prompt(key, found, entry.spans) for key, found in busiest]


def _field_for_prompt(key: str, found: _Field, spans: int) -> Dict[str, Any]:
    shown: Dict[str, Any] = {"field": key, "set_on": f"{found.spans / spans:.0%}"}
    if found.numeric:
        shown["number_range"] = [min(found.numbers), max(found.numbers)]
    elif found.choices:
        shown["values"] = [value for value, _ in found.values.most_common(PROMPT_VALUES)]
    else:
        shown["values"] = "free text or ids: only exists or not_exists"
    return shown


# ---------------------------------------------------------------------------
# The model's answer
# ---------------------------------------------------------------------------


def _ask_for_every_field(schema: Dict[str, Any]) -> None:
    # Gemini leaves optional fields out; required, it answers them.
    schema["required"] = list(schema.get("properties", {}))


class DescribedCondition(BaseModel):
    model_config = ConfigDict(json_schema_extra=_ask_for_every_field)

    field: str = Field(
        description=(
            "A field the catalogue lists for the span kind the target judges, exactly as "
            "listed: kind, name, span_name, duration_ms, status or an attribute key."
        )
    )
    op: DescribeOp  # type: ignore[valid-type]
    values: List[str] = Field(
        description=(
            "Values exactly as the catalogue lists them: one for ==, != and the number "
            "comparisons, one or more for in and not_in, none for exists and not_exists."
        )
    )


class DescribedPhrase(BaseModel):
    model_config = ConfigDict(json_schema_extra=_ask_for_every_field)

    phrase: str = Field(description="The words of the description this reads, as written.")
    conditions: List[DescribedCondition]
    within: str = Field(
        description=(
            "An agent from the catalogue's agents when the phrase says which agent the "
            "spans run inside; empty otherwise."
        )
    )


class NotMappedPhrase(BaseModel):
    model_config = ConfigDict(json_schema_extra=_ask_for_every_field)

    phrase: str = Field(description="The words of the description, as written.")
    reason: str = Field(description="Why the catalogue can't express it, in one sentence.")


class DescribedTarget(BaseModel):
    """The answer the model gives: what to judge, and each phrase read or not."""

    model_config = ConfigDict(json_schema_extra=_ask_for_every_field)

    on: TargetKind = Field(
        description=(
            "One of the targets the prompt lists. A step's own preset (tool_call, retrieval, "
            "model_call, agent, guardrail) whenever the description is about one kind of step, "
            "even when the catalogue lists none of its spans; span only across kinds."
        )
    )
    phrases: List[DescribedPhrase]
    not_mapped: List[NotMappedPhrase]


# ---------------------------------------------------------------------------
# What comes back
# ---------------------------------------------------------------------------


class PhraseReading(BaseModel):
    """How one phrase was read: "refund or cancellation" as "each tool call named
    `issue_refund` or `cancel_order`", found in ``matching_traces`` of the traces read."""

    phrase: str
    reading: str
    matching_traces: Optional[int] = None
    notes: List[str] = []
    """What was left out of the phrase's reading, such as a value no span carries."""


class UnmappedPhrase(BaseModel):
    phrase: str
    reason: str


class TargetDescription(BaseModel):
    """A target read from a description. ``target`` is None when nothing the description
    asks for can be judged in the traces read; ``problem`` then says why."""

    target: Optional[Target] = None
    target_summary: Optional[str] = None
    readings: List[PhraseReading] = []
    not_mapped: List[UnmappedPhrase] = []
    traces: int = 0
    problem: Optional[str] = None
    preview: Optional[Dict[str, Any]] = None
    """What the target picks in the same traces, as ``Target.preview`` returns it; the
    platform fills it in."""


# ---------------------------------------------------------------------------
# Checking the answer against the catalogue
# ---------------------------------------------------------------------------


class _Unmapped(Exception):
    """A phrase the catalogue can't express; the message says why."""


@dataclass
class _Checked:
    phrase: str
    conditions: List[Condition]
    within: Optional[str]
    notes: List[str]


def _quoted(values: Iterable[Any], limit: int = 5) -> str:
    shown = [f"`{v}`" for v in list(values)[:limit]]
    return ", ".join(shown) if shown else "none"


def _noun(kinds: Sequence[str], plural: bool = True) -> str:
    if list(kinds) == [TURNS]:
        return "replies" if plural else "reply"
    nouns = {
        preset.noun[1 if plural else 0]
        for preset in TARGETS.values()
        if preset.span_kind is not None and preset.span_kind in kinds
    }
    if len(nouns) == 1 and len(kinds) == 1:
        return nouns.pop()
    span = "spans" if plural else "span"
    return f"{', '.join(f'`{k}`' for k in kinds)} {span}" if kinds else span


# The last part of a reported metadata key that names an agent (``…metadata.agent``).
_AGENT_KEY_PART = "agent"


class _Reader:
    """Checks the model's phrases against the catalogue for one target kind."""

    def __init__(self, on: TargetKind, catalogue: TraceCatalogue):
        self.on = on
        self.catalogue = catalogue
        self.kinds: List[str] = []

    def judged_kinds(self, phrases: Sequence[DescribedPhrase]) -> List[str]:
        """The span kinds the target judges: a preset's kind, the kinds a span target's
        conditions name (all seen kinds when none does), or the kinds of turn roots."""
        if self.on is TargetKind.REPLY:
            return [TURNS]
        if self.on in PER_SPAN and self.on is not TargetKind.SPAN:
            return [preset_of(self.on).span_kind]
        named = [
            span_kind_value(value)
            for phrase in phrases
            for c in phrase.conditions
            if _field_key(c.field.strip()) == SpecialField.KIND
            and c.op in (ConditionOp.EQ, ConditionOp.IN)
            for value in c.values
        ]
        seen = [kind for kind in named if kind in self.catalogue.kinds]
        return sorted(set(seen)) if named else sorted(self.catalogue.kinds)

    def check(self, phrase: DescribedPhrase) -> _Checked:
        if self.on not in PER_UNIT and (phrase.conditions or phrase.within.strip()):
            raise _Unmapped(f"{preset_of(self.on).label} is judged once, so it takes no conditions")
        notes: List[str] = []
        conditions = [self._condition(c, notes) for c in phrase.conditions]
        within = self._within(phrase.within.strip()) if phrase.within.strip() else None
        conditions, within = self._one_agent_reading(conditions, within, notes)
        if not conditions and within is None:
            raise _Unmapped("It maps onto no field the traces carry")
        return _Checked(phrase.phrase, conditions, within, notes)

    def _one_agent_reading(
        self, conditions: List[Condition], within: Optional[str], notes: List[str]
    ) -> Tuple[List[Condition], Optional[str]]:
        """An agent that runs as agent spans and is also reported in metadata is read one way,
        as inside it, whichever the model chose; a note says what that leaves out."""
        if self.on not in PER_SPAN:
            return conditions, within
        named = [
            c
            for c in conditions
            if c.op is ConditionOp.EQ
            and self._is_agent_key(c.field)
            and str(c.value) in self.catalogue.agents
            and str(c.value) == (within or str(c.value))
        ]
        if within is None and len(named) == 1:
            within = str(named[0].value)
        if within is None:
            return conditions, within
        conditions = [c for c in conditions if c not in named]
        reported = [
            key
            for key in self._agent_keys()
            if within in (self.catalogue.merged(self.kinds, key) or _Field()).values
        ]
        if reported:
            notes.append(
                f"`{within}` runs as an agent in these traces, so this reads as inside it; "
                f"steps that only report it in {_quoted(reported)} aren't picked"
            )
        return conditions, within

    @staticmethod
    def _is_agent_key(key: str) -> bool:
        return (
            key.startswith(REPORTED_METADATA_PREFIX) and key.rsplit(".", 1)[-1] == _AGENT_KEY_PART
        )

    def _agent_keys(self) -> List[str]:
        keys = {
            key
            for kind in self.kinds
            for key in (self.catalogue.kinds.get(kind) or _Kind()).fields
            if self._is_agent_key(key)
        }
        return sorted(keys)

    def _within(self, agent: str) -> str:
        if self.on not in PER_SPAN:
            raise _Unmapped(f"Only steps run inside an agent, not a {self.on.value}")
        if agent not in self.catalogue.agents:
            raise _Unmapped(
                f"No agent named `{agent}` ran in the last {self.catalogue.traces} traces; "
                f"agents seen: {_quoted(self.catalogue.agents)}"
            )
        return agent

    def _condition(self, described: DescribedCondition, notes: List[str]) -> Condition:
        op = ConditionOp(described.op)
        key = _field_key(described.field.strip())
        if key == SpecialField.KIND:
            if self.on is not TargetKind.SPAN:
                raise _Unmapped(
                    f"{preset_of(self.on).label} picks its spans' kind itself; a condition on "
                    "the kind would narrow it to nothing"
                )
            return self._kind_condition(op, described.values)
        found = self.catalogue.merged(self.kinds, key)
        if found is None:
            raise _Unmapped(self._missing_key(key))
        if op in VALUELESS_OPS:
            return Condition(field=key, op=op)
        if op in NUMERIC_OPS:
            return Condition(field=key, op=op, value=self._number(key, found, described.values))
        return Condition(field=key, op=op, value=self._picked(key, op, found, described, notes))

    def _missing_key(self, key: str) -> str:
        noun = _noun(self.kinds)
        elsewhere = [kind for kind in self.catalogue.carriers(key) if kind not in self.kinds]
        if elsewhere:
            return (
                f"`{key}` is set on {_noun(elsewhere)}, not on {noun}; a condition reads the "
                f"judged {_noun(self.kinds, plural=False)}'s own fields"
            )
        return f"No {noun} in the last {self.catalogue.traces} traces carries `{key}`"

    def _kind_condition(self, op: ConditionOp, values: List[str]) -> Condition:
        kinds = [span_kind_value(v) for v in values]
        unseen = [k for k in kinds if k not in self.catalogue.kinds]
        if unseen or not kinds or op not in _PICK_OPS:
            raise _Unmapped(
                f"No span of kind {_quoted(unseen or values)} in the last "
                f"{self.catalogue.traces} traces; kinds seen: {_quoted(self.catalogue.kinds)}"
            )
        one = op in _ONE_VALUE_OPS
        return Condition(field=SpecialField.KIND, op=op, value=kinds[0] if one else kinds)

    def _number(self, key: str, found: _Field, values: List[str]) -> float:
        value = number(values[0]) if len(values) == 1 else None
        if value is None or not found.numeric:
            raise _Unmapped(f"`{key}` is not a number the traces carry, so it can't be compared")
        return int(value) if value.is_integer() else value

    def _picked(
        self,
        key: str,
        op: ConditionOp,
        found: _Field,
        described: DescribedCondition,
        notes: List[str],
    ) -> Any:
        if not found.choices and not found.numeric:
            raise _Unmapped(f"`{key}` holds free text or ids, not values to pick by")
        lower = {shown.lower(): shown for shown in found.values}
        picked, unseen = [], []
        for value in described.values:
            shown = value if value in found.values else lower.get(value.strip().lower())
            (picked if shown is not None else unseen).append(shown or value)
        if op in _ONE_VALUE_OPS and (len(described.values) != 1 or unseen):
            raise _Unmapped(self._unseen(key, unseen or described.values, found))
        if not picked:
            raise _Unmapped(self._unseen(key, unseen, found))
        if unseen:
            notes.append(self._unseen(key, unseen, found))
        raw = [found.raw[shown] for shown in picked]
        return raw[0] if op in _ONE_VALUE_OPS else raw

    def _unseen(self, key: str, values: Sequence[str], found: _Field) -> str:
        seen = [value for value, _ in found.values.most_common(PROMPT_VALUES)]
        return (
            f"No {_noun(self.kinds, plural=False)} in the last {self.catalogue.traces} traces "
            f"has `{key}` {_quoted(values)}; seen: {_quoted(seen, PROMPT_VALUES)}"
        )


# ---------------------------------------------------------------------------
# Putting it together
# ---------------------------------------------------------------------------


def _named_preset(target: Target) -> Target:
    """A preset's names as the editor holds them: a condition on the kind's own name key
    (``ai.tool.name`` for tool calls) as one on ``name``, and a single name as ``name``,
    which "Which one?" shows."""
    if target.on not in PER_SPAN or target.on is TargetKind.SPAN or target.name:
        return target
    own_key = _OWN_NAME_KEY.get(preset_of(target.on).span_kind)
    where = [
        c.model_copy(update={"field": SpecialField.NAME.value})
        if own_key and _field_key(c.field) == own_key and c.op in CHOICE_OPS
        else c
        for c in target.where or ()
    ]
    rows = [
        c
        for c in where
        if c.field == SpecialField.NAME
        and (c.op is ConditionOp.EQ or (c.op is ConditionOp.IN and len(c.value) == 1))
    ]
    if len(rows) != 1:
        return target.model_copy(update={"where": where or None})
    name = rows[0].value if rows[0].op is ConditionOp.EQ else rows[0].value[0]
    rest = [c for c in where if c is not rows[0]]
    return target.model_copy(update={"name": str(name), "where": rest or None})


def _partial(on: TargetKind, checked: _Checked, kind_rows: List[Condition]) -> Optional[Target]:
    """The target one phrase alone makes, to count its traces and word it. A span target
    keeps the kinds the whole target names."""
    where = list(checked.conditions)
    if on is TargetKind.SPAN and not any(c.field == SpecialField.KIND for c in where):
        where = kind_rows + where
    try:
        return _named_preset(Target(on=on, where=where or None, within=checked.within))
    except (ValidationError, ValueError):
        return None


def _matching(target: Target, traces: Sequence[Trace]) -> int:
    return sum(1 for trace in traces if target.select(trace))


def _reading(
    on: TargetKind, checked: _Checked, kind_rows: List[Condition], traces: Sequence[Trace]
) -> PhraseReading:
    partial = _partial(on, checked, kind_rows)
    if partial is None:
        words = " and ".join(c.field for c in checked.conditions) or str(checked.within)
        return PhraseReading(phrase=checked.phrase, reading=words, notes=checked.notes)
    return PhraseReading(
        phrase=checked.phrase,
        reading=partial.describe(pass_rule=False),
        matching_traces=_matching(partial, traces),
        notes=checked.notes,
    )


def _step_asked(answer: DescribedTarget) -> TargetKind:
    """The preset a span target stands for when its kind conditions name one step kind."""
    if answer.on is not TargetKind.SPAN:
        return answer.on
    named = {
        span_kind_value(value)
        for phrase in answer.phrases
        for c in phrase.conditions
        if _field_key(c.field.strip()) == SpecialField.KIND
        for value in c.values
    }
    steps = [kind for kind, p in TARGETS.items() if p.span_kind in named and kind in PER_SPAN]
    return steps[0] if len(steps) == 1 and len(named) == 1 else answer.on


def _no_kind_problem(on: TargetKind, catalogue: TraceCatalogue) -> Optional[str]:
    preset = preset_of(on)
    if on not in PER_SPAN or on is TargetKind.SPAN or preset.span_kind in catalogue.kinds:
        return None
    return (
        f"The last {catalogue.traces} traces hold no {preset.noun[1]}, so there is nothing "
        f"to judge. {preset.hint}"
    )


def _widest(answer: DescribedTarget) -> List[NotMappedPhrase]:
    """The model's unmapped phrases, without one a longer one already holds."""
    words = [p.phrase.strip().lower() for p in answer.not_mapped]
    return [
        p
        for p, own in zip(answer.not_mapped, words, strict=True)
        if not any(own != other and own in other for other in words)
    ]


def _assemble(
    answer: DescribedTarget, catalogue: TraceCatalogue, traces: Sequence[Trace]
) -> TargetDescription:
    not_mapped = [UnmappedPhrase(phrase=p.phrase, reason=p.reason) for p in _widest(answer)]
    problem = _no_kind_problem(_step_asked(answer), catalogue)
    if problem:
        dropped = [UnmappedPhrase(phrase=p.phrase, reason=problem) for p in answer.phrases]
        return TargetDescription(
            not_mapped=dropped + not_mapped, traces=catalogue.traces, problem=problem
        )
    reader = _Reader(answer.on, catalogue)
    reader.kinds = reader.judged_kinds(answer.phrases)
    kept: List[_Checked] = []
    # The model reported these itself: a reading of the same phrase would be a guess.
    reported = {p.phrase.strip().lower() for p in answer.not_mapped}
    for phrase in answer.phrases:
        if phrase.phrase.strip().lower() in reported:
            continue
        try:
            checked = reader.check(phrase)
        except _Unmapped as e:
            not_mapped.append(UnmappedPhrase(phrase=phrase.phrase, reason=str(e)))
            continue
        agents = {c.within for c in kept if c.within}
        if checked.within and agents and checked.within not in agents:
            reason = "A target looks inside one agent, and another phrase named one already"
            not_mapped.append(UnmappedPhrase(phrase=phrase.phrase, reason=reason))
            continue
        kept.append(checked)
    if (answer.phrases or answer.not_mapped) and not kept:
        # A bare "each tool call" would judge what nobody asked for.
        problem = "No phrase of the description maps onto what the traces carry"
        return TargetDescription(not_mapped=not_mapped, traces=catalogue.traces, problem=problem)
    return _described(answer.on, kept, not_mapped, catalogue, traces)


def _described(
    on: TargetKind,
    kept: List[_Checked],
    not_mapped: List[UnmappedPhrase],
    catalogue: TraceCatalogue,
    traces: Sequence[Trace],
) -> TargetDescription:
    where = [c for checked in kept for c in checked.conditions]
    within = next((checked.within for checked in kept if checked.within), None)
    if on is TargetKind.SPAN and not any(c.field == SpecialField.KIND for c in where):
        problem = "Nothing in the description says which kind of span to judge"
        return TargetDescription(not_mapped=not_mapped, traces=catalogue.traces, problem=problem)
    try:
        target = _named_preset(Target(on=on, where=where or None, within=within))
    except (ValidationError, ValueError) as e:
        problem = (
            "Nothing in the description says which spans to judge"
            if on is TargetKind.SPAN and not where
            else f"The phrases read don't make a target: {e}"
        )
        return TargetDescription(not_mapped=not_mapped, traces=catalogue.traces, problem=problem)
    kind_rows = [c for c in where if c.field == SpecialField.KIND]
    return TargetDescription(
        target=target,
        target_summary=target.describe(),
        readings=[_reading(on, checked, kind_rows, traces) for checked in kept],
        not_mapped=not_mapped,
        traces=catalogue.traces,
    )


def _target_choices() -> List[Dict[str, Any]]:
    choices = [
        {"on": kind.value, "label": preset.label, "span_kind": preset.span_kind}
        for kind, preset in TARGETS.items()
    ]
    return choices + [{"on": TargetKind.SPAN.value, "label": "Custom spans", "span_kind": None}]


def _rejection(error: ValidationError) -> str:
    return "\n".join(
        f"- {'.'.join(str(p) for p in err['loc']) or 'answer'}: {err['msg']}"
        for err in error.errors()
    )


def _ask(model: Any, prompt: str) -> DescribedTarget:
    response = model.generate(prompt, schema=DescribedTarget)
    if isinstance(response, dict) and "error" in response:
        raise RuntimeError(str(response["error"]))
    data = response if isinstance(response, dict) else response.model_dump()
    # Providers differ in whether they hold the answer to the schema; this always does.
    return DescribedTarget.model_validate(data)


def _answer(model: Any, prompt: str) -> DescribedTarget:
    """The model's answer; one that breaks the schema goes back once with the reason."""
    try:
        return _ask(model, prompt)
    except ValidationError as e:
        logger.warning("Target description answer rejected, retrying:\n%s", _rejection(e))
        retry = (
            f"{prompt}\n\n## Your previous answer was rejected\n\n{_rejection(e)}\n\n"
            "Answer again with these fixed."
        )
    try:
        return _ask(model, retry)
    except ValidationError as e:
        raise DescriptionRejected(_rejection(e)) from e


def render_prompt(description: str, catalogue: TraceCatalogue) -> str:
    env = Environment(loader=FileSystemLoader(str(_ASSETS_DIR)), autoescape=False)
    return env.get_template("describe_target.jinja").render(
        description=description,
        targets=_target_choices(),
        ops=[op.value for op in DESCRIBE_OPS],
        catalogue=json.dumps(catalogue.for_prompt(), indent=1, default=str),
    )


def describe_target(description: str, traces: Sequence[Trace], model: Any) -> TargetDescription:
    """Read ``description`` as a target over ``traces`` with ``model``.

    Every condition in the result names a key and values some judged span in ``traces``
    carries; phrases that can't be expressed so are in ``not_mapped`` with the reason.

    Raises:
        NoTracesToRead: ``traces`` hold no span.
        DescriptionRejected: the model's answer broke its schema twice.
        RuntimeError: the model answered with an error.
    """
    description = description.strip()
    if not description:
        raise ValueError("Describe what the metric should judge")
    catalogue = TraceCatalogue(traces)
    if catalogue.empty:
        raise NoTracesToRead("There are no recent traces to read the description against")
    prompt = render_prompt(description[:DESCRIPTION_MAX_LENGTH], catalogue)
    answer = _answer(model, prompt)
    described = _assemble(answer, catalogue, traces)
    refused = _refused(answer, described, catalogue)
    if not refused:
        return described
    # The checks refused phrases the model read: send them back once with the reasons.
    retry = f"{prompt}\n\n## Phrases your previous answer could not keep\n\n" + "\n".join(
        f'- "{p.phrase}": {p.reason}' for p in refused
    )
    retry += (
        "\n\nAnswer again. Map these with fields the judged kind carries and values listed "
        "for them, or put them in not_mapped."
    )
    try:
        again = _assemble(_answer(model, retry), catalogue, traces)
    except DescriptionRejected:
        return described
    return again if len(again.readings) > len(described.readings) else described


def _refused(
    answer: DescribedTarget, described: TargetDescription, catalogue: TraceCatalogue
) -> List[UnmappedPhrase]:
    """Phrases worth a second reading: those the checks refused, and those the model left
    unmapped though one of their words is a value the judged spans carry ("internal")."""
    reported = {p.phrase.strip().lower() for p in answer.not_mapped}
    values = _judged_values(answer.on, catalogue)
    return [
        p
        for p in described.not_mapped
        if p.phrase.strip().lower() not in reported or _words(p.phrase) & values
    ]


def _words(text: str) -> set:
    return set(re.findall(r"[a-z0-9_]{3,}", text.lower()))


def _judged_values(on: TargetKind, catalogue: TraceCatalogue) -> set:
    """The short choice values the spans a preset judges carry, lower-cased."""
    kind = preset_of(on).span_kind if on in PER_SPAN else None
    entry = catalogue.turns if on is TargetKind.REPLY else catalogue.kinds.get(kind or "")
    if entry is None:
        return set()
    return {
        value.lower() for found in entry.fields.values() if found.choices for value in found.values
    }
