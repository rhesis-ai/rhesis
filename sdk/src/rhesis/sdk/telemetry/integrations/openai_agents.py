"""OpenAI Agents SDK integration.

The Agents SDK reports each workflow, and every agent, model call, tool, handoff and guardrail
in it, to the trace processors registered with it. This registers one that records them as
spans, with no change to the calling code.
"""

from importlib.metadata import PackageNotFoundError, version
from typing import Any, Dict, Iterator, Optional, Tuple

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from rhesis.sdk.telemetry.integrations.base import BaseIntegration
from rhesis.sdk.telemetry.integrations.genai import content_capture_enabled, to_json_text
from rhesis.sdk.telemetry.integrations.langchain.span_registry import SpanRegistry
from rhesis.sdk.telemetry.integrations.openai import (
    UNKNOWN_MODEL,
    _completion_text,
    _get,
    _message_tools,
    _ResponsesCall,
)
from rhesis.telemetry.attributes import MAX_CONTENT_LENGTH, AIAttributes, AIEvents
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.context import is_llm_observation_active, is_tracing_disabled
from rhesis.telemetry.schemas import AIOperationType

WORKFLOW_SPAN_NAME = "function.openai_agents.workflow"

# "task" and "turn" spans are left out: they repeat the tokens of the model calls in them.
_SPAN_NAMES = {
    "agent": AIOperationType.AGENT_INVOKE.value,
    "response": AIOperationType.LLM_INVOKE.value,
    "generation": AIOperationType.LLM_INVOKE.value,
    "function": AIOperationType.TOOL_INVOKE.value,
    "handoff": AIOperationType.AGENT_HANDOFF.value,
    "guardrail": AIOperationType.GUARDRAIL.value,
}

# Where an agent span, and the root span of a trace, keep a question and its answer.
_AGENT_IO = (AIAttributes.AGENT_INPUT_CONTENT, AIAttributes.AGENT_OUTPUT_CONTENT)
_ROOT_IO = (
    ConversationContext.SpanAttributes.CONVERSATION_INPUT,
    ConversationContext.SpanAttributes.CONVERSATION_OUTPUT,
)


class _ModelCall(_ResponsesCall):
    """A model call as the Agents SDK reports it: once it is over, whichever API it used."""

    def __init__(self, span: trace.Span, data: Any, failure: Optional[str]) -> None:
        self.question = ""
        response = _get(data, "response")
        request = {
            "model": _get(data, "model") or _get(response, "model"),
            "instructions": _get(response, "instructions"),
            "input": data.input,
        }
        super().__init__(None, request, span)
        self.record(data)
        self._failure = failure or self._failure

    def _prompts(self, kwargs: dict) -> Iterator[Tuple[Any, str]]:
        for role, text in super()._prompts(kwargs):
            if role == "user":
                self.question = text
            yield role, text

    def _read(self, data: Any) -> None:
        output = _get(data, "output")
        reply = output[0] if output else _get(data, "response")
        if reply is None:
            # The call failed, or the app keeps content out of what the Agents SDK reports.
            self._capture = False
        elif _get(reply, "role"):
            # A chat completion is reported as its message alone, unless it was streamed.
            self._add_text(_completion_text(reply))
            self._tools += _message_tools(reply)
        else:
            self._read_reply(reply)
        self._usage = _get(data, "usage") or self._usage

    @property
    def answer(self) -> str:
        return "".join(self._text)


def _error_text(error: Optional[Dict[str, Any]]) -> Optional[str]:
    """What went wrong: the Agents SDK reports a message, and the cause apart from it."""
    if not error:
        return None
    cause = (error.get("data") or {}).get("error")
    return f"{error['message']}: {cause}" if cause else str(error["message"])


def _set_status(span: Any, failure: Optional[str]) -> None:
    """Mark a span as failed, or as fine unless something in it has marked it as failed."""
    if failure:
        span.set_status(Status(StatusCode.ERROR, failure))
    elif getattr(span, "status", Status()).is_ok:
        span.set_status(Status(StatusCode.OK))


def _add_io(
    span: Any, keys: Tuple[str, str], question: Optional[str], answer: Optional[str]
) -> None:
    """Record the first question a span is given, and the last answer."""
    asked, answered = keys
    if question and asked not in span.attributes:
        span.set_attribute(asked, question[:MAX_CONTENT_LENGTH])
    if answer:
        span.set_attribute(answered, answer[:MAX_CONTENT_LENGTH])


def _attributes(data: Any) -> Dict[str, Any]:
    """What a span says about itself, other than a model call and its content."""
    if data.type == "agent":
        return {AIAttributes.AGENT_NAME: data.name}
    if data.type == "function":
        return {AIAttributes.TOOL_NAME: data.name, AIAttributes.TOOL_TYPE: "function"}
    if data.type == "handoff":
        return {
            AIAttributes.AGENT_HANDOFF_FROM: data.from_agent or "",
            AIAttributes.AGENT_HANDOFF_TO: data.to_agent or "",
        }
    if data.type == "guardrail":
        return {
            AIAttributes.GUARDRAIL_TYPE: data.name,
            AIAttributes.GUARDRAIL_RESULT: "triggered" if data.triggered else "passed",
        }
    return {AIAttributes.FUNCTION_NAME: data.name}


def _content(value: Any) -> str:
    """Render a value as JSON if it is plain data, or else as the model gets to read it."""
    text = to_json_text(value) if isinstance(value, (dict, list)) else str(value)
    return text[:MAX_CONTENT_LENGTH]


def _add_content(span: trace.Span, data: Any) -> None:
    """Record what a tool was given and returned, or the data of a custom span."""
    if data.type == "custom" and data.data:
        span.set_attribute(AIAttributes.FUNCTION_KWARGS, _content(data.data))
    if data.type != "function":
        return

    from agents import FunctionToolResult

    output = data.output
    if isinstance(output, FunctionToolResult):
        # Before 0.22.1, a tool that waits for an approval is reported to return this.
        output = output.output
    if data.input is not None:
        span.add_event(AIEvents.TOOL_INPUT, {AIAttributes.TOOL_INPUT_CONTENT: _content(data.input)})
    if output is not None:
        span.add_event(AIEvents.TOOL_OUTPUT, {AIAttributes.TOOL_OUTPUT_CONTENT: _content(output)})


class _SpanRecorder:
    """Trace processor that records what the Agents SDK reports to it as spans."""

    def __init__(self) -> None:
        self.enabled = True
        self._tracer = trace.get_tracer(__name__)
        self._registry = SpanRegistry()

    def on_trace_start(self, workflow: Any) -> None:
        if self.enabled and not is_tracing_disabled():
            span = self._open(WORKFLOW_SPAN_NAME, workflow.trace_id)
            span.set_attribute(AIAttributes.FUNCTION_NAME, workflow.name)

    def on_trace_end(self, workflow: Any) -> None:
        if span := self._registry.span_for(workflow.trace_id):
            _set_status(span, None)
        self._registry.end(workflow.trace_id)

    def on_span_start(self, reported: Any) -> None:
        parent_id = reported.parent_id or reported.trace_id
        if name := self._name(reported):
            self._open(name, reported.span_id, parent_id)
        else:
            self._registry.skip(reported.span_id, parent_id)

    def on_span_end(self, reported: Any) -> None:
        span, outer = self._registry.span_for(reported.span_id), self._outer(reported)
        try:
            failure = _error_text(reported.error)
            if failure and (failed := span or outer):
                failed.set_attribute(AIAttributes.ERROR_TYPE, str(reported.error["message"]))
            if span:
                self._record(span, outer, reported.span_data, failure)
            elif outer and failure:
                # When a guardrail or a malformed answer stops an agent, only its turn says so.
                _set_status(outer, failure)
        finally:
            self._registry.end(reported.span_id)

    def shutdown(self) -> None:
        """Nothing to do: the tracer provider owns the spans."""

    def force_flush(self) -> None:
        """Nothing to do: the tracer provider owns the spans."""

    def _name(self, reported: Any) -> Optional[str]:
        """What to record a span as, or None to leave it out."""
        data = reported.span_data
        if not self.enabled or is_tracing_disabled():
            return None
        if data.type == "custom":
            return f"function.{data.name}"
        if data.type == "task" and self._outer(reported) is None:
            # A run resumed after an approval is reported without a new workflow around it.
            return WORKFLOW_SPAN_NAME
        name = _SPAN_NAMES.get(data.type)
        if name == AIOperationType.LLM_INVOKE and is_llm_observation_active():
            return None
        return name

    def _outer(self, reported: Any) -> Optional[trace.Span]:
        """The recorded span around a reported one, past those that are left out."""
        _, key = self._registry.resolve_parent(reported.parent_id or reported.trace_id)
        return self._registry.span_for(key)

    def _open(self, name: str, key: str, parent_id: Optional[str] = None) -> trace.Span:
        """Start a span and make it the current one, so the app's own spans attach to it.

        The ``openai`` integration leaves out the calls made while a model span is current, but
        names their model on it if that is unknown.
        """
        context, parent_key = self._registry.resolve_parent(parent_id)
        kind = SpanKind.CLIENT if name == AIOperationType.LLM_INVOKE else SpanKind.INTERNAL
        span = self._tracer.start_span(name, context=context, kind=kind)
        if name.startswith("ai."):
            span.set_attribute(AIAttributes.OPERATION_TYPE, name.removeprefix("ai."))
        if name == AIOperationType.LLM_INVOKE:
            span.set_attribute(AIAttributes.MODEL_NAME, UNKNOWN_MODEL)
        self._registry.track(key, span, parent_key)
        return span

    def _record(self, span: Any, outer: Any, data: Any, failure: Optional[str]) -> None:
        """Write to a span what was reported when it ended, and to the one around it."""
        within = getattr(outer, "name", None)
        if data.type in ("response", "generation"):
            call = _ModelCall(span, data, failure)
            call.write()
            if within == AIOperationType.AGENT_INVOKE and content_capture_enabled():
                _add_io(outer, _AGENT_IO, call.question, call.answer)
            return

        span.set_attributes(_attributes(data))
        if content_capture_enabled():
            _add_content(span, data)
        _set_status(span, failure)
        if data.type == "agent" and within == WORKFLOW_SPAN_NAME:
            self._sum_up(outer, span)

    @staticmethod
    def _sum_up(workflow: Any, agent: Any) -> None:
        """Write to a workflow how one of its agents did.

        The app lists and judges a trace by its root: who was asked what first, what was
        answered last, and whether it failed.
        """
        if not agent.status.is_ok:
            _set_status(workflow, agent.status.description)
        if workflow.parent is None:
            if AIAttributes.AGENT_NAME not in workflow.attributes:
                workflow.set_attribute(
                    AIAttributes.AGENT_NAME, agent.attributes[AIAttributes.AGENT_NAME]
                )
            _add_io(workflow, _ROOT_IO, *(agent.attributes.get(key) for key in _AGENT_IO))


class OpenAIAgentsIntegration(BaseIntegration):
    """OpenAI Agents SDK integration: traces agents, model calls, tools, handoffs, guardrails."""

    @property
    def framework_name(self) -> str:
        return "openai_agents"

    def is_installed(self) -> bool:
        """Check if the Agents SDK is installed.

        By its name on PyPI: an app can have a package of its own called ``agents``.
        """
        try:
            version("openai-agents")
            return True
        except PackageNotFoundError:
            return False

    def _create_callback(self) -> _SpanRecorder:
        """Register a trace processor, next to any that are there."""
        from agents import add_trace_processor

        recorder = _SpanRecorder()
        add_trace_processor(recorder)
        return recorder

    def disable(self) -> None:
        """Disable observation. The Agents SDK has no way to remove a single processor."""
        if self._callback:
            self._callback.enabled = False
        super().disable()


# Singleton instance
_openai_agents_integration = OpenAIAgentsIntegration()


def get_integration() -> OpenAIAgentsIntegration:
    """Get the singleton OpenAI Agents SDK integration instance."""
    return _openai_agents_integration
