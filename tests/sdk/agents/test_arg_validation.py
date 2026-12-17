"""Tests for pre-dispatch tool argument checks."""

import pytest

from rhesis.sdk.agents.arg_validation import (
    find_missing_arguments,
    find_placeholder_ids,
    parse_encoded_arguments,
)

# Mirrors the real create_test_set_bulk schema closely enough to exercise
# the nested-item path that produced most of the server 422s.
BULK_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "test_set_type": {"type": "string"},
        "tests": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "requirement": {"type": "string"},
                    "category": {"type": "string"},
                    "topic": {"type": "string"},
                    "prompt": {
                        "anyOf": [
                            {
                                "type": "object",
                                "properties": {"content": {"type": "string"}},
                                "required": ["content"],
                            },
                            {"type": "null"},
                        ]
                    },
                },
                "required": ["requirement", "category", "topic"],
            },
        },
    },
    "required": ["name", "test_set_type", "tests"],
}


def _test_item(**overrides):
    item = {"requirement": "b", "category": "c", "topic": "t"}
    item.update(overrides)
    return item


@pytest.mark.unit
class TestFindMissingArguments:
    def test_no_schema_is_a_no_op(self):
        assert find_missing_arguments({"anything": 1}, None) is None
        assert find_missing_arguments({}, {}) is None

    def test_valid_payload_passes(self):
        args = {"name": "n", "test_set_type": "Multi-Turn", "tests": [_test_item()]}
        assert find_missing_arguments(args, BULK_SCHEMA) is None

    def test_missing_top_level_field(self):
        args = {"name": "n", "tests": [_test_item()]}
        error = find_missing_arguments(args, BULK_SCHEMA)
        assert error is not None
        assert "test_set_type" in error

    def test_missing_item_field_is_located_by_index(self):
        args = {
            "name": "n",
            "test_set_type": "Single-Turn",
            "tests": [_test_item(), {"requirement": "b"}],
        }
        error = find_missing_arguments(args, BULK_SCHEMA)
        assert error is not None
        assert "tests[1].category" in error
        assert "tests[1].topic" in error

    def test_nested_object_required_field(self):
        args = {
            "name": "n",
            "test_set_type": "Single-Turn",
            "tests": [_test_item(prompt={"language_code": "en"})],
        }
        error = find_missing_arguments(args, BULK_SCHEMA)
        assert error is not None
        assert "tests[0].prompt.content" in error

    def test_empty_arguments_get_a_distinct_message(self):
        """The silently-dropped-payload case must not read like a normal miss."""
        error = find_missing_arguments({}, BULK_SCHEMA)
        assert error is not None
        assert "No arguments were received" in error
        assert "name" in error

    def test_only_first_items_are_checked(self):
        """Bulk payloads are sampled, not scanned end to end."""
        args = {
            "name": "n",
            "test_set_type": "Single-Turn",
            "tests": [_test_item() for _ in range(20)] + [{"requirement": "b"}],
        }
        assert find_missing_arguments(args, BULK_SCHEMA) is None

    def test_null_counts_as_missing(self):
        args = {"name": None, "test_set_type": "Single-Turn", "tests": [_test_item()]}
        error = find_missing_arguments(args, BULK_SCHEMA)
        assert error is not None
        assert "name" in error

    def test_loose_enum_values_are_not_rejected(self):
        """The API normalises casing, so local checks must not second-guess it."""
        args = {"name": "n", "test_set_type": "multi_turn", "tests": [_test_item()]}
        assert find_missing_arguments(args, BULK_SCHEMA) is None

    def test_empty_list_is_left_to_the_server(self):
        args = {"name": "n", "test_set_type": "Single-Turn", "tests": []}
        assert find_missing_arguments(args, BULK_SCHEMA) is None


@pytest.mark.parametrize(
    "value",
    [
        "c6369ce8-9c3b-4720-82a6-4d153db14fd4",
        "4bf92f3577b34da6a3ce929d0e0e4736",
        "V1StGXR8_Z5jdHi6B-myT",  # nano_id
    ],
)
def test_real_ids_pass(value):
    assert find_placeholder_ids({"metric_id": value, "name": "pending"}) is None


@pytest.mark.parametrize(
    "value", ["pending_id_resolution", "<metric id>", "TBD", "--------", "{{metric_1}}"]
)
def test_placeholder_ids_are_rejected(value):
    """A placeholder sent before the metric existed came back as a raw 422."""
    error = find_placeholder_ids({"metric_id": value})
    assert error is not None and "later step" in error


# The shape that produced the 422: config is declared an object, and the model
# hands it back as the JSON string it was taught to write by the outer payload.
METRIC_SCHEMA = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "config": {"type": "object"},
        "tags": {"type": "array"},
        "threshold": {"type": "number"},
        "target": {"anyOf": [{"type": "object"}, {"type": "string"}]},
    },
    "required": ["name"],
}


def test_an_encoded_object_is_decoded():
    args = {"name": "Tone", "config": '{"threshold": 0.5}'}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == ["config"]
    assert args["config"] == {"threshold": 0.5}


def test_an_encoded_array_is_decoded():
    args = {"name": "Tone", "tags": '["safety", "tone"]'}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == ["tags"]
    assert args["tags"] == ["safety", "tone"]


def test_an_object_sent_as_an_object_is_left_alone():
    args = {"name": "Tone", "config": {"threshold": 0.5}}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == []
    assert args["config"] == {"threshold": 0.5}


@pytest.mark.parametrize(
    "value",
    [
        "not json at all",
        "{broken",
        '"just a string"',
        "null",
        "[1, 2]",  # parses, but the schema says object
    ],
)
def test_a_string_that_is_not_the_declared_type_is_left_alone(value):
    """Validation reports it; guessing at the intent here would mangle it."""
    args = {"name": "Tone", "config": value}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == []
    assert args["config"] == value


def test_a_field_with_alternatives_is_left_alone():
    """``target`` accepts a string, so the string may be exactly what was meant."""
    args = {"name": "Tone", "target": '{"kind": "span"}'}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == []
    assert args["target"] == '{"kind": "span"}'


def test_a_plain_string_field_is_left_alone():
    args = {"name": "Tone", "description": "{not meant as json}"}

    assert parse_encoded_arguments(args, METRIC_SCHEMA) == []


@pytest.mark.parametrize("schema", [None, {}, {"type": "object"}, "nonsense"])
def test_no_usable_schema_changes_nothing(schema):
    args = {"config": '{"threshold": 0.5}'}

    assert parse_encoded_arguments(args, schema) == []
    assert args["config"] == '{"threshold": 0.5}'


def test_no_arguments_changes_nothing():
    assert parse_encoded_arguments({}, METRIC_SCHEMA) == []


def test_a_type_declared_as_a_list_is_left_alone():
    """``dict.get`` on a list key raises, which would take down the whole step."""
    schema = {"properties": {"config": {"type": ["object", "null"]}}}
    args = {"config": '{"threshold": 0.5}'}

    assert parse_encoded_arguments(args, schema) == []
    assert args["config"] == '{"threshold": 0.5}'
