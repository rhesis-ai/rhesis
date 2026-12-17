"""Shared constants and enums for the agent framework."""

from enum import StrEnum


class Action(StrEnum):
    """Actions the LLM can take in the ReAct loop."""

    CALL_TOOL = "call_tool"
    FINISH = "finish"


class Role(StrEnum):
    """Conversation message roles."""

    USER = "user"
    ASSISTANT = "assistant"


class ToolMeta(StrEnum):
    """Keys used in tool definition dicts for write-guard classification.

    ``readOnlyHint`` and ``destructiveHint`` follow MCP ToolAnnotations
    naming (camelCase). ``requires_confirmation`` and ``http_method``
    are Rhesis-specific extensions (snake_case).
    """

    REQUIRES_CONFIRMATION = "requires_confirmation"
    READONLY_HINT = "readOnlyHint"
    DESTRUCTIVE_HINT = "destructiveHint"
    HTTP_METHOD = "http_method"


class InternalTool(StrEnum):
    """Pseudo-tool names for internal execution steps."""

    FINISH = "finish"
    ERROR = "error"
    SAVE_PLAN = "save_plan"
    AWAIT_TASK = "await_task"
    READ_ATTACHED_FILE = "read_attached_file"
    LOAD_TOOLS = "load_tools"


class ToolOutcome(StrEnum):
    """How a tool call ended, for the record a step writes about itself.

    Every value but ``OK`` means the call produced no result the agent could
    use. They are kept apart because the fix for each is different: a held call
    is the agent's own machinery, a rejected one is the model writing a call it
    could have written correctly, and a failed one is the server disagreeing.

    ``SERVER_ERROR`` is only a call the server answered and refused.
    ``TOOL_ERROR`` is one that never got an answer, and ``UNKNOWN_TOOL`` one
    for a name no tool answers to. Counting all three as a server refusal
    would hide a broken tool behind a working server.
    """

    OK = "ok"
    # Held back, and expected to be sent again.
    NOT_LOADED = "not_loaded"
    SIBLING_HELD = "sibling_held"
    AWAITING_CONFIRMATION = "awaiting_confirmation"
    # Refused here, before it was sent.
    PLAN_CONSTRAINT = "plan_constraint"
    BAD_ARGUMENTS = "bad_arguments"
    REPEAT_REFUSED = "repeat_refused"
    # Sent, and it came back without a result.
    SERVER_ERROR = "server_error"
    TOOL_ERROR = "tool_error"
    UNKNOWN_TOOL = "unknown_tool"


class AgentMode(StrEnum):
    """Lifecycle phases for the ArchitectAgent."""

    DISCOVERY = "discovery"
    PLANNING = "planning"
    CREATING = "creating"
    EXECUTING = "executing"
