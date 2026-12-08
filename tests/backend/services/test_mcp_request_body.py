"""The JSON body an MCP tool call sends, for the MCP server and the Architect alike."""

from rhesis.backend.app.mcp_server.tools import request_body


def test_leftover_arguments_are_the_body():
    assert request_body({"baseline": "auto"}, {"has_body": True}) == {"baseline": "auto"}


def test_a_post_with_only_optional_fields_still_sends_a_body():
    # compare_runs called with just its path param answered 422 "Field required".
    assert request_body({}, {"has_body": True}) == {}


def test_a_get_sends_no_body():
    assert request_body({}, {"has_body": False}) is None
