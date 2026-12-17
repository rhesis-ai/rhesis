"""Tests for BaseAgent class."""

import json
from unittest.mock import AsyncMock, Mock

import pytest

from rhesis.sdk.agents.base import BaseAgent, BaseTool, MCPTool
from rhesis.sdk.agents.schemas import ExecutionStep, ToolCall, ToolResult
from rhesis.sdk.models.base import BaseLLM

# ── helpers ────────────────────────────────────────────────────────


class DummyTool(BaseTool):
    """Concrete BaseTool for testing."""

    @property
    def name(self) -> str:
        return "dummy"

    @property
    def description(self) -> str:
        return "A dummy tool"

    @property
    def parameters_schema(self) -> dict:
        return {"properties": {"x": {"type": "string"}}}

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(tool_name="dummy", success=True, content="ok")


def _make_agent(
    mock_model,
    tools=None,
    max_iterations=5,
    max_tool_executions=None,
    timeout_seconds=None,
    history_window=None,
):
    return BaseAgent(
        model=mock_model,
        tools=tools or [],
        max_iterations=max_iterations,
        max_tool_executions=max_tool_executions,
        timeout_seconds=timeout_seconds,
        history_window=history_window,
        verbose=False,
    )


def _finish_dict(answer="Done"):
    return {
        "reasoning": "Finished",
        "action": "finish",
        "tool_calls": [],
        "final_answer": answer,
    }


def _tool_dict(tool_name="dummy", args=None):
    return {
        "reasoning": "Calling tool",
        "action": "call_tool",
        "tool_calls": [
            {
                "tool_name": tool_name,
                "arguments": json.dumps(args or {}),
            }
        ],
        "final_answer": None,
    }


# ── tests ──────────────────────────────────────────────────────────


@pytest.mark.unit
class TestBaseAgentInit:
    """Test BaseAgent initialization."""

    @pytest.fixture
    def mock_model(self):
        model = Mock(spec=BaseLLM)
        model.a_generate = AsyncMock(return_value={})
        return model

    def test_default_parameters(self, mock_model):
        agent = _make_agent(mock_model)
        assert agent.max_iterations == 5
        assert agent._max_tool_executions == 15
        assert agent._timeout_seconds is None
        assert agent._history_window == 20
        assert agent._tools == []
        assert agent._execution_history == []

    def test_custom_parameters(self, mock_model):
        agent = _make_agent(
            mock_model,
            max_iterations=10,
            max_tool_executions=5,
            timeout_seconds=30.0,
            history_window=10,
        )
        assert agent.max_iterations == 10
        assert agent._max_tool_executions == 5
        assert agent._timeout_seconds == 30.0
        assert agent._history_window == 10

    def test_has_turn_lock(self, mock_model):
        agent = _make_agent(mock_model)
        assert hasattr(agent, "_turn_lock")


@pytest.mark.unit
class TestBaseAgentToolRouting:
    """Test default tool routing."""

    @pytest.fixture
    def mock_model(self):
        model = Mock(spec=BaseLLM)
        return model

    @pytest.mark.asyncio
    async def test_base_tool_dispatch(self, mock_model):
        tool = DummyTool()
        agent = _make_agent(mock_model, tools=[tool])

        tc = ToolCall(tool_name="dummy", arguments="{}")
        result = await agent.execute_tool(tc)

        assert result.success
        assert result.content == "ok"

    @pytest.mark.asyncio
    async def test_unknown_tool_returns_not_found(self, mock_model):
        agent = _make_agent(mock_model)

        tc = ToolCall(tool_name="nonexistent", arguments="{}")
        result = await agent.execute_tool(tc)

        assert not result.success
        assert "not found" in result.error

    @pytest.mark.asyncio
    async def test_mcp_tool_dispatch(self, mock_model):
        mcp = Mock(spec=MCPTool)
        mcp.execute = AsyncMock(
            return_value=ToolResult(
                tool_name="search",
                success=True,
                content="results",
            )
        )
        mcp.list_tools = AsyncMock(return_value=[{"name": "search"}])
        agent = _make_agent(mock_model, tools=[mcp])

        tc = ToolCall(tool_name="search", arguments='{"q": "hi"}')
        result = await agent.execute_tool(tc)

        assert result.success
        assert result.content == "results"

    @pytest.mark.asyncio
    async def test_provider_that_lacks_the_tool_is_skipped(self, mock_model):
        """The Architect lists its MCP provider first. The provider raises for a name it
        doesn't serve, which used to end the search before a later named tool was tried."""
        mcp = Mock(spec=MCPTool)
        mcp.execute = AsyncMock(side_effect=ValueError("Tool not available: dummy"))
        mcp.list_tools = AsyncMock(return_value=[{"name": "search"}])
        agent = _make_agent(mock_model, tools=[mcp, DummyTool()])

        result = await agent.execute_tool(ToolCall(tool_name="dummy", arguments="{}"))

        assert result.success and result.content == "ok"
        mcp.execute.assert_not_called()

    @pytest.mark.asyncio
    async def test_provider_that_serves_the_tool_still_wins(self, mock_model):
        """explore_endpoint is both an MCP tool and a named tool; the provider keeps it."""
        mcp = Mock(spec=MCPTool)
        mcp.execute = AsyncMock(
            return_value=ToolResult(tool_name="dummy", success=True, content="from provider")
        )
        mcp.list_tools = AsyncMock(return_value=[{"name": "dummy"}])
        agent = _make_agent(mock_model, tools=[mcp, DummyTool()])

        result = await agent.execute_tool(ToolCall(tool_name="dummy", arguments="{}"))

        assert result.content == "from provider"

    @pytest.mark.asyncio
    async def test_get_available_tools_aggregates(self, mock_model):
        base_tool = DummyTool()
        mcp = Mock(spec=MCPTool)
        mcp.list_tools = AsyncMock(
            return_value=[{"name": "mcp_tool", "description": "An MCP tool"}]
        )
        agent = _make_agent(mock_model, tools=[base_tool, mcp])

        tools = await agent.get_available_tools()
        names = [t["name"] for t in tools]

        assert "dummy" in names
        assert "mcp_tool" in names


@pytest.mark.unit
class TestBaseAgentRunLoop:
    """Test _run_loop failsafes."""

    @pytest.fixture
    def mock_model(self):
        model = Mock(spec=BaseLLM)
        return model

    @pytest.mark.asyncio
    async def test_finish_returns_answer(self, mock_model):
        agent = _make_agent(mock_model)
        mock_model.a_generate.return_value = _finish_dict("hello")

        result = await agent.run_async("hi")
        assert result.success
        assert result.final_answer == "hello"

    @pytest.mark.asyncio
    async def test_max_iterations_failsafe(self, mock_model):
        tool = DummyTool()
        agent = _make_agent(mock_model, tools=[tool], max_iterations=2)
        mock_model.a_generate.return_value = _tool_dict()

        result = await agent.run_async("go")
        assert "maximum number of internal iterations" in result.final_answer

    @pytest.mark.asyncio
    async def test_timeout_failsafe(self, mock_model):
        agent = _make_agent(mock_model, max_iterations=100, timeout_seconds=0.0)
        mock_model.a_generate.return_value = _tool_dict()

        result = await agent.run_async("go")
        assert "run out of time" in result.final_answer

    @pytest.mark.asyncio
    async def test_max_tool_executions_failsafe(self, mock_model):
        tool = DummyTool()
        agent = _make_agent(
            mock_model,
            tools=[tool],
            max_iterations=100,
            max_tool_executions=2,
        )
        mock_model.a_generate.return_value = _tool_dict()

        result = await agent.run_async("go")
        assert "maximum number of tool calls" in result.final_answer


@pytest.mark.unit
class FailingTool(BaseTool):
    """Fails every call and counts how many reached it."""

    def __init__(self):
        self.calls = 0

    @property
    def name(self) -> str:
        return "save_plan"

    @property
    def description(self) -> str:
        return "Always fails"

    @property
    def parameters_schema(self) -> dict:
        return {"properties": {"x": {"type": "string"}}}

    async def execute(self, **kwargs) -> ToolResult:
        self.calls += 1
        return ToolResult(tool_name="save_plan", success=False, error="Field required")


class SometimesFailingTool(FailingTool):
    """Fails a call whose x starts with "bad", like a chart rejected for a dropped filter."""

    async def execute(self, **kwargs) -> ToolResult:
        self.calls += 1
        if str(kwargs.get("x", "")).startswith("bad"):
            return ToolResult(tool_name="save_plan", success=False, error="Field required")
        return ToolResult(tool_name="save_plan", success=True, content="ok")


class TestRepeatedFailures:
    """A turn spent six identical save_plan failures before hitting the iteration cap."""

    @pytest.fixture
    def mock_model(self):
        return Mock(spec=BaseLLM)

    @pytest.mark.asyncio
    async def test_an_identical_failed_call_is_not_sent_again(self, mock_model):
        tool = FailingTool()
        agent = _make_agent(mock_model, tools=[tool], max_iterations=10)
        mock_model.a_generate = AsyncMock(
            side_effect=[_tool_dict("save_plan", {"x": "a"})] * 3 + [_finish_dict()]
        )

        await agent.run_async("go")

        assert tool.calls == 1
        refused = agent._execution_history[1].tool_results[0]
        assert "already failed" in refused.error and "Field required" in refused.error

    @pytest.mark.asyncio
    async def test_a_tool_is_refused_after_three_failures(self, mock_model):
        tool = FailingTool()
        agent = _make_agent(mock_model, tools=[tool], max_iterations=10)
        mock_model.a_generate = AsyncMock(
            side_effect=[_tool_dict("save_plan", {"x": str(i)}) for i in range(5)]
            + [_finish_dict()]
        )

        await agent.run_async("go")

        assert tool.calls == 3
        assert "failed 3 times" in agent._execution_history[3].tool_results[0].error

    @pytest.mark.asyncio
    async def test_a_success_between_failures_keeps_the_tool_available(self, mock_model):
        """Two charts, each rejected once and then corrected, shut show_chart off for the turn."""
        tool = SometimesFailingTool()
        agent = _make_agent(mock_model, tools=[tool], max_iterations=10)
        xs = ["bad1", "bad2", "good1", "bad3", "bad4", "good2"]
        mock_model.a_generate = AsyncMock(
            side_effect=[_tool_dict("save_plan", {"x": x}) for x in xs] + [_finish_dict()]
        )

        await agent.run_async("go")

        assert tool.calls == len(xs)

    @pytest.mark.asyncio
    async def test_failures_do_not_carry_into_the_next_turn(self, mock_model):
        tool = FailingTool()
        agent = _make_agent(mock_model, tools=[tool], max_iterations=10)
        mock_model.a_generate = AsyncMock(
            side_effect=[_tool_dict("save_plan", {"x": "a"}), _finish_dict()] * 2
        )

        await agent.run_async("go")
        await agent.run_async("again")

        assert tool.calls == 2


class TestBaseAgentHistoryWindowing:
    """Test _format_history windowing."""

    @pytest.fixture
    def mock_model(self):
        model = Mock(spec=BaseLLM)
        return model

    def test_window_truncation(self, mock_model):
        agent = _make_agent(mock_model, history_window=2)

        for i in range(5):
            agent._execution_history.append(
                ExecutionStep(
                    iteration=i,
                    reasoning=f"step {i}",
                    action="call_tool",
                    tool_calls=[],
                    tool_results=[],
                )
            )

        formatted = agent._format_history()
        assert "step 3" in formatted
        assert "step 4" in formatted
        assert "step 0" not in formatted
        assert "earlier tool steps omitted" in formatted

    def test_result_content_truncation(self, mock_model):
        agent = _make_agent(mock_model, history_window=10)
        long_content = "x" * 5000
        agent._execution_history.append(
            ExecutionStep(
                iteration=1,
                reasoning="test",
                action="call_tool",
                tool_calls=[],
                tool_results=[
                    ToolResult(
                        tool_name="t",
                        success=True,
                        content=long_content,
                    )
                ],
            )
        )

        formatted = agent._format_history()
        assert "x" * 4000 in formatted
        assert "x" * 4001 not in formatted

    def test_empty_history(self, mock_model):
        agent = _make_agent(mock_model)
        assert agent._format_history() == ""


@pytest.mark.unit
class TestToolCallSchema:
    """Test ToolCall.arguments round-trips correctly."""

    def test_json_string_parsed_to_dict(self):
        tc = ToolCall(tool_name="test", arguments='{"x": 1}')
        assert tc.arguments == {"x": 1}

    def test_dict_passed_through(self):
        tc = ToolCall(tool_name="test", arguments={"x": 1})
        assert tc.arguments == {"x": 1}

    def test_model_dump_roundtrip(self):
        tc = ToolCall(tool_name="test", arguments='{"x": 1}')
        dumped = tc.model_dump()
        restored = ToolCall(**dumped)
        assert restored.arguments == {"x": 1}

    def test_empty_string_becomes_empty_dict(self):
        tc = ToolCall(tool_name="test", arguments="{}")
        assert tc.arguments == {}

    def test_invalid_json_becomes_empty_dict(self):
        tc = ToolCall(tool_name="test", arguments="not json")
        assert tc.arguments == {}

    def test_invalid_json_is_logged(self, caplog):
        """Silently dropping the payload makes the server's 422 unreadable."""
        with caplog.at_level("ERROR", logger="rhesis.sdk.agents.schemas"):
            ToolCall(tool_name="test", arguments="{broken")
        assert "not valid JSON" in caplog.text

    def test_valid_json_non_object_becomes_empty_dict(self):
        """A bare list parses fine but would otherwise fail ToolCall validation."""
        tc = ToolCall(tool_name="test", arguments="[1, 2]")
        assert tc.arguments == {}

    def test_default_is_empty_dict(self):
        tc = ToolCall(tool_name="test")
        assert tc.arguments == {}


@pytest.mark.unit
class TestFormatTools:
    """Test the tool descriptions rendered into the iteration prompt."""

    @pytest.fixture
    def agent(self):
        model = Mock(spec=BaseLLM)
        model.a_generate = AsyncMock(return_value={})
        return _make_agent(model)

    @staticmethod
    def _tool(properties, required=None):
        schema = {"type": "object", "properties": properties}
        if required:
            schema["required"] = required
        return [{"name": "t", "description": "d", "inputSchema": schema}]

    def test_no_tools(self, agent):
        assert agent._format_tools([]) == "(no tools available)"

    def test_top_level_params_and_required_flag(self, agent):
        out = agent._format_tools(
            self._tool({"name": {"type": "string", "description": "The name"}}, ["name"])
        )
        assert "name: string (required)  -- The name" in out

    def test_server_managed_fields_excluded(self, agent):
        out = agent._format_tools(self._tool({"id": {"type": "string"}, "x": {"type": "string"}}))
        assert "id:" not in out
        assert "x: string" in out

    def test_nested_id_is_kept(self, agent):
        """A nested 'id' is a reference, not a server-managed field.

        generate_test_set's sources items carry only an id — hiding it
        would contradict the tool description.
        """
        out = agent._format_tools(
            self._tool(
                {
                    "sources": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {"id": {"type": "string"}},
                            "required": ["id"],
                        },
                    }
                }
            )
        )
        assert "id: string (required)" in out

    def test_array_item_properties_are_expanded(self, agent):
        """The 'tests: array[object]' case — item fields must be visible."""
        out = agent._format_tools(
            self._tool(
                {
                    "tests": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "requirement": {"type": "string"},
                                "category": {"type": "string"},
                            },
                            "required": ["requirement", "category"],
                        },
                    }
                },
                ["tests"],
            )
        )
        assert "tests: array[object] (required)" in out
        assert "Each item:" in out
        assert "requirement: string (required)" in out
        assert "category: string (required)" in out

    def test_nested_object_properties_are_expanded(self, agent):
        out = agent._format_tools(
            self._tool(
                {
                    "config": {
                        "type": "object",
                        "properties": {"generation_prompt": {"type": "string"}},
                    }
                }
            )
        )
        assert "generation_prompt: string" in out

    def test_optional_wrapper_is_unwrapped(self, agent):
        """Optional[Model] arrives as anyOf[Model, null] and must still expand."""
        out = agent._format_tools(
            self._tool(
                {
                    "prompt": {
                        "anyOf": [
                            {
                                "type": "object",
                                "properties": {"content": {"type": "string"}},
                                "required": ["content"],
                            },
                            {"type": "null"},
                        ]
                    }
                }
            )
        )
        assert "content: string (required)" in out

    def test_recursion_stops_at_max_depth(self, agent):
        """Three levels below the top — enough for tests[].prompt.content — then stop."""
        deep = {
            "type": "object",
            "properties": {
                "l1": {
                    "type": "object",
                    "properties": {
                        "l2": {
                            "type": "object",
                            "properties": {
                                "l3": {
                                    "type": "object",
                                    "properties": {"l4": {"type": "string"}},
                                }
                            },
                        }
                    },
                }
            },
        }
        out = agent._format_tools([{"name": "t", "description": "d", "inputSchema": deep}])
        assert "l1: object" in out
        assert "l2: object" in out
        assert "l3: object" in out
        assert "l4:" not in out

    def test_dict_any_object_has_nothing_to_expand(self, agent):
        """Dict[str, Any] renders as a bare object with no invented fields."""
        out = agent._format_tools(self._tool({"metadata": {"type": "object"}}))
        assert "metadata: object" in out
        assert "Each item:" not in out

    def test_enum_renders_literals(self, agent):
        out = agent._format_tools(
            self._tool({"test_type": {"type": "string", "enum": ["Single-Turn", "Multi-Turn"]}})
        )
        assert 'test_type: "Single-Turn" | "Multi-Turn"' in out


class TestSystemPromptCaching:
    """The per-step call marks the system prompt for the cache where the model supports it."""

    def _model(self, caches: bool):
        model = Mock(spec=BaseLLM)
        model.caches_marked_prompts = caches
        model.a_generate = AsyncMock(return_value=_finish_dict("hello"))
        return model

    @pytest.mark.asyncio
    async def test_marks_system_prompt_when_supported(self):
        model = self._model(True)
        await _make_agent(model).run_async("hi")

        kwargs = model.a_generate.call_args.kwargs
        system, user = kwargs["messages"]
        assert system["role"] == "system"
        assert system["content"][0]["cache_control"] == {"type": "ephemeral"}
        assert system["content"][0]["text"] == _make_agent(model).system_prompt
        assert user["role"] == "user" and "hi" in user["content"]
        assert "system_prompt" not in kwargs

    @pytest.mark.asyncio
    async def test_plain_prompt_when_not_supported(self):
        model = self._model(False)
        await _make_agent(model).run_async("hi")

        kwargs = model.a_generate.call_args.kwargs
        assert "messages" not in kwargs
        assert "hi" in kwargs["prompt"]
        assert kwargs["system_prompt"]


class TestServerErrorDetail:
    """The record names which argument a 422 rejected, which is the point of it."""

    @staticmethod
    def _detail(error):
        from rhesis.sdk.agents.base import _server_error_detail

        return _server_error_detail(error)

    def test_a_422_names_the_field_and_the_type(self):
        error = json.dumps(
            {
                "status_code": 422,
                "detail": {
                    "detail": [
                        {
                            "type": "dict_type",
                            "loc": ["body", "config"],
                            "msg": "Input should be a valid dictionary",
                        }
                    ]
                },
            }
        )

        assert self._detail(error) == " status=422 field=config error_type=dict_type"

    def test_a_detail_list_at_the_top_level_reads_the_same(self):
        error = json.dumps(
            {"status_code": 422, "detail": [{"type": "missing", "loc": ["body", "name"]}]}
        )

        assert self._detail(error) == " status=422 field=name error_type=missing"

    def test_a_status_with_no_field_detail_still_records_the_status(self):
        assert self._detail(json.dumps({"status_code": 500, "detail": "boom"})) == " status=500"

    @pytest.mark.parametrize(
        "error",
        [None, "", "Missing required argument(s): name.", "{status_code: not json}", "[]"],
    )
    def test_anything_that_is_not_a_server_body_records_nothing(self, error):
        assert self._detail(error) == ""
