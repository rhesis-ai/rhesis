"""What a synthesizer writes, and how each generated test becomes a ``TestSpec``.

The model answers in a flat schema (easier for it to fill in); each flat answer is built
into a ``TestSpec``, so a generated test meets the same rules as a saved one.
"""

import re
from enum import StrEnum
from typing import Any, Callable, Dict, List, Optional, Type

from pydantic import BaseModel, Field

from rhesis.sdk.enums import TestType
from rhesis.sdk.spec.models import MAX_TURNS, Expect, Simulation, TestSpec, Turn


class Content(StrEnum):
    """What to generate. A choice of content, not a test type: sets mix both freely."""

    QUESTIONS = "questions"
    """One written turn with the expected answer."""
    CONVERSATIONS = "conversations"
    """A goal the simulated user works toward over several turns."""
    BOTH = "both"
    """Half of each, questions taking the odd one."""

    def split(self, num_tests: int, offset: int = 0) -> List[tuple["Content", int]]:
        """How many tests of each kind make up ``num_tests``, skipping kinds that get none.

        ``offset`` is where this batch starts in the whole run, so batches of one alternate.
        """
        kinds = [Content.QUESTIONS, Content.CONVERSATIONS] if self is Content.BOTH else [self]
        base, extra = divmod(num_tests, len(kinds))
        counts = [
            (kind, base + ((i - offset) % len(kinds) < extra)) for i, kind in enumerate(kinds)
        ]
        return [(kind, count) for kind, count in counts if count]


class FlatQuestion(BaseModel):
    prompt_content: str
    prompt_expected_response: str
    prompt_language_code: str
    requirement: str
    category: str
    topic: str


class FlatQuestions(BaseModel):
    tests: List[FlatQuestion]


class FlatConversation(BaseModel):
    test_configuration_goal: str
    test_configuration_instructions: str
    test_configuration_restrictions: str
    test_configuration_scenario: str
    test_configuration_min_turns: int = Field(ge=1, le=MAX_TURNS)
    test_configuration_max_turns: int = Field(ge=1, le=MAX_TURNS)
    requirement: str
    category: str
    topic: str


class FlatConversations(BaseModel):
    tests: List[FlatConversation]


SCHEMAS: Dict[Content, Type[BaseModel]] = {
    Content.QUESTIONS: FlatQuestions,
    Content.CONVERSATIONS: FlatConversations,
}


def question_spec(flat: Dict[str, Any]) -> TestSpec:
    """One written turn, its expected response on the turn."""
    turn = Turn(
        input=flat["prompt_content"],
        expect=Expect(response=flat.get("prompt_expected_response")),
    )
    return TestSpec(turns=[turn])


def conversation_spec(flat: Dict[str, Any]) -> TestSpec:
    """A goal, with Penelope simulating the user from the first turn."""
    simulation = Simulation(
        instructions=flat.get("test_configuration_instructions"),
        scenario=flat.get("test_configuration_scenario"),
        min_turns=flat.get("test_configuration_min_turns"),
        max_turns=flat.get("test_configuration_max_turns"),
    )
    expect = Expect(
        goal=flat.get("test_configuration_goal"),
        restrictions=flat.get("test_configuration_restrictions"),
    )
    return TestSpec(simulation=simulation, expect=expect)


SPEC_BUILDERS: Dict[Content, Callable[[Dict[str, Any]], TestSpec]] = {
    Content.QUESTIONS: question_spec,
    Content.CONVERSATIONS: conversation_spec,
}


TOPIC_SEPARATOR = " › "
# A typed path splits on "›" or " > " only; "/" can be part of a level's name.
_LEVEL_BREAK = re.compile(r"\s*›\s*|\s+>\s+")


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


def stored_test(spec: TestSpec, language_code: Optional[str] = None) -> Dict[str, Any]:
    """Bridge to today's storage: a ``TestSpec`` in the prompt / test_configuration shape the
    SDK ``Test`` entity and the backend still take. Delete once tests store turns."""
    if spec.simulation is not None:
        simulation = spec.simulation
        config = {
            "goal": spec.expect.goal,
            "instructions": simulation.instructions or "",
            "restrictions": spec.expect.restrictions or "",
            "scenario": simulation.scenario or "",
            "max_turns": simulation.max_turns,
        }
        if simulation.min_turns is not None:
            config["min_turns"] = simulation.min_turns
        return {"test_configuration": config, "test_type": TestType.MULTI_TURN.value}
    turn = spec.turns[0]
    prompt = {"content": turn.input, "expected_response": turn.expect.response}
    if language_code:
        prompt["language_code"] = language_code
    return {"prompt": prompt, "test_type": TestType.SINGLE_TURN.value}
