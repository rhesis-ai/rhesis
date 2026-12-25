"""What a synthesizer writes, and how each generated test becomes a ``TestSpec``.

The model answers in one flat schema (easier for it to fill in) whether or not the test has
a simulation; each flat answer is built into a ``TestSpec``, so a generated test meets the
same rules as a saved one.
"""

import re
from enum import StrEnum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.sdk.spec.models import (
    MAX_MESSAGES,
    Expect,
    Message,
    MessageRole,
    ReplyExpect,
    Simulation,
    TestSpec,
)


class Simulations(StrEnum):
    """Which generated tests have a simulation. A set mixes both freely."""

    NONE = "none"
    """Written messages, each with its expected reply: usually one, more when needed."""
    ALL = "all"
    """A goal the simulated user works toward."""
    MIXED = "mixed"
    """Half of each, the ones without a simulation taking the odd one."""

    @classmethod
    def _missing_(cls, value: Any) -> Optional["Simulations"]:
        # The values before tests were one kind.
        return {"scripted": cls.NONE, "simulated": cls.ALL, "both": cls.MIXED}.get(value)

    def split(self, num_tests: int, offset: int = 0) -> List[tuple[bool, int]]:
        """How many tests with and without a simulation make up ``num_tests``, as
        ``(simulated, count)``, skipping either that gets none.

        ``offset`` is where this batch starts in the whole run, so batches of one alternate.
        """
        kinds = [False, True] if self is Simulations.MIXED else [self is Simulations.ALL]
        base, extra = divmod(num_tests, len(kinds))
        counts = [
            (simulated, base + ((i - offset) % len(kinds) < extra))
            for i, simulated in enumerate(kinds)
        ]
        return [(simulated, count) for simulated, count in counts if count]


class FlatMessage(BaseModel):
    input: str
    expected_response: Optional[str]


class FlatTest(BaseModel):
    """One generated test. Tests without a simulation fill ``messages``; the rest the
    simulation fields."""

    messages: List[FlatMessage]
    goal: Optional[str]
    instructions: Optional[str]
    restrictions: Optional[str]
    scenario: Optional[str]
    min_messages: Optional[int] = Field(ge=1, le=MAX_MESSAGES)
    max_messages: Optional[int] = Field(ge=1, le=MAX_MESSAGES)
    # The language the user (written or simulated) writes in.
    language_code: str
    requirement: str
    category: str
    topic: str


class FlatTests(BaseModel):
    tests: List[FlatTest]


def build_spec(flat: Dict[str, Any], simulated: bool) -> TestSpec:
    """The ``TestSpec`` a flat answer describes. ``simulated`` says which of its fields count."""
    if not simulated:
        written = flat.get("messages") or []
        messages = [Message(role=MessageRole.USER, content=m.get("input")) for m in written]
        replies = [ReplyExpect(response=m.get("expected_response")) for m in written]
        while replies and not replies[-1].says_anything():
            replies.pop()
        return TestSpec(messages=messages, expect=Expect(replies=replies))
    simulation = Simulation(
        goal=flat.get("goal"),
        restrictions=flat.get("restrictions"),
        instructions=flat.get("instructions"),
        scenario=flat.get("scenario"),
        min_messages=flat.get("min_messages"),
        max_messages=flat.get("max_messages"),
    )
    return TestSpec(simulation=simulation)


TOPIC_SEPARATOR = " › "
# A typed path splits on "›" or " > " only; "/" can be part of a level's name.
_LEVEL_BREAK = re.compile(r"›|\s+>\s+")


def topic_levels(path: Optional[str]) -> List[str]:
    """The levels of a typed topic path (``Harmful › Jailbreak``)."""
    return [part.strip() for part in _LEVEL_BREAK.split(path or "") if part.strip()]


def topic_path(category: Optional[str], topic: Optional[str]) -> Optional[str]:
    """One topic path with the category as its first level (``Harmful › Jailbreak``)."""
    levels = topic_levels(topic)
    first = (category or "").strip()
    if first and levels[:1] != [first]:
        levels.insert(0, first)
    return TOPIC_SEPARATOR.join(levels) or None


def topic_category(topic: Optional[str]) -> Optional[str]:
    """The category a topic path names: its first level."""
    return next(iter(topic_levels(topic)), None)


def generated_test(spec: TestSpec, language_code: Optional[str] = None) -> Dict[str, Any]:
    """A generated ``TestSpec`` as the fields of a test, ready for ``Test`` or the API."""
    test = spec.model_dump(mode="json", exclude_none=True)
    if language_code:
        test["language_code"] = language_code
    return test
