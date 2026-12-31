"""Tests that mcp_tools.yaml contains expected tools and valid structure."""

import importlib.util
import json
import re
from pathlib import Path
from typing import ClassVar

import pytest
import yaml

_REPO_ROOT = Path(__file__).resolve().parents[3]
_MCP_TOOLS_YAML = _REPO_ROOT / "apps/backend/src/rhesis/backend/app/mcp_server/mcp_tools.yaml"
_MCP_SCHEMA_PY = _REPO_ROOT / "apps/backend/src/rhesis/backend/app/mcp_server/schema.py"


def load_tool_configs():
    with open(_MCP_TOOLS_YAML) as f:
        return yaml.safe_load(f).get("tools", [])


def _load_schema_module():
    spec = importlib.util.spec_from_file_location("mcp_schema_module", _MCP_SCHEMA_PY)
    assert spec and spec.loader, f"Could not load schema module from {_MCP_SCHEMA_PY}"
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.unit
class TestExploreEndpointInMcpTools:
    def test_explore_endpoint_in_yaml(self):
        names = [tc["name"] for tc in load_tool_configs()]
        assert "explore_endpoint" in names

    def test_explore_endpoint_is_post(self):
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        cfg = configs["explore_endpoint"]
        assert cfg["method"].upper() == "POST"
        assert "/explore" in cfg["path"]

    def test_explore_endpoint_requires_confirmation(self):
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        assert configs["explore_endpoint"].get("requires_confirmation") is True

    def test_explore_endpoint_has_strategy_and_goal_params(self):
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["explore_endpoint"]
        params = cfg.get("parameters", {})
        assert "strategy" in params
        assert "goal" in params


@pytest.mark.unit
class TestInputSchemaPropertyNames:
    def test_dollar_prefixed_params_are_sanitized(self):
        build_input_schema = _load_schema_module().build_input_schema
        operation = {
            "parameters": [
                {"name": "$filter", "in": "query", "schema": {"type": "string"}},
                {"name": "$select", "in": "query", "schema": {"type": "string"}},
                {"name": "source_id", "in": "path", "required": True},
            ]
        }
        schema = build_input_schema(operation, {}, {})
        props = schema["properties"]
        assert "filter" in props and "$filter" not in props
        assert "select" in props and "$select" not in props
        assert schema["required"] == ["source_id"]

    def test_yaml_override_keyed_by_sanitized_name_applies(self):
        build_input_schema = _load_schema_module().build_input_schema
        operation = {
            "parameters": [
                {"name": "$filter", "in": "query", "schema": {"type": "string"}},
            ]
        }
        schema = build_input_schema(operation, {}, {"filter": {"description": "search by title"}})
        assert schema["properties"]["filter"]["description"] == "search by title"


@pytest.mark.unit
class TestNewMcpToolsPresent:
    NEW_TOOLS = frozenset(
        {
            "get_test_set",
            "list_test_set_tests",
            "get_endpoint",
            "get_metric",
            "create_source",
            "update_metric",
            "remove_requirement_from_metric",
            "update_test_set",
            "get_test",
            "update_test",
            "get_requirement",
            "get_test_set_last_run",
            "get_test_set_metrics",
            "get_project",
        }
    )

    def test_new_tools_in_yaml(self):
        names = {tc["name"] for tc in load_tool_configs()}
        missing = self.NEW_TOOLS - names
        assert not missing, f"Missing tools: {sorted(missing)}"


@pytest.mark.unit
class TestTagMcpToolsPresent:
    TAG_TOOLS = frozenset({"list_tags", "assign_tag"})

    def test_tag_tools_in_yaml(self):
        names = {tc["name"] for tc in load_tool_configs()}
        missing = self.TAG_TOOLS - names
        assert not missing, f"Missing tag tools: {sorted(missing)}"

    def test_assign_tag_path_and_method(self):
        by_name = {tc["name"]: tc for tc in load_tool_configs()}
        cfg = by_name["assign_tag"]
        assert cfg["method"].upper() == "POST"
        assert cfg["path"] == "/tags/{entity_type}/{entity_id}"

    def test_list_tags_default_query_select(self):
        by_name = {tc["name"]: tc for tc in load_tool_configs()}
        cfg = by_name["list_tags"]
        assert cfg.get("default_query", {}).get("$select") == "id,name"

    def test_assign_tag_requires_confirmation(self):
        by_name = {tc["name"]: tc for tc in load_tool_configs()}
        assert by_name["assign_tag"].get("requires_confirmation") is True


@pytest.mark.unit
class TestListAnnotationsTool:
    """The annotations tool is how the architect sees human feedback."""

    def _cfg(self):
        return {tc["name"]: tc for tc in load_tool_configs()}["list_annotations"]

    def test_list_annotations_in_yaml(self):
        names = {tc["name"] for tc in load_tool_configs()}
        assert "list_annotations" in names

    def test_list_annotations_is_read_only_get(self):
        cfg = self._cfg()
        assert cfg["method"].upper() == "GET"
        # GET gets readOnlyHint automatically, so it must not be confirmation-gated.
        assert "requires_confirmation" not in cfg

    def test_list_annotations_path_has_trailing_slash(self):
        # Must match the OpenAPI path key exactly or the tool is silently skipped.
        assert self._cfg()["path"] == "/annotations/"

    def test_list_annotations_declares_page_size(self):
        page_size = self._cfg().get("page_size")
        assert page_size is not None
        # peek-ahead sends limit=page_size+1, which must stay within the
        # endpoint's le=100 cap.
        assert page_size + 1 <= 100

    def test_list_annotations_description_documents_scoping(self):
        description = self._cfg()["description"]
        for token in ("test_run_id", "entity_type", "test_result_id", "trace_db_id"):
            assert token in description, f"description should explain {token}"

    def test_list_annotations_input_schema_exposes_filters(self):
        """Build the schema from the real app so a path/param drift fails here."""
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        by_name = {t.name: t for t in tools}
        assert "list_annotations" in by_name, (
            "tool absent — path likely does not match any OpenAPI route"
        )

        props = by_name["list_annotations"].inputSchema["properties"]
        for param in (
            "test_run_id",
            "entity_type",
            "resolved",
            "rating",
            "target_type",
            "search",
            "skip",
        ):
            assert param in props, f"{param} missing from tool schema"

        # page_size means the server owns pagination.
        assert "limit" not in props
        assert operations["list_annotations"]["method"] == "GET"

    def test_list_annotations_is_readonly_hinted(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        tool = {t.name: t for t in tools}["list_annotations"]
        assert tool.annotations.readOnlyHint is True
        assert tool.annotations.destructiveHint is False


@pytest.mark.unit
class TestAnnotationWriteTools:
    """Reading annotations is not enough; the architect can record one too.

    These are the only annotation tools that write, so the confirmation gate
    and the target shape are what matter here.
    """

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    @pytest.mark.parametrize("name", ["get_annotation", "create_annotation", "update_annotation"])
    def test_the_tool_resolves_against_a_real_route(self, name):
        """A path that matches no OpenAPI route makes the tool vanish silently."""
        by_name, _ = self._built()
        assert name in by_name, f"{name} absent — path likely matches no route"

    @pytest.mark.parametrize("name", ["create_annotation", "update_annotation"])
    def test_writes_are_confirmation_gated(self, name):
        assert self._cfg(name).get("requires_confirmation") is True

    @pytest.mark.parametrize("name", ["create_annotation", "update_annotation"])
    def test_writes_are_not_hinted_read_only(self, name):
        by_name, _ = self._built()
        assert by_name[name].annotations.readOnlyHint is not True

    def test_get_annotation_is_read_only(self):
        cfg = self._cfg("get_annotation")
        assert cfg["method"].upper() == "GET"
        assert "requires_confirmation" not in cfg

    def test_create_exposes_the_parent_and_the_verdict(self):
        by_name, operations = self._built()
        props = by_name["create_annotation"].inputSchema["properties"]
        for param in ("entity_type", "entity_id", "status_id", "comments", "target"):
            assert param in props, f"{param} missing from create_annotation schema"
        assert operations["create_annotation"]["method"] == "POST"

    def test_create_warns_off_the_flat_target_shape(self):
        """Responses carry target flat; sending that on a write is ignored.

        A model copying `target_type` from a list_annotations row into a create
        call would land an annotation on the whole entity instead of the metric
        it named, with no error, so the parameter doc has to say so.
        """
        target_doc = self._cfg("create_annotation")["parameters"]["target"]["description"]
        assert "target_type" in target_doc
        assert "metric" in target_doc and "Turn 2" in target_doc

    def test_create_says_whose_judgement_it_is(self):
        """An annotation is attributed to a person, not to the model."""
        description = self._cfg("create_annotation")["description"]
        assert "own initiative" in description or "own opinion" in description

    def test_create_says_it_overrides_the_parent(self):
        description = self._cfg("create_annotation")["description"]
        assert "OVERRIDES" in description or "overrides" in description

    def test_update_documents_the_author_only_rule(self):
        description = self._cfg("update_annotation")["description"]
        assert "author" in description

    def test_the_odata_filter_override_is_keyed_without_the_dollar(self):
        """Overrides are matched on the sanitized property name.

        Keyed as `$filter`, the description is dropped AND a second bogus
        `$filter` property appears next to the real `filter` one, so the tool
        advertises two filters and documents neither.
        """
        params = self._cfg("list_annotations")["parameters"]
        assert "filter" in params
        assert "$filter" not in params

        by_name, _ = self._built()
        props = by_name["list_annotations"].inputSchema["properties"]
        assert "$filter" not in props
        assert "named parameters" in props["filter"]["description"]


@pytest.mark.unit
class TestToolsReturningWhatAPersonWrote:
    """A tool that hands back someone's words has to say not to invent them.

    Issue #2402: asked for the reviews on a test run, the Architect reported
    none of the real ones and wrote some of its own. Fabricated reviewer
    feedback is worse than an empty answer, because it is attributed to a
    named colleague and nothing in the reply marks it as invented.

    The prompt now forbids it, but the prompt is the Architect's alone. Any
    MCP client reads only the tool description, so the rule has to live there
    too. This is the check that the next such tool gets it: comments, tasks
    and tuning judgements are all the same shape, and whoever exposes one will
    not think of this bug.
    """

    # Tools whose response carries free text a person wrote, attributed to
    # them. Add to this when a new one is exposed rather than relaxing the
    # assertion -- the point is that the list grows with the surface.
    PERSON_AUTHORED: ClassVar[set[str]] = {
        "list_annotations",
        "get_annotation",
        "list_requirement_examples",
    }

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    @pytest.mark.parametrize("name", sorted(PERSON_AUTHORED))
    def test_the_description_forbids_reporting_what_was_not_returned(self, name):
        description = self._cfg(name)["description"]
        assert "never report an annotation that is not in the response" in description.replace(
            "\n", " "
        ).replace("  ", " "), f"{name} should forbid reporting rows it did not return"

    @pytest.mark.parametrize("name", sorted(PERSON_AUTHORED))
    def test_the_description_says_to_quote_rather_than_paraphrase(self, name):
        """A paraphrase puts words in a named person's mouth as surely as an
        invention does."""
        description = self._cfg(name)["description"].replace("\n", " ")
        assert "quote comments" in description
        assert "user.name" in description

    def test_the_list_tool_says_an_empty_result_is_the_answer(self):
        """The failure mode is a void being filled, so emptiness needs to read
        as a finding rather than as a gap."""
        description = self._cfg("list_annotations")["description"].replace("\n", " ")
        assert "empty result means nobody has annotated it" in description


@pytest.mark.unit
class TestEmptyListResponsesSayTheyAreEmpty:
    """The server side of the same problem.

    A bare [] is a void, and a model handed one tends to fill it. Every
    paginated tool gets a line saying the emptiness is the answer.
    """

    def _format(self, data, page_size=20, current_skip=0):
        from rhesis.backend.app.mcp_server.tools import format_list_response

        return format_list_response(data, page_size, current_skip)

    def test_an_empty_first_page_carries_a_hint(self):
        formatted = self._format([])

        assert formatted["results"] == []
        assert formatted["_pagination"]["returned"] == 0
        hint = formatted["_pagination"]["hint"]
        assert "No results matched" in hint
        assert "Do not describe results you did not receive" in hint

    def test_a_page_with_results_gets_no_empty_hint(self):
        formatted = self._format([{"id": "1"}])

        assert "hint" not in formatted["_pagination"]

    def test_an_empty_later_page_is_not_reported_as_nothing_found(self):
        """Paging past the end is exhaustion, not an absence of matches, and
        saying "none exist" there would contradict the rows already returned."""
        formatted = self._format([], current_skip=20)

        assert "hint" not in formatted["_pagination"]

    def test_a_full_page_still_advertises_the_next_one(self):
        formatted = self._format([{"id": str(i)} for i in range(21)], page_size=20)

        assert formatted["_pagination"]["has_more"] is True
        assert "next_skip" in formatted["_pagination"]


@pytest.mark.unit
class TestWritesReportWhatTheyActuallyWrote:
    """Issue #2516: 95 tests requested, 8 created, 95 reported.

    The response already carried the real number. Nothing contradicted an
    agent that reported the request instead, and the gap was invisible from
    the conversation -- it took querying the API to find. So the shortfall is
    stated in the response rather than left to be noticed.
    """

    def _check(self, body, data, count_check=None):
        from rhesis.backend.app.mcp_server.tools import annotate_write_count

        op = {
            "count_check": count_check or {"request_list": "tests", "response_count": "total_tests"}
        }
        return annotate_write_count(data, body, op)

    def test_a_shortfall_is_stated_in_the_response(self):
        result = self._check({"tests": [{}] * 95}, {"success": True, "total_tests": 8})

        assert result["_count_check"]["requested"] == 95
        assert result["_count_check"]["written"] == 8
        warning = result["_count_check"]["warning"]
        assert "Report 8" in warning
        assert "not the number you asked for" in warning

    def test_a_matching_count_is_left_alone(self):
        result = self._check({"tests": [{}] * 8}, {"success": True, "total_tests": 8})

        assert "_count_check" not in result

    def test_an_overshoot_is_also_reported(self):
        """Not expected, but silence on a mismatch is the bug, either way."""
        result = self._check({"tests": [{}]}, {"success": True, "total_tests": 3})

        assert result["_count_check"]["written"] == 3

    def test_a_tool_without_the_check_is_untouched(self):
        from rhesis.backend.app.mcp_server.tools import annotate_write_count

        data = {"total_tests": 8}
        assert annotate_write_count(data, {"tests": [{}] * 95}, {}) == data

    def test_a_missing_field_on_either_side_is_untouched(self):
        """A response shape change must not turn into a bogus warning."""
        assert "_count_check" not in self._check({"tests": [{}]}, {"success": True})
        assert "_count_check" not in self._check({}, {"total_tests": 8})

    def test_a_malformed_check_does_not_break_dispatch(self):
        """This runs on every call, so a bad yaml entry must not raise.

        It returns the data untouched instead -- which loses the warning, and
        is why test_every_declared_check_is_well_formed fails the build for a
        typo rather than letting it degrade quietly here.
        """
        from rhesis.backend.app.mcp_server.tools import annotate_write_count

        data = {"total_tests": 8}
        body = {"tests": [{}] * 95}
        for malformed in ("tests", [], {"request_list": "tests"}, {"response_count": "n"}, {}):
            assert annotate_write_count(data, body, {"count_check": malformed}) == data

    def test_every_declared_check_is_well_formed(self):
        """A typo in either key silently disables the guard at dispatch, which
        is the failure this whole mechanism exists to prevent. Catch it here."""
        for tc in load_tool_configs():
            check = tc.get("count_check")
            if check is None:
                continue
            assert isinstance(check, dict), f"{tc['name']}: count_check must be a mapping"
            assert check.get("request_list"), f"{tc['name']}: count_check needs request_list"
            assert check.get("response_count"), f"{tc['name']}: count_check needs response_count"

    def test_both_bulk_writers_declare_the_check(self):
        """add_tests_bulk is how a large set is built up, so a batch that
        lands short has to report itself as loudly as the first one does."""
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        for name in ("create_test_set_bulk", "add_tests_bulk"):
            assert configs[name]["count_check"] == {
                "request_list": "tests",
                "response_count": "total_tests",
            }, f"{name} should declare the shortfall check"

    def test_every_declared_check_names_a_real_response_field(self):
        """Both keys can be present and the guard still never fire.

        annotate_write_count returns the data untouched when the response
        carries no field by that name, so a check naming one the route does
        not return is indistinguishable at runtime from no check at all.
        create_test_set_bulk shipped that way: the response had id and name
        but no total_tests, so the #2516 guard was dead from the day it was
        declared, on the one tool #2516 was about. Resolve the name against
        the route's own response schema instead of trusting the yaml.
        """
        from rhesis.backend.app.main import app

        openapi = app.openapi()
        components = openapi.get("components", {}).get("schemas", {})

        def _response_properties(path: str, method: str) -> dict:
            operation = openapi["paths"][path][method.lower()]
            success = next(
                body for code, body in operation["responses"].items() if code.startswith("2")
            )
            schema = success["content"]["application/json"]["schema"]
            ref = schema.get("$ref")
            if ref:
                schema = components[ref.rsplit("/", 1)[-1]]
            return schema.get("properties", {})

        for tc in load_tool_configs():
            check = tc.get("count_check")
            if check is None:
                continue
            field = check["response_count"]
            properties = _response_properties(tc["path"], tc["method"])
            assert field in properties, (
                f"{tc['name']}: count_check reads '{field}' but "
                f"{tc['method']} {tc['path']} returns {sorted(properties)}"
            )

    def test_the_bulk_tool_declares_the_check(self):
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["create_test_set_bulk"]
        assert cfg["count_check"] == {"request_list": "tests", "response_count": "total_tests"}

    def test_the_bulk_tool_says_to_report_the_returned_count(self):
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["create_test_set_bulk"]
        description = cfg["description"].replace("\n", " ")
        assert "REPORT total_tests FROM THE RESPONSE" in description
        assert "_count_check" in description

    def test_the_check_reaches_the_operation_map(self):
        """It is read from op at dispatch, so it has to survive the build."""
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        _, operations = build_tools_and_operations(app)
        assert operations["create_test_set_bulk"]["count_check"] is not None


@pytest.mark.unit
class TestLargeSetsAreBuiltInBatches:
    """Issue #2785: 95 tests in one call produced 8.

    The cap is the model's output, not the API, so the platform cannot stop
    a long array being cut off. What it can do is offer a second tool to
    append to an existing set, and say plainly where the limit is.
    """

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def test_add_tests_bulk_resolves_against_a_real_route(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        assert "add_tests_bulk" in {t.name for t in tools}
        assert operations["add_tests_bulk"]["path"] == "/tests/bulk"
        assert operations["add_tests_bulk"]["method"] == "POST"

    def test_add_tests_bulk_is_confirmation_gated(self):
        assert self._cfg("add_tests_bulk").get("requires_confirmation") is True

    def test_it_takes_the_set_to_append_to(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        props = {t.name: t for t in tools}["add_tests_bulk"].inputSchema["properties"]
        assert "test_set_id" in props
        assert "tests" in props

    def test_both_tools_name_the_batch_size(self):
        """A limit nobody states is a limit nobody respects."""
        for name in ("create_test_set_bulk", "add_tests_bulk"):
            assert "25" in self._cfg(name)["description"], f"{name} should give the batch size"

    def test_the_first_tool_points_at_the_second(self):
        """Otherwise an agent with 95 tests has no route other than one call."""
        description = self._cfg("create_test_set_bulk")["description"].replace("\n", " ")
        assert "add_tests_bulk" in description

    def test_appending_without_a_set_is_warned_against(self):
        """test_set_id is optional on the route, and omitting it creates tests
        that belong to nothing -- which looks like success."""
        doc = self._cfg("add_tests_bulk")["parameters"]["test_set_id"]["description"]
        assert "REQUIRED in practice" in doc


@pytest.mark.unit
class TestModelsAreDiscoverable:
    """Issue #2516 again: the Architect flagged that it could not verify a
    judge model name because no tool listed them, and it was right -- the
    model had been saved with its first character missing.

    A metric naming a model the organization lacks is accepted at creation
    and fails at evaluation, so the name has to be checkable beforehand.
    """

    def test_list_models_exists_and_resolves(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        assert "list_models" in {t.name for t in tools}

    def test_list_models_is_read_only(self):
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["list_models"]
        assert cfg["method"].upper() == "GET"
        assert "requires_confirmation" not in cfg

    def test_the_filter_param_tells_the_agent_what_to_pass(self):
        """The agent sees "filter" and the server sends "$filter". The doc has
        to speak to the caller rather than explain the sanitizing to whoever
        maintains the yaml, or the agent reads it and passes $filter."""
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["list_models"]
        doc = cfg["parameters"]["filter"]["description"].replace("\n", " ")
        assert 'Pass it as "filter"' in doc

    def test_the_agent_never_sees_a_dollar_prefixed_filter(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        props = {t.name: t for t in tools}["list_models"].inputSchema["properties"]
        assert "filter" in props
        assert "$filter" not in props

    def test_list_models_says_why_it_matters(self):
        """Without the reason an agent has no cue to call it before creating
        a metric, which is the moment that matters."""
        description = {tc["name"]: tc for tc in load_tool_configs()}["list_models"]["description"]
        assert "create_metric" in description


@pytest.mark.unit
class TestPublishedCatalogMatchesTheToolSurface:
    """skills/rhesis/references/tool-catalog.md ships as the agent's tool
    reference and nothing regenerates it from mcp_tools.yaml.

    The two directions of drift are not equally bad, but both are now closed,
    so both are enforced for every tool. A tool the catalog documents but the
    server does not expose sends an agent to call something that is not there;
    a tool the server exposes but the catalog omits is one the agent never
    learns it has.
    """

    @staticmethod
    def _documented():
        catalog = _REPO_ROOT / "skills/rhesis/references/tool-catalog.md"
        return set(re.findall(r"^### `([a-z_]+)`", catalog.read_text(), re.M))

    def test_the_catalog_names_no_tool_the_server_lacks(self):
        """The published skill told agents to call get_test_result_stats and
        get_test_run_stats long after both left the yaml."""
        phantom = self._documented() - {tc["name"] for tc in load_tool_configs()}
        assert not phantom, (
            f"tool-catalog.md documents tools the MCP server does not expose: {sorted(phantom)}"
        )

    def test_the_catalog_documents_every_tool_the_server_exposes(self):
        """The garak and owasp surfaces sat in the yaml undocumented, so an
        agent reading the skill had no way to know red-teaming was available."""
        missing = {tc["name"] for tc in load_tool_configs()} - self._documented()
        assert not missing, f"tools missing from the published catalog: {sorted(missing)}"


@pytest.mark.unit
class TestTraceTools:
    """Traces are the only view of what the application actually did.

    Before these tools existed the agent could read a result and the
    annotations on a trace, but could not open the trace itself. The two ids
    are what these tests guard hardest: the hex addresses the read route and
    the span row id addresses everything else, and confusing them fails
    quietly in one direction and loudly in the other.
    """

    TRACE_TOOLS: ClassVar[set[str]] = {
        "list_traces",
        "list_trace_providers",
        "list_trace_agents",
        "get_trace",
        "get_trace_tool_calls",
        "get_trace_metrics",
        "lookup_span",
        "list_spans",
        "list_trace_attributes",
    }

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    def test_trace_tools_in_yaml(self):
        names = {tc["name"] for tc in load_tool_configs()}
        missing = self.TRACE_TOOLS - names
        assert not missing, f"Missing trace tools: {sorted(missing)}"

    @pytest.mark.parametrize("name", sorted(TRACE_TOOLS))
    def test_the_tool_resolves_against_a_real_route(self, name):
        """A path that matches no OpenAPI route makes the tool vanish silently.

        The telemetry routes have no trailing slash, unlike /annotations/, so
        this is the check that catches a copied-in slash.
        """
        by_name, _ = self._built()
        assert name in by_name, f"{name} absent — path likely matches no route"

    @pytest.mark.parametrize("name", sorted(TRACE_TOOLS))
    def test_trace_tools_are_read_only(self, name):
        """Nothing here writes; ingestion is the SDK's job, not the agent's."""
        cfg = self._cfg(name)
        assert cfg["method"].upper() == "GET"
        assert "requires_confirmation" not in cfg
        by_name, _ = self._built()
        assert by_name[name].annotations.readOnlyHint is True

    def test_list_traces_does_not_declare_page_size(self):
        """page_size would mis-page this route rather than help it.

        The peek-ahead reads skip and sets limit, but this route pages by
        offset and answers with {traces, total, limit, offset} rather than a
        bare list. format_list_response no-ops on a dict, so the wrapper would
        add no metadata while next_skip advised a parameter the route ignores,
        leaving the agent re-reading page one.
        """
        assert "page_size" not in self._cfg("list_traces")

    def test_list_traces_caps_the_default_page(self):
        """Without this the route's own default of 100 traces comes back."""
        assert self._cfg("list_traces")["default_query"]["limit"] == 20

    def test_list_traces_tells_the_agent_to_page_by_offset(self):
        description = self._cfg("list_traces")["description"]
        assert "offset" in description
        assert "not skip" in description

    def test_the_route_really_has_no_skip(self):
        """Pins the claim rather than the prose making it.

        Every other list tool pages by skip, so "this one takes offset" is the
        kind of statement that quietly stops being true. If the route ever
        gains skip, this fails and the description gets revisited.
        """
        by_name, _ = self._built()
        props = by_name["list_traces"].inputSchema["properties"]
        assert "skip" not in props
        assert "offset" in props

    def test_list_traces_exposes_the_filters_that_matter(self):
        by_name, operations = self._built()
        props = by_name["list_traces"].inputSchema["properties"]
        for param in (
            "test_run_id",
            "test_result_id",
            "endpoint_id",
            "status_code",
            "span_name",
            "search",
            "duration_min_ms",
            "start_time_after",
            "trace_metrics_status",
            "root_spans_only",
            "offset",
        ):
            assert param in props, f"{param} missing from list_traces schema"
        assert operations["list_traces"]["method"] == "GET"

    def test_list_traces_documents_both_ids(self):
        """The listing carries only the hex, which is the trap."""
        description = self._cfg("list_traces")["description"]
        assert "root_spans[0].id" in description
        assert "32-char hex" in description

    def test_list_traces_says_an_unpriced_cost_is_not_a_free_one(self):
        """Null and zero mean different things, and the difference is silent.

        Null is "no price held for this model"; zero is "priced, and free".
        An agent that adds nulls in as zero under-reports a total and calls it
        the answer, which is the same failure as reporting a request back as a
        result: a plausible number nothing in the conversation contradicts.
        """
        description = self._cfg("list_traces")["description"].replace("\n", " ")
        assert "null is not zero" in description.lower()
        assert "not priced" in description
        assert "floor" in description

    def test_list_traces_explains_the_fail_closed_project_scope(self):
        """An empty list here usually means no project scope, not no traces.

        Without this the agent reports "there are no traces" to a user looking
        at a screen full of them.
        """
        description = self._cfg("list_traces")["description"]
        assert "project_id" in description
        assert "empty" in description.lower()

    def test_root_spans_only_explains_what_false_does(self):
        """Finding the failing operation needs the non-default value, so the
        doc has to say what it changes, not just that the flag exists."""
        doc = self._cfg("list_traces")["parameters"]["root_spans_only"]["description"]
        assert "every span" in doc
        assert "default" in doc

    def test_status_code_warns_it_matches_the_root_span(self):
        """A trace whose inner LLM call failed can have an OK root span."""
        doc = self._cfg("list_traces")["parameters"]["status_code"]["description"]
        assert "root" in doc
        assert "root_spans_only" in doc

    def test_get_trace_says_project_id_is_required(self):
        """The one read route in the API that will not infer the project."""
        cfg = self._cfg("get_trace")
        assert "REQUIRED" in cfg["parameters"]["project_id"]["description"]
        by_name, _ = self._built()
        assert "project_id" in by_name["get_trace"].inputSchema["required"]

    def test_get_trace_tool_calls_says_where_the_calls_go(self):
        """Its only use is a test's expectation: one list on a test with a
        simulation, a list per reply on a written one."""
        description = " ".join(self._cfg("get_trace_tool_calls")["description"].split())
        assert "update_test" in description
        assert "expected_tool_calls_per_turn" not in description
        assert "one list for the whole conversation" in description
        assert "send expect (its current values from get_test) with tool_calls" in description
        assert "each entry of expect.replies" in description
        by_name, _ = self._built()
        assert "project_id" in by_name["get_trace_tool_calls"].inputSchema["required"]

    def test_get_trace_points_at_the_row_id(self):
        """This response is the only place the row id can be got."""
        description = self._cfg("get_trace")["description"]
        assert "root_spans[0].id" in description
        assert "create_annotation" in description

    def test_get_trace_warns_how_large_its_response_can_be(self):
        """Nothing truncates it, at any layer.

        The MCP server has no size cap, ingestion has no span cap, and a span
        carries up to 8000 characters of prompt and completion plus 10000 of
        conversation IO on the root. A twenty-span trace is tens of thousands
        of tokens, so the tool has to say so and name the cheaper call.
        """
        description = self._cfg("get_trace")["description"]
        assert "span_count" in description
        assert "root_spans_only=false" in description

    def test_list_traces_is_framed_as_diagnostic_not_routine(self):
        """Traces answer a question a result cannot; they are not a step in
        summarising a run. Without the NEVER an agent tends to open one per
        result while writing a pass-rate report, which costs context and tells
        the reader nothing they asked for."""
        description = self._cfg("list_traces")["description"]
        assert "diagnostic step, not part of routine analysis" in description
        assert "NEVER: open traces to build a run summary" in description

    def test_list_traces_says_why_it_is_the_cheap_call(self):
        """Its rows carry no attributes and no events, which is the whole
        reason the span listing is a usable substitute for the span tree."""
        description = self._cfg("list_traces")["description"]
        assert "no span attributes" in description
        assert "span_count" in description

    def test_the_listing_schema_really_carries_no_span_payload(self):
        """Pins the claim the guidance rests on.

        If TraceSummary ever gains attributes or events, the cheap path stops
        being cheap and every "use the listing instead" line above is wrong.
        """
        from rhesis.backend.app.schemas.telemetry import TraceSummary

        assert "attributes" not in TraceSummary.model_fields
        assert "events" not in TraceSummary.model_fields
        assert "span_count" in TraceSummary.model_fields

    def test_get_trace_metrics_points_at_insights_for_breakdowns(self):
        """Breakdowns by dimension, and metric verdicts on traces, are get_insights'."""
        description = self._cfg("get_trace_metrics")["description"]
        assert "get_insights" in description
        assert "entity=metric_unit" in description

    def test_get_trace_names_the_per_span_results(self):
        description = self._cfg("get_trace")["description"]
        assert "metric_results" in description
        assert "span_verdicts" in description
        # Whole-trace results colour no span (#3022), and the rows carry expected too.
        assert "trace_results" in description and "colour no span" in description
        assert "measured and expected" in description

    def test_get_test_result_leads_to_its_trace_and_rows(self):
        description = self._cfg("get_test_result")["description"]
        assert "trace_id and project_id" in description
        assert "get_trace needs both" in description
        assert "metric_results" in description

    def test_metric_unit_is_scoped_and_production_rows_say_what_they_lack(self):
        description = self._cfg("get_insights")["description"]
        assert "test_run_ids (or a date window)" in description
        assert "test_run, test_set or endpoint" in description

    def test_get_insights_describes_metric_unit_and_source(self):
        from rhesis.backend.app.services.insights.registry import REGISTRY

        tool = self._cfg("get_insights")
        description = tool["description"]
        assert 'entity="metric_unit"' in description
        assert "Tool-call metrics by tool name" in description
        assert "A retrieval metric by agent, production only" in description
        assert "group_by=[metric,source]" in description
        # Every entity the registry has is named, and every metric_unit filter has a
        # description an MCP client reads.
        for entity in REGISTRY:
            assert f'"{entity}"' in tool["parameters"]["entity"]["description"], entity
        for name in REGISTRY["metric_unit"].filters:
            assert name in tool["parameters"], name

    def test_get_trace_metrics_flags_unpriced_traces(self):
        """Reporting a partial cost as the total is the failure mode here."""
        description = self._cfg("get_trace_metrics")["description"]
        assert "priced_traces" in description

    def test_lookup_span_documents_the_way_back_from_an_annotation(self):
        description = self._cfg("lookup_span")["description"]
        assert "trace_db_id" in description
        assert "list_annotations" in description

    def test_create_annotation_says_a_trace_takes_the_row_id(self):
        """The whole point of the two-id warnings elsewhere: this call.

        Sending the hex as entity_id addresses no row, so the annotation
        cannot be created at all.
        """
        doc = self._cfg("create_annotation")["parameters"]["entity_id"]["description"]
        assert "Trace" in doc
        assert "root_spans[0].id" in doc
        assert "trace_db_id" in doc

    @pytest.mark.parametrize("name", sorted(TRACE_TOOLS))
    def test_the_published_catalog_documents_the_tool(self, name):
        """skills/rhesis/references/tool-catalog.md is hand-maintained.

        It ships to users as the agent's tool reference, and nothing regenerates
        it, so a tool added here and not there is invisible to every agent
        reading the skill.
        """
        catalog = _REPO_ROOT / "skills/rhesis/references/tool-catalog.md"
        assert f"### `{name}`" in catalog.read_text(), (
            f"{name} is in mcp_tools.yaml but not in the published tool catalog"
        )

    def test_search_warns_that_it_overrides_span_name(self):
        """crud/telemetry.py applies span_name in an `elif`, so passing both
        drops span_name with no error and returns a wider set than asked for."""
        doc = self._cfg("list_traces")["parameters"]["search"]["description"]
        assert "span_name" in doc
        assert "IGNORED" in doc or "ignored" in doc

    def test_search_documents_that_it_reaches_inner_spans(self):
        """It collects matching trace ids and returns whole traces, so it finds
        a trace whose child span carried the text even in the root-span view.
        That is what makes it the tool for an error message, where status_code
        only tests the row."""
        doc = self._cfg("list_traces")["parameters"]["search"]["description"]
        assert "every span" in doc
        assert "status_message" in doc

    def test_the_provider_filter_names_where_its_values_come_from(self):
        """A filter whose values cannot be discovered is the status_id trap.

        create_annotation once required a status_id that no tool exposed. An
        unmatched provider is worse than an error: the route accepts it and
        returns an empty page, which reads as "nothing used that provider"
        rather than as a typo.
        """
        doc = self._cfg("list_traces")["parameters"]["provider"]["description"]
        assert "list_trace_providers" in doc

    def test_list_trace_providers_explains_the_unknown_bucket(self):
        """ "unknown" is a real value, not a gap, and worth filtering to."""
        description = self._cfg("list_trace_providers")["description"]
        assert "unknown" in description

    def test_get_test_result_points_at_the_trace_for_why(self):
        """A result says what came back; only a trace says what happened."""
        description = self._cfg("get_test_result")["description"]
        assert "list_traces" in description
        assert "test_result_id" in description

    def test_list_annotations_says_how_to_open_the_trace(self):
        """It already warns which id links; reading one needs a second step."""
        description = self._cfg("list_annotations")["description"]
        assert "lookup_span" in description

    @pytest.mark.parametrize("name", ["get_trace", "get_trace_metrics"])
    def test_a_required_project_names_where_to_get_it(self, name):
        """These two are the only read routes that will not infer the project.

        Required and unguessable is a dead end unless the doc says which
        earlier tool result carries it, so the agent's alternative is asking
        the user for a UUID they do not have.
        """
        doc = self._cfg(name)["parameters"]["project_id"]["description"]
        assert "REQUIRED" in doc
        assert any(
            source in doc for source in ("list_traces", "context.project_id", "list_projects")
        ), f"{name} should name where project_id comes from"


@pytest.mark.unit
class TestGetTestResultDocumentsAnnotations:
    """A result carries its own annotation projections; the tool should say so."""

    def test_annotation_fields_are_documented(self):
        cfg = {tc["name"]: tc for tc in load_tool_configs()}["get_test_result"]
        for field in ("last_annotation", "matches_annotation", "annotation_summary"):
            assert field in cfg["description"], f"{field} undocumented"


@pytest.mark.unit
class TestCreateMetricDocumentsDescriptiveFields:
    """A metric the architect creates must be rich, not just scoreable.

    These fields exist on MetricCreate but carry no Pydantic descriptions,
    so the YAML overrides are the only thing telling the agent to fill
    them. Without them the agent sends name + evaluation_prompt only.
    """

    RICH_FIELDS = ("description", "evaluation_steps", "reasoning", "explanation")

    def _cfg(self):
        return {tc["name"]: tc for tc in load_tool_configs()}["create_metric"]

    def test_descriptive_fields_are_documented(self):
        params = self._cfg().get("parameters", {})
        missing = [f for f in self.RICH_FIELDS if f not in params]
        assert not missing, f"create_metric does not document: {missing}"

    def test_descriptive_field_docs_are_substantive(self):
        params = self._cfg()["parameters"]
        for field in self.RICH_FIELDS:
            text = (params[field] or {}).get("description", "")
            assert len(text.strip()) > 40, f"{field} needs a real description, got: {text!r}"

    def test_tool_description_demands_rich_metrics(self):
        description = self._cfg()["description"]
        for field in self.RICH_FIELDS:
            assert field in description, f"description should name {field}"

    def test_evaluation_steps_documents_the_stored_step_format(self):
        """Steps are split on '---' for display; a '1. 2. 3.' list renders as one step."""
        steps = self._cfg()["parameters"]["evaluation_steps"]["description"]
        assert "Step N:" in steps
        assert "---" in steps

    def test_the_names_a_judge_can_be_given_are_the_sdks(self):
        from rhesis.sdk.metrics.mentions import mention_problems

        cfg = self._cfg()
        assert "{{ expected.response }}" in cfg["parameters"]["evaluation_prompt"]["description"]
        assert "WHAT A JUDGE GETS" in cfg["description"]
        assert list(mention_problems([cfg["description"]])) == []

    def test_descriptive_fields_reach_the_tool_schema(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        props = {t.name: t for t in tools}["create_metric"].inputSchema["properties"]
        for field in self.RICH_FIELDS:
            assert field in props, f"{field} absent from create_metric schema"
            assert props[field].get("description"), (
                f"{field} reached the schema with no description — the agent "
                "has no reason to fill it"
            )


@pytest.mark.unit
class TestMcpToolsYamlStructure:
    """Every tool entry must declare name, method, and path."""

    EXPECTED_NEW_PATHS: ClassVar[set[tuple[str, str, str]]] = {
        ("get_test_set", "GET", "/test_sets/{test_set_identifier}"),
        ("list_test_set_tests", "GET", "/test_sets/{test_set_identifier}/tests"),
        ("get_endpoint", "GET", "/endpoints/{endpoint_id}"),
        ("get_metric", "GET", "/metrics/{metric_id}"),
        ("create_source", "POST", "/sources/"),
        ("update_metric", "PUT", "/metrics/{metric_id}"),
        (
            "remove_requirement_from_metric",
            "DELETE",
            "/metrics/{metric_id}/requirements/{requirement_id}",
        ),
        ("update_test_set", "PUT", "/test_sets/{test_set_identifier}"),
        ("get_test", "GET", "/tests/{test_id}"),
        ("update_test", "PUT", "/tests/{test_id}"),
        ("get_requirement", "GET", "/requirements/{requirement_id}"),
        ("get_test_set_last_run", "GET", "/test_sets/{test_set_identifier}/last-run/{endpoint_id}"),
        ("get_test_set_metrics", "GET", "/test_sets/{test_set_identifier}/metrics"),
        ("get_project", "GET", "/projects/{project_id}"),
    }

    def test_all_entries_have_required_keys(self):
        for tc in load_tool_configs():
            assert tc.get("name")
            assert tc.get("method")
            assert tc.get("path", "").startswith("/")

    def test_new_tool_paths_configured(self):
        by_name = {tc["name"]: tc for tc in load_tool_configs()}
        for name, method, path in self.EXPECTED_NEW_PATHS:
            cfg = by_name[name]
            assert cfg["method"].upper() == method
            assert cfg["path"] == path


@pytest.mark.unit
class TestToolParameterDocumentation:
    """The rendered tool schema is the agent's only source of truth.

    An undescribed parameter is a field the model has to guess at, and a
    guess that misses costs a failed call plus a wasted ReAct iteration.
    """

    # The tools the Architect drives when it builds a suite. Failures here
    # are the ones users actually see, so these must be fully documented.
    # The rest of the catalog (update_*, endpoint config) still has gaps —
    # widen this set as they get cleaned up rather than relaxing the rule.
    CREATION_TOOLS: ClassVar[set[str]] = {
        "create_project",
        "create_requirement",
        "create_metric",
        "generate_metric",
        "improve_metric",
        "create_source",
        "add_requirement_to_metric",
        "create_test_set_bulk",
        "generate_test_set",
    }

    # Described by the OpenAPI schema itself, so a YAML override would only
    # duplicate them.
    EXEMPT: ClassVar[set[str]] = {"skip", "limit", "sort_by", "sort_order", "filter", "select"}

    # Mirrors _SERVER_MANAGED_FIELDS in rhesis.sdk.agents.base, which strips
    # these before the agent ever sees them. Duplicated rather than imported
    # so the backend suite does not depend on the SDK being installed, and
    # does not reach into a private name across package boundaries.
    SERVER_MANAGED: ClassVar[set[str]] = {
        "id",
        "nano_id",
        "user_id",
        "organization_id",
        "created_at",
        "updated_at",
        "owner_id",
        "assignee_id",
        "status_id",
        "model_id",
        "backend_type_id",
        "metric_type_id",
    }

    @staticmethod
    def _build_tools():
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    @staticmethod
    def _enum_values(prop):
        """Read enum values through the anyOf wrapper Optional[X] produces."""
        if "enum" in prop:
            return prop["enum"]
        for variant in prop.get("anyOf", []):
            if "enum" in variant:
                return variant["enum"]
        return None

    def test_creation_tool_parameters_are_described(self):
        by_name, _ = self._build_tools()
        undescribed = []
        for name in sorted(self.CREATION_TOOLS):
            schema = by_name[name].inputSchema or {}
            for param, prop in schema.get("properties", {}).items():
                if param in self.SERVER_MANAGED or param in self.EXEMPT:
                    continue
                if not prop.get("description"):
                    undescribed.append(f"{name}.{param}")

        assert not undescribed, (
            "Undescribed parameters on creation tools — the agent has to "
            "guess what to send. Add a description in mcp_tools.yaml: "
            f"{sorted(undescribed)}"
        )

    def test_required_fields_are_marked_in_schema(self):
        """Fields the route rejects when missing must say so in the schema.

        generate_test_set used to 400 on a missing name while declaring it
        optional, so the agent omitted it and ate a failure every time.
        """
        by_name, _ = self._build_tools()

        generate = by_name["generate_test_set"].inputSchema
        assert "config" in generate["required"]
        assert "name" in generate["required"]
        assert generate["properties"]["config"]["required"] == ["requirements"]

        bulk = by_name["create_test_set_bulk"].inputSchema
        assert "tests" in bulk["required"]
        # Sets have no type, and a test may carry no labels: the set's metrics can name its judges.
        assert "test_set_type" not in bulk["properties"]
        item_required = bulk["properties"]["tests"]["items"].get("required", [])
        assert not {"requirement", "category", "topic"} & set(item_required)
        assert "metrics" in bulk["properties"]

    def test_simulations_exposes_its_allowed_values(self):
        """Bare `string` makes the model learn the values from prose."""
        by_name, _ = self._build_tools()

        bulk = by_name["create_test_set_bulk"].inputSchema["properties"]
        assert "test_type" not in bulk["tests"]["items"]["properties"]

        generate = by_name["generate_test_set"].inputSchema["properties"]
        assert "test_type" not in generate
        assert "content" not in generate
        assert self._enum_values(generate["simulations"]) == ["none", "all", "mixed"]
        owasp = by_name["generate_owasp_test_set"].inputSchema["properties"]
        assert "content" not in owasp
        assert self._enum_values(owasp["simulations"]) == ["none", "all", "mixed"]

    def test_project_id_is_not_required_for_generation(self):
        """It resolves from the request scope, so the agent need not send it."""
        by_name, _ = self._build_tools()
        generate = by_name["generate_test_set"].inputSchema
        assert "project_id" not in generate.get("required", [])
        assert generate["properties"]["project_id"].get("description")


@pytest.mark.unit
class TestProjectScopeGuidance:
    """Tool docs must not tell the agent to resolve or ask for a project.

    ``create_endpoint`` used to say ``project_id`` was REQUIRED and to
    "resolve it via list_projects (use the user's project, or ask if
    ambiguous)". Both are wrong: ``EndpointCreate.project_id`` is optional and
    ``auto_stamp`` fills it from the request scope. The agent followed the docs
    and asked the user which project they meant on every session.
    """

    _PROJECT_SCOPED_CREATES = ("create_endpoint", "create_project")

    def _tool(self, name):
        for tc in load_tool_configs():
            if tc["name"] == name:
                return tc
        pytest.fail(f"{name} missing from mcp_tools.yaml")

    @pytest.mark.parametrize("tool_name", _PROJECT_SCOPED_CREATES)
    def test_project_id_param_says_omit(self, tool_name):
        param = self._tool(tool_name)["parameters"]["project_id"]
        assert "Omit" in param["description"], (
            f"{tool_name} should tell the agent to omit project_id — the request scope supplies it"
        )

    @pytest.mark.parametrize("tool_name", _PROJECT_SCOPED_CREATES)
    def test_no_tool_asks_the_user_for_a_project(self, tool_name):
        tool = self._tool(tool_name)
        blob = " ".join(
            [tool.get("description", "")]
            + [p.get("description", "") for p in tool["parameters"].values()]
        )
        for banned in ("ask if ambiguous", "REQUIRED. UUID of the project"):
            assert banned not in blob, f"{tool_name} still says: {banned!r}"

    def test_create_endpoint_does_not_chain_through_list_projects(self):
        desc = self._tool("create_endpoint")["description"]
        assert "list_projects" not in desc, (
            "create_endpoint must not send the agent to list_projects — the "
            "endpoint lands in the request's project automatically"
        )

    def test_get_project_does_not_claim_create_endpoint_needs_it(self):
        desc = self._tool("get_project")["description"]
        assert "project_id\n      is required" not in desc
        assert "Not needed before create_endpoint" in desc.replace("\n      ", " ") or (
            "NOT needed before create_endpoint" in desc.replace("\n      ", " ")
        ), "get_project should say create_endpoint does not need it"


@pytest.mark.unit
class TestMetricTargets:
    """The target choices TARGETS in create_metric describes are the SDK's, all of them."""

    def _tool(self, tool_name):
        return next(t for t in load_tool_configs() if t["name"] == tool_name)

    def _targets(self):
        description = " ".join(self._tool("create_metric")["description"].split())
        return description[description.index("TARGETS.") :]

    def _config(self, tool_name):
        return " ".join(self._tool(tool_name)["parameters"]["config"]["description"].split())

    def test_every_target_and_aggregation_is_described(self):
        from rhesis.sdk.metrics.targets import Aggregation, TargetKind

        described = self._targets()

        missing = [k.value for k in [*TargetKind, *Aggregation] if f'"{k.value}"' not in described]
        assert not missing, f"TARGETS doesn't describe {missing}"

    def test_every_refinement_is_described(self):
        from rhesis.sdk.metrics.targets import REFINEMENTS

        described = self._targets()

        missing = [name for name in REFINEMENTS if f'"{name}"' not in described]
        assert not missing, f"TARGETS doesn't describe {missing}"

    def test_every_reader_is_described(self):
        from rhesis.sdk.metrics.targets import EVENT_READER, READERS

        described = self._targets()

        missing = [r for r in [*READERS, f"{EVENT_READER}<name>"] if f'"{r}"' not in described]
        assert not missing, f"TARGETS doesn't describe {missing}"

    @pytest.mark.parametrize("tool_name", ["create_metric", "update_metric"])
    def test_both_config_params_point_at_them(self, tool_name):
        assert "TARGETS" in self._config(tool_name)


@pytest.mark.unit
class TestRuleMetrics:
    """The rule settings create_metric describes are the SDK's, all of them."""

    def _description(self):
        tool = next(t for t in load_tool_configs() if t["name"] == "create_metric")
        return " ".join(tool["description"].split())

    def test_every_field_and_operator_is_described(self):
        from rhesis.sdk.metrics.providers.native.rules import FIELDS, OPS

        described = self._description()

        missing = [name for name in (*FIELDS, *OPS) if f" {name}" not in described]
        assert not missing, f"create_metric doesn't describe {missing}"

    def test_every_response_match_and_similarity_is_described(self):
        from rhesis.sdk.metrics.providers.native.rules import RESPONSE_MATCHES, SIMILARITIES

        described = self._description()

        missing = [
            name for name in (*RESPONSE_MATCHES, *SIMILARITIES) if f'"{name}"' not in described
        ]
        assert not missing, f"create_metric doesn't describe {missing}"

    def test_every_rule_class_is_named(self):
        described = self._description()

        for class_name in ("FieldRule", "ResponseRule", "ToolCallTrajectory"):
            assert f'"{class_name}"' in described


@pytest.mark.unit
class TestReportMcpTools:
    """Agents may build report drafts; publishing stays with a person in the app."""

    TOOLS = ("list_reports", "get_report", "create_report", "update_report", "draft_report_summary")

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def test_tools_resolve_against_real_routes(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        missing = set(self.TOOLS) - {t.name for t in tools}
        assert not missing, f"{sorted(missing)} absent — path likely matches no route"

    def test_no_tool_publishes_deletes_or_copies_a_report(self):
        for tc in load_tool_configs():
            if not tc["path"].startswith("/reports"):
                continue
            assert tc["name"] in self.TOOLS, f"unexpected report tool {tc['name']}"
            assert not tc["path"].endswith(("/publish", "/copy"))
            assert tc["method"] != "DELETE"

    @pytest.mark.parametrize("name", ["create_report", "update_report"])
    def test_writes_are_confirmation_gated(self, name):
        assert self._cfg(name).get("requires_confirmation") is True

    @pytest.mark.parametrize("name", ["list_reports", "get_report"])
    def test_the_authors_summary_is_quoted_not_invented(self, name):
        """A report's summary is a named person's words, like an annotation."""
        description = " ".join(self._cfg(name)["description"].split())
        assert "Quote the summary".lower() in description.lower()
        assert "user.name" in description


@pytest.mark.unit
class TestScheduleTools:
    """The schedule tools exist, resolve against real routes, and gate the right writes."""

    TOOLS: ClassVar[list[str]] = [
        "schedule_test_set",
        "list_test_run_schedules",
        "get_test_run_schedule",
        "update_test_run_schedule",
        "pause_test_run_schedule",
        "resume_test_run_schedule",
        "skip_next_test_run_schedule_run",
        "run_test_run_schedule_now",
        "delete_test_run_schedule",
    ]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        return {t.name: t for t in tools}

    def test_every_tool_resolves_against_a_route(self):
        built = self._built()
        missing = [name for name in self.TOOLS if name not in built]
        assert missing == [], f"no matching route: {missing}"

    @pytest.mark.parametrize(
        "name", ["schedule_test_set", "update_test_run_schedule", "delete_test_run_schedule"]
    )
    def test_creating_changing_and_deleting_need_confirmation(self, name):
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        assert configs[name].get("requires_confirmation") is True

    def test_schedule_input_carries_the_nested_spec(self):
        schema = self._built()["schedule_test_set"].inputSchema
        assert {"endpoint_id", "schedule", "test_set_id", "test_set_ids"} <= set(
            schema["properties"]
        )
        assert "cron" in str(schema["properties"]["schedule"])

    def test_descriptions_say_not_to_show_cron(self):
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        assert "never the cron expression" in configs["schedule_test_set"]["description"]


@pytest.mark.unit
class TestSpanTargetTools:
    """An agent writes a span target from the catalogue, previews it, then saves it."""

    TOOLS: ClassVar[list[str]] = [
        "list_trace_attributes",
        "preview_target",
        "describe_target",
        "list_spans",
    ]

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    def test_every_tool_resolves_against_a_route(self):
        by_name, _ = self._built()
        missing = [name for name in self.TOOLS if name not in by_name]
        assert missing == [], f"no matching route: {missing}"

    def test_the_catalogue_takes_project_kind_and_days(self):
        by_name, _ = self._built()
        props = by_name["list_trace_attributes"].inputSchema["properties"]
        assert {"project_id", "kind", "days"} <= set(props)

    def test_the_preview_takes_project_target_and_traces(self):
        by_name, _ = self._built()
        schema = by_name["preview_target"].inputSchema
        assert {"project_id", "target", "traces", "endpoint_id"} <= set(schema["properties"])
        assert "project_id" in schema["required"]

    def test_the_preview_estimates_a_saved_metric(self):
        by_name, _ = self._built()
        schema = by_name["preview_target"].inputSchema
        # Without a target, the metric's own is previewed, so target isn't required.
        assert "metric_id" in schema["properties"]
        assert "target" not in schema["required"]
        description = self._cfg("preview_target")["description"]
        for named in ("estimate", "model_calls_per_trace", "cost_usd_per_1000_traces"):
            assert named in description
        assert "metric_id" in schema["properties"]["target"]["description"]

    def test_the_preview_changes_nothing_so_needs_no_confirmation(self):
        assert "requires_confirmation" not in self._cfg("preview_target")

    def test_the_preview_is_read_only_though_it_posts(self):
        by_name, _ = self._built()
        annotations = by_name["preview_target"].annotations
        assert annotations.readOnlyHint is True
        assert annotations.destructiveHint is False

    def test_describe_takes_a_project_and_words_and_changes_nothing(self):
        by_name, operations = self._built()
        schema = by_name["describe_target"].inputSchema
        assert {"project_id", "description", "endpoint_id"} <= set(schema["properties"])
        assert {"project_id", "description"} <= set(schema["required"])
        assert operations["describe_target"]["path"] == "/metrics/targets/describe"
        assert by_name["describe_target"].annotations.readOnlyHint is True

    def test_describe_says_when_to_build_a_target_instead(self):
        description = self._cfg("describe_target")["description"]
        assert "list_trace_attributes" in description
        assert "not_mapped" in description

    def test_the_spans_list_takes_a_target(self):
        by_name, operations = self._built()
        assert "target" in by_name["list_spans"].inputSchema["properties"]
        assert operations["list_spans"]["path"] == "/telemetry/spans"

    def test_the_spans_list_caps_its_page_and_pages_by_offset(self):
        cfg = self._cfg("list_spans")
        assert "page_size" not in cfg
        assert cfg["default_query"]["limit"] == 20
        assert "offset" in cfg["description"]

    @pytest.mark.parametrize("name", ["create_metric", "update_metric"])
    def test_metric_writes_send_the_agent_to_the_catalogue_and_the_preview(self, name):
        description = self._cfg(name)["description"]
        assert "list_trace_attributes" in description
        assert "preview_target" in description

    @pytest.mark.parametrize("name", ["create_metric", "update_metric"])
    def test_metric_writes_say_the_response_carries_summary_and_warnings(self, name):
        description = self._cfg(name)["description"]
        assert "target_summary" in description
        assert "warnings" in description

    def test_create_metric_documents_the_span_form(self):
        from rhesis.sdk.metrics.conditions import CONDITION_OPS, MET_WHEN_MISSING, SPECIAL_FIELDS
        from rhesis.sdk.metrics.targets import Refinement, TargetKind

        description = self._cfg("create_metric")["description"]
        for name in [k.value for k in TargetKind] + [r.value for r in Refinement]:
            assert f'"{name}"' in description, name
        for op in CONDITION_OPS:
            assert f'"{op.value}"' in description, op
        for field in SPECIAL_FIELDS:
            assert f'"{field.value}"' in description, field
        missing = ", ".join(f'"{op.value}"' for op in MET_WHEN_MISSING[:-1])
        assert f'meets only {missing} and "{MET_WHEN_MISSING[-1].value}"' in description

    def test_create_metric_gives_both_examples(self):
        description = " ".join(self._cfg("create_metric")["description"].split())
        assert '"name": "issue_refund", "within": "billing_agent"' in description
        assert '"app.customer_tier", "op": "==", "value": "gold"' in description

    def test_list_metrics_selects_the_target_summary(self):
        selected = self._cfg("list_metrics")["default_query"]["$select"].split(",")
        assert "target_summary" in selected

    def test_the_architect_runs_the_preview_without_approval(self, monkeypatch):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server import local_tools
        from rhesis.sdk.agents.constants import ToolMeta

        monkeypatch.setattr(
            local_tools, "visible_tools_for", lambda operations, *_args: frozenset(operations)
        )
        provider = local_tools.LocalToolProvider(app, "unused", principal=None)
        provider._initialize()
        defs = {d["name"]: d for d in provider._tool_defs}

        # The Architect holds every POST for approval unless the tool says it only reads.
        assert defs["preview_target"][ToolMeta.HTTP_METHOD] == "POST"
        assert defs["preview_target"][ToolMeta.READONLY_HINT] is True
        assert ToolMeta.READONLY_HINT not in defs["create_metric"]


@pytest.mark.unit
class TestEndpointReportTools:
    """Agents read what an endpoint reports before choosing a per-span target."""

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    def test_get_endpoint_report_resolves_and_is_read_only(self):
        tools, _ = self._built()
        tool = tools["get_endpoint_report"]
        assert tool.annotations.readOnlyHint is True
        assert {"endpoint_id", "days"} <= set(tool.inputSchema["properties"])

    def test_get_endpoint_adds_the_report_by_default(self):
        _, operations = self._built()
        assert operations["get_endpoint"]["default_query"] == {"include_report": True}
        description = " ".join(self._cfg("get_endpoint")["description"].split())
        assert "READ the report BEFORE creating, planning or reusing any metric" in description

    def test_list_test_runs_filters_by_endpoint(self):
        tools, _ = self._built()
        assert "endpoint_id" in tools["list_test_runs"].inputSchema["properties"]
        key_fields = self._cfg("list_test_runs")["description"].split("Key fields:")[1]
        assert "endpoint" not in key_fields.split(".")[0]

    def test_list_endpoints_describes_capabilities(self):
        assert "capabilities" in self._cfg("list_endpoints")["description"]

    @pytest.mark.parametrize("name", ["create_metric", "update_metric", "generate_metric"])
    def test_metric_writes_take_an_endpoint(self, name):
        tools, _ = self._built()
        assert "endpoint_id" in tools[name].inputSchema["properties"]
        assert "endpoint_id" in self._cfg(name)["parameters"]


@pytest.mark.unit
class TestRescoreTool:
    """A re-score starts a run over stored traces, so it is confirmed and dry-run first."""

    def _cfg(self):
        return {tc["name"]: tc for tc in load_tool_configs()}["rescore"]

    def test_it_resolves_and_needs_confirmation(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        tool = {t.name: t for t in tools}["rescore"]
        assert operations["rescore"]["method"] == "POST"
        assert self._cfg()["requires_confirmation"] is True
        assert {
            "project_id",
            "test_run_id",
            "trace_ids",
            "filter",
            "metric_ids",
            "evaluation_model_id",
            "dry_run",
        } <= set(tool.inputSchema["properties"])
        assert "rescore_traces" not in operations

    def test_execute_takes_a_target_per_metric_and_no_reused_outputs(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        props = {t.name: t for t in tools}["execute_test_set"].inputSchema["properties"]
        assert "metrics" in props
        assert "reference_test_run_id" not in props
        execute = {tc["name"]: tc for tc in load_tool_configs()}["execute_test_set"]
        assert "in this run only" in " ".join(execute["description"].split())

    def test_it_says_old_results_stay_and_overrides_carry(self):
        description = " ".join(self._cfg()["description"].split())
        assert "keeps the old results" in description
        assert "override is carried" in description
        assert "dry_run true first" in description
        assert "get_job_status" in description


class TestRunAgainTools:
    """The run-again tools resolve against their routes and take the run-again options."""

    @pytest.mark.parametrize("name", ["run_test_run_again", "run_test_run_batch_again"])
    def test_resolves_with_its_options(self, name):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, _ = build_tools_and_operations(app)
        schema = {t.name: t for t in tools}[name].inputSchema
        assert {"failures_only", "parameter_versions"} <= set(schema["properties"])
        assert {"run", "current"} <= set(str(schema["properties"]["parameter_versions"]).split("'"))
        configs = {tc["name"]: tc for tc in load_tool_configs()}
        assert not configs[name].get("requires_confirmation")


@pytest.mark.unit
class TestSavedTargetTools:
    """Agents reuse a saved target before writing conditions, as they reuse metrics."""

    READS: ClassVar[list[str]] = [
        "list_saved_targets",
        "get_saved_target",
        "list_saved_target_metrics",
        "propose_target_from_span",
    ]
    WRITES: ClassVar[list[str]] = ["create_saved_target", "update_saved_target"]

    def _cfg(self, name):
        return {tc["name"]: tc for tc in load_tool_configs()}[name]

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    @pytest.mark.parametrize("name", READS + WRITES)
    def test_the_tool_resolves_against_a_real_route(self, name):
        by_name, _ = self._built()
        assert name in by_name, f"{name} absent — path likely matches no route"

    @pytest.mark.parametrize("name", WRITES)
    def test_writes_are_confirmation_gated(self, name):
        assert self._cfg(name).get("requires_confirmation") is True

    @pytest.mark.parametrize("name", READS)
    def test_reads_are_read_only(self, name):
        by_name, _ = self._built()
        assert "requires_confirmation" not in self._cfg(name)
        assert by_name[name].annotations.readOnlyHint is True

    def test_saved_targets_take_the_metric_capabilities(self):
        _, operations = self._built()
        assert operations["list_saved_targets"]["capability"] == "metric:read"
        assert operations["create_saved_target"]["capability"] == "metric:create"
        assert operations["update_saved_target"]["capability"] == "metric:update"

    def test_create_takes_a_name_and_a_target(self):
        by_name, _ = self._built()
        schema = by_name["create_saved_target"].inputSchema
        assert {"name", "target"} <= set(schema["required"])

    def test_create_says_a_saved_target_has_no_pass_rule(self):
        from rhesis.backend.app.schemas.saved_target import PASS_RULE_KEYS

        description = self._cfg("create_saved_target")["description"]
        for key in PASS_RULE_KEYS:
            assert f'"{key}"' in description

    def test_update_says_it_changes_every_metric_and_names_them(self):
        description = " ".join(self._cfg("update_saved_target")["description"].split())
        assert "EVERY metric" in description
        assert "metrics_updated" in description
        assert "list_saved_target_metrics" in description

    def test_the_proposal_takes_the_span_row_id(self):
        by_name, operations = self._built()
        assert by_name["propose_target_from_span"].inputSchema["required"] == ["span_db_id"]
        assert operations["propose_target_from_span"]["path"] == (
            "/telemetry/spans/{span_db_id}/target_proposal"
        )
        assert "left_out" in self._cfg("propose_target_from_span")["description"]

    @pytest.mark.parametrize("name", ["create_metric", "update_metric"])
    def test_metric_writes_take_a_saved_target_and_reuse_one_first(self, name):
        by_name, _ = self._built()
        props = by_name[name].inputSchema["properties"]
        assert {"saved_target_name", "saved_target_id"} <= set(props)
        assert {"saved_target_name", "saved_target_id"} <= set(self._cfg(name)["parameters"])
        assert "list_saved_targets" in self._cfg(name)["description"]

    def test_update_metric_says_how_to_detach(self):
        description = " ".join(self._cfg("update_metric")["description"].split())
        assert "saved_target_id null" in description

    def test_list_metrics_selects_the_saved_target(self):
        selected = self._cfg("list_metrics")["default_query"]["$select"].split(",")
        assert "saved_target" in selected

    def test_the_metric_listing_really_carries_the_saved_target(self):
        from rhesis.backend.app.schemas.metric import MetricDetail

        assert "saved_target" in MetricDetail.model_fields

    def test_the_preview_names_the_suggested_name(self):
        from rhesis.backend.app.schemas.metric import TargetPreview

        assert "suggested_name" in TargetPreview.model_fields
        assert "suggested_name" in self._cfg("preview_target")["description"]


@pytest.mark.unit
class TestBulkWritersDescribeTheTestShapes:
    """The Architect often loads add_tests_bulk without create_test_set_bulk.
    With only a pointer to the other tool's description, it wrote conversation
    tests as messages with made-up replies, which run only on endpoints with
    {{ messages }}."""

    @staticmethod
    def _tests_doc(name):
        config = {tc["name"]: tc for tc in load_tool_configs()}[name]
        return config["parameters"]["tests"]["description"]

    def test_both_bulk_writers_share_one_description(self):
        assert self._tests_doc("add_tests_bulk") == self._tests_doc("create_test_set_bulk")

    def test_dialogue_tests_are_simulations_not_written_replies(self):
        doc = self._tests_doc("add_tests_bulk")
        assert "a scripted test of one message never satisfies such a request" in doc
        assert "question" not in doc.lower()
        assert "Never write assistant messages yourself" in doc

    def test_update_test_says_the_same_about_replies(self):
        update_test = {tc["name"]: tc for tc in load_tool_configs()}["update_test"]
        doc = update_test["parameters"]["messages"]["description"]
        assert "Never write assistant messages yourself" in doc


class TestWorkTools:
    """Work is grouped by checkout and branch on the server, and the development cycle runs on
    the rhesis CLI: no tool takes a session or connects, checks, runs or discards."""

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    def test_no_tool_takes_a_session(self):
        tools, _ = self._built()
        for name, tool in tools.items():
            assert "session_id" not in tool.inputSchema["properties"], name

    def test_there_is_no_session_to_start_or_read(self):
        tools, _ = self._built()
        assert not {"start_session", "get_session", "update_session", "log_session"} & set(tools)

    def test_the_development_cycle_is_the_cli(self):
        tools, _ = self._built()
        assert not {"connect_agent", "check_agent", "run_agent", "discard_work"} & set(tools)


@pytest.mark.unit
class TestWorkHeaderDispatch:
    """handle_call_tool forwards the checkout context `rhesis tool` sent, so what it creates
    joins that checkout and branch's work; with none, nothing is added."""

    def _call(self, monkeypatch, headers=()):
        import asyncio
        from types import SimpleNamespace

        import mcp.types as mcp_types
        from fastapi import FastAPI, Request
        from mcp.server.lowlevel.server import request_ctx
        from mcp.shared.context import RequestContext

        from rhesis.backend.app.mcp_server import server as mcp_server

        app = FastAPI()

        @app.get("/test_sets/")
        def list_sets(request: Request):
            names = ("x-rhesis-checkout", "x-rhesis-branch")
            return [{name: request.headers.get(name) for name in names}]

        monkeypatch.setattr(mcp_server, "_visible_tool_names", lambda request, ops: frozenset(ops))
        handler = mcp_server._create_mcp_server(app).request_handlers[mcp_types.CallToolRequest]
        call = mcp_types.CallToolRequest(
            method="tools/call",
            params=mcp_types.CallToolRequestParams(name="list_test_sets", arguments={}),
        )
        raw = [(k.lower().encode(), v.encode()) for k, v in headers]
        request = Request({"type": "http", "method": "POST", "path": "/mcp", "headers": raw})
        request.state.user = SimpleNamespace(id="u-1")

        async def run():
            context = RequestContext(
                request_id=1, meta=None, session=None, lifespan_context=None, request=request
            )
            token = request_ctx.set(context)
            try:
                return await handler(call)
            finally:
                request_ctx.reset(token)

        return json.loads(asyncio.run(run()).root.content[0].text)["results"]

    def test_the_checkout_context_is_forwarded(self, monkeypatch):
        sent = [("X-Rhesis-Checkout", "ab12cd34"), ("X-Rhesis-Branch", "fix/refunds")]
        body = self._call(monkeypatch, sent)
        assert body[0] == {"x-rhesis-checkout": "ab12cd34", "x-rhesis-branch": "fix/refunds"}

    def test_without_context_nothing_is_added(self, monkeypatch):
        body = self._call(monkeypatch)
        assert body[0] == {"x-rhesis-checkout": None, "x-rhesis-branch": None}


class TestRunReadingTools:
    """get_run_summary and the evidence and compare tools (contract 9 and 10)."""

    def _built(self):
        from rhesis.backend.app.main import app
        from rhesis.backend.app.mcp_server.tools import build_tools_and_operations

        tools, operations = build_tools_and_operations(app)
        return {t.name: t for t in tools}, operations

    @pytest.mark.parametrize(
        "name,method,path",
        [
            ("get_run_summary", "GET", "/test_runs/{test_run_id}/summary"),
            ("list_failure_groups", "GET", "/test_runs/{test_run_id}/failure_groups"),
            ("get_trace_compact", "GET", "/telemetry/traces/{trace_id}/compact"),
            ("compare_runs", "POST", "/test_runs/{test_run_id}/comparisons"),
        ],
    )
    def test_the_tool_resolves_against_its_route(self, name, method, path):
        tools, operations = self._built()
        assert name in tools
        assert operations[name]["method"] == method
        assert operations[name]["path"] == path

    def test_failure_groups_page_by_ten(self):
        _, operations = self._built()
        assert operations["list_failure_groups"]["page_size"] == 10

    def test_get_trace_compact_takes_focus_and_size(self):
        tools, _ = self._built()
        schema = tools["get_trace_compact"].inputSchema
        assert {"focus_span_id", "turn", "max_tokens"} <= set(schema["properties"])
        assert {"trace_id", "project_id"} <= set(schema["required"])

    def test_compare_runs_takes_the_baseline(self):
        tools, _ = self._built()
        schema = tools["compare_runs"].inputSchema
        assert "baseline" in schema["properties"] and "metric_ids" not in schema["properties"]
        assert "baseline" not in schema.get("required", [])
