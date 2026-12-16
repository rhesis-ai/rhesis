"""MCP tool arguments are refused with the field and the expected shape, so a coding agent can
fix the call in one try. Checked against the real tools' input schemas."""

import pytest

from rhesis.backend.app.mcp_server.validation import input_problem

_METRIC = {"name": "Accuracy", "evaluation_prompt": "Judge it", "score_type": "binary"}
_TEST = {"requirement": "Correct prices", "category": "Accuracy", "topic": "Pricing"}


@pytest.fixture(scope="module")
def schemas():
    from rhesis.backend.app.main import app
    from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

    tools, _ = build_tools_and_operations(app)
    return {tool.name: tool.inputSchema for tool in tools}


def test_arguments_that_fit_pass(schemas):
    assert input_problem(_METRIC, schemas["create_metric"]) is None


def test_a_wrong_type_names_the_field_and_the_shape(schemas):
    problem = input_problem({**_METRIC, "evaluation_steps": 3}, schemas["create_metric"])
    assert problem == (
        "Input validation error: evaluation_steps: expected a string, or a list of strings, "
        "got a number"
    )


def test_steps_as_a_list_fit(schemas):
    assert (
        input_problem({**_METRIC, "evaluation_steps": ["Read", "Score"]}, schemas["create_metric"])
        is None
    )


def test_a_plain_string_prompt_fits(schemas):
    body = {"name": "Set", "test_set_type": "Single-Turn", "tests": [{**_TEST, "prompt": "Hi?"}]}
    assert input_problem(body, schemas["create_test_set_bulk"]) is None


def test_a_nested_problem_gives_its_path(schemas):
    body = {"name": "Set", "test_set_type": "Single-Turn", "tests": [{**_TEST, "prompt": 5}]}
    problem = input_problem(body, schemas["create_test_set_bulk"])
    assert problem == (
        "Input validation error: tests[0].prompt: expected an object with content, "
        "or a string, got a number"
    )


def test_a_missing_field_is_named(schemas):
    problem = input_problem(
        {"evaluation_prompt": "x", "score_type": "binary"}, schemas["create_metric"]
    )
    assert problem == "Input validation error: arguments: 'name' is required"
