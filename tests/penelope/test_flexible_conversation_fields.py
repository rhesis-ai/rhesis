"""The conversation id is found under any of the names targets use for it."""

import pytest

from rhesis.penelope.conversation import (
    CONVERSATION_FIELD_NAMES,
    extract_conversation_id,
    get_conversation_field_name,
)


@pytest.mark.parametrize("field", CONVERSATION_FIELD_NAMES)
def test_every_field_name_is_found(field):
    data = {"message": "Hello", field: "id-1"}

    assert get_conversation_field_name(data) == field
    assert extract_conversation_id(data) == "id-1"


@pytest.mark.parametrize(
    "data, field, value",
    [
        ({"thread_id": "t", "session_id": "s", "conversation_id": "c"}, "conversation_id", "c"),
        ({"chat_id": "ch", "session_id": "s"}, "session_id", "s"),
        ({"conversation_id": "", "session_id": "s"}, "session_id", "s"),
        ({"conversation_id": None, "thread_id": "t"}, "thread_id", "t"),
        ({"message": "Hello"}, None, None),
        ({}, None, None),
    ],
)
def test_the_first_field_with_a_value_wins(data, field, value):
    assert get_conversation_field_name(data) == field
    assert extract_conversation_id(data) == value
