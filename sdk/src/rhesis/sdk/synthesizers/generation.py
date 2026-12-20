"""What a synthesizer writes, and how each generated test becomes a ``TestSpec``.

The model answers in one flat schema (easier for it to fill in) whichever facet it writes;
each flat answer is built into a ``TestSpec``, so a generated test meets the same rules as a
saved one.
"""

import re
from enum import StrEnum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

from rhesis.sdk.spec.models import MAX_TURNS, Expect, Facet, Simulation, TestSpec, Turn


class GenerationFacet(StrEnum):
    """Which tests to write. Sets mix scripted and simulated tests freely."""

    SCRIPTED = Facet.SCRIPTED.value
    """Written turns, each with its expected response: usually one, more when needed."""
    SIMULATED = Facet.SIMULATED.value
    """A goal the simulated user works toward."""
    BOTH = "both"
    """Half of each, scripted taking the odd one."""

    def split(self, num_tests: int, offset: int = 0) -> List[tuple[Facet, int]]:
        """How many tests of each facet make up ``num_tests``, skipping facets that get none.

        ``offset`` is where this batch starts in the whole run, so batches of one alternate.
        """
        facets = (
            [Facet.SCRIPTED, Facet.SIMULATED]
            if self is GenerationFacet.BOTH
            else [Facet(self.value)]
        )
        base, extra = divmod(num_tests, len(facets))
        counts = [
            (facet, base + ((i - offset) % len(facets) < extra)) for i, facet in enumerate(facets)
        ]
        return [(facet, count) for facet, count in counts if count]


class FlatTurn(BaseModel):
    input: str
    expected_response: Optional[str]


class FlatTest(BaseModel):
    """One generated test. Scripted tests fill ``turns``; simulated ones the rest."""

    turns: List[FlatTurn]
    goal: Optional[str]
    instructions: Optional[str]
    restrictions: Optional[str]
    scenario: Optional[str]
    min_turns: Optional[int] = Field(ge=1, le=MAX_TURNS)
    max_turns: Optional[int] = Field(ge=1, le=MAX_TURNS)
    # The language the user (written or simulated) writes in.
    language_code: str
    requirement: str
    category: str
    topic: str


class FlatTests(BaseModel):
    tests: List[FlatTest]


def build_spec(flat: Dict[str, Any], facet: Facet) -> TestSpec:
    """The ``TestSpec`` a flat answer describes. ``facet`` says which of its fields count."""
    if facet is Facet.SCRIPTED:
        turns = [
            Turn(input=turn.get("input"), expect=Expect(response=turn.get("expected_response")))
            for turn in flat.get("turns") or []
        ]
        return TestSpec(turns=turns)
    simulation = Simulation(
        instructions=flat.get("instructions"),
        scenario=flat.get("scenario"),
        min_turns=flat.get("min_turns"),
        max_turns=flat.get("max_turns"),
    )
    expect = Expect(goal=flat.get("goal"), restrictions=flat.get("restrictions"))
    return TestSpec(simulation=simulation, expect=expect)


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
