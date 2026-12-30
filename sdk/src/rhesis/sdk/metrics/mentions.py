"""Names a question asks for, written ``{{ expected }}``.

A judge always gets what it judges and, for a turn, the messages before it. A name in its
question adds something and requires it: a unit without it is not applicable, and no model is
called.

    Metric(
        name="Right tools",
        target="conversation",
        evaluation_prompt="Did the agent make the calls in {{ expected.tool_calls }}?",
        categories=["yes", "no"],
        passing_categories=["yes"],
    )

A question naming no expected value is given what rhesis-sdk 0.24.0 gave it, the expected
response included. One naming some is given only those.
"""

import json
import re
from enum import StrEnum
from typing import Any, Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

from rhesis.sdk.entities.trace import Span, Trace, TraceTurn
from rhesis.sdk.metrics.arguments import expected_responses, judged_turns, turn_blocks
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall
from rhesis.telemetry.attributes import AIAttributes

#: The most characters of one value of a step or a call.
_VALUE_MAX_CHARS = 2_000
#: The most characters of the messages before a turn. The oldest are left out first.
BEFORE_MAX_CHARS = 20_000

_MENTION = re.compile(r"\{\{\s*([A-Za-z_][\w.]*)\s*\}\}")
#: Anything written like a name, so a misspelled one is refused. JSON in braces isn't.
_LIKE_A_MENTION = re.compile(r"\{\{\s*([A-Za-z_][^{}\"'\n:]*?)\s*\}\}")


class Mention(StrEnum):
    """What a question can ask for."""

    EXPECTED = "expected"
    """Everything the test expects of what is judged."""
    EXPECTED_RESPONSE = "expected.response"
    EXPECTED_TOOL_CALLS = "expected.tool_calls"
    EXPECTED_CONTEXT = "expected.context"
    EXPECTED_GOAL = "expected.goal"
    EXPECTED_RESTRICTIONS = "expected.restrictions"
    INPUT = "input"
    OUTPUT = "output"
    BEFORE = "before"
    TOOL_CALLS = "tool_calls"
    CONTEXT = "context"
    MODEL_CALLS = "model_calls"
    AGENTS = "agents"
    GUARDRAILS = "guardrails"
    CHANGES = "changes"


EXPECTED_PARTS = (
    Mention.EXPECTED_RESPONSE,
    Mention.EXPECTED_TOOL_CALLS,
    Mention.EXPECTED_CONTEXT,
    Mention.EXPECTED_GOAL,
    Mention.EXPECTED_RESTRICTIONS,
)
#: Names that belong to one turn, which a whole conversation has many of.
_OF_ONE_TURN = (Mention.INPUT, Mention.OUTPUT, Mention.BEFORE)
#: What a turn or conversation is judged on. An empty reply is judged, not passed over.
_JUDGED = (Mention.INPUT, Mention.OUTPUT)
#: Names given as a list of the unit's steps of one kind.
_STEPS = {
    Mention.MODEL_CALLS: AIAttributes.OPERATION_LLM_INVOKE,
    Mention.AGENTS: AIAttributes.OPERATION_AGENT_INVOKE,
    Mention.GUARDRAILS: AIAttributes.OPERATION_GUARDRAIL,
    Mention.CHANGES: AIAttributes.OPERATION_EFFECT_CHANGE,
}
#: What the judge reads in place of each name.
_WORDS = {
    Mention.EXPECTED: 'everything under "Expected" below',
    Mention.EXPECTED_RESPONSE: 'the "Expected response" below',
    Mention.EXPECTED_TOOL_CALLS: 'the "Expected tool calls" below',
    Mention.EXPECTED_CONTEXT: 'the "Expected context" below',
    Mention.EXPECTED_GOAL: 'the "Expected goal" below',
    Mention.EXPECTED_RESTRICTIONS: 'the "Restrictions" below',
    Mention.INPUT: "the user's message",
    Mention.OUTPUT: "the agent's reply",
    Mention.BEFORE: "the messages before it",
    Mention.TOOL_CALLS: "the tool calls the agent made",
    Mention.CONTEXT: "the context the agent retrieved",
    Mention.MODEL_CALLS: 'the "Model calls" below',
    Mention.AGENTS: 'the "Agents" below',
    Mention.GUARDRAILS: 'the "Guardrail checks" below',
    Mention.CHANGES: 'the "Changes" below',
}
_TITLES = {
    Mention.EXPECTED_RESPONSE: "Expected response",
    Mention.EXPECTED_GOAL: "Expected goal",
    Mention.EXPECTED_RESTRICTIONS: "Restrictions (what the agent must not do)",
    Mention.INPUT: "The user's message in this turn",
    Mention.OUTPUT: "The agent's reply in this turn",
    Mention.BEFORE: "Messages before this turn",
    Mention.TOOL_CALLS: "Tool calls the agent made in this turn",
    Mention.CONTEXT: "Context the agent retrieved in this turn",
    Mention.MODEL_CALLS: "Model calls",
    Mention.AGENTS: "Agents",
    Mention.GUARDRAILS: "Guardrail checks",
    Mention.CHANGES: "Changes",
}
#: Words people may type for a name that exists.
_MEANT = {
    "documents": Mention.CONTEXT,
    "retrievals": Mention.CONTEXT,
    "retrieved_context": Mention.CONTEXT,
    "response": Mention.OUTPUT,
    "reply": Mention.OUTPUT,
    "goal": Mention.EXPECTED_GOAL,
    "restrictions": Mention.EXPECTED_RESTRICTIONS,
    "expected.documents": Mention.EXPECTED_CONTEXT,
    "expected.retrievals": Mention.EXPECTED_CONTEXT,
}


# ---------------------------------------------------------------------------
# Reading a question
# ---------------------------------------------------------------------------


def _words(texts: Iterable[Any], pattern: re.Pattern = _MENTION) -> List[str]:
    found = [word for text in texts if isinstance(text, str) for word in pattern.findall(text)]
    return list(dict.fromkeys(found))


def mentions(*texts: Optional[str]) -> List[Mention]:
    """The names ``texts`` ask for, in order. A word that isn't one is left as text: a metric
    saved before may hold any."""
    known = set(Mention)
    return [Mention(word) for word in _words(texts) if word in known]


def mention_problems(texts: Iterable[Any], target: Optional[str] = None) -> Iterator[str]:
    """What is wrong with the names in ``texts``, for a metric judging ``target`` (a target's
    kind, or None when it isn't known)."""
    from rhesis.sdk.metrics.targets import PER_SPAN, TargetKind

    whole = target in (TargetKind.CONVERSATION, TargetKind.RUN)
    for word in _words(texts, _LIKE_A_MENTION):
        shown = f"{{{{ {word} }}}}"
        if word not in set(Mention):
            yield f"{shown} is not something a judge can be given.{_suggestion(word)}"
        elif whole and word in _OF_ONE_TURN:
            yield f'{shown} belongs to one turn, so it needs target="turn"'
        elif target in PER_SPAN and word.startswith(Mention.EXPECTED):
            yield (
                f"{shown} can't be used here: a test expects nothing of a single step, so it "
                'needs target="turn" or target="conversation"'
            )


def judge_problems(cls: Any, texts: Iterable[Any], target: Optional[str] = None) -> List[str]:
    """``mention_problems`` of a metric of class ``cls``. Only a judge's braces are names;
    those of other metrics are text."""
    takes = getattr(cls, "TAKES_NAMES", None)
    if takes is None:
        return []
    if takes:
        return list(mention_problems(texts, target))
    return [
        f"{cls.__name__} can't be given {{{{ {name} }}}}. It already reads the whole path and "
        "the expected tool calls; for anything else, use a NumericJudge or CategoricalJudge"
        for name in mentions(*texts)
    ]


def _suggestion(word: str) -> str:
    from rhesis.sdk.metrics.metric_input import did_you_mean
    from rhesis.sdk.metrics.targets import TargetKind

    if word in list(TargetKind):
        return f' To judge it, set target="{word}".'
    if word in _MEANT:
        return f" Did you mean {_MEANT[word].value!r}?"
    names = [name.value for name in Mention]
    return did_you_mean(word, names) or f" Choose from {', '.join(names)}."


def compares_with_test(names: Iterable[Mention]) -> bool:
    """Whether any of ``names`` is something a test expects."""
    return any(name.startswith(Mention.EXPECTED) for name in names)


def fill(text: Optional[str]) -> Optional[str]:
    """``text`` as the judge reads it: each name in words that point at what it is given."""
    if not text:
        return text
    known = set(Mention)
    return _MENTION.sub(lambda m: _WORDS[Mention(m[1])] if m[1] in known else m[0], text)


# ---------------------------------------------------------------------------
# What a name stands for
# ---------------------------------------------------------------------------


def before_text(turns: Sequence[TraceTurn], limit: int = BEFORE_MAX_CHARS) -> str:
    """The messages of ``turns`` within ``limit`` characters. The oldest are left out first,
    and the text says how many."""
    from rhesis.sdk.metrics.trace_text import cut_text

    blocks = turn_blocks(turns, [None] * len(turns), details=False)
    room, kept = limit, len(turns)
    while kept and len(blocks[kept - 1]) + 2 <= room:
        kept -= 1
        room -= len(blocks[kept]) + 2
    if turns and kept == len(turns):  # even the last turn is too long on its own
        kept -= 1
        blocks[kept] = cut_text(blocks[kept], limit)[0]
    note = [f"({kept} earlier turn{'' if kept == 1 else 's'} left out)"] if kept else []
    return "\n\n".join([*note, *blocks[kept:]])


def _value(value: Any) -> str:
    from rhesis.sdk.metrics.trace_text import cut_text

    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return cut_text(text, _VALUE_MAX_CHARS)[0]


def _call(name: str, arguments: Any) -> str:
    if arguments is None:
        return f"  {name}"
    if not isinstance(arguments, dict):
        return f"  {name}({_value(arguments)})"
    given = (f"{key}: {_value(json.dumps(item, default=str))}" for key, item in arguments.items())
    return f"  {name}({', '.join(given)})"


def _expected_calls(expectations: Expectations) -> Optional[List[Tuple[str, Any]]]:
    """The expected calls under their turn's heading: one list with no heading for the test's
    own; None when it doesn't say."""
    if expectations.tool_calls is not None:
        return [("", expectations.tool_calls)]
    replies = enumerate(expectations.replies or (), start=1)
    calls = [(f"  Turn {n}:", r.tool_calls) for n, r in replies if r.tool_calls is not None]
    return calls or None


def _expected_calls_text(groups: List[Tuple[str, List[ExpectedToolCall]]], trace: Trace) -> str:
    """The expected calls, how to compare them, and the calls made as one plain list. Judges
    given that list found missing calls far more often than from the conversation alone."""
    if any(calls for _, calls in groups):
        rule = (
            "each must be made, as many times as it is listed; arguments that are not listed "
            "do not matter"
        )
    else:
        rule = "the agent should call no tools at all"
    lines = [f"Expected tool calls ({rule}):"]
    for heading, calls in groups:
        lines += [heading] if heading else []
        lines += [_call(call.name, call.arguments) for call in calls] or ["  No calls"]
    made = [_call(call["name"], call.get("arguments")) for call in trace.tool_calls]
    lines += ["", "Tool calls the agent made, without their results:", *(made or ["  No calls"])]
    return "\n".join(lines)


def _expected_response_text(trace: Trace, expectations: Expectations) -> Optional[str]:
    turns = judged_turns(trace)
    said = [
        (number, text)
        for number, text in enumerate(expected_responses(turns, expectations), start=1)
        if text and text.strip()
    ]
    if not said:
        return None
    if len(turns) == 1:
        return f"{_TITLES[Mention.EXPECTED_RESPONSE]}: {said[0][1]}"
    lines = [f"  Turn {number}: {text}" for number, text in said]
    return "\n".join([f"{_TITLES[Mention.EXPECTED_RESPONSE]}, by turn:", *lines])


def _expected_context_text(trace: Trace, expectations: Expectations) -> Optional[str]:
    turns = judged_turns(trace)
    lines = []
    for number, turn in enumerate(turns, start=1):
        for text in expectations.reply(turn.place).context or ():
            lines.append(f"  Turn {number}: {text}" if len(turns) > 1 else f"  {text}")
    lines = lines or [f"  {text}" for text in expectations.context or ()]
    if not lines:
        return None
    title = "Expected context (each text should be in the context the agent retrieved)"
    return "\n".join([f"{title}:", *lines])


def _expected_part(
    name: Mention, trace: Trace, expectations: Optional[Expectations]
) -> Optional[str]:
    if expectations is None:
        return None
    if name is Mention.EXPECTED_RESPONSE:
        return _expected_response_text(trace, expectations)
    if name is Mention.EXPECTED_TOOL_CALLS:
        groups = _expected_calls(expectations)
        return None if groups is None else _expected_calls_text(groups, trace)
    if name is Mention.EXPECTED_CONTEXT:
        return _expected_context_text(trace, expectations)
    goal = name is Mention.EXPECTED_GOAL
    text = expectations.goal if goal else expectations.restrictions
    return f"{_TITLES[name]}: {text}" if text and text.strip() else None


def _step(span: Span) -> str:
    from rhesis.sdk.metrics.targets import _name

    lines = [f"  {_name(span) or span.kind}"]
    for label, value in (("in", span.input), ("out", span.output)):
        if value not in (None, ""):
            lines.append(f"    {label}: {_value(value)}")
    return "\n".join(lines)


def _around(trace: Trace) -> Trace:
    """The turn a judged step sits in; anything else judged is its own."""
    return trace._turn_around or trace


def _happened(name: Mention, trace: Trace) -> Optional[str]:
    """What happened under ``name``, as text; None when nothing did."""
    around = _around(trace)
    if name is Mention.BEFORE:
        return before_text(trace._turns_before) or None
    if name is Mention.TOOL_CALLS:
        calls = [_call(call["name"], call.get("arguments")) for call in around.tool_calls]
        return "\n".join(calls) or None
    if name is Mention.CONTEXT:
        return "\n".join(f"  {_value(text)}" for text in around.context) or None
    if name in _STEPS:
        return "\n".join(_step(span) for span in around.spans(kind=_STEPS[name])) or None
    value = around.input if name is Mention.INPUT else around.output
    return None if value in (None, "") else _value(value)


def _shown_already(name: Mention, trace: Trace) -> bool:
    """Whether what is judged shows ``name`` without a section of its own. A step shows only
    itself; a turn or conversation shows its messages, context and tool calls."""
    return trace._turn_around is None and name not in _STEPS


def _expected_names(name: Mention, trace: Trace) -> Tuple[Mention, ...]:
    """``expected`` as its parts. The goal is the whole conversation's, so one turn isn't
    held to it."""
    if name is not Mention.EXPECTED:
        return (name,)
    return tuple(
        part for part in EXPECTED_PARTS if part is not Mention.EXPECTED_GOAL or not trace._is_unit
    )


def missing(
    names: Sequence[Mention], trace: Trace, expectations: Optional[Expectations]
) -> Optional[str]:
    """Why the metric can't judge this: the first name it asks for that isn't there."""
    for name in names:
        if name in _JUDGED and trace._turn_around is None:
            continue
        if name.startswith(Mention.EXPECTED):
            parts = _expected_names(name, trace)
            if all(_expected_part(part, trace, expectations) is None for part in parts):
                what = name.value.removeprefix("expected").strip(".").replace("_", " ")
                return (
                    f"The test doesn't say the expected {what}."
                    if what
                    else ("The test doesn't say what is expected.")
                )
        elif _happened(name, trace) is None and not _is_expected(name, names, trace, expectations):
            return _ABSENT.get(name) or f"No {name.value.replace('_', ' ')} here."
    return None


#: What happened, and what a test says of it.
_EXPECTED_OF = {
    Mention.TOOL_CALLS: Mention.EXPECTED_TOOL_CALLS,
    Mention.CONTEXT: Mention.EXPECTED_CONTEXT,
}


def _is_expected(
    name: Mention, names: Sequence[Mention], trace: Trace, expectations: Optional[Expectations]
) -> bool:
    """Whether the question compares ``name`` with what the test expects of it. An agent that
    made none of the expected calls is then judged for it, not passed over."""
    part = _EXPECTED_OF.get(name)
    asked = part is not None and (part in names or Mention.EXPECTED in names)
    return asked and _expected_part(part, trace, expectations) is not None


_ABSENT = {
    Mention.INPUT: "There is no user message here.",
    Mention.OUTPUT: "There is no reply here.",
    Mention.BEFORE: "This is the first turn, so nothing comes before it.",
    Mention.CONTEXT: "No context was retrieved here.",
}


def sections(names: Sequence[Mention], trace: Trace, expectations: Optional[Expectations]) -> str:
    """What ``names`` add to what the judge reads. Nothing already shown is given again."""
    found: Dict[Mention, str] = {}
    for name in names:
        if name.startswith(Mention.EXPECTED):
            for part in _expected_names(name, trace):
                text = _expected_part(part, trace, expectations)
                if text is not None:
                    found[part] = text
        elif not _shown_already(name, trace):
            found[name] = f"{_TITLES[name]}:\n{_happened(name, trace)}"
    parts = [text for name, text in found.items() if name in EXPECTED_PARTS]
    if Mention.EXPECTED in names and parts:
        parts.insert(0, "Expected")
    return "\n\n".join([*parts, *(t for name, t in found.items() if name not in EXPECTED_PARTS)])
