"""MCP reads stay small and never run with arguments the tool does not take."""

import json

import pytest

from rhesis.backend.app.mcp_server.tools import (
    MAX_LIST_RESPONSE_CHARS,
    apply_query_overrides,
    format_list_response,
    format_unknown,
    request_body,
    take_query,
    unknown_arguments,
)

pytestmark = pytest.mark.unit

LIST_OP = {
    "method": "GET",
    "has_body": False,
    "page_size": 20,
    "parameters": [
        {"name": "test_run_id", "in": "path"},
        {"name": "$filter", "in": "query"},
        {"name": "skip", "in": "query"},
        {"name": "limit", "in": "query"},
    ],
}


class TestPageSize:
    def test_a_smaller_limit_is_kept(self):
        query, _, page_size = apply_query_overrides({"limit": 1}, LIST_OP)
        assert page_size == 1 and query["limit"] == 2

    def test_a_larger_limit_is_capped_at_the_page_size(self):
        query, _, page_size = apply_query_overrides({"limit": 500}, LIST_OP)
        assert page_size == 20 and query["limit"] == 21

    @pytest.mark.parametrize("limit", [0, -3, "many", None])
    def test_a_meaningless_limit_is_ignored(self, limit):
        _, _, page_size = apply_query_overrides({"limit": limit}, LIST_OP)
        assert page_size == 20


class TestListSizeCap:
    def test_rows_that_would_pass_the_cap_go_to_the_next_page(self):
        # A run carries its test set, endpoint and project: 18 of them were ~47,000 tokens.
        rows = [{"id": str(i), "nested": "x" * 4_800} for i in range(18)]
        formatted = format_list_response(rows, page_size=20, current_skip=0)

        page = formatted["_pagination"]
        assert len(json.dumps(formatted["results"])) <= MAX_LIST_RESPONSE_CHARS
        assert 0 < page["returned"] < 18
        assert page["has_more"] is True
        assert page["next_skip"] == page["returned"]
        assert "$select" in page["hint"]

    def test_a_small_page_is_not_cut(self):
        formatted = format_list_response([{"id": "1"}, {"id": "2"}], 20, 0)
        assert formatted["_pagination"] == {"returned": 2, "has_more": False}

    def test_a_single_huge_row_is_still_returned(self):
        formatted = format_list_response([{"id": "1", "big": "x" * 50_000}], 20, 0)
        assert formatted["_pagination"]["returned"] == 1


class TestFilterName:
    @pytest.mark.parametrize("key", ["filter", "$filter"])
    def test_both_spellings_reach_the_query(self, key):
        arguments = {key: "name eq 'x'"}
        assert take_query(arguments, LIST_OP) == {"$filter": "name eq 'x'"}
        assert arguments == {}


class TestUnknownArguments:
    def test_leftovers_on_a_tool_without_a_body_are_named(self):
        assert unknown_arguments({"project_id": "p", "limit2": 1}, LIST_OP) == [
            "limit2",
            "project_id",
        ]

    def test_a_tool_with_a_body_takes_the_rest_as_its_body(self):
        assert unknown_arguments({"name": "x"}, {**LIST_OP, "has_body": True}) == []

    def test_the_refusal_lists_what_the_tool_takes(self):
        detail = json.loads(format_unknown("list_test_runs", ["project_id"], LIST_OP))["detail"]
        assert "does not take project_id, so nothing was run" in detail
        assert "It takes: filter, limit, skip, test_run_id." in detail


def test_leftover_arguments_are_the_body():
    assert request_body({"baseline": "auto"}, {"has_body": True}) == {"baseline": "auto"}


def test_a_post_with_only_optional_fields_still_sends_a_body():
    # compare_runs called with just its path param answered 422 "Field required".
    assert request_body({}, {"has_body": True}) == {}


def test_a_get_sends_no_body():
    assert request_body({}, {"has_body": False}) is None
