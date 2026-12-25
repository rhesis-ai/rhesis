"""Base classes for agents and tools.

BaseAgent provides the ReAct loop. BaseTool is the abstract tool interface.
MCPTool adapts MCP servers into the BaseTool interface.
"""

import asyncio
import json
import logging
import time
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import jinja2
from opentelemetry import trace
from pydantic import ValidationError

from rhesis.sdk.agents.constants import Action, InternalTool, ToolOutcome
from rhesis.sdk.agents.errors import format_user_facing_error
from rhesis.sdk.agents.events import AgentEventHandler, _emit
from rhesis.sdk.agents.schemas import (
    AgentAction,
    AgentResult,
    ExecutionStep,
    ToolCall,
    ToolResult,
)
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.factory import get_model
from rhesis.sdk.telemetry.content_capture import content_capture_enabled
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.context import is_tracing_disabled
from rhesis.telemetry.schemas import AIOperationType

logger = logging.getLogger(__name__)

# Cap prompt/completion content stamped on LLM spans to keep the OTEL
# exporter payload small.  Matches the tool-tracing cap.
_MAX_LLM_CONTENT = 8000

_LLM_TRACER = trace.get_tracer("rhesis.sdk.agents.llm")

# How many levels of nested object/array-item properties to expand in the
# tool descriptions.  Two covers ``tests[].prompt.content`` — the deepest
# shape in the Rhesis catalog — without bloating the prompt further.
_MAX_SCHEMA_DEPTH = 2

# Fields managed by the server — agents should never send these.
_SERVER_MANAGED_FIELDS: frozenset[str] = frozenset(
    {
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
)


# ── error messages ─────────────────────────────────────────────────


_MODEL_CAPABILITY_HINT = (
    "The selected generation model could not produce a valid response. "
    "This usually means the model isn't capable of following the "
    "structured-output schema reliably. Try a more capable model "
    "(e.g. switch your generation model in workspace settings) and "
    "send the message again."
)


def _server_error_detail(error: Optional[str]) -> str:
    """The status and rejected field of a server error, as logfmt, else "".

    A tool's error is the server's JSON body, so this reads its structure rather
    than its prose. Which field a 422 names is the point of the whole record: it
    says which argument the model keeps getting wrong.
    """
    if not error or "status_code" not in error:
        return ""
    try:
        body = json.loads(error)
    except (TypeError, ValueError):
        return ""
    if not isinstance(body, dict):
        return ""

    parts = []
    status = body.get("status_code")
    if isinstance(status, int):
        parts.append(f" status={status}")

    detail = body.get("detail")
    if isinstance(detail, dict):
        detail = detail.get("detail")
    if isinstance(detail, list) and detail and isinstance(detail[0], dict):
        first = detail[0]
        loc = first.get("loc")
        if isinstance(loc, list):
            field = ".".join(str(p) for p in loc if p != "body")
            if field:
                parts.append(f" field={field}")
        kind = first.get("type")
        if isinstance(kind, str):
            parts.append(f" error_type={kind}")
    return "".join(parts)


def _model_capability_message(provider_detail: Optional[str] = None) -> str:
    """Build a user-facing message for LLM structured-output failures."""
    if provider_detail:
        # Avoid leaking the generic provider fallback string back to the
        # user; it adds no information beyond the hint above.
        generic = "an error occurred while processing the request"
        if provider_detail.strip().lower().rstrip(".") != generic:
            return f"{_MODEL_CAPABILITY_HINT} (model error: {provider_detail})"
    return _MODEL_CAPABILITY_HINT


# ── MCP content extraction ─────────────────────────────────────────


def extract_mcp_content(result) -> str:
    """Extract text content from an MCP tool result.

    Shared by ``MCPTool.execute()`` and ``ToolExecutor._extract_content()``.
    """
    content_parts = []
    content_list = getattr(result, "content", None)
    if not content_list:
        return ""
    for item in content_list:
        if hasattr(item, "text"):
            content_parts.append(item.text)
        elif hasattr(item, "resource"):
            resource = item.resource
            if hasattr(resource, "text"):
                content_parts.append(resource.text)
    return "\n\n".join(content_parts)


# ── BaseTool ────────────────────────────────────────────────────────


class BaseTool(ABC):
    """Abstract base class for tools that agents can invoke.

    Subclass this to create concrete tools. Both SDK-side and
    backend-side tools share this interface.
    """

    @property
    @abstractmethod
    def name(self) -> str:
        """Unique name identifying this tool."""
        ...

    @property
    @abstractmethod
    def description(self) -> str:
        """Human-readable description of what this tool does."""
        ...

    @property
    def parameters_schema(self) -> dict:
        """JSON Schema describing accepted parameters."""
        return {}

    @property
    def requires_confirmation(self) -> Optional[bool]:
        """Whether this tool requires user confirmation before execution.

        Returns ``True`` for tools that modify state, ``False`` for
        read-only tools, or ``None`` to let the agent infer from
        other metadata (e.g. HTTP method).  Subclasses override this
        to declare their intent explicitly.
        """
        return None

    @abstractmethod
    async def execute(self, **kwargs) -> ToolResult:
        """Execute this tool with the given arguments."""
        ...

    def to_dict(self) -> dict:
        """Serialize tool metadata for LLM tool descriptions."""
        d: dict = {
            "name": self.name,
            "description": self.description,
            "inputSchema": self.parameters_schema,
        }
        if self.requires_confirmation is not None:
            d["requires_confirmation"] = self.requires_confirmation
        return d


# ── MCPTool ─────────────────────────────────────────────────────────


class MCPTool:
    """Wraps an MCP server as a tool source for agents.

    MCPTool is not a single tool -- it represents a *server* that
    exposes multiple tools via the MCP protocol. Agents expand it
    into individual tool descriptions at runtime.
    """

    def __init__(self, client):
        self._client = client
        self._connected = False

    @classmethod
    def from_url(
        cls,
        url: str,
        api_key: Optional[str] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> "MCPTool":
        """Connect to an MCP server via HTTP/StreamableHTTP."""
        from rhesis.sdk.agents.mcp.client import MCPClient

        final_headers = dict(headers or {})
        if api_key:
            final_headers["Authorization"] = f"Bearer {api_key}"

        client = MCPClient(
            server_name="http",
            transport_type="http",
            transport_params={"url": url, "headers": final_headers},
        )
        return cls(client=client)

    @classmethod
    def from_provider(
        cls,
        provider: str,
        credentials: Dict[str, str],
    ) -> "MCPTool":
        """Connect to a known MCP provider (confluence, jira, etc.).

        Uses built-in provider templates to configure the connection.
        """
        from rhesis.sdk.agents.mcp.client import MCPClientFactory

        factory = MCPClientFactory.from_provider(provider, credentials)
        # Get the server name from the config
        config = factory._load_config()
        servers = config.get("mcpServers", {})
        server_name = next(iter(servers))
        client = factory.create_client(server_name)
        return cls(client=client)

    async def _ensure_connected(self) -> None:
        """Connect or reconnect if the session was lost."""
        if not self._connected:
            # Reset stale state left over from a destroyed event loop
            self._client._reset()
            await self.connect()
            return
        # Session may have been destroyed (e.g. event loop closed
        # between asyncio.run() calls). Detect and reconnect.
        session = getattr(self._client, "session", None)
        if session is None:
            self._connected = False
            self._client._reset()
            await self.connect()

    async def list_tools(self) -> List[Dict[str, Any]]:
        """Discover tools from the MCP server."""
        try:
            await self._ensure_connected()
            return await self._client.list_tools()
        except Exception:
            # Reconnect on any transport error
            self._connected = False
            await self.connect()
            return await self._client.list_tools()

    async def execute(self, tool_name: str, **kwargs) -> ToolResult:
        """Route execution to the MCP server."""
        try:
            await self._ensure_connected()
        except Exception:
            self._connected = False
            await self.connect()

        result = await self._client.call_tool(tool_name, kwargs)
        content = extract_mcp_content(result)

        # Check for MCP-level errors
        if hasattr(result, "isError") and result.isError:
            return ToolResult(
                tool_name=tool_name,
                success=False,
                content="",
                error=content,
                reason=ToolOutcome.SERVER_ERROR,
            )

        return ToolResult(tool_name=tool_name, success=True, content=content)

    async def connect(self) -> None:
        """Connect to the MCP server."""
        await self._client.connect()
        self._connected = True

    async def disconnect(self) -> None:
        """Disconnect from the MCP server."""
        await self._client.disconnect()
        self._connected = False


# ── BaseAgent ───────────────────────────────────────────────────────


class BaseAgent:
    """Base class providing the ReAct reasoning loop.

    Provides concrete defaults for tool routing and execution so
    that subclasses only need to override behaviour they want to
    customise. ``MCPAgent`` overrides ``get_available_tools()`` and
    ``execute_tool()``; ``ArchitectAgent`` overrides prompt building
    and adds multi-turn conversation state.

    Supports event handlers for lifecycle notifications (tool start/end,
    LLM invocations, iteration progress, etc.). Pass a list of
    ``AgentEventHandler`` instances to receive events.
    """

    _MAX_FAILURES_PER_TOOL = 3
    _DEFAULT_HISTORY_WINDOW = 20

    def __init__(
        self,
        model: Optional[Union[str, BaseLLM]] = None,
        system_prompt: Optional[str] = None,
        max_iterations: int = 10,
        tools: Optional[List[Union[BaseTool, MCPTool]]] = None,
        max_tool_executions: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        history_window: Optional[int] = None,
        verbose: bool = False,
        prompt_templates_dir: Optional[Path] = None,
        jinja_env: Optional[jinja2.Environment] = None,
        event_handlers: Optional[List[AgentEventHandler]] = None,
    ):
        # Template environment
        templates_dir = prompt_templates_dir or (Path(__file__).parent / "mcp" / "prompt_templates")
        if jinja_env is not None:
            self._jinja_env = jinja_env
        else:
            self._jinja_env = jinja2.Environment(
                loader=jinja2.FileSystemLoader(str(templates_dir)),
                autoescape=False,
                trim_blocks=True,
                lstrip_blocks=True,
            )

        self.model = self._resolve_model(model)
        self.system_prompt = system_prompt or self._load_default_system_prompt()
        self.max_iterations = max_iterations
        self._tools: List[Union[BaseTool, MCPTool]] = list(tools or [])
        # Tool names each MCP provider serves, looked up once per provider.
        self._provider_tool_names: Dict[int, set] = {}
        self._max_tool_executions = (
            max_tool_executions if max_tool_executions is not None else max_iterations * 3
        )
        self._timeout_seconds = timeout_seconds
        self._history_window = (
            history_window if history_window is not None else self._DEFAULT_HISTORY_WINDOW
        )
        self.verbose = verbose
        self._event_handlers: List[AgentEventHandler] = list(event_handlers or [])
        self._execution_history: List[ExecutionStep] = []
        # This turn's failed calls (call key -> error) and failures per tool, so a
        # call that already failed is refused instead of sent again.
        self._turn_failures: Dict[str, str] = {}
        self._turn_failure_counts: Dict[str, int] = {}
        self._needs_confirmation = False
        self._turn_lock = asyncio.Lock()

    @property
    def needs_confirmation(self) -> bool:
        """Whether the last response asks the user to confirm an action.

        This flag is set by ``_handle_finish_action`` from the LLM's
        ``AgentAction.needs_confirmation`` field.  It is a passive
        record of intent — enforcement (blocking tool calls until the
        user confirms) is implemented by subclasses that override
        ``_handle_tool_calls``.  See ``ArchitectAgent`` for the
        concrete write-guard implementation.
        """
        return self._needs_confirmation

    # ── tool interface (concrete defaults) ─────────────────────────

    async def get_available_tools(self) -> List[Dict[str, Any]]:
        """Aggregate tool descriptions from all tool sources."""
        all_tools: List[Dict[str, Any]] = []
        for tool in self._tools:
            if isinstance(tool, MCPTool):
                all_tools.extend(await tool.list_tools())
            elif isinstance(tool, BaseTool):
                all_tools.append(tool.to_dict())
        return all_tools

    async def execute_tool(self, tool_call: ToolCall) -> ToolResult:
        """Route a tool call to the matching tool source."""
        tool_name = tool_call.tool_name
        arguments = tool_call.arguments

        for tool in self._tools:
            if isinstance(tool, BaseTool):
                if tool.name == tool_name:
                    try:
                        return await tool.execute(**arguments, _event_handlers=self._event_handlers)
                    except Exception as e:
                        return ToolResult(
                            tool_name=tool_name,
                            success=False,
                            error=str(e),
                            reason=ToolOutcome.TOOL_ERROR,
                        )
            elif isinstance(tool, MCPTool):
                # A provider answers an unknown name with an error rather than passing,
                # which would hide a named tool listed after it.
                if not await self._provider_serves(tool, tool_name):
                    continue
                try:
                    return await tool.execute(tool_name, **arguments)
                except Exception as e:
                    error_str = str(e).lower()
                    if "not found" in error_str:
                        continue
                    return ToolResult(
                        tool_name=tool_name,
                        success=False,
                        error=str(e),
                        reason=ToolOutcome.TOOL_ERROR,
                    )

        return ToolResult(
            tool_name=tool_name,
            success=False,
            error=f"Tool '{tool_name}' not found",
            reason=ToolOutcome.UNKNOWN_TOOL,
        )

    async def _provider_serves(self, provider: "MCPTool", tool_name: str) -> bool:
        names = self._provider_tool_names.get(id(provider))
        if names is None:
            try:
                names = {t.get("name") for t in await provider.list_tools()}
            except Exception:
                # Can't tell; let execute() decide, as before.
                return True
            self._provider_tool_names[id(provider)] = names
        return tool_name in names

    # ── model helpers ───────────────────────────────────────────────

    @staticmethod
    def _resolve_model(
        model: Optional[Union[str, BaseLLM]],
    ) -> BaseLLM:
        """Convert model string or instance to BaseLLM."""
        if isinstance(model, BaseLLM):
            return model
        return get_model(model)

    # ── prompt helpers ──────────────────────────────────────────────

    def _load_default_system_prompt(self) -> str:
        template = self._jinja_env.get_template("system_prompt.j2")
        return template.render()

    def _prompt_kwargs(self, prompt: str) -> Dict[str, Any]:
        """The prompt arguments for one step's model call.

        The system prompt is the same on every step of every session, so where the
        provider supports it, it is marked for the prompt cache. Implicit caching
        alone was seen missing even on identical back-to-back calls.
        """
        if not self.system_prompt or self.model.caches_marked_prompts is not True:
            return {"prompt": prompt, "system_prompt": self.system_prompt}
        system_block = {
            "type": "text",
            "text": self.system_prompt,
            "cache_control": {"type": "ephemeral"},
        }
        return {
            "messages": [
                {"role": "system", "content": [system_block]},
                {"role": "user", "content": prompt},
            ]
        }

    def _build_prompt(
        self,
        user_query: str,
        available_tools: List[Dict[str, Any]],
    ) -> str:
        tools_text = self._format_tools(available_tools)
        history_text = self._format_history()
        template = self._jinja_env.get_template("iteration_prompt.j2")
        return template.render(
            user_query=user_query,
            tools_text=tools_text,
            history_text=history_text,
        )

    @staticmethod
    def _unwrap_optional(prop: Dict[str, Any]) -> Dict[str, Any]:
        """Return the single meaningful variant of an ``anyOf``/``oneOf``.

        ``Optional[Simulation]`` reaches us as ``anyOf: [Simulation, null]``.
        Unwrapping it is what lets the nested renderer see the object's
        fields instead of stopping at the union.
        """
        for key in ("anyOf", "oneOf"):
            if key in prop:
                variants = [v for v in prop[key] if v.get("type") != "null"]
                if len(variants) == 1:
                    return variants[0]
        return prop

    @staticmethod
    def _schema_type(prop: Dict[str, Any]) -> str:
        """Derive a human-readable type string from a JSON Schema property."""
        # Enum values → show literals
        if "enum" in prop:
            return " | ".join(f'"{v}"' for v in prop["enum"])

        # anyOf / oneOf (e.g. Optional[ScoreType])
        for key in ("anyOf", "oneOf"):
            if key in prop:
                parts: List[str] = []
                for variant in prop[key]:
                    if variant.get("type") == "null":
                        continue
                    parts.append(BaseAgent._schema_type(variant))
                return " | ".join(parts) if parts else "any"

        typ = prop.get("type", "any")

        if typ == "array":
            items = prop.get("items", {})
            inner = BaseAgent._schema_type(items)
            return f"array[{inner}]"

        return str(typ)

    def _format_schema_properties(
        self,
        schema: Dict[str, Any],
        indent: str,
        depth: int,
    ) -> List[str]:
        """Render a JSON Schema object's properties as indented lines."""
        properties = schema.get("properties", {})
        required_set = set(schema.get("required", []))

        lines: List[str] = []
        for pname, pschema in properties.items():
            # Only the request body's own top-level fields are server-managed.
            # Nested objects use the same names for real references — the
            # ``id`` inside a ``sources`` item is the one field that matters.
            if depth == 0 and pname in _SERVER_MANAGED_FIELDS:
                continue
            type_str = self._schema_type(pschema)
            req = " (required)" if pname in required_set else ""
            pdesc = pschema.get("description", "")
            line = f"{indent}{pname}: {type_str}{req}"
            if pdesc:
                line += f"  -- {pdesc}"
            lines.append(line)
            if depth < _MAX_SCHEMA_DEPTH:
                lines.extend(self._format_nested_properties(pschema, indent + "  ", depth + 1))
        return lines

    def _format_nested_properties(
        self,
        prop: Dict[str, Any],
        indent: str,
        depth: int,
    ) -> List[str]:
        """Render the inner shape of an object or array-of-object property.

        Without this the LLM only ever sees ``array[object]`` and has to
        guess the item fields, which is a common source of 422s from the
        server on its first attempt.
        """
        inner = self._unwrap_optional(prop)

        if inner.get("type") == "array":
            items = self._unwrap_optional(inner.get("items", {}))
            if items.get("properties"):
                return [f"{indent}Each item:"] + self._format_schema_properties(
                    items, indent + "  ", depth
                )
            return []

        if inner.get("properties"):
            return self._format_schema_properties(inner, indent, depth)
        return []

    def _format_tools(self, tools: List[Dict[str, Any]]) -> str:
        """Build a rich tool description for the LLM.

        Each parameter shows its type, whether it is required, and its
        description.  Nested object and array-item shapes are expanded up
        to ``_MAX_SCHEMA_DEPTH`` levels.  Server-managed fields are
        excluded so the LLM never tries to send them.
        """
        if not tools:
            return "(no tools available)"

        descriptions: List[str] = []
        for tool in tools:
            desc = f"- {tool['name']}: {tool.get('description', 'No description')}"
            schema = tool.get("inputSchema") or {}

            param_lines = self._format_schema_properties(schema, "    ", 0)
            if param_lines:
                desc += "\n  Parameters:\n" + "\n".join(param_lines)

            descriptions.append(desc)
        return "\n".join(descriptions)

    def _format_history(self) -> str:
        if not self._execution_history:
            return ""
        window = self._execution_history[-self._history_window :]
        parts: List[str] = []
        if len(self._execution_history) > self._history_window:
            omitted = len(self._execution_history) - self._history_window
            parts.append(f"[... {omitted} earlier tool steps omitted ...]")
        for step in window:
            parts.append(f"[Tool iteration {step.iteration}] Reasoning: {step.reasoning[:200]}")
            if step.tool_calls:
                for tc in step.tool_calls:
                    parts.append(f"  Called: {tc.tool_name}")
            if step.tool_results:
                for tr in step.tool_results:
                    if tr.success:
                        content_preview = tr.content[:4000]
                        parts.append(f"  Result ({tr.tool_name}): {content_preview}")
                    else:
                        parts.append(f"  Error ({tr.tool_name}): {tr.error}")
        return "\n".join(parts)

    # ── ReAct loop ──────────────────────────────────────────────────

    async def _run_loop(self, user_query: str) -> str:
        """Core ReAct loop. Returns final answer or a fallback message."""
        available_tools = await self.get_available_tools()
        logger.info(f"[Agent] Discovered {len(available_tools)} tools")

        iteration = 0
        tool_exec_count = 0
        turn_start = time.monotonic()
        self._turn_failures = {}
        self._turn_failure_counts = {}

        while iteration < self.max_iterations:
            iteration += 1

            # Timeout guard
            if self._timeout_seconds is not None:
                elapsed = time.monotonic() - turn_start
                if elapsed >= self._timeout_seconds:
                    logger.warning("Agent timed out after %.1fs", elapsed)
                    return (
                        "I've run out of time for this turn. "
                        "Please send another message to continue."
                    )

            if self.verbose:
                print(f"\n{'=' * 70}")
                print(f"Iteration {iteration}/{self.max_iterations}")
                print("=" * 70)

            step, should_finish = await self._execute_iteration(
                user_query, available_tools, iteration
            )
            self._execution_history.append(step)

            if should_finish:
                if self.verbose:
                    print(f"\nAgent finished after {iteration} iteration(s)")
                if step.action == Action.FINISH and step.tool_results:
                    return step.tool_results[0].content
                return ""

            # Track tool executions for the failsafe
            if step.action == Action.CALL_TOOL and step.tool_calls:
                tool_exec_count += len(step.tool_calls)
                if tool_exec_count > self._max_tool_executions:
                    logger.warning(
                        "Agent exceeded max tool executions (%d)",
                        self._max_tool_executions,
                    )
                    return (
                        "I've reached the maximum number of tool "
                        "calls for this turn. Please send another "
                        "message to continue."
                    )

        if self.verbose:
            print(f"\nMax iterations ({self.max_iterations}) reached")
        return (
            "I've reached the maximum number of internal "
            "iterations for this turn. Please send another "
            "message to continue."
        )

    async def run_async(self, user_query: str) -> AgentResult:
        """Execute the ReAct loop asynchronously."""
        async with self._turn_lock:
            self._execution_history.clear()
            await _emit(self._event_handlers, "on_agent_start", query=user_query)

            if self.verbose:
                print("\n" + "=" * 70)
                print("Agent Starting")
                print("=" * 70)
                print(f"Max iterations: {self.max_iterations}")

            final_answer = await self._run_loop(user_query)

            max_reached = len(self._execution_history) >= self.max_iterations and not any(
                s.action == Action.FINISH for s in self._execution_history
            )
            finished_ok = any(s.action == Action.FINISH for s in self._execution_history)

            # Check if the last finish step had an error
            success = finished_ok
            error = None
            if finished_ok:
                last_finish = next(
                    s for s in reversed(self._execution_history) if s.action == Action.FINISH
                )
                if last_finish.tool_results and not last_finish.tool_results[0].success:
                    success = False
                    error = last_finish.tool_results[0].error or "Unknown error"
            elif max_reached:
                success = False
                error = f"Agent did not complete task within {self.max_iterations} iterations."
            else:
                # Failsafe (timeout / max tool calls) triggered
                success = False
                error = final_answer

            result = AgentResult(
                final_answer=final_answer,
                execution_history=list(self._execution_history),
                iterations_used=len(self._execution_history),
                max_iterations_reached=max_reached,
                success=success,
                error=error,
            )
            await _emit(self._event_handlers, "on_agent_end", result=result)
            return result

    def run(self, user_query: str) -> AgentResult:
        """Execute the agent synchronously."""
        return asyncio.run(self.run_async(user_query))

    # ── iteration helpers ───────────────────────────────────────────

    async def _execute_iteration(
        self,
        user_query: str,
        available_tools: List[Dict[str, Any]],
        iteration: int,
    ) -> Tuple[ExecutionStep, bool]:
        """Execute one ReAct iteration."""
        await _emit(
            self._event_handlers,
            "on_iteration_start",
            iteration=iteration,
        )

        prompt = self._build_prompt(user_query, available_tools)
        action = await self._get_llm_action(prompt, iteration)
        if action is None:
            step = self._create_error_step(iteration, "Failed to parse LLM response")
            await _emit(
                self._event_handlers,
                "on_iteration_end",
                iteration=iteration,
                action="error",
            )
            return step, True

        if self.verbose:
            print(f"\n   Reasoning: {action.reasoning}")
            print(f"   Action: {action.action}")

        if action.action == Action.FINISH:
            result = await self._handle_finish_action(action, iteration)
        elif action.action == Action.CALL_TOOL:
            result = await self._handle_tool_calls(action, iteration)
            self._record_tool_outcomes(result[0])
        else:
            result = self._handle_unknown_action(action, iteration)

        await _emit(
            self._event_handlers,
            "on_iteration_end",
            iteration=iteration,
            action=action.action,
        )
        return result

    async def _get_llm_action(self, prompt: str, iteration: int) -> Optional[AgentAction]:
        logger.info(f"[Agent] Iteration {iteration}: Sending prompt to LLM")
        if self.verbose:
            print("\nReasoning...")

        await _emit(self._event_handlers, "on_llm_start", iteration=iteration)

        _span_cm = (
            trace.use_span(trace.NonRecordingSpan(trace.INVALID_SPAN_CONTEXT))
            if is_tracing_disabled()
            else _LLM_TRACER.start_as_current_span(
                AIOperationType.LLM_INVOKE,
                kind=trace.SpanKind.CLIENT,
            )
        )
        with _span_cm as span:
            span.set_attribute(AIAttributes.OPERATION_TYPE, AIAttributes.OPERATION_LLM_INVOKE)
            provider = getattr(self.model, "PROVIDER", "") or type(self.model).__name__
            model_name = getattr(self.model, "model_name", "")
            if provider:
                span.set_attribute(AIAttributes.MODEL_PROVIDER, str(provider))
            if model_name:
                span.set_attribute(AIAttributes.MODEL_NAME, str(model_name))
            span.set_attribute("agent.iteration", iteration)
            if content_capture_enabled():
                span.add_event(
                    AIEvents.PROMPT,
                    {
                        AIAttributes.PROMPT_ROLE: "user",
                        AIAttributes.PROMPT_CONTENT: prompt[:_MAX_LLM_CONTENT],
                    },
                )

            try:
                response = await self.model.a_generate(
                    schema=AgentAction, **self._prompt_kwargs(prompt)
                )

                # Providers signal failure (HTTP error, no JSON in output,
                # etc.) by returning ``{"error": "..."}`` instead of an
                # ``AgentAction`` payload. Most often this means the
                # configured generation model can't reliably produce
                # structured output. Surface a message that points the
                # user at their model settings rather than letting it
                # trip the AgentAction validator.
                if (
                    isinstance(response, dict)
                    and "error" in response
                    and "reasoning" not in response
                    and "action" not in response
                ):
                    provider_msg = str(response.get("error") or "LLM request failed")
                    logger.error(
                        "[Agent] LLM provider returned error: %s",
                        provider_msg,
                    )
                    span.set_attribute(AIAttributes.ERROR_TYPE, "provider_error")
                    span.set_status(trace.Status(trace.StatusCode.ERROR, provider_msg))
                    await _emit(
                        self._event_handlers,
                        "on_error",
                        error=RuntimeError(_model_capability_message(provider_msg)),
                    )
                    return None

                if isinstance(response, dict):
                    action = AgentAction(**response)
                else:
                    action = AgentAction(**json.loads(response))
                logger.info(
                    f"[Agent] Iteration {iteration}: "
                    f"Action={action.action}, "
                    f"Reasoning='{action.reasoning[:100]}...'"
                )
                span.set_attribute("agent.action", str(action.action))
                if content_capture_enabled():
                    span.add_event(
                        AIEvents.COMPLETION,
                        {AIAttributes.COMPLETION_CONTENT: action.reasoning[:_MAX_LLM_CONTENT]},
                    )
                span.set_status(trace.Status(trace.StatusCode.OK))
                await _emit(self._event_handlers, "on_llm_end", action=action)
                return action
            except (ValueError, TypeError, KeyError, ValidationError) as e:
                # These arise when the LLM produces malformed or non-
                # schema-compliant JSON (e.g. AgentAction(**response)
                # fails because a required field is missing or has the
                # wrong type, raising pydantic.ValidationError). That
                # is a model capability issue, so surface the friendly
                # hint.
                logger.error(
                    f"[Agent] Failed to parse LLM response: {e}",
                    exc_info=True,
                )
                span.set_attribute(AIAttributes.ERROR_TYPE, "schema_validation_error")
                span.set_status(trace.Status(trace.StatusCode.ERROR, str(e)))
                span.record_exception(e)
                friendly = RuntimeError(_model_capability_message())
                await _emit(self._event_handlers, "on_error", error=friendly)
                return None
            except Exception as e:
                # Network errors, rate limits, timeouts, etc. — pass
                # through the real exception so the user gets an
                # actionable message rather than a misleading "model
                # isn't capable" hint.
                logger.error(
                    "[Agent] Unexpected error during LLM request: %s",
                    e,
                    exc_info=True,
                )
                span.set_attribute(AIAttributes.ERROR_TYPE, "transport_error")
                span.set_status(trace.Status(trace.StatusCode.ERROR, str(e)))
                span.record_exception(e)
                friendly = RuntimeError(format_user_facing_error(e))
                await _emit(self._event_handlers, "on_error", error=friendly)
                return None

    async def _handle_finish_action(
        self, action: AgentAction, iteration: int
    ) -> Tuple[ExecutionStep, bool]:
        logger.info("[Agent] Agent finishing")
        self._needs_confirmation = action.needs_confirmation
        if self.verbose:
            ans = action.final_answer[:200] if action.final_answer else ""
            print(f"\nFinal Answer: {ans}...")
        return (
            ExecutionStep(
                iteration=iteration,
                reasoning=action.reasoning,
                action=Action.FINISH,
                tool_calls=[],
                tool_results=[
                    ToolResult(
                        tool_name=InternalTool.FINISH,
                        success=True,
                        content=action.final_answer or "",
                    )
                ],
            ),
            True,
        )

    async def _stream_final_response(
        self,
        prompt: str,
        system_prompt: str,
        fallback_content: str,
        needs_confirmation: bool = False,
    ) -> str:
        """Stream a final response via generate_stream(), emitting events.

        Returns the full accumulated text. On error, emits on_stream_end
        with the error and returns the fallback content.
        """
        await _emit(
            self._event_handlers,
            "on_stream_start",
            needs_confirmation=needs_confirmation,
        )

        accumulated = ""
        try:
            async for chunk in self.model.generate_stream(
                prompt=prompt,
                system_prompt=system_prompt,
            ):
                accumulated += chunk
                await _emit(
                    self._event_handlers,
                    "on_text_chunk",
                    chunk=chunk,
                )

            await _emit(
                self._event_handlers,
                "on_stream_end",
                content=accumulated,
            )
            return accumulated

        except Exception as e:
            logger.error("Streaming failed, falling back to seed: %s", e, exc_info=True)
            await _emit(
                self._event_handlers,
                "on_stream_end",
                content=fallback_content,
                error=format_user_facing_error(e),
            )
            return fallback_content

    async def _handle_tool_calls(
        self, action: AgentAction, iteration: int
    ) -> Tuple[ExecutionStep, bool]:
        if not action.tool_calls:
            logger.warning("Action is '%s' but no tool_calls provided", Action.CALL_TOOL)
            return (
                ExecutionStep(
                    iteration=iteration,
                    reasoning=action.reasoning,
                    action=Action.CALL_TOOL,
                    tool_calls=[],
                    tool_results=[
                        ToolResult(
                            tool_name=InternalTool.ERROR,
                            success=False,
                            error="No tool calls specified",
                        )
                    ],
                ),
                False,
            )

        tool_names = [tc.tool_name for tc in action.tool_calls]
        logger.info(f"[Agent] Calling {len(action.tool_calls)} tool(s): {tool_names}")
        if self.verbose:
            print(f"\nCalling {len(action.tool_calls)} tool(s):")
            for tc in action.tool_calls:
                print(f"   - {tc.tool_name}")

        tool_results = await self._execute_tools(action.tool_calls, reasoning=action.reasoning)
        return (
            ExecutionStep(
                iteration=iteration,
                reasoning=action.reasoning,
                action=Action.CALL_TOOL,
                tool_calls=action.tool_calls,
                tool_results=tool_results,
            ),
            False,
        )

    async def _execute_tools(
        self, tool_calls: List[ToolCall], reasoning: str = ""
    ) -> List[ToolResult]:
        results: List[ToolResult] = []
        for tc in tool_calls:
            arguments = tc.arguments
            refused = self._refuse_repeated_failure(tc)
            if refused:
                # Never sent, so nothing for the user to see; the model reads why.
                results.append(refused)
                continue
            await _emit(
                self._event_handlers,
                "on_tool_start",
                tool_name=tc.tool_name,
                arguments=arguments,
                reasoning=reasoning,
            )

            t0 = time.monotonic()
            result = await self.execute_tool(tc)
            result.duration_ms = round((time.monotonic() - t0) * 1000)
            results.append(result)
            self._note_outcome(tc, result)

            await _emit(
                self._event_handlers,
                "on_tool_end",
                tool_name=tc.tool_name,
                result=result,
                arguments=tc.arguments,
            )

            if self.verbose:
                if result.success:
                    print(f"      + {result.tool_name}: {len(result.content)} chars")
                else:
                    print(f"      x {result.tool_name}: {result.error}")
        return results

    def _note_outcome(self, tool_call: ToolCall, result: ToolResult) -> None:
        """Track failures so a call that keeps failing is refused (see _refuse_repeated_failure)."""
        if not result.success:
            logger.warning("[Agent] Tool %s failed: %s", tool_call.tool_name, result.error)
            self._turn_failures[self._call_key(tool_call)] = result.error or ""
            self._turn_failure_counts[tool_call.tool_name] = (
                self._turn_failure_counts.get(tool_call.tool_name, 0) + 1
            )
        else:
            # Counts failures in a row: a tool called many times a turn (one chart per
            # breakdown) may correct a few rejected calls without being shut off.
            self._turn_failure_counts.pop(tool_call.tool_name, None)

    def _record_outcome(
        self, tool_name: str, outcome: str, iteration: int, detail: str = ""
    ) -> None:
        """Write how one call ended.

        Logfmt, so the shape of what goes wrong can be counted rather than
        recalled. Without it a call the agent held back left no trace at all,
        and a rejected one left only prose addressed to the model.
        """
        logger.info(
            "[Agent] tool_outcome tool=%s outcome=%s iteration=%d%s",
            tool_name,
            outcome,
            iteration,
            detail,
        )

    def _record_tool_outcomes(self, step: ExecutionStep) -> None:
        """Write how each call in a step ended."""
        for index, call in enumerate(step.tool_calls):
            if index >= len(step.tool_results):
                # A step that carries no result for a call is one still waiting
                # on the user.
                self._record_outcome(
                    call.tool_name, ToolOutcome.AWAITING_CONFIRMATION, step.iteration
                )
                continue
            result = step.tool_results[index]
            if result.success:
                self._record_outcome(call.tool_name, ToolOutcome.OK, step.iteration)
            else:
                self._record_outcome(
                    call.tool_name,
                    result.reason or ToolOutcome.TOOL_ERROR,
                    step.iteration,
                    _server_error_detail(result.error),
                )

    async def _report_unsent(
        self,
        tool_call: ToolCall,
        error: str,
        reasoning: str = "",
        failed: bool = True,
        reason: str = ToolOutcome.BAD_ARGUMENTS,
    ) -> ToolResult:
        """Report a call rejected before sending the way a failed call is reported.

        ``failed=False`` is for a call that was right to make, only not yet. It is
        not counted, so sending it again unchanged is not refused as a repeat, and
        it rides out on the result as ``deferred`` so the UI does not show it red.
        """
        refused = self._refuse_repeated_failure(tool_call) if failed else None
        if refused:
            return refused
        await _emit(
            self._event_handlers,
            "on_tool_start",
            tool_name=tool_call.tool_name,
            arguments=tool_call.arguments,
            reasoning=reasoning,
        )
        result = ToolResult(
            tool_name=tool_call.tool_name,
            success=False,
            error=error,
            deferred=not failed,
            reason=reason,
        )
        if failed:
            self._note_outcome(tool_call, result)
        await _emit(
            self._event_handlers,
            "on_tool_end",
            tool_name=tool_call.tool_name,
            result=result,
            arguments=tool_call.arguments,
        )
        return result

    @staticmethod
    def _call_key(tool_call: ToolCall) -> str:
        return (
            f"{tool_call.tool_name}:{json.dumps(tool_call.arguments, sort_keys=True, default=str)}"
        )

    def _refuse_repeated_failure(self, tool_call: ToolCall) -> Optional[ToolResult]:
        """A result refusing a call that can't succeed this turn, or None to send it.

        In production a turn spent six calls on the same failing save_plan and
        five on a rejected generate_test_set before hitting the iteration cap.
        """
        previous = self._turn_failures.get(self._call_key(tool_call))
        failures = self._turn_failure_counts.get(tool_call.tool_name, 0)
        if previous is not None:
            error = (
                f"Not sent: this exact call already failed this turn ({previous}). "
                "Change the arguments, or stop and tell the user what went wrong."
            )
        elif failures >= self._MAX_FAILURES_PER_TOOL:
            error = (
                f"Not sent: {tool_call.tool_name} has failed {failures} times in a row "
                "this turn. Stop calling it and tell the user what went wrong."
            )
        else:
            return None
        logger.warning("[Agent] Refused %s: %s", tool_call.tool_name, error)
        return ToolResult(
            tool_name=tool_call.tool_name,
            success=False,
            error=error,
            reason=ToolOutcome.REPEAT_REFUSED,
        )

    def _handle_unknown_action(
        self, action: AgentAction, iteration: int
    ) -> Tuple[ExecutionStep, bool]:
        logger.warning(f"Unknown action: {action.action}")
        return (
            ExecutionStep(
                iteration=iteration,
                reasoning=action.reasoning,
                action=action.action,
                tool_calls=[],
                tool_results=[
                    ToolResult(
                        tool_name=InternalTool.ERROR,
                        success=False,
                        error=f"Unknown action: {action.action}",
                    )
                ],
            ),
            True,
        )

    def _create_error_step(self, iteration: int, error_msg: str) -> ExecutionStep:
        return ExecutionStep(
            iteration=iteration,
            reasoning=f"Error: {error_msg}",
            action=Action.FINISH,
            tool_calls=[],
            tool_results=[
                ToolResult(
                    tool_name=InternalTool.ERROR,
                    success=False,
                    error=error_msg,
                )
            ],
        )
