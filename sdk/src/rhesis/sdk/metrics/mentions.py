"""The expected values a judge's text can name, written ``{{ expected.response }}``.

Naming one gives it to the judge and requires it: a test without it is not applicable, and no
model is called.

    Metric(
        name="Right tools",
        evaluation_prompt="Did the agent make the calls in {{ expected.tool_calls }}?",
        categories=["yes", "no"],
        passing_categories=["yes"],
    )

Anything else in braces is text, as it was before names existed.
"""

import json
import re
from enum import StrEnum
from typing import Any, Iterable, Iterator, List, Optional, Sequence, Tuple

from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.expectations import Expectations, ExpectedToolCall


class Mention(StrEnum):
    """An expected value a judge can name. Its field on ``Expectations`` follows the dot."""

    RESPONSE = "expected.response"
    TOOL_CALLS = "expected.tool_calls"
    GOAL = "expected.goal"
    RESTRICTIONS = "expected.restrictions"

    @property
    def field(self) -> str:
        return self.value.removeprefix("expected.")


#: The judge settings that can name values.
MENTIONING_TEXT = ("evaluation_prompt", "evaluation_steps", "reasoning", "evaluation_examples")

_MENTION = re.compile(r"\{\{\s*(expected(?:\.\w+)*)\s*\}\}")
#: What the judge reads in place of each name.
_WORDS = {
    Mention.RESPONSE: "the expected response",
    Mention.TOOL_CALLS: 'the "Expected tool calls" below',
    Mention.GOAL: 'the "Expected goal" below',
    Mention.RESTRICTIONS: 'the "Restrictions" below',
}


def _words(texts: Iterable[Any]) -> List[str]:
    found = [word for text in texts if isinstance(text, str) for word in _MENTION.findall(text)]
    return list(dict.fromkeys(found))


def mentions(texts: Iterable[Any]) -> List[Mention]:
    """The values ``texts`` name, in order."""
    known = set(Mention)
    return [Mention(word) for word in _words(texts) if word in known]


def mention_problems(texts: Iterable[Any]) -> Iterator[str]:
    """A sentence for each ``{{ expected... }}`` in ``texts`` that names nothing."""
    from rhesis.sdk.metrics.metric_input import did_you_mean

    names = [name.value for name in Mention]
    for word in _words(texts):
        if word not in names:
            hint = did_you_mean(word, names) or f" Choose from {', '.join(names)}."
            yield f"{{{{ {word} }}}} is not something a test expects.{hint}"


def fill(text: Optional[str], goal: Optional[str] = None) -> Optional[str]:
    """``text`` as the judge reads it: each name in words that point at its value. ``goal`` is
    where the judge already has the goal, if it does."""
    words = {**_WORDS, Mention.GOAL: goal} if goal else _WORDS
    known = set(Mention)
    return text and _MENTION.sub(
        lambda found: words[Mention(found[1])] if found[1] in known else found[0], text
    )


def missing(names: Sequence[Mention], expectations: Optional[Expectations]) -> Optional[str]:
    """Why a judge naming ``names`` can't judge this; None when every value is there."""
    for name in names:
        if name is Mention.TOOL_CALLS:
            absent = expectations is None or _expected_calls(expectations) is None
        else:
            absent = not (getattr(expectations, name.field, None) or "").strip()
        if absent:
            return f"There is no expected {_noun(name)} to compare with."
    return None


def _noun(name: Mention) -> str:
    return name.field.replace("_", " ")


def expected_text(
    names: Sequence[Mention], trace: Trace, expectations: Expectations, goal_shown: bool = False
) -> str:
    """The named values the judge isn't already shown, as sections of its prompt. It always has
    the expected response, and the goal when ``goal_shown``, so neither is repeated."""
    sections = []
    if Mention.GOAL in names and not goal_shown:
        sections.append(f"Expected goal:\n{expectations.goal}")
    if Mention.RESTRICTIONS in names:
        sections.append(f"Restrictions (what the agent must not do):\n{expectations.restrictions}")
    if Mention.TOOL_CALLS in names:
        sections.append(_tool_calls_text(_expected_calls(expectations) or [], trace))
    return "\n\n".join(sections)


def _expected_calls(
    expectations: Expectations,
) -> Optional[List[Tuple[str, List[ExpectedToolCall]]]]:
    """The expected calls, under a heading for each turn when the test lists them by turn;
    None when it doesn't say."""
    if expectations.tool_calls is not None:
        return [("", expectations.tool_calls)]
    per_turn = enumerate(expectations.tool_calls_per_turn or (), start=1)
    return [(f"  Turn {n}:", calls) for n, calls in per_turn if calls is not None] or None


def _call(name: str, arguments: Any) -> str:
    return f"  {name}" if arguments is None else f"  {name}({json.dumps(arguments, default=str)})"


def _tool_calls_text(groups: List[Tuple[str, List[ExpectedToolCall]]], trace: Trace) -> str:
    """The expected calls, how to compare them, and the calls made as one plain list, which
    judges find missing calls in far more often than in a conversation."""
    rule = (
        "each must be made, as many times as it is listed; arguments that are not listed do "
        "not matter"
        if any(calls for _, calls in groups)
        else "the agent should call no tools at all"
    )
    lines = [f"Expected tool calls ({rule}):"]
    for heading, calls in groups:
        lines += [heading] if heading else []
        lines += [_call(call.name, call.arguments) for call in calls] or ["  No calls"]
    made = [_call(call["name"], call.get("arguments")) for call in trace.tool_calls]
    lines += ["", "Tool calls the agent made, without their results:", *(made or ["  No calls"])]
    return "\n".join(lines)
