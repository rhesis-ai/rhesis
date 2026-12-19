"""Request fields an earlier API had: a request that still sends one gets a 422 naming what
replaced it, instead of the field being dropped in silence."""

from typing import Any, ClassVar, Mapping

from pydantic import BaseModel, model_validator

#: The old test shape's fields and what replaced each.
REPLACED_TEST_FIELDS: Mapping[str, str] = {
    "prompt": "turns: each turn's input, with expect.response for the expected answer",
    "prompt_id": "turns",
    "test_type": "simulation: a test with a simulation is simulated, one without runs its turns",
    "test_type_id": "simulation",
    "test_configuration": (
        "simulation (instructions, scenario, min_turns, max_turns) and expect (goal, "
        "restrictions, tool_calls)"
    ),
    "category": "topic: the category is the topic path's first level",
    "priority": "tags: tag the test, such as priority:high",
    "status_id": "tags: tag the test, such as needs-review",
}


class RefusesReplaced(BaseModel):
    """Refuses each field of ``replaced_fields`` a request sends."""

    replaced_fields: ClassVar[Mapping[str, str]] = {}

    @model_validator(mode="before")
    @classmethod
    def _refuse_replaced(cls, data: Any) -> Any:
        if isinstance(data, Mapping):
            sent = [
                f"{field} was replaced by {by}"
                for field, by in cls.replaced_fields.items()
                if field in data
            ]
            if sent:
                raise ValueError("; ".join(sent) + ". Upgrade rhesis-sdk if it sent this.")
        return data


class RefusesOldTestFields(RefusesReplaced):
    replaced_fields = REPLACED_TEST_FIELDS


#: A test set's old type: a set holds scripted and simulated tests alike.
REPLACED_TEST_SET_FIELDS: Mapping[str, str] = {
    "test_set_type": "the tests' own shape: a set holds scripted and simulated tests alike",
    "test_set_type_id": "the tests' own shape",
}


class RefusesOldTestSetFields(RefusesReplaced):
    replaced_fields = REPLACED_TEST_SET_FIELDS
