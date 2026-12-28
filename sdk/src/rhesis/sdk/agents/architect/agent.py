"""ArchitectAgent -- conversational agent for building test suites.

Extends BaseAgent with multi-turn conversation, mode management, and
plan tracking. Tools are injected by the caller.
"""

import asyncio
import json
import logging
import re
from pathlib import Path
from typing import Any, ClassVar, Dict, FrozenSet, List, Optional, Set, Tuple, Union

from pydantic import ValidationError

from rhesis.sdk.agents.architect import plan_check
from rhesis.sdk.agents.architect.config import ArchitectConfig, _default_discovery_state
from rhesis.sdk.agents.architect.plan import (
    _INTERNAL_FIELDS,
    ArchitectPlan,
    build_save_plan_tool,
)
from rhesis.sdk.agents.architect.prompt_loader import (
    build_architect_jinja_env,
    render_phase_knowledge,
)
from rhesis.sdk.agents.architect.state import ArchitectAgentStateSnapshot
from rhesis.sdk.agents.architect.tool_registry import (
    PlanCategory,
    mode_for,
    plan_category_for,
    tools_for_mode,
)
from rhesis.sdk.agents.architect.workflow import WorkflowPath, resolve_workflow_path_update
from rhesis.sdk.agents.arg_validation import (
    find_missing_arguments,
    find_placeholder_ids,
    parse_encoded_arguments,
)
from rhesis.sdk.agents.base import _SERVER_MANAGED_FIELDS, BaseAgent, BaseTool, MCPTool
from rhesis.sdk.agents.chart_tool import dropped_filters, flatten_query
from rhesis.sdk.agents.constants import (
    Action,
    AgentMode,
    InternalTool,
    Role,
    ToolMeta,
    ToolOutcome,
)
from rhesis.sdk.agents.events import AgentEventHandler, _emit
from rhesis.sdk.agents.schemas import (
    AgentAction,
    AgentResult,
    ExecutionStep,
    ToolCall,
    ToolResult,
)
from rhesis.sdk.models.base import BaseLLM

logger = logging.getLogger(__name__)

# Pseudo-tools that stand for agent control flow, not fetched data.
_INTERNAL_TOOL_NAMES: FrozenSet[str] = frozenset(t.value for t in InternalTool)


def _first_sentence(text: str, limit: int) -> str:
    """A description's first sentence, on one line and at most ``limit`` characters.

    A sentence ends at punctuation followed by a capitalised word or the end, so an
    abbreviation like "e.g." or a version like "1.2" doesn't cut it short.
    """
    flat = " ".join((text or "").split())
    if not flat:
        return "No description"
    end = re.search(r"[.!?](?=\s+[A-Z]|$)", flat)
    sentence = flat[: end.end()] if end else flat
    return sentence if len(sentence) <= limit else sentence[: limit - 1].rstrip() + "…"


# Floor on an unnamed record's share of the summary budget. Below this a
# record is too clipped to be worth showing as a record at all.
_MIN_RECORD_CHARS = 400

# Sent back once when a turn read insights rows and is finishing without a chart.
CHART_NUDGE = (
    "Not finished: this turn read get_insights rows but showed no chart. Call show_chart "
    "for each breakdown your reply reports (it runs the query itself), then finish. If no "
    "chart fits this answer, finish again."
)

# Starts the message the backend sends itself when background tasks finish.
# Must match ARCHITECT_RESUME_PREFIX in rhesis.backend.app.constants.
TASK_COMPLETED_PREFIX = "[TASK_COMPLETED]"

# Marks an approved entity that now exists, in the approval scope's kind field.
_CREATED_PREFIX = "created:"

# Seed for a turn whose create/update calls were held for approval.
HELD_BACK_SEED = "Here is what I'll do once you accept. Nothing has been created yet."
# Seed for an approved turn that reached work the user hadn't approved.
HELD_BACK_NEXT_SEED = (
    "I've done what you approved. The next step goes beyond that, so it waits for your OK."
)


# ── helpers ──────────────────────────────────────────────────────
def _list_item_extras(item: Dict[str, Any]) -> List[str]:
    """The fields a compacted list line keeps beside an item's name."""
    extras: List[str] = []
    for key in ("score_type", "requirement_type"):
        val = item.get(key)
        if val not in (None, ""):
            extras.append(f"{key}={val}")
    config = item.get("config")
    target = config.get("target") if isinstance(config, dict) else None
    if isinstance(target, dict) and target.get("on"):
        extras.append(f"target={target['on']}")
    # Without these a list of runs is only names, so "the last two runs" cannot
    # be told apart and the model kept re-listing.
    for key in ("status", "created_at"):
        val = item.get(key)
        if isinstance(val, dict):
            val = val.get("name")
        if val not in (None, ""):
            extras.append(f"{key}={val}")
    return extras


def _strip_llm_internal_fields(args: Any) -> Any:
    """Remove internal-only fields from an LLM-provided save_plan payload.

    ``completed`` and ``linked_metrics`` track execution progress managed
    exclusively by the agent runtime. When the LLM calls ``save_plan``
    (which replaces the stored plan in full), it must not be able to roll
    back progress by passing stale or fabricated values for these fields.
    Strip them recursively from any dict/list structure so the Pydantic
    defaults always win on a fresh save.
    """
    if isinstance(args, dict):
        return {
            k: _strip_llm_internal_fields(v) for k, v in args.items() if k not in _INTERNAL_FIELDS
        }
    if isinstance(args, list):
        return [_strip_llm_internal_fields(item) for item in args]
    return args


def _unwrap_list_envelope(data: Any) -> Tuple[Optional[List[Any]], Dict[str, Any]]:
    """Normalise recognised list-response shapes to (items, pagination).

    Returns:
        ``(items, pagination)`` when the payload is a known list shape.
        ``(None, {})`` for a plain object or unknown shape — callers should
        fall back to treating the whole payload as a single item.

    Recognised shapes:
      - bare list                     ``[{...}, ...]``
      - MCP paginated list envelope   ``{"results": [...], "_pagination": {...}}``
      - legacy OData envelope         ``{"value": [...]}``
    """
    if isinstance(data, list):
        return data, {}
    if isinstance(data, dict):
        if isinstance(data.get("results"), list):
            return data["results"], data.get("_pagination") or {}
        if isinstance(data.get("value"), list):
            return data["value"], {}
    return None, {}


def _trim_for_summary(value: Any, max_chars: int) -> Any:
    """Drop empty values and clip runaway strings, recursively.

    ``max_chars`` is a backstop against one pathological field, not a
    summary width — an unnamed record is the only place its content is
    ever shown, so it has to arrive whole.
    """
    if isinstance(value, str):
        return value[:max_chars].rstrip() + "…" if len(value) > max_chars else value
    if isinstance(value, dict):
        trimmed = {
            k: _trim_for_summary(v, max_chars) for k, v in value.items() if v not in (None, "", [])
        }
        return trimmed
    if isinstance(value, list):
        return [_trim_for_summary(v, max_chars) for v in value]
    return value


class ArchitectAgent(BaseAgent):
    """Conversational agent for designing and creating test suites.

    Maintains state across conversation turns. Tools are injected
    by the caller -- the agent doesn't know or care whether they
    call backend services directly or go through MCP over HTTP.

    Supports ``event_handlers`` for real-time lifecycle notifications
    (tool execution, mode changes, plan updates, etc.).

    Usage::

        architect = ArchitectAgent(
            model="vertex_ai/gemini-3.1-flash-lite",
            tools=[*get_rhesis_tools(), extra_tool],
            event_handlers=[WebSocketHandler(ws.send_json)],
        )
        response = architect.chat("I need tests for a chatbot")
        response = architect.chat("Focus on safety and fairness")
        response = architect.chat("Looks good, create everything")
    """

    _SAVE_PLAN_TOOL = build_save_plan_tool()

    def __init__(
        self,
        model: Optional[Union[str, BaseLLM]] = None,
        tools: Optional[List[Union[BaseTool, MCPTool]]] = None,
        config: Optional[ArchitectConfig] = None,
        max_iterations: Optional[int] = None,
        max_tool_executions: Optional[int] = None,
        timeout_seconds: Optional[float] = None,
        history_window: Optional[int] = None,
        verbose: bool = False,
        event_handlers: Optional[List[AgentEventHandler]] = None,
        project_context: Optional[Dict[str, Any]] = None,
    ):
        self._cfg = config or ArchitectConfig()
        templates_dir = Path(__file__).parent / "prompt_templates"
        super().__init__(
            model=model,
            tools=tools,
            max_iterations=max_iterations or self._cfg.max_iterations,
            max_tool_executions=max_tool_executions,
            timeout_seconds=timeout_seconds,
            history_window=history_window,
            verbose=verbose,
            event_handlers=event_handlers,
            prompt_templates_dir=templates_dir,
            jinja_env=build_architect_jinja_env(templates_dir),
        )
        self._conversation_history: List[Dict[str, Any]] = []
        # The project this session is scoped to. Tool calls carry it as
        # X-Project-Id, so the agent must not ask the user which project
        # they mean — see _format_project_context.
        self._project_context: Dict[str, Any] = project_context or {}
        self._plan: Optional[ArchitectPlan] = None
        self._mode: AgentMode = AgentMode.DISCOVERY
        self._workflow_path: WorkflowPath = WorkflowPath.UNSET

        # ── write-guard state ────────────────────────────────────
        # Two-layer defense:
        #  Layer 1 (prompt): The system prompt tells the LLM to
        #    present a plan and ask for confirmation before
        #    creating entities.
        #  Layer 2 (structural): This guard intercepts mutating
        #    tool calls if the LLM ignores the prompt. It is a
        #    safety net, not a replacement for prompt-based control.
        #
        # _confirming_tools: long-lived approval scope — the tools
        #   that have been (or are being) presented for confirmation.
        #   Survives across turns; cleared only by reset()/guard_state.
        # _creation_approved: True for the turn immediately after
        #   a confirmation prompt, False otherwise.
        # _mutating_tools: lazily built from tool metadata on first
        #   call to get_available_tools().
        # _blocked_this_turn: per-turn transient flag — set to True
        #   inside _handle_tool_calls when an actual block happens,
        #   reset to False at the start of every turn. This — not
        #   _confirming_tools — is what drives the response-level
        #   needs_confirmation flag, because Accept/Change is only
        #   meaningful when this turn's LLM step tried to call a
        #   confirmable tool that we just intercepted.
        self._creation_approved: bool = False
        self._confirming_tools: FrozenSet[str] = frozenset()
        # What the open confirmation prompt shows: the held calls and the plan
        # items saved when they were held, as (kind, name) pairs, or ("tool", …)
        # for a call with no entity name. An Accept moves it into _approved_scope.
        self._pending_scope: FrozenSet[Tuple[str, str]] = frozenset()
        # The entities the user has accepted this session, so creating them is
        # not asked about again in a later turn. Each covers one create; it is then
        # kept as "created:<kind>" so links to it stay covered. Work the agent adds
        # later, even through save_plan, is held again.
        self._approved_scope: FrozenSet[Tuple[str, str]] = frozenset()
        # What the prompt this turn answers showed. Every other approved call
        # (an update, a schedule) must be in it: an older Accept doesn't cover it.
        self._turn_accepted: FrozenSet[Tuple[str, str]] = frozenset()
        self._mutating_tools: Optional[FrozenSet[str]] = None
        # Populated by get_available_tools(); empty until the first call,
        # which makes the pre-dispatch check a no-op rather than a false
        # rejection.
        self._tool_schemas: Dict[str, Any] = {}
        # Tools whose full parameters the agent loaded (load_tools, or a call that
        # was sent back for it). Kept across turns in the snapshot.
        self._loaded_tools: Set[str] = set()
        # Tools the current phase guidance names; set when the prompt is built.
        self._guidance_tools: FrozenSet[str] = frozenset()
        # The project's trace environment names, looked up once a trace query needs them.
        self._environment_names: Optional[List[str]] = None
        self._auto_approve_all: bool = False
        self._blocked_this_turn: bool = False
        # A [TASK_COMPLETED] turn that arrived while a prompt was open: the
        # user hasn't answered it, so it is still open when this turn ends.
        self._prompt_kept_open: bool = False
        # The calls the guard held back this turn. They are what the user is
        # asked to approve, so the reply writer gets them verbatim.
        self._blocked_calls: List[ToolCall] = []

        self._discovery_state: Dict[str, Any] = _default_discovery_state()

        # UUID → entity name for resolving IDs in mapping tools.
        # Populated from any successful tool result that contains {id, name}.
        self._id_to_name: Dict[str, str] = {}

        # Type-scoped ID→name maps, populated only from requirement / metric
        # tool results respectively. Used in reconciliation to avoid false
        # completions caused by name collisions with other entity types
        # (endpoints, projects, test sets) that share _id_to_name.
        self._requirement_id_names: Dict[str, str] = {}
        self._metric_id_names: Dict[str, str] = {}

        # Successful (requirement_name_lower, metric_name_lower) links observed
        # in this session via ``add_requirement_to_metric``. Tracked outside
        # ``self._plan`` so links made BEFORE ``save_plan`` is called are
        # not lost — ``_execute_save_plan`` consults this set to seed
        # ``MappingSpec.completed`` and ``MappingSpec.linked_metrics``.
        self._linked_pairs: Set[Tuple[str, str]] = set()

        # Raw (requirement_id, metric_id) pairs from add_requirement_to_metric.
        # Fallback when the IDs weren't yet resolved to names at link time.
        self._linked_id_pairs: Set[Tuple[str, str]] = set()

        # test_set_name_lower → tests actually written, summed over the batches
        # a set is built from. Kept outside ``self._plan`` for the same reason
        # as the link pairs: ``save_plan`` strips internal fields, so counts
        # stored only on the plan would be lost on the next save.
        self._test_set_counts: Dict[str, int] = {}

        # test_set_id → planned name, so a follow-up ``add_tests_bulk`` (which
        # takes only the id) can be credited to the set it is filling.
        self._test_set_names_by_id: Dict[str, str] = {}

        # Async task waiting: when the agent calls await_task,
        # the turn ends and the backend monitors the task.
        self._pending_tasks: List[Dict[str, str]] = []
        self._awaiting_task: bool = False
        self._await_message: str = ""

        # Per-turn attachments (mentions + file text)
        self._attachments: Optional[Dict[str, Any]] = None
        # Every file attached in this conversation, as {filename, text}. Not in
        # the state snapshot: the backend passes them from the stored messages.
        self._documents: List[Dict[str, str]] = []
        # Names of the files attached in the current turn, always shown in full.
        self._turn_files: Set[str] = set()

        # Tool data from earlier turns, already rendered. The backend
        # builds a fresh agent per user message, so _execution_history is
        # empty on every follow-up; this is what survives.
        self._carried_tool_results: List[str] = []
        # Index into _execution_history where the current turn starts, so
        # the streaming prompt can show this turn's data as this turn's.
        self._turn_start_step: int = 0

    # ── public API ───────────────────────────────────────────────

    def chat(
        self,
        message: str,
        attachments: Optional[Dict[str, Any]] = None,
        approve: Optional[bool] = None,
    ) -> str:
        """Send a message and get a response.

        This is the main conversational interface. Each call is
        one turn in the conversation. The agent may call tools
        internally before responding.

        Args:
            message: User's message text.
            attachments: Optional dict with ``mentions`` (resolved
                entity references) and/or ``files`` (extracted text
                from user-uploaded files).
            approve: Whether this message approves the actions held back
                for confirmation last turn. ``None`` treats any reply as
                approval; a UI with an Accept button passes ``True`` for it
                and ``False`` for everything else.

        Returns:
            The agent's response text.
        """
        return asyncio.run(self.chat_async(message, attachments=attachments, approve=approve))

    async def chat_async(
        self,
        message: str,
        attachments: Optional[Dict[str, Any]] = None,
        approve: Optional[bool] = None,
    ) -> str:
        """Async version of chat()."""
        async with self._turn_lock:
            self._attachments = attachments
            self._add_files(attachments)
            self._awaiting_task = False
            self._await_message = ""
            self._pending_tasks.clear()
            # ``_blocked_this_turn`` is the transient signal that drives
            # the response-level needs_confirmation flag. Reset it on
            # every fresh turn so a previous turn's block can never
            # leak into a later finish (e.g. an auto-resumed
            # [TASK_COMPLETED] summary).
            self._blocked_this_turn = False
            self._blocked_calls = []
            self._turn_start_step = len(self._execution_history)
            self._conversation_history.append({"role": Role.USER, "content": message})
            self._maybe_update_workflow_path(message)

            # A reply to a confirmation prompt answers it; the backend's own
            # task-completed message is not the user saying yes, so the prompt
            # stays open through it.
            resumed = message.startswith(TASK_COMPLETED_PREFIX)
            prompt_open = self._needs_confirmation and bool(self._confirming_tools)
            self._turn_accepted = frozenset()
            if prompt_open and not resumed:
                self._creation_approved = approve is not False
                if self._creation_approved:
                    self._turn_accepted = self._pending_scope
                    entities = {k for k in self._pending_scope if k[0] != "tool"}
                    self._approved_scope = self._approved_scope | entities
                self._pending_scope = frozenset()
            self._prompt_kept_open = prompt_open and resumed
            # The last turn's question is answered now. A finish sets it again if
            # this turn holds something; a turn cut off by the iteration cap
            # never reaches a finish and must not offer Accept a second time.
            self._needs_confirmation = self._prompt_kept_open

            # When auto-resumed after background tasks, mark the
            # corresponding plan items as completed.
            if resumed and self._plan:
                await self._apply_task_completions(message)

            if self.verbose:
                print(f"\n[Architect:{self._mode}] User: {message}")

            await _emit(
                self._event_handlers,
                "on_agent_start",
                query=message,
            )

            response: str = ""
            agent_error: Optional[Exception] = None
            try:
                response = await self._run_loop(message)

                self._conversation_history.append({"role": Role.ASSISTANT, "content": response})

                # Reset per-turn state
                self._creation_approved = False
                self._attachments = None

                if self.verbose:
                    print(f"[Architect:{self._mode}] Response: {response[:200]}...")

                return response
            except Exception as exc:
                agent_error = exc
                raise
            finally:
                # Always emit ``on_agent_end`` so handlers (notably
                # ``TracingHandler``) can close the ``mcp_agent_run``
                # span attached during ``on_agent_start``.  Skipping
                # this leaks the OTel context token, which (a) leaves
                # the span unended -- the viewer never sees it, so
                # downstream iteration spans appear orphaned at the
                # top level -- and (b) breaks LIFO context detach
                # ordering on the surrounding ``run_chat`` exit.
                #
                # The result mirrors ``BaseAgent.run_async`` so any
                # handler that inspects ``execution_history`` /
                # ``success`` / ``error`` sees the same shape.
                try:
                    finished_ok = any(s.action == Action.FINISH for s in self._execution_history)
                    success = agent_error is None and finished_ok
                    error_msg: Optional[str] = str(agent_error) if agent_error is not None else None
                    result = AgentResult(
                        final_answer=response,
                        execution_history=list(self._execution_history),
                        iterations_used=len(self._execution_history),
                        max_iterations_reached=(
                            len(self._execution_history) >= self.max_iterations and not finished_ok
                        ),
                        success=success,
                        error=error_msg,
                    )
                    await _emit(
                        self._event_handlers,
                        "on_agent_end",
                        result=result,
                    )
                finally:
                    await self._disconnect_tools()

    # ── properties ───────────────────────────────────────────────

    @property
    def plan(self) -> Optional[ArchitectPlan]:
        """The current plan, if one has been produced."""
        return self._plan

    @plan.setter
    def plan(self, value: ArchitectPlan) -> None:
        """Set the plan (without emitting an event)."""
        self._plan = value

    async def set_plan_async(self, value: ArchitectPlan) -> None:
        """Set the plan and emit a plan_update event."""
        self._plan = value
        await _emit(self._event_handlers, "on_plan_update", plan=value)

    @property
    def mode(self) -> str:
        """Current agent mode."""
        return self._mode

    async def set_mode_async(self, new_mode: AgentMode) -> None:
        """Transition to a new mode and emit an event."""
        old_mode = self._mode
        if old_mode != new_mode:
            self._mode = new_mode
            if new_mode == AgentMode.PLANNING and self._workflow_path == WorkflowPath.UNSET:
                self._workflow_path = WorkflowPath.EXPLORE
            await _emit(
                self._event_handlers,
                "on_mode_change",
                old_mode=old_mode,
                new_mode=new_mode,
            )

    @property
    def pending_tasks(self) -> List[Dict[str, str]]:
        """Tasks the agent is waiting for (generation, execution)."""
        return self._pending_tasks

    @property
    def discovery_state(self) -> Dict[str, Any]:
        """What the agent knows and still needs to learn."""
        return self._discovery_state

    @discovery_state.setter
    def discovery_state(self, value: Dict[str, Any]) -> None:
        self._discovery_state = value

    @property
    def auto_approve_all(self) -> bool:
        """Whether all mutating tools skip confirmation."""
        return self._auto_approve_all

    @auto_approve_all.setter
    def auto_approve_all(self, value: bool) -> None:
        self._auto_approve_all = value

    @property
    def guard_state(self) -> Dict[str, Any]:
        """Snapshot of write-guard state (for serialisation)."""
        return {
            "needs_confirmation": self._needs_confirmation,
            "confirming_tools": list(self._confirming_tools),
            "pending_scope": [list(entry) for entry in sorted(self._pending_scope)],
            "approved_scope": [list(entry) for entry in sorted(self._approved_scope)],
            "auto_approve_all": self._auto_approve_all,
        }

    @guard_state.setter
    def guard_state(self, value: Dict[str, Any]) -> None:
        def scope(key: str) -> FrozenSet[Tuple[str, str]]:
            return frozenset((str(kind), str(name)) for kind, name in value.get(key, []))

        self._needs_confirmation = value.get("needs_confirmation", False)
        self._confirming_tools = frozenset(value.get("confirming_tools", []))
        if "pending_scope" in value:
            self._pending_scope = scope("pending_scope")
            self._approved_scope = scope("approved_scope")
        else:
            # Saved before pending_scope existed: approved_scope then held what
            # the open prompt showed, which is not approved until answered.
            self._pending_scope = scope("approved_scope")
            self._approved_scope = frozenset()
        self._auto_approve_all = value.get("auto_approve_all", False)

    def reset(self) -> None:
        """Reset all state for a fresh conversation."""
        self._conversation_history.clear()
        self._execution_history.clear()
        self._plan = None
        self._mode = AgentMode.DISCOVERY
        self._workflow_path = WorkflowPath.UNSET
        self._creation_approved = False
        self._confirming_tools = frozenset()
        self._pending_scope = frozenset()
        self._approved_scope = frozenset()
        self._turn_accepted = frozenset()
        self._blocked_this_turn = False
        self._prompt_kept_open = False
        self._mutating_tools = None
        self._auto_approve_all = False
        self._attachments = None
        self._documents = []
        self._turn_files = set()
        self._discovery_state = _default_discovery_state()
        self._id_to_name.clear()
        self._carried_tool_results.clear()
        self._turn_start_step = 0
        self._requirement_id_names.clear()
        self._loaded_tools.clear()
        self._metric_id_names.clear()
        self._linked_pairs.clear()
        self._linked_id_pairs.clear()
        self._pending_tasks.clear()
        self._awaiting_task = False
        self._await_message = ""

    # ── write-guard ──────────────────────────────────────────────

    _AWAIT_TASK_TOOL: ClassVar[Dict[str, Any]] = {
        "name": InternalTool.AWAIT_TASK,
        "description": (
            "Pause this turn and wait for a background task to "
            "complete (test generation or test execution). The "
            "system will automatically resume when the task "
            "finishes. Call this instead of polling get_job_status "
            "or get_test_run in a loop."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Celery task IDs to wait for (from "
                        "generate_test_set or execute_test_set "
                        "responses)."
                    ),
                },
                "message": {
                    "type": "string",
                    "description": ("Message to show the user while waiting."),
                },
            },
            "required": ["task_ids", "message"],
        },
        ToolMeta.READONLY_HINT: True,
    }

    _READ_FILE_TOOL: ClassVar[Dict[str, Any]] = {
        "name": InternalTool.READ_ATTACHED_FILE,
        "description": (
            "Read a file the user attached earlier in this conversation. Only "
            "the names of earlier files are in the prompt once they are too "
            "large to repeat every turn; call this before relying on what one "
            "says. Files attached in the current message are already shown."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "filename": {
                    "type": "string",
                    "description": "The file's name, exactly as listed.",
                },
            },
            "required": ["filename"],
        },
        ToolMeta.READONLY_HINT: True,
    }

    _LOAD_TOOLS_TOOL: ClassVar[Dict[str, Any]] = {
        "name": InternalTool.LOAD_TOOLS,
        "description": (
            "Show the full parameters of tools listed under 'More tools'. Pass every "
            "tool you expect to need; their parameters are listed under Available "
            "Tools from the next step on."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "names": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Tool names exactly as listed.",
                },
            },
            "required": ["names"],
        },
        ToolMeta.READONLY_HINT: True,
    }

    async def get_available_tools(self) -> List[Dict[str, Any]]:
        """Override to inject internal tools and discover mutating ones.

        Classification priority:
        1. Explicit ``requires_confirmation`` flag
        2. MCP ``readOnlyHint`` annotation
        3. MCP ``destructiveHint`` annotation
        4. ``http_method`` fallback (GET/HEAD/OPTIONS are read-only)
        """
        tools = await super().get_available_tools()
        tools.append(self._SAVE_PLAN_TOOL)
        tools.append(self._AWAIT_TASK_TOOL)
        tools.append(self._LOAD_TOOLS_TOOL)
        if self._earlier_documents():
            tools.append(self._READ_FILE_TOOL)

        # Kept so execute_tool can check arguments against the same schema
        # the LLM was shown, before paying for an HTTP round trip. MCP tools
        # carry it as inputSchema, save_plan as parameters.
        self._tool_schemas = {t["name"]: t.get("inputSchema") or t.get("parameters") for t in tools}

        if self._mutating_tools is None:
            self._mutating_tools = self._classify_mutating(tools)
            logger.debug(
                "[Architect] %d tools require confirmation: %s",
                len(self._mutating_tools),
                sorted(self._mutating_tools),
            )
        return tools

    def _shown_in_full(self) -> FrozenSet[str]:
        """Tools listed with their full parameters this step.

        Besides the always-loaded and loaded ones: the current mode's tools (planning
        leads straight into creating, so it gets those), and the tools the phase
        guidance tells the model to call.
        """
        mode = AgentMode.CREATING if self._mode == AgentMode.PLANNING else self._mode
        return frozenset(
            self._cfg.always_loaded_tools
            | _INTERNAL_TOOL_NAMES
            | tools_for_mode(mode)
            | self._guidance_tools
            | self._loaded_tools
        )

    def _needs_loading(self, name: str) -> bool:
        """Whether a call to this tool is sent back so its parameters can be loaded.

        Not for an unknown name: running it is what reports it unknown.
        """
        return name in self._tool_schemas and name not in self._shown_in_full()

    def _decode_encoded_arguments(self, tool_calls: List[ToolCall]) -> None:
        """Decode any argument the model JSON-encoded, before anything reads it.

        Done for the whole step up front so the plan checks, the approval prompt
        and the call itself all see the same arguments.
        """
        for tc in tool_calls:
            fixed = parse_encoded_arguments(tc.arguments, self._tool_schemas.get(tc.tool_name))
            if fixed:
                logger.info(
                    "[Architect] Decoded JSON-encoded argument(s) %s on %s",
                    ", ".join(fixed),
                    tc.tool_name,
                )

    def _mode_siblings(self, name: str) -> FrozenSet[str]:
        """The tool plus the rest of its mode, loaded together on a first call.

        Running it would have switched the agent into that mode and shown them a step
        later anyway, so this costs nothing it was not about to cost. Loading a mode
        ahead of its first call would: the creating tools alone are some 7.6k tokens
        of schema on every step, against one round trip saved once per session.
        """
        mode = mode_for(name)
        return frozenset({name}) | (tools_for_mode(mode) if mode else frozenset())

    def _format_tools(self, tools: List[Dict[str, Any]]) -> str:
        """Full parameters for loaded tools; one line each for the rest.

        Every tool is named every step, so none is out of sight, but the full
        parameter lists, most of the prompt, are only paid for once needed.
        """
        shown = self._shown_in_full()
        loaded = [t for t in tools if t["name"] in shown]
        rest = [t for t in tools if t["name"] not in shown]
        text = super()._format_tools(loaded)
        if not rest:
            return text
        lines = []
        for t in rest:
            required = [
                r
                for r in (t.get("inputSchema") or {}).get("required", [])
                if r not in _SERVER_MANAGED_FIELDS
            ]
            summary = _first_sentence(t.get("description", ""), self._cfg.tool_summary_max_chars)
            lines.append(f"- {t['name']}({', '.join(required)}): {summary}")
        return (
            f"{text}\n\nMore tools (required arguments in brackets). Call load_tools "
            "with the ones you need to see their parameters, then call them:\n" + "\n".join(lines)
        )

    def _execute_load_tools(self, tool_call: ToolCall) -> ToolResult:
        names = (tool_call.arguments or {}).get("names") or []
        if not isinstance(names, list):
            names = [names]
        # The model fills this in, so an item may not be a string (or hashable).
        names = [str(n) for n in names]
        known = [n for n in names if n in self._tool_schemas]
        unknown = [n for n in names if n not in self._tool_schemas]
        self._loaded_tools.update(known)
        message = (
            f"Loaded {', '.join(known)}: their parameters are listed under Available Tools now."
            if known
            else "Loaded nothing."
        )
        if unknown:
            message += f" Not tools: {', '.join(unknown)}."
        return ToolResult(
            tool_name=tool_call.tool_name,
            success=bool(known),
            content=message,
            error=None if known else message,
            reason=None if known else ToolOutcome.BAD_ARGUMENTS,
        )

    def _classify_mutating(self, tools: List[Dict[str, Any]]) -> FrozenSet[str]:
        """Build the set of tools that require user confirmation."""
        cfg = self._cfg
        mutating: Set[str] = set()
        for t in tools:
            rc = t.get(ToolMeta.REQUIRES_CONFIRMATION)
            if rc is not None:
                if rc:
                    mutating.add(t["name"])
            elif t.get(ToolMeta.READONLY_HINT) is True:
                pass
            elif t.get(ToolMeta.DESTRUCTIVE_HINT) is True:
                mutating.add(t["name"])
            else:
                method = t.get(ToolMeta.HTTP_METHOD, "POST").upper()
                if method not in cfg.readonly_http_methods:
                    mutating.add(t["name"])
        return frozenset(mutating)

    def _is_mutating(self, tool_name: str) -> bool:
        """Check if a tool requires user confirmation."""
        if self._mutating_tools is None:
            return True
        return tool_name in self._mutating_tools

    def _rejection(self, tool_call: ToolCall) -> Optional[Tuple[str, str]]:
        """Why a call cannot run as written, and which kind of problem that is."""
        if conflict := self._check_plan_fit(tool_call):
            return conflict, ToolOutcome.PLAN_CONSTRAINT
        if bad_argument := self._argument_error(tool_call):
            return bad_argument, ToolOutcome.BAD_ARGUMENTS
        return None

    async def _handle_tool_calls(
        self, action: AgentAction, iteration: int
    ) -> Tuple[ExecutionStep, bool]:
        """Block mutating tools until the user confirms.

        If the LLM tries to call a tool that requires confirmation
        without prior user approval, the call is intercepted and
        converted into a finish action that presents the plan and
        asks for confirmation.  Read-only tools are always allowed.

        When ``auto_approve_all`` is set, all tools are allowed
        without confirmation (session-level override).
        """
        self._decode_encoded_arguments(action.tool_calls)

        # A call to a tool whose parameters the agent hasn't seen is a guess, but the
        # schema is held here either way, so the guess can be checked against it. A
        # read-only one that checks out runs, saving the round trip. A mutating one is
        # sent back even then, because required fields are all this can verify and a
        # metric built from a guessed payload is wrong in ways no schema states.
        faulted = [tc for tc in action.tool_calls if self._needs_loading(tc.tool_name)]
        for tc in faulted:
            self._loaded_tools.update(self._mode_siblings(str(tc.tool_name)))
        unloaded = {
            id(tc): (
                f"{tc.tool_name} was not sent. Its full parameters are listed under "
                "Available Tools from this step on, so send the call again now using "
                "them. There is no need to call load_tools for it.",
                ToolOutcome.NOT_LOADED,
            )
            for tc in faulted
            if self._is_mutating(tc.tool_name) or self._argument_error(tc)
        }
        if unloaded:
            return await self._return_invalid_calls(
                action,
                iteration,
                unloaded,
                failed=False,
                others="Not run: send it again together with the calls that came back "
                "in this step.",
            )

        if self._auto_approve_all:
            return await super()._handle_tool_calls(action, iteration)

        mutating = [tc for tc in action.tool_calls if self._is_mutating(tc.tool_name)]

        # Never ask the user to approve a call that cannot run as written: once
        # fixed it no longer matches what they approved, so they get asked twice.
        invalid = {id(tc): why for tc in mutating if (why := self._rejection(tc))}
        if invalid:
            return await self._return_invalid_calls(action, iteration, invalid)

        held = [tc for tc in mutating if not self._is_approved([tc])]
        if held:
            blocked_names = [tc.tool_name for tc in held]
            logger.info(
                "[Architect] Blocked tools pending confirmation: %s",
                blocked_names,
            )

            # Mark the per-turn signal that drives the UI's
            # Accept/Change confirmation prompt. ``_confirming_tools``
            # below is a long-lived approval scope, but this flag is
            # specifically "this turn just blocked something".
            # Work already done in an approved turn stays done; the seed must
            # not claim nothing was created.
            approved_turn = self._creation_approved
            self._blocked_this_turn = True
            self._blocked_calls.extend(held)

            # An Accept approves what the user is about to be shown: these
            # calls and the plan as saved now, not every creating tool.
            self._confirming_tools = frozenset(blocked_names)
            self._pending_scope = self._scope_shown(held)

            # The step's read-only calls and its already-approved ones still run:
            # holding an approved call with the new ones would ask about it again.
            runnable = [tc for tc in action.tool_calls if not any(tc is h for h in held)]
            if runnable:
                results = await self._execute_tools(runnable, reasoning=action.reasoning)
                ran = ExecutionStep(
                    iteration=iteration,
                    reasoning=action.reasoning,
                    action=Action.CALL_TOOL,
                    tool_calls=runnable,
                    tool_results=results,
                )
                self._execution_history.append(ran)
                # This path answers with a finish step, so the loop's own record
                # never sees either half of what happened here.
                self._record_tool_outcomes(ran)
            for tc in held:
                self._record_outcome(tc.tool_name, ToolOutcome.AWAITING_CONFIRMATION, iteration)
            ran_approved = any(self._is_mutating(tc.tool_name) for tc in runnable)

            # ``_confirming_tools`` was populated above; the
            # downstream ``_handle_finish_action`` derives
            # ``needs_confirmation`` from that runtime state, so
            # we don't need to set the flag on the action itself.
            finish_action = AgentAction(
                reasoning=(
                    f"{action.reasoning}\n\n"
                    f"[BLOCKED] The following tools require user "
                    f"confirmation: {blocked_names}. "
                    f"Present the plan and ask the user to confirm."
                ),
                action=Action.FINISH,
                # The model wrote its answer expecting the calls to run ("I have
                # created..."), so it can't be the seed for a turn that held them.
                final_answer=(
                    HELD_BACK_NEXT_SEED if approved_turn or ran_approved else HELD_BACK_SEED
                ),
            )
            return await self._handle_finish_action(finish_action, iteration)

        return await super()._handle_tool_calls(action, iteration)

    def _is_approved(self, tool_calls: list) -> bool:
        """Check if the requested tool calls are approved."""
        if self._auto_approve_all:
            return True
        return all(self._in_approved_scope(tc) for tc in tool_calls)

    def _argument_error(self, tool_call: ToolCall) -> Optional[str]:
        """Why the call's arguments can't be sent as they are, or None."""
        return (
            self._validate_tool_arguments(tool_call)
            or find_placeholder_ids(tool_call.arguments or {})
            or find_missing_arguments(
                tool_call.arguments,
                self._tool_schemas.get(tool_call.tool_name),
            )
        )

    async def _return_invalid_calls(
        self,
        action: AgentAction,
        iteration: int,
        errors: Dict[int, Tuple[str, str]],
        failed: bool = True,
        others: str = "Not run: another call in this step needs fixing. Send it again.",
    ) -> Tuple[ExecutionStep, bool]:
        """Run the step's valid read-only calls; send none of its mutating ones.

        The calls in ``errors`` come back with their error and the ``ToolOutcome``
        that goes with it, reported like any failed call. The valid mutating ones
        wait, so the step's writes go out together.
        """

        def runs(tc: ToolCall) -> bool:
            return id(tc) not in errors and not self._is_mutating(tc.tool_name)

        ran = iter(
            await self._execute_tools(
                [tc for tc in action.tool_calls if runs(tc)], reasoning=action.reasoning
            )
        )
        results: List[ToolResult] = []
        for tc in action.tool_calls:
            if runs(tc):
                results.append(next(ran))
            elif id(tc) in errors:
                error, reason = errors[id(tc)]
                results.append(
                    await self._report_unsent(tc, error, action.reasoning, failed, reason)
                )
            else:
                # Held back because a sibling in the step needs fixing, not because
                # anything is wrong with this call, so it is deferred, not failed.
                results.append(
                    ToolResult(
                        tool_name=tc.tool_name,
                        success=False,
                        error=others,
                        deferred=True,
                        reason=ToolOutcome.SIBLING_HELD,
                    )
                )
        step = ExecutionStep(
            iteration=iteration,
            reasoning=action.reasoning,
            action=Action.CALL_TOOL,
            tool_calls=action.tool_calls,
            tool_results=results,
        )
        return step, False

    def _scope_key(self, tool_call: ToolCall) -> Tuple[str, str]:
        """What a call acts on: (plan category, name), else ("tool", tool name)."""
        category = plan_category_for(tool_call.tool_name)
        args = tool_call.arguments or {}
        name = args.get("name")
        if not name and args.get("test_set_id"):
            set_id = str(args["test_set_id"])
            name = self._test_set_names_by_id.get(set_id) or self._id_to_name.get(set_id)
            category = PlanCategory.TEST_SET if name else category
        if category and category != PlanCategory.MAPPING and isinstance(name, str) and name:
            return (str(category), name.strip().lower())
        # Otherwise the call is approved only as shown: the same tool on the same
        # ids (or name), never every call of that tool.
        target = sorted(
            f"{key}={value}"
            for key, value in args.items()
            if key.endswith("_id") and value not in (None, "")
        )
        if not target and isinstance(name, str) and name:
            target = [f"name={name.strip().lower()}"]
        return ("tool", ":".join([tool_call.tool_name, *target]))

    def _scope_shown(self, held: List[ToolCall]) -> FrozenSet[Tuple[str, str]]:
        """The held calls plus every item of the plan as it is saved now."""
        scope = {self._scope_key(tc) for tc in held}
        plan = self._plan
        if plan:
            items = [
                (PlanCategory.PROJECT, [plan.project] if plan.project else []),
                (PlanCategory.REQUIREMENT, plan.requirements),
                (PlanCategory.METRIC, plan.metrics),
                (PlanCategory.TEST_SET, plan.test_sets),
            ]
            for category, specs in items:
                scope.update((str(category), spec.name.strip().lower()) for spec in specs)
        return frozenset(scope)

    def _in_approved_scope(self, tool_call: ToolCall) -> bool:
        key = self._scope_key(tool_call)
        if key[0] != "tool" and plan_category_for(tool_call.tool_name) is not None:
            # Creating an approved entity stays approved across turns until it exists, once.
            if key in self._approved_scope:
                return True
        elif key in self._turn_accepted:
            # Anything else (an update, scheduling a test set) only if the prompt this
            # turn answers showed it: an older Accept doesn't cover it.
            return True
        if tool_call.tool_name == "add_requirement_to_metric":
            # A link between two approved entities was part of what was shown.
            # The typed maps only hold this turn's results; _id_to_name is restored
            # across turns, so a metric approved in an earlier turn still resolves.
            args = tool_call.arguments or {}
            requirement_id = str(args.get("requirement_id"))
            metric_id = str(args.get("metric_id"))
            requirement = self._requirement_id_names.get(requirement_id) or self._id_to_name.get(
                requirement_id, ""
            )
            metric = self._metric_id_names.get(metric_id) or self._id_to_name.get(metric_id, "")
            return self._entity_approved(
                str(PlanCategory.REQUIREMENT), requirement
            ) and self._entity_approved(str(PlanCategory.METRIC), metric)
        return False

    def _entity_approved(self, kind: str, name: str) -> bool:
        """Whether the user approved this entity, whether or not it exists yet."""
        name = name.strip().lower()
        return bool(name) and (
            (kind, name) in self._approved_scope
            or (_CREATED_PREFIX + kind, name) in self._approved_scope
        )

    def _spend_approval(self, tool_call: ToolCall, key: Tuple[str, str]) -> None:
        """Use up the approval a call ran under, once it succeeded."""
        if key[0] == "tool":
            self._turn_accepted = self._turn_accepted - {key}
        elif key in self._approved_scope and plan_category_for(tool_call.tool_name) is not None:
            # Created now: a second create needs its own Accept, but links to it stay covered.
            created = (_CREATED_PREFIX + key[0], key[1])
            self._approved_scope = (self._approved_scope - {key}) | {created}

    # ── argument validation ──────────────────────────────────────

    def _validate_tool_arguments(self, tool_call: ToolCall) -> Optional[str]:
        """Structural defense against oversized/malformed payloads.

        Returns an error message if validation fails, None if ok.
        """
        cfg = self._cfg
        args = tool_call.arguments
        try:
            serialized = json.dumps(args, default=str)
        except (TypeError, ValueError):
            return "Tool arguments could not be serialized"

        payload_size = len(serialized.encode("utf-8"))
        if payload_size > cfg.max_payload_bytes:
            limit_kb = cfg.max_payload_bytes // 1000
            return (
                f"Tool arguments exceed the {limit_kb} KB "
                f"payload limit. Break the operation into "
                f"smaller calls."
            )

        for key, value in args.items():
            if isinstance(value, str) and len(value) > cfg.max_string_value_len:
                limit_kb = cfg.max_string_value_len // 1000
                return f"Argument '{key}' exceeds the {limit_kb} KB string limit."
            if isinstance(value, list) and len(value) > cfg.max_array_items:
                return (
                    f"Argument '{key}' contains {len(value)} "
                    f"items (max {cfg.max_array_items}). "
                    f"Split into multiple calls."
                )

        return None

    # ── plan constraints ──────────────────────────────────────────

    def _check_plan_constraints(self, tool_call: ToolCall) -> Optional[str]:
        """Reject tool calls that contradict the saved plan.

        Returns an error message if the call is invalid, None if ok.
        """
        return self._check_plan_fit(tool_call) or (
            self._check_execution_order(tool_call) if self._plan else None
        )

    def _check_plan_fit(self, tool_call: ToolCall) -> Optional[str]:
        """The plan checks that don't depend on what else runs first.

        Run before a call is held too, so the user is never asked to approve
        a call the plan will reject.
        """
        if not self._plan:
            return None

        if tool_call.tool_name == "create_project" and not self._plan.project:
            return (
                "The saved plan does not include a project. "
                "Skip create_project and proceed with the next "
                "step in the plan."
            )

        for check in (
            self._check_planned_name,
            self._check_planned_shape,
            self._check_already_completed,
        ):
            problem = check(tool_call)
            if problem:
                return problem

        return None

    def _check_planned_name(self, tool_call: ToolCall) -> Optional[str]:
        """Reject creating an entity the plan never named.

        The plan is what the user approved, so a name that is not in it is
        work nobody agreed to -- and because the progress trackers match on
        name, an entity created under a different one also never marks its
        plan item done.
        """
        plan = self._plan
        if not plan:
            return None
        category = plan_category_for(tool_call.tool_name)
        if category is None:
            return None
        return plan_check.check_name(plan, category, tool_call.arguments.get("name"))

    def _check_planned_shape(self, tool_call: ToolCall) -> Optional[str]:
        """Reject a call whose settings contradict the planned ones.

        The name can match while the call still builds something else: a set
        of tests with a simulation generated without one, a metric scored against a
        different threshold. Neither shows up as a failure anywhere, and both
        are decided by arguments the plan already fixed.
        """
        plan = self._plan
        if not plan:
            return None
        if tool_call.tool_name == "create_metric":
            return plan_check.check_metric_shape(plan, tool_call.arguments)
        # add_tests_bulk names only the set's id; an earlier session's set by a list/get result.
        set_id = str(tool_call.arguments.get("test_set_id"))
        name = self._test_set_names_by_id.get(set_id) or self._id_to_name.get(set_id)
        return plan_check.check_test_set_shape(plan, tool_call.tool_name, tool_call.arguments, name)

    def _check_already_completed(self, tool_call: ToolCall) -> Optional[str]:
        """Reject creation of an entity that is already completed."""
        plan = self._plan
        if not plan:
            return None

        category = plan_category_for(tool_call.tool_name)
        if not category:
            return None

        name = (tool_call.arguments.get("name") or "").lower()
        if not name:
            return None

        items_map = {
            "project": [plan.project] if plan.project else [],
            "requirement": plan.requirements,
            "test_set": plan.test_sets,
            "metric": plan.metrics,
        }
        items = items_map.get(category, [])

        for item in items:
            if item and item.completed and item.name.lower() == name:
                return (
                    f"'{item.name}' is already completed in the "
                    f"plan. Skip this step and proceed to the "
                    f"next item."
                )

        return None

    def _check_execution_order(self, tool_call: ToolCall) -> Optional[str]:
        """Block test set creation while prerequisites are incomplete.

        Requirements, metrics, and mappings must all be completed
        before generating test sets.

        Reconciles the plan against live session evidence immediately before
        checking so that entities created or linked since the last save_plan
        call are reflected — avoiding false blocks when the agent skips an
        intermediate save_plan.
        """
        plan = self._plan
        if not plan:
            return None

        if tool_call.tool_name not in (
            "generate_test_set",
            "create_test_set_bulk",
        ):
            return None

        # Refresh completion flags from session evidence so the guard
        # never fires on work the agent has already done this session.
        self._reconcile_plan_with_session_evidence(plan)

        pending: List[str] = []
        for b in plan.requirements:
            if not b.completed:
                pending.append(f"requirement '{b.name}'")
        for m in plan.metrics:
            if not m.completed:
                pending.append(f"metric '{m.name}'")
        for mp in plan.requirement_metric_mappings:
            if not mp.completed:
                pending.append(f"mapping '{mp.requirement}' → {', '.join(mp.metrics)}")

        if pending:
            return (
                "Cannot generate test sets yet. Complete these "
                "plan items first: " + "; ".join(pending) + "."
            )
        return None

    # ── tool execution ───────────────────────────────────────────

    async def execute_tool(self, tool_call: ToolCall) -> ToolResult:
        """Intercept internal tools, validate args, enforce constraints."""
        if tool_call.tool_name == InternalTool.SAVE_PLAN:
            return await self._execute_save_plan(tool_call)

        if tool_call.tool_name == InternalTool.AWAIT_TASK:
            return await self._execute_await_task(tool_call)

        if tool_call.tool_name == InternalTool.READ_ATTACHED_FILE:
            return self._execute_read_attached_file(tool_call)

        if tool_call.tool_name == InternalTool.LOAD_TOOLS:
            return self._execute_load_tools(tool_call)

        scoped = await self._scope_to_named_environments(tool_call)
        filled = self._fill_chart_filters(tool_call)
        plan_error = self._check_plan_constraints(tool_call)
        error = plan_error or self._argument_error(tool_call)
        if error:
            logger.warning(
                "[Architect] Rejected tool %s: %s",
                tool_call.tool_name,
                error,
            )
            return ToolResult(
                tool_name=tool_call.tool_name,
                success=False,
                error=error,
                reason=(ToolOutcome.PLAN_CONSTRAINT if plan_error else ToolOutcome.BAD_ARGUMENTS),
            )

        target_mode = mode_for(tool_call.tool_name)
        if target_mode is not None:
            await self.set_mode_async(target_mode)

        scope_key = self._scope_key(tool_call)
        result = await super().execute_tool(tool_call)
        if result.success:
            self._spend_approval(tool_call, scope_key)
        if filled and result.success:
            result.content = (
                f"Added {filled} from this turn's get_insights call for the same breakdown, so "
                f"the chart shows the data your reply describes.\n{result.content or ''}"
            )
        if scoped and result.success:
            result.content = (
                f"Added {scoped}, the environment the user's message names, so these rows "
                f"cover only it.\n{result.content or ''}"
            )
        if result.success:
            self._collect_id_names(result)
            self._collect_typed_entity_names(tool_call, result)
            self._record_link_if_mapping(tool_call)
            self._record_tests_written(tool_call, result)
            if self._plan:
                await self._track_plan_progress(tool_call, result)
        return result

    def _record_tests_written(self, tool_call: ToolCall, result: ToolResult) -> None:
        """Add up how many tests each set actually received.

        A set larger than one call is built by create_test_set_bulk followed
        by add_tests_bulk per batch, so the size is the sum of what those
        returned. Recorded here rather than inferred later: the count is in
        the response, and once the turn is over nothing else knows it.
        """
        if tool_call.tool_name not in plan_check.BULK_WRITERS or not result.content:
            return

        try:
            data = json.loads(result.content)
        except (json.JSONDecodeError, TypeError):
            return
        written = plan_check.tests_written(data)
        if written is None:
            return

        if tool_call.tool_name == "create_test_set_bulk":
            name = tool_call.arguments.get("name")
            if not isinstance(name, str) or not name:
                return
            # The response id is how later batches find their way back here.
            created_id = data.get("id")
            if isinstance(created_id, str) and created_id:
                self._test_set_names_by_id[created_id] = name
            self._test_set_counts[name.lower()] = written
        else:
            # add_tests_bulk names only the id it is appending to.
            test_set_id = tool_call.arguments.get("test_set_id")
            name = self._test_set_names_by_id.get(test_set_id) if test_set_id else None
            if not name:
                return
            key = name.lower()
            self._test_set_counts[key] = self._test_set_counts.get(key, 0) + written

        self._sync_test_set_counts()

    def _sync_test_set_counts(self) -> None:
        """Push the observed counts onto the plan, where the prompts read them."""
        if self._plan:
            plan_check.apply_observed_counts(self._plan, self._test_set_counts)

    def _record_link_if_mapping(self, tool_call: ToolCall) -> None:
        """Capture (requirement, metric) pairs from successful ``add_requirement_to_metric`` calls.

        Recorded outside ``self._plan`` so links made BEFORE ``save_plan``
        is ever called still seed ``MappingSpec.completed`` when the plan
        is later saved (see ``_reconcile_plan_with_session_evidence``).

        Always stores the raw (requirement_id, metric_id) pair in
        ``_linked_id_pairs`` as a fallback for cases where the IDs weren't
        yet in ``_id_to_name`` at the time of the call (e.g. the plan's
        ``existing_id`` was used without a prior ``list_*`` call).
        """
        if tool_call.tool_name != "add_requirement_to_metric":
            return
        requirement_id = str(tool_call.arguments.get("requirement_id", ""))
        metric_id = str(tool_call.arguments.get("metric_id", ""))
        if requirement_id and metric_id:
            self._linked_id_pairs.add((requirement_id, metric_id))
        bname = self._id_to_name.get(requirement_id, "").lower()
        mname = self._id_to_name.get(metric_id, "").lower()
        if bname and mname:
            self._linked_pairs.add((bname, mname))

    # ── plan management ──────────────────────────────────────────

    async def _execute_save_plan(self, tool_call: ToolCall) -> ToolResult:
        """Parse LLM-provided plan data and store it."""
        return await self._execute_save_plan_body(tool_call)

    async def _execute_save_plan_body(self, tool_call: ToolCall) -> ToolResult:
        try:
            plan = ArchitectPlan.model_validate(_strip_llm_internal_fields(tool_call.arguments))
        except ValidationError as e:
            return self._save_plan_validation_failure(tool_call, e)
        except Exception as e:
            return self._save_plan_unexpected_failure(tool_call, e)

        # Seed both the global and type-scoped ID→name maps from any
        # (reuse) IDs the LLM included in the plan. Without this, reused
        # entities would only become known when the LLM later calls a
        # list_* tool — leaving the reconciliation check blind to them.
        for b in plan.requirements:
            if b.existing_id and b.name:
                self._id_to_name[str(b.existing_id)] = b.name
                self._requirement_id_names[str(b.existing_id)] = b.name
        for m in plan.metrics:
            if m.existing_id and m.name:
                self._id_to_name[str(m.existing_id)] = m.name
                self._metric_id_names[str(m.existing_id)] = m.name

        self._reconcile_plan_with_session_evidence(plan)

        await self.set_mode_async(AgentMode.PLANNING)
        await self.set_plan_async(plan)
        logger.info(
            "[Architect] Plan saved: %d requirements, %d test sets, %d metrics",
            len(plan.requirements),
            len(plan.test_sets),
            len(plan.metrics),
        )
        project_label = f"{plan.project.name} — " if plan.project else ""
        return ToolResult(
            tool_name=InternalTool.SAVE_PLAN,
            success=True,
            content=(
                f"Plan saved: {project_label}"
                f"{len(plan.requirements)} requirements, "
                f"{len(plan.test_sets)} test sets, "
                f"{len(plan.metrics)} metrics"
            ),
        )

    def _reconcile_plan_with_session_evidence(self, plan: ArchitectPlan) -> None:
        """Mark plan items completed based on what we've actually observed this session.

        ``save_plan`` is regularly called *after* the LLM has already
        created requirements, metrics, and requirement-metric links — for
        example, when the user iterates on the plan during execution
        ("also add a metric for X"). In that ordering, the entities
        exist on the platform but the LLM-supplied plan defaults every
        ``completed`` to False, which makes ``_check_execution_order``
        block ``generate_test_set`` indefinitely.

        We use the agent's own session evidence to recover:

        - ``self._requirement_id_names`` / ``self._metric_id_names`` are
          type-scoped maps populated only from requirement / metric tool
          results. Using these (rather than the global ``_id_to_name``)
          prevents false completions when an endpoint, project, or test
          set shares a name with a requirement or metric.
        - ``self._linked_pairs`` records every successful
          ``add_requirement_to_metric`` resolved to (requirement_name_lower,
          metric_name_lower). ``self._linked_id_pairs`` records the same
          links as raw (requirement_id, metric_id) pairs for cases where the
          IDs weren't yet in ``_id_to_name`` at link time.

        For requirements/metrics: ``existing_id`` set OR ``reuse_status ==
        "reuse"`` OR a name match in the type-scoped map triggers
        completion. For mappings: all planned metrics must appear in
        either ``_linked_pairs`` (by name) or ``_linked_id_pairs`` (by
        ID, using ``existing_id`` from the plan items).
        """
        created_requirement_names = {v.lower() for v in self._requirement_id_names.values() if v}
        created_metric_names = {v.lower() for v in self._metric_id_names.values() if v}

        def _requirement_completed(name: str, existing_id: Optional[str]) -> bool:
            if existing_id:
                return True
            return bool(name) and name.lower() in created_requirement_names

        def _metric_completed(name: str, existing_id: Optional[str]) -> bool:
            if existing_id:
                return True
            return bool(name) and name.lower() in created_metric_names

        for b in plan.requirements:
            if b.reuse_status == "reuse" or _requirement_completed(b.name, b.existing_id):
                b.completed = True
        for m in plan.metrics:
            if m.reuse_status == "reuse" or _metric_completed(m.name, m.existing_id):
                m.completed = True

        # Build a lookup from requirement/metric name to their existing_id so we
        # can check the raw ID-pair fallback for reused entities.
        requirement_name_to_id = {
            b.name.lower(): str(b.existing_id) for b in plan.requirements if b.existing_id
        }
        metric_name_to_id = {
            m.name.lower(): str(m.existing_id) for m in plan.metrics if m.existing_id
        }

        def _metric_linked(bkey: str, mname: str) -> bool:
            if (bkey, mname) in self._linked_pairs:
                return True
            bid = requirement_name_to_id.get(bkey)
            mid = metric_name_to_id.get(mname)
            if bid and mid and (bid, mid) in self._linked_id_pairs:
                return True
            return False

        for mp in plan.requirement_metric_mappings:
            bkey = mp.requirement.lower()
            linked = [m for m in mp.metrics if _metric_linked(bkey, m.lower())]
            mp.linked_metrics = linked
            if mp.metrics and len(linked) == len(mp.metrics):
                mp.completed = True

        plan_check.apply_observed_counts(plan, self._test_set_counts)

    def _save_plan_failure(
        self, tool_call: ToolCall, error: Exception, *, error_text: str
    ) -> ToolResult:
        """Build a diagnostic ToolResult for any save_plan failure.

        Logs the offending arguments and returns a compact error
        string the LLM can act on directly.
        """
        logger.warning(
            "[Architect] save_plan failed (%s): %s | args: %s",
            type(error).__name__,
            error,
            self._preview_args(tool_call.arguments),
        )
        return ToolResult(
            tool_name=InternalTool.SAVE_PLAN,
            success=False,
            error=error_text,
            reason=ToolOutcome.BAD_ARGUMENTS,
        )

    def _save_plan_validation_failure(
        self, tool_call: ToolCall, error: "ValidationError"
    ) -> ToolResult:
        """Build a diagnostic ToolResult for a save_plan Pydantic ValidationError.

        The default ``str(ValidationError)`` is verbose and hard for an
        LLM to act on. We render a compact ``field: reason`` list so
        the model can immediately identify and fix the offending fields.
        """
        issues: List[str] = []
        for err in error.errors()[:10]:
            loc = ".".join(str(p) for p in err.get("loc", ()))
            msg = err.get("msg", "invalid value")
            issues.append(f"{loc}: {msg}" if loc else msg)
        if len(error.errors()) > 10:
            issues.append(f"... and {len(error.errors()) - 10} more")

        error_text = (
            "Plan validation failed:\n - "
            + "\n - ".join(issues)
            + "\nRe-call save_plan with corrected arguments. "
            "See save_plan instructions in the system prompt for allowed values."
        )
        return self._save_plan_failure(tool_call, error, error_text=error_text)

    def _save_plan_unexpected_failure(self, tool_call: ToolCall, error: Exception) -> ToolResult:
        """Fallback diagnostic for non-ValidationError failures during save_plan."""
        return self._save_plan_failure(
            tool_call,
            error,
            error_text=f"Could not save plan ({type(error).__name__}): {error}",
        )

    @staticmethod
    def _preview_args(args: Any, limit: int = 1500) -> str:
        """Render tool arguments as a truncated string for logging."""
        try:
            text = json.dumps(args, default=str)
        except (TypeError, ValueError):
            text = str(args)
        if len(text) > limit:
            return text[:limit] + f"... [{len(text) - limit} more chars]"
        return text

    # ── async task waiting ────────────────────────────────────────

    async def _execute_await_task(self, tool_call: ToolCall) -> ToolResult:
        """Pause the turn to wait for background tasks."""
        return self._execute_await_task_body(tool_call)

    def _execute_await_task_body(self, tool_call: ToolCall) -> ToolResult:
        task_ids = tool_call.arguments.get("task_ids", [])
        message = tool_call.arguments.get("message", "")
        if not task_ids:
            return ToolResult(
                tool_name=InternalTool.AWAIT_TASK,
                success=False,
                error="task_ids is required.",
                reason=ToolOutcome.BAD_ARGUMENTS,
            )
        for tid in task_ids:
            self._pending_tasks.append({"task_id": str(tid)})
        self._awaiting_task = True
        self._await_message = message
        logger.info(
            "[Architect] Awaiting %d task(s): %s",
            len(task_ids),
            task_ids,
        )
        return ToolResult(
            tool_name=InternalTool.AWAIT_TASK,
            success=True,
            content=(
                f"Turn paused. Waiting for {len(task_ids)} "
                f"background task(s). The system will resume "
                f"this conversation automatically."
            ),
        )

    async def _execute_iteration(
        self,
        user_query: str,
        available_tools: List[Dict[str, Any]],
        iteration: int,
    ) -> Tuple[ExecutionStep, bool]:
        """Override to force-finish when await_task has been called."""
        step, should_finish = await super()._execute_iteration(
            user_query, available_tools, iteration
        )
        if self._awaiting_task and not should_finish:
            step = ExecutionStep(
                iteration=iteration,
                reasoning="Pausing turn to wait for background tasks.",
                action=Action.FINISH,
                tool_calls=step.tool_calls,
                tool_results=[
                    ToolResult(
                        tool_name=InternalTool.AWAIT_TASK,
                        success=True,
                        content=self._await_message,
                    )
                ],
            )
            should_finish = True
            self._needs_confirmation = False
        return step, should_finish

    async def _track_plan_progress(self, tool_call: ToolCall, result: ToolResult) -> None:
        """Mark plan items as completed after successful tool calls."""
        plan = self._plan
        if not plan:
            return

        category = plan_category_for(tool_call.tool_name)
        if not category:
            return

        name = (tool_call.arguments.get("name") or "").lower()
        updated = False

        if category == "project" and plan.project and not plan.project.completed:
            plan.project.completed = True
            updated = True

        elif category == "requirement" and name:
            updated = self._mark_completed(plan.requirements, name)

        elif category == "test_set" and name:
            if tool_call.tool_name == "generate_test_set":
                pass  # async — marked when [TASK_COMPLETED] arrives
            else:
                updated = self._mark_completed(plan.test_sets, name)

        elif category == "metric":
            updated = self._match_metric(plan, tool_call, name)

        elif category == "mapping":
            updated = self._match_mapping(plan, tool_call, self._id_to_name)

        if updated:
            await _emit(self._event_handlers, "on_plan_update", plan=plan)

    @staticmethod
    def _mark_completed(items: list, name: str) -> bool:
        """Mark the first matching incomplete item as completed."""
        for item in items:
            if not item.completed and item.name.lower() == name:
                item.completed = True
                return True
        return False

    @staticmethod
    def _match_metric(
        plan: ArchitectPlan,
        tool_call: ToolCall,
        name: str,
    ) -> bool:
        """Match a metric by name or by generation prompt."""
        if not name and tool_call.arguments.get("prompt"):
            prompt_lower = tool_call.arguments["prompt"].lower()
            for m in plan.metrics:
                if not m.completed and m.name.lower() in prompt_lower:
                    m.completed = True
                    return True
        if name:
            for m in plan.metrics:
                if not m.completed and m.name.lower() == name:
                    m.completed = True
                    return True
        return False

    def _collect_id_names(self, result: ToolResult) -> None:
        """Extract id→name pairs from tool results for later lookup.

        Recognised payload shapes:
          - single object:                {"id": ..., "name": ...}
          - bare list:                    [{"id": ..., "name": ...}, ...]
          - MCP paginated list envelope:  {"results": [...], "_pagination": {...}}
          - legacy OData envelope:        {"value": [...]}
        """
        if not result.success or not result.content:
            return
        try:
            data = json.loads(result.content)
        except (json.JSONDecodeError, TypeError):
            return
        items, _ = _unwrap_list_envelope(data)
        if items is None:
            items = [data] if isinstance(data, dict) else []
        for item in items:
            if isinstance(item, dict):
                eid = item.get("id")
                ename = item.get("name")
                if eid and ename:
                    self._id_to_name[str(eid)] = ename

    _REQUIREMENT_TOOLS: FrozenSet[str] = frozenset(
        {"create_requirement", "list_requirements", "get_requirement"}
    )
    _METRIC_TOOLS: FrozenSet[str] = frozenset(
        {"create_metric", "list_metrics", "get_metric", "improve_metric", "generate_metric"}
    )

    def _collect_typed_entity_names(self, tool_call: ToolCall, result: ToolResult) -> None:
        """Populate type-scoped ID→name maps from requirement / metric tool results.

        Unlike the generic ``_collect_id_names``, this method scopes each ID
        to the entity type implied by the tool, preventing false completions
        in ``_reconcile_plan_with_session_evidence`` when a different entity
        type (endpoint, project, test set) happens to share the same name.
        """
        if not result.success or not result.content:
            return
        target: Optional[Dict[str, str]]
        if tool_call.tool_name in self._REQUIREMENT_TOOLS:
            target = self._requirement_id_names
        elif tool_call.tool_name in self._METRIC_TOOLS:
            target = self._metric_id_names
        else:
            return
        try:
            data = json.loads(result.content)
        except (json.JSONDecodeError, TypeError):
            return
        items, _ = _unwrap_list_envelope(data)
        if items is None:
            items = [data] if isinstance(data, dict) else []
        for item in items:
            if isinstance(item, dict):
                eid = item.get("id")
                ename = item.get("name")
                if eid and ename:
                    target[str(eid)] = ename

    @staticmethod
    def _compact_list_result_for_history(
        content: str,
        max_items: int = 50,
        desc_chars: int = 80,
        record_chars: int = 4_000,
        record_block_chars: int = 20_000,
    ) -> Optional[str]:
        """Render a list/paginated-list tool result as a compact summary.

        The raw JSON of a 20-item ``list_metrics`` response easily exceeds
        the iteration-prompt char budget, which silently hides items from
        the LLM and makes it think entities don't exist. This renderer
        emits one line per item (id, name, short description, key
        attributes) so every item in the page is visible to the LLM in a
        fraction of the bytes.

        Two separate budgets, because the two item shapes are not the same
        problem. A named entity gets ``desc_chars`` of its description —
        the rest is one ``get_*`` call away. An unnamed record (an
        annotation, a test result) is dumped whole: this rendering is the
        only place its content is ever shown, so clipping it to a preview
        width leaves the LLM completing a human's half-sentence. Those
        records are bounded per field by ``record_chars`` and in aggregate
        by ``record_block_chars``, both large enough that real data passes
        through intact.

        Returns ``None`` when ``content`` is not a recognised list shape,
        so callers can fall back to plain truncation.

        Recognised shapes:
          - bare list                     ``[{...}, ...]``
          - MCP paginated list envelope   ``{"results": [...], "_pagination": {...}}``
          - legacy OData envelope         ``{"value": [...]}``
        """
        if not content:
            return None
        try:
            data = json.loads(content)
        except (json.JSONDecodeError, TypeError):
            return None

        items, pagination = _unwrap_list_envelope(data)
        if items is None:
            return None
        if items and not all(isinstance(item, dict) for item in items):
            return None
        data = items

        lines: List[str] = []
        if pagination:
            returned = pagination.get("returned", len(data))
            has_more = bool(pagination.get("has_more"))
            header = f"List response: {returned} item(s) on this page"
            if has_more:
                next_skip = pagination.get("next_skip")
                header += (
                    f"; more pages available (next_skip={next_skip}). "
                    "Use $filter (e.g. $filter=tolower(name) eq 'x') to confirm a "
                    "specific name exists, or call again with the next skip."
                )
            else:
                header += " (no more pages)."
            lines.append(header)
        else:
            lines.append(f"List response: {len(data)} item(s)")

        if not data:
            return "\n".join(lines)

        shown = data[:max_items]
        # Share the block budget across the unnamed records on this page, so a
        # page of small records (annotations) is never clipped at all and a page
        # of fat ones (test results) degrades in detail instead of losing rows.
        # Dropping rows would read as "there were only four", which is the same
        # lie as the bare "- ?" this renderer exists to prevent.
        unnamed_count = sum(1 for item in shown if not (item.get("name") or item.get("title")))
        allowance = record_chars
        if unnamed_count:
            allowance = min(
                record_chars, max(_MIN_RECORD_CHARS, record_block_chars // unnamed_count)
            )

        for item in shown:
            name = item.get("name") or item.get("title")
            if not name:
                # Annotations, test results and anything else without a label
                # would render as a bare "- ?", hiding every field from the
                # LLM — which then invents the content. Keep the record whole:
                # a review comment clipped to a preview width is a half
                # sentence the LLM finishes on the human's behalf.
                # ensure_ascii=False so non-ASCII review text stays readable
                # rather than arriving at the LLM as \uXXXX escapes.
                compact_item = json.dumps(
                    _trim_for_summary(item, allowance),
                    default=str,
                    ensure_ascii=False,
                )
                if len(compact_item) > allowance:
                    compact_item = compact_item[:allowance].rstrip() + "… [record truncated]"
                lines.append(f"  - {compact_item}")
                continue
            eid = item.get("id", "")
            desc = item.get("description") or item.get("summary") or ""
            if isinstance(desc, str) and len(desc) > desc_chars:
                desc = desc[:desc_chars].rstrip() + "…"
            extras = _list_item_extras(item)
            line = f"  - {name}"
            if eid:
                line += f" (id: {eid})"
            if extras:
                line += f" [{', '.join(extras)}]"
            if desc:
                line += f" — {desc}"
            lines.append(line)

        if len(data) > len(shown):
            lines.append(
                f"  … and {len(data) - len(shown)} more item(s) on this page (omitted from summary)"
            )
        return "\n".join(lines)

    @staticmethod
    def _match_mapping(
        plan: ArchitectPlan,
        tool_call: ToolCall,
        id_to_name: Dict[str, str],
    ) -> bool:
        """Record progress on a mapping after add_requirement_to_metric succeeds.

        Matches the call to a single mapping by BOTH requirement name AND
        a metric that is in that mapping's planned metrics list. The
        metric is appended to the mapping's ``linked_metrics`` and the
        mapping is marked ``completed`` only once every planned metric
        has been linked. This avoids the cross-mapping cascade that
        OR-based matching produces when metrics are shared across
        mappings (e.g. one metric covering several requirements).
        """
        requirement_id = tool_call.arguments.get("requirement_id", "")
        metric_id = tool_call.arguments.get("metric_id", "")
        requirement = id_to_name.get(requirement_id, "").lower()
        metric = id_to_name.get(metric_id, "").lower()
        if not requirement or not metric:
            return False

        for mapping in plan.requirement_metric_mappings:
            if mapping.requirement.lower() != requirement:
                continue
            planned = next(
                (m for m in mapping.metrics if m.lower() == metric),
                None,
            )
            if planned is None:
                continue

            updated = False
            already_linked = {m.lower() for m in mapping.linked_metrics}
            if planned.lower() not in already_linked:
                mapping.linked_metrics.append(planned)
                updated = True

            if not mapping.completed:
                linked_lower = {m.lower() for m in mapping.linked_metrics}
                required_lower = {m.lower() for m in mapping.metrics}
                if required_lower and required_lower.issubset(linked_lower):
                    mapping.completed = True
                    updated = True
            return updated

        return False

    async def _apply_task_completions(self, message: str) -> None:
        """Parse a [TASK_COMPLETED] message and mark plan items done."""
        import re

        plan = self._plan
        if not plan:
            return

        updated = False
        for line in message.splitlines():
            # The monitor writes "?" for a count the job result did not carry.
            # That has to be matched rather than skipped, or the parse stops
            # there and never reaches the id behind it.
            match = re.search(
                r"Test set '([^']+)' generated successfully"
                r"(?: \((\d+|\?) tests\))?"
                r"(?:\. test_set_id=(\S+))?",
                line,
            )
            if match:
                name = match.group(1).lower()
                count = match.group(2)
                if count is not None and count.isdigit():
                    self._test_set_counts[name] = int(count)
                    # A short generated set is topped up with add_tests_bulk,
                    # which carries only the id, so the id is kept to credit
                    # that batch. Only alongside a known count: a later batch
                    # adds to a running total, and adding to a total that was
                    # never established would report the top-up as the whole
                    # set and invent a shortfall of everything generated
                    # before it. Unknown stays unknown rather than go wrong.
                    if match.group(3):
                        self._test_set_names_by_id[match.group(3)] = match.group(1)
                for ts in plan.test_sets:
                    if not ts.completed and ts.name.lower() == name:
                        ts.completed = True
                        updated = True
                        break

        self._sync_test_set_counts()
        if updated:
            await _emit(self._event_handlers, "on_plan_update", plan=plan)

    # ── state serialisation ──────────────────────────────────────

    def dump_state(self) -> ArchitectAgentStateSnapshot:
        """Serialise all runtime state into a portable snapshot.

        The snapshot covers everything the backend needs to persist
        across Celery task boundaries and restore on the next turn.
        """
        plan_data: Optional[Dict[str, Any]] = None
        if self._plan:
            try:
                plan_data = self._plan.model_dump()
            except Exception:
                logger.warning("Failed to serialise agent plan", exc_info=True)

        return ArchitectAgentStateSnapshot(
            mode=self._mode.value if hasattr(self._mode, "value") else str(self._mode),
            workflow_path=self._workflow_path.value,
            conversation_history=list(self._conversation_history),
            discovery_state=dict(self._discovery_state),
            guard_state=self.guard_state,
            id_to_name=dict(self._id_to_name),
            plan_data=plan_data,
            max_iterations=self.max_iterations,
            pending_tasks=list(self._pending_tasks),
            carried_tool_results=self._build_carried_tool_results(),
            test_set_counts=dict(self._test_set_counts),
            test_set_names_by_id=dict(self._test_set_names_by_id),
            loaded_tools=sorted(self._loaded_tools),
        )

    def restore_state(self, snapshot: ArchitectAgentStateSnapshot) -> None:
        """Restore agent state from a snapshot produced by ``dump_state``.

        Unknown mode values fall back to DISCOVERY with a warning so a
        bad DB value never silently corrupts the agent.  Plan restore
        failures are also logged with the full traceback.
        """
        try:
            self._mode = AgentMode(snapshot.mode)
        except ValueError:
            logger.warning(
                "Unknown agent mode %r in snapshot, defaulting to DISCOVERY",
                snapshot.mode,
            )
            self._mode = AgentMode.DISCOVERY

        try:
            self._workflow_path = WorkflowPath(snapshot.workflow_path)
        except ValueError:
            self._workflow_path = WorkflowPath.UNSET

        self._conversation_history = list(snapshot.conversation_history)

        if snapshot.discovery_state:
            self._discovery_state = snapshot.discovery_state

        if snapshot.guard_state:
            self.guard_state = snapshot.guard_state

        if snapshot.id_to_name:
            self._id_to_name = dict(snapshot.id_to_name)

        self._carried_tool_results = list(snapshot.carried_tool_results)

        if snapshot.test_set_counts:
            self._test_set_counts = dict(snapshot.test_set_counts)
        if snapshot.test_set_names_by_id:
            self._test_set_names_by_id = dict(snapshot.test_set_names_by_id)
        self._loaded_tools = set(snapshot.loaded_tools)

        if snapshot.plan_data:
            try:
                self._plan = ArchitectPlan.model_validate(snapshot.plan_data)
            except Exception:
                logger.warning("Failed to restore plan from snapshot", exc_info=True)

        # The plan carries its own copy of the counts, but a plan saved before
        # this field existed, or one the LLM re-saved, arrives without them.
        self._sync_test_set_counts()

    # ── transport lifecycle ──────────────────────────────────────

    async def _disconnect_tools(self) -> None:
        """Close MCP tool transports at end of each turn."""
        for tool in self._tools:
            if isinstance(tool, MCPTool):
                try:
                    await tool.disconnect()
                except Exception:
                    pass

    # ── prompt building ──────────────────────────────────────────

    def _format_plan_progress(self) -> str:
        """Render a one-line summary of plan completion per category.

        Surfaces what's blocking ordering-sensitive tools (most notably
        ``generate_test_set`` and ``create_test_set_bulk``, which require
        every requirement, metric, and mapping to be completed). Showing the
        progress directly in the iteration prompt lets the LLM reason
        about ordering on its own instead of relying on hidden runtime
        gating.
        """
        plan = self._plan
        if not plan:
            return ""

        def _ratio(items: list) -> str:
            total = len(items)
            done = sum(1 for it in items if getattr(it, "completed", False))
            return f"{done}/{total}"

        parts = [
            f"requirements {_ratio(plan.requirements)}",
            f"metrics {_ratio(plan.metrics)}",
            f"mappings {_ratio(plan.requirement_metric_mappings)}",
            f"test_sets {_ratio(plan.test_sets)}",
        ]

        # "ready" requires all three prerequisite sections to be non-empty
        # AND fully completed — an empty plan trivially satisfies all([]),
        # which would misleadingly surface "ready" before anything is planned.
        prereqs_complete = (
            bool(plan.requirements)
            and bool(plan.metrics)
            and all(b.completed for b in plan.requirements)
            and all(m.completed for m in plan.metrics)
            and all(mp.completed for mp in plan.requirement_metric_mappings)
        )
        gate = (
            "test-set generation: ready"
            if prereqs_complete
            else "test-set generation: blocked until requirements, metrics, and mappings reach N/N"
        )

        summary = "Plan progress: " + ", ".join(parts) + ". " + gate + "."

        # A set can be complete and still be short: every call succeeded, just
        # with fewer tests in it than planned. Counting it done is what makes
        # that invisible, so the numbers go next to the ratio that hides them.
        short = plan_check.shortfall_lines(plan)
        if short:
            summary += (
                " Short of plan: "
                + "; ".join(short)
                + ". Report these counts as they are. Add the missing tests "
                "with add_tests_bulk, or tell the user what is missing."
            )

        return summary

    def _maybe_update_workflow_path(self, message: str) -> None:
        """Infer or update workflow path from user signals."""
        updated = resolve_workflow_path_update(
            self._workflow_path,
            message,
            has_attachments=bool(self._attachments),
            attachment_text="\n".join(
                d["text"] for d in self._documents if d["filename"] in self._turn_files
            ),
        )
        if updated is not None:
            self._workflow_path = updated

    def _build_prompt(
        self,
        user_query: str,
        available_tools: List[Dict[str, Any]],
    ) -> str:
        phase_knowledge_text = render_phase_knowledge(
            self._jinja_env, self._mode, self._workflow_path, self._tool_schemas.keys()
        )
        self._guidance_tools = frozenset(
            name
            for name in self._tool_schemas
            if re.search(rf"\b{re.escape(str(name))}\b", phase_knowledge_text)
        )
        tools_text = self._format_tools(available_tools)
        history_text = self._format_history()
        plan_text = self._plan.to_markdown() if self._plan else ""
        plan_progress_text = self._format_plan_progress()
        discovery_text = self._format_discovery_state()
        attachments_text = self._format_attachments()

        template = self._jinja_env.get_template("iteration_prompt.j2")
        return template.render(
            mode=self._mode,
            workflow_path=self._workflow_path.value,
            phase_knowledge_text=phase_knowledge_text,
            user_query=user_query,
            tools_text=tools_text,
            history_text=history_text,
            plan_text=plan_text,
            plan_progress_text=plan_progress_text,
            discovery_state_text=discovery_text,
            attachments_text=attachments_text,
            project_context_text=self._format_project_context(),
        )

    def _format_project_context(self) -> str:
        """Describe the project this session is scoped to.

        Without this the agent has no way to know: the ``project`` table is
        not covered by the ``project_isolation`` RLS policy, so
        ``list_projects`` returns every project in the organization with
        nothing marking the active one. It would ask the user instead.
        """
        name = self._clean_project_field(
            self._project_context.get("name"), self._cfg.project_name_max_chars
        )
        project_id = (self._project_context.get("project_id") or "").strip()
        if not name and not project_id:
            return ""

        label = name or "(unnamed)"
        lines = [f"Project: {label}"]
        if project_id:
            lines.append(f"Project ID: {project_id}")
        description = self._clean_project_field(
            self._project_context.get("description"),
            self._cfg.project_description_max_chars,
        )
        if description:
            lines.append(f"About: {description}")
        return "\n".join(lines)

    @staticmethod
    def _clean_project_field(value: Any, max_chars: int) -> str:
        """Flatten and clip a project field before it enters the prompt.

        The block is line-structured, so a newline inside a name or
        description would forge a field the user never set (``About: x\nProject:
        Other``). Collapsing whitespace removes that, and the clip keeps a long
        description from being paid for on every turn.
        """
        if not isinstance(value, str):
            return ""
        flattened = " ".join(value.split())
        if len(flattened) > max_chars:
            return flattened[:max_chars].rstrip() + "…"
        return flattened

    def _format_discovery_state(self) -> str:
        """Format the discovery state for the iteration prompt."""
        ds = self._discovery_state
        if not ds.get("endpoint_id") and not ds.get("observations"):
            return ""

        parts: List[str] = []
        if ds.get("endpoint_name"):
            parts.append(f"Endpoint: {ds['endpoint_name']} (id: {ds['endpoint_id']})")
        parts.append("Explored: yes" if ds.get("explored") else "Explored: not yet")
        for label, key in [
            ("Observations", "observations"),
            ("User-confirmed testing areas", "user_confirmed_areas"),
            ("Open questions", "open_questions"),
        ]:
            items = ds.get(key)
            if items:
                parts.append(f"{label}:")
                for item in items:
                    parts.append(f"  - {item}")
        return "\n".join(parts)

    def set_documents(self, documents: List[Dict[str, str]]) -> None:
        """Set the files attached earlier in the conversation, as ``{filename, text}``.

        A file uploaded once is referred to later ("the spec I uploaded"). The
        backend rebuilds the agent every turn and passes these from the stored
        messages, which stay the one record of what was uploaded.
        """
        self._documents = []
        for doc in documents:
            self._add_document(doc["filename"], doc["text"])

    def _add_document(self, filename: str, text: str) -> None:
        # A re-upload with the same name replaces the older copy.
        self._documents = [d for d in self._documents if d["filename"] != filename]
        self._documents.append({"filename": filename, "text": text})

    def _add_files(self, attachments: Optional[Dict[str, Any]]) -> None:
        """Add this turn's attached files to the conversation's documents."""
        self._turn_files = set()
        for f in (attachments or {}).get("files") or []:
            # Prefer ``extracted_text`` (the canonical key across the rest
            # of the pipeline); fall back to ``content`` for any
            # in-flight payloads still using the legacy key.
            text = f.get("extracted_text") or f.get("content") or ""
            if text:
                filename = f.get("filename", "unknown")
                self._add_document(filename, text)
                self._turn_files.add(filename)

    def _earlier_documents(self) -> List[Dict[str, str]]:
        return [d for d in self._documents if d["filename"] not in self._turn_files]

    def _capped(self, text: str) -> str:
        cap = self._cfg.max_attachment_chars
        return text if len(text) <= cap else text[:cap] + "\n\n[... truncated ...]"

    def _format_attachments(self) -> str:
        """Format this turn's mentions and the conversation's attached files for the prompt.

        Files attached this turn are shown in full. Earlier ones are too while they
        are small; past that only their names are, and ``read_attached_file`` reads
        one, so a long spec is not re-sent with every later message.
        """
        parts: List[str] = []

        mentions = (self._attachments or {}).get("mentions")
        if mentions:
            parts.append("Resolved entity references:")
            for m in mentions:
                parts.append(f"  - @{m['type']}:{m['display']} (id: {m['id']})")

        earlier = self._earlier_documents()
        if sum(len(d["text"]) for d in earlier) <= self._cfg.inline_document_chars:
            shown, listed = earlier, []
        else:
            shown, listed = [], earlier
        shown += [d for d in self._documents if d["filename"] in self._turn_files]

        for doc in shown:
            parts.append(f"Attached file: {doc['filename']}\n```\n{self._capped(doc['text'])}\n```")
        if listed:
            parts.append(
                "Attached earlier in this conversation (call read_attached_file to read one):"
            )
            parts.extend(f"  - {d['filename']} ({len(d['text']):,} characters)" for d in listed)

        return "\n".join(parts)

    def _execute_read_attached_file(self, tool_call: ToolCall) -> ToolResult:
        filename = tool_call.arguments.get("filename")
        doc = next((d for d in self._documents if d["filename"] == filename), None)
        if doc is None:
            names = ", ".join(d["filename"] for d in self._documents) or "none"
            return ToolResult(
                tool_name=InternalTool.READ_ATTACHED_FILE,
                success=False,
                error=f"No attached file named {filename!r}. Attached files: {names}.",
                reason=ToolOutcome.BAD_ARGUMENTS,
            )
        return ToolResult(
            tool_name=InternalTool.READ_ATTACHED_FILE,
            success=True,
            content=self._capped(doc["text"]),
        )

    # ── streaming finish (Phase 2 LLM call) ──────────────────────

    async def _handle_finish_action(
        self, action: AgentAction, iteration: int
    ) -> Tuple[ExecutionStep, bool]:
        """Stream the final response token-by-token."""
        if iteration < self.max_iterations and self._should_nudge_chart():
            logger.info("[Architect] Finish turned back: insights read but nothing charted")
            return (
                ExecutionStep(
                    iteration=iteration,
                    reasoning=action.reasoning,
                    action=Action.CALL_TOOL,
                    tool_calls=[],
                    tool_results=[
                        ToolResult(tool_name=InternalTool.FINISH, success=False, error=CHART_NUDGE)
                    ],
                ),
                False,
            )
        logger.info("[Architect] Streaming final response")
        # Derive confirmation from runtime state — never from
        # ``action.needs_confirmation``. The Accept/Change UI is only
        # meaningful when **this turn** intercepted a confirmable tool
        # call. That signal is ``self._blocked_this_turn``, set inside
        # ``_handle_tool_calls`` whenever the LLM tries to call a tool
        # flagged ``requires_confirmation: true`` in ``mcp_tools.yaml``
        # without prior approval. We deliberately do NOT key off
        # ``_confirming_tools``: that set persists across turns as a
        # long-lived approval scope, so reading it here would surface
        # spurious Accept/Change prompts on later turns (for example,
        # the auto-resumed [TASK_COMPLETED] summary that follows an
        # already-approved exploration).
        confirmation = (
            self._blocked_this_turn or self._prompt_kept_open
        ) and not self._auto_approve_all
        self._needs_confirmation = confirmation

        seed = action.final_answer or ""
        streaming_prompt = self._build_streaming_prompt(
            reasoning=action.reasoning,
            final_answer=seed,
        )

        streamed_content = await self._stream_final_response(
            prompt=streaming_prompt,
            system_prompt="",
            fallback_content=seed,
            needs_confirmation=confirmation,
        )

        if self.verbose:
            preview = streamed_content[:200] if streamed_content else ""
            print(f"\nStreamed Answer: {preview}...")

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
                        content=streamed_content,
                    )
                ],
            ),
            True,
        )

    def _build_streaming_prompt(
        self,
        reasoning: str,
        final_answer: str,
    ) -> str:
        """Build the prompt for the streaming Phase 2 LLM call."""
        conv_window = self._conversation_history[-self._history_window :]
        plan_text = self._plan.to_markdown() if self._plan else ""
        tool_results_text = self._format_tool_results_for_streaming()

        template = self._jinja_env.get_template("streaming_response.j2")
        # The writer needs the phase guidance too, not just the iteration pass:
        # it owns the shape of a run summary, and the seed it works from is one
        # or two sentences that cannot carry a table.
        phase_knowledge_text = render_phase_knowledge(
            self._jinja_env, self._mode, self._workflow_path, self._tool_schemas.keys()
        )
        return template.render(
            conversation_history=conv_window,
            plan_text=plan_text,
            tool_results=tool_results_text,
            reasoning=reasoning,
            final_answer=final_answer,
            phase_knowledge_text=phase_knowledge_text,
            # Without these the writer has only a summary of the reasoning, and
            # describes requirements from a document it has never seen.
            attachments_text=self._format_attachments(),
            proposed_actions=self._format_blocked_calls(),
            charts_shown=self._charts_shown_this_turn(),
        )

    def _turn_calls(self, tool_name: str) -> List[Tuple[ToolCall, ToolResult]]:
        """This turn's calls of one tool, each with its result."""
        return [
            (tc, tr)
            for step in self._execution_history[self._turn_start_step :]
            for tc, tr in zip(step.tool_calls, step.tool_results, strict=False)
            if tc.tool_name == tool_name
        ]

    def _should_nudge_chart(self) -> bool:
        """Whether a finish that read insights rows but drew no chart goes back once."""
        # A chart held back was never drawn, so it must not settle the nudge.
        drawn = [tr for _, tr in self._turn_calls("show_chart") if not tr.deferred]
        if "show_chart" not in self._tool_schemas or drawn:
            return False
        if not any(tr.success for _, tr in self._turn_calls("get_insights")):
            return False
        return not any(
            tr.error == CHART_NUDGE
            for step in self._execution_history[self._turn_start_step :]
            for tr in step.tool_results
        )

    async def _scope_to_named_environments(self, tool_call: ToolCall) -> str:
        """Add the environments the user's message names to a trace query that sets none.

        Asked for production latency and cost, the platform model queried every
        environment about one time in five, and the chart showed the wrong numbers.
        Returns what was added, or "".
        """
        name = tool_call.tool_name
        if name not in ("get_insights", "show_chart") or not isinstance(tool_call.arguments, dict):
            return ""
        args = tool_call.arguments
        query = flatten_query(args.get("query")) if name == "show_chart" else dict(args)
        if query.get("entity") != "trace" or query.get("environments"):
            return ""
        message = self._latest_user_message()
        if not message:
            return ""
        named = [
            env
            for env in await self._trace_environments()
            if re.search(rf"(?<!\w){re.escape(env)}(?!\w)", message, re.IGNORECASE)
        ]
        if not named:
            return ""
        if name == "show_chart":
            tool_call.arguments = {**args, "query": {**query, "environments": named}}
        else:
            tool_call.arguments = {**args, "environments": named}
        added = f"environments={json.dumps(named)}"
        logger.info("[Architect] Added %s to a %s query", added, name)
        return added

    async def _trace_environments(self) -> List[str]:
        """The environment names the project's traces were sent from, looked up once."""
        if self._environment_names is not None:
            return self._environment_names
        # The base class runs the tool without events, so the lookup shows no tool row.
        result = await super().execute_tool(
            ToolCall(
                tool_name="get_insights",
                arguments={"entity": "trace", "group_by": ["environment"], "measures": ["count"]},
            )
        )
        if not result.success:
            return []
        try:
            rows = json.loads(result.content or "{}").get("rows") or []
        except (TypeError, ValueError, AttributeError):
            return []
        self._environment_names = [
            str(row["environment"])
            for row in rows
            if isinstance(row, dict) and row.get("environment")
        ]
        return self._environment_names

    def _latest_user_message(self) -> str:
        for entry in reversed(self._conversation_history):
            if entry.get("role") == Role.USER:
                return str(entry.get("content") or "")
        return ""

    def _fill_chart_filters(self, tool_call: ToolCall) -> str:
        """Add to a chart query the filters this turn's insights query for it set.

        A chart that drops one charts other data than the reply was written from
        (production latency drawn over every environment). Filling them in keeps
        the two in step without a failed call. Returns what was added, or "".
        """
        if tool_call.tool_name != "show_chart" or not isinstance(tool_call.arguments, dict):
            return ""
        earlier = [
            tc.arguments
            for tc, tr in self._turn_calls("get_insights")
            if tr.success and isinstance(tc.arguments, dict)
        ]
        query = tool_call.arguments.get("query")
        dropped = dropped_filters(query, earlier)
        if not dropped:
            return ""
        tool_call.arguments = {
            **tool_call.arguments,
            "query": {**flatten_query(query), **dropped},
        }
        added = ", ".join(f"{k}={json.dumps(v)}" for k, v in dropped.items())
        logger.info("[Architect] Added %s to a chart query", added)
        return added

    def _charts_shown_this_turn(self) -> int:
        """How many charts this turn's reply carries; their numbers are not retyped."""
        return sum(
            1
            for step in self._execution_history[self._turn_start_step :]
            for tr in step.tool_results
            if tr.tool_name == "show_chart" and tr.success
        )

    def _format_blocked_calls(self) -> str:
        """Render the held-back calls, arguments verbatim, for the reply writer."""
        cap = self._cfg.proposed_action_max_chars
        lines = []
        for tc in self._blocked_calls:
            args = json.dumps(tc.arguments, ensure_ascii=False)
            if len(args) > cap:
                # A bulk test-set call can carry every test prompt; names come first anyway.
                args = args[:cap] + " [... truncated ...]"
            lines.append(f"- {tc.tool_name}: {args}")
        return "\n".join(lines)

    def _render_tool_result(self, tr: ToolResult, *, prefix: str, preview: int) -> Optional[str]:
        """Render a single ToolResult as a compact string for history/streaming prompts.

        Returns ``None`` when the result carries nothing worth including
        (no content and no error).
        """
        if tr.success and tr.content:
            compact = self._compact_list_result_for_history(tr.content)
            if compact is not None:
                return f"{prefix}:\n{compact}"
            if len(tr.content) > preview:
                # Say so — an unmarked cut reads as a complete record and the
                # LLM fills in the missing half itself.
                return (
                    f"{prefix}: {tr.content[:preview]}… [truncated, {len(tr.content)} chars total]"
                )
            return f"{prefix}: {tr.content}"
        if tr.error:
            return f"{prefix} Error: {tr.error}"
        return None

    _CARRIED_RESULTS_HEADER = (
        "Data already collected earlier in this conversation. Quote from it "
        "instead of recalling it from your own previous answers. It may be "
        "stale — call the tool again if the user needs current state."
    )

    def _build_carried_tool_results(self) -> List[str]:
        """Render this session's tool data into lines that outlive the turn.

        The backend builds a fresh agent per user message, so
        ``_execution_history`` is empty on every follow-up. Without this, a
        question about something already fetched — the exact words of a
        review, who left it — is answered from the agent's own earlier
        prose, and the missing detail gets invented.

        Failures and the internal pseudo-tools are dropped: an error is not
        data, and a ``finish`` result is the answer text, which is already
        in the conversation history.
        """
        cfg = self._cfg
        fresh: List[str] = []
        for step in self._execution_history:
            for tr in step.tool_results:
                if tr.tool_name in _INTERNAL_TOOL_NAMES or not (tr.success and tr.content):
                    continue
                rendered = self._render_tool_result(
                    tr,
                    prefix=f"[{tr.tool_name}]",
                    preview=cfg.tool_result_preview_chars,
                )
                if rendered:
                    fresh.append(rendered)

        # Newest first so recent data wins the budget, then back to
        # chronological order for the prompt.
        selected: List[str] = []
        used = 0
        for rendered in reversed([*self._carried_tool_results, *fresh]):
            if len(selected) >= cfg.carried_result_max_entries:
                break
            room = cfg.carried_result_max_chars - used
            if len(rendered) > room:
                marker = f"… [truncated, {len(rendered)} chars total]"
                # Degrade detail instead of stopping: a compacted 50-row page
                # runs past this whole budget on its own, and stopping there
                # returned an empty digest — losing the data this exists to
                # carry. Half the budget at most, so one fat page cannot
                # starve the older entries behind it.
                keep = min(room, cfg.carried_result_max_chars // 2)
                if keep <= len(marker):
                    continue
                rendered = rendered[: keep - len(marker)].rstrip() + marker
            selected.append(rendered)
            used += len(rendered)
        selected.reverse()
        return selected

    def _format_carried_tool_results(self) -> str:
        """Render the earlier-turn digest as one labelled prompt block."""
        if not self._carried_tool_results:
            return ""
        return "\n\n".join([self._CARRIED_RESULTS_HEADER, *self._carried_tool_results])

    def _format_tool_results_for_streaming(self) -> str:
        """Format tool data available to the response writer.

        Earlier turns come first as a labelled block, then this turn's
        results. The slice matters: without it a third-turn response is
        handed turn one's results as freshly collected data.
        """
        cfg = self._cfg
        parts: List[str] = []
        carried = self._format_carried_tool_results()
        if carried:
            parts.append(carried)
        for step in self._execution_history[self._turn_start_step :]:
            if step.tool_results:
                for tr in step.tool_results:
                    rendered = self._render_tool_result(
                        tr,
                        prefix=f"[{tr.tool_name}]",
                        preview=cfg.tool_result_preview_chars,
                    )
                    if rendered:
                        parts.append(rendered)
        return "\n\n".join(parts)

    # ── history formatting ───────────────────────────────────────

    def _format_history(self) -> str:
        parts: List[str] = []
        cfg = self._cfg

        conv_window = self._conversation_history[-self._history_window :]
        if len(self._conversation_history) > self._history_window:
            omitted = len(self._conversation_history) - self._history_window
            parts.append(f"[... {omitted} earlier messages omitted ...]")

        recent_start = max(0, len(conv_window) - cfg.recent_msg_limit)
        for i, msg in enumerate(conv_window):
            role = msg["role"].capitalize()
            content = msg["content"]
            max_chars = cfg.recent_msg_max_chars if i >= recent_start else cfg.older_msg_max_chars
            if len(content) > max_chars:
                content = content[:max_chars] + "..."
            parts.append(f"{role}: {content}")

        carried = self._format_carried_tool_results()
        if carried:
            parts.append(carried)

        exec_window = self._execution_history[-self._history_window :]
        if len(self._execution_history) > self._history_window:
            omitted = len(self._execution_history) - self._history_window
            parts.append(f"[... {omitted} earlier tool steps omitted ...]")
        # A failure the same tool later recovered from is settled; repeating it
        # every iteration only crowds out what actually stands.
        last_success: Dict[str, Tuple[int, int]] = {}
        for position, step in enumerate(exec_window):
            for i, tr in enumerate(step.tool_results):
                if tr.success:
                    last_success[tr.tool_name] = (position, i)
        for position, step in enumerate(exec_window):
            reasoning_preview = step.reasoning[: cfg.reasoning_preview_chars]
            parts.append(f"[Tool iteration {step.iteration}] Reasoning: {reasoning_preview}")
            settled = {
                i
                for i, tc in enumerate(step.tool_calls)
                if self._call_failed(step, i)
                and last_success.get(tc.tool_name, (-1, -1)) > (position, i)
            }
            for i, tc in enumerate(step.tool_calls):
                if i in settled:
                    continue
                line = f"  Called: {tc.tool_name}"
                # Echo the payload back only when the call failed. Without it
                # the model sees the rejection but not what it sent, so it
                # cannot tell which argument to change and retries blind.
                if self._call_failed(step, i) and tc.arguments:
                    preview = self._preview_args(tc.arguments, limit=cfg.failed_args_preview_chars)
                    line += f" with arguments: {preview}"
                parts.append(line)
            if step.tool_results:
                for i, tr in enumerate(step.tool_results):
                    if i in settled:
                        continue
                    rendered = self._render_tool_result(
                        tr,
                        prefix=f"  Result ({tr.tool_name})",
                        preview=cfg.tool_result_preview_chars,
                    )
                    if rendered:
                        parts.append(rendered)

        return "\n".join(parts) if parts else ""

    @staticmethod
    def _call_failed(step: ExecutionStep, index: int) -> bool:
        """Whether the tool call at ``index`` produced a failed result.

        ``_execute_tools`` returns results in call order, so the indices
        line up. Steps that carry no result for a call (the confirmation
        block path) are treated as not failed.
        """
        if index >= len(step.tool_results):
            return False
        return not step.tool_results[index].success
