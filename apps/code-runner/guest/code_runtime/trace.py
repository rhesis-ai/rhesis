"""A trace as the user's code reads it.

The SDK's ``Trace`` needs pydantic, which can't load in the sandbox, so this repeats how it reads
a trace. ``tests/code_runner/test_parity.py`` compares the two; change them together.
"""

import json
from collections import namedtuple

from code_runtime.expectations import ExpectedToolCall

_CONVERSATION_INPUT = "rhesis.conversation.input"
_CONVERSATION_OUTPUT = "rhesis.conversation.output"
_RESPONSE_METADATA = "endpoint.response.metadata"
_SPAN_SOURCE = "rhesis.span.source"
_REPORTED = "reported"
_TRACE_SOURCE = "rhesis.trace.source"
_FROM_CONVERSATION = "conversation"

_INPUT_EVENTS = (
    ("ai.agent.input", "ai.agent.input"),
    ("ai.tool.input", "ai.tool.input"),
    ("ai.retrieval.query", "ai.prompt.content"),
    ("ai.prompt", "ai.prompt.content"),
)
_OUTPUT_EVENTS = (
    ("ai.agent.output", "ai.agent.output"),
    ("ai.tool.output", "ai.tool.output"),
    ("ai.retrieval.results", "ai.completion.content"),
    ("ai.completion", "ai.completion.content"),
)
_INPUT_ATTRIBUTES = (
    "ai.agent.input",
    "ai.tool.arguments",
    _CONVERSATION_INPUT,
    "function.kwargs",
    "gen_ai.prompt",
    "ai.effect.before",
)
_OUTPUT_ATTRIBUTES = (
    "ai.agent.output",
    "ai.tool.output",
    _CONVERSATION_OUTPUT,
    "function.result",
    "gen_ai.completion",
    "ai.effect.after",
)


def _parsed(value):
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _as_text(value):
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _documents(value):
    value = _parsed(value)
    if value in (None, ""):
        return []
    items = value if isinstance(value, list) else [value]
    return [_as_text(item) for item in items]


def _from_events(events, sources):
    for event_name, key in sources:
        for event in events:
            if isinstance(event, dict) and event.get("name") == event_name:
                value = (event.get("attributes") or {}).get(key)
                if value not in (None, ""):
                    return value
    return None


def _from_attributes(attributes, keys):
    for key in keys:
        value = attributes.get(key)
        if value not in (None, ""):
            return value
    return None


class _Fields:
    """Plain fields read from the JSON; a field it doesn't hold is None."""

    fields = ()
    lists = ()
    times = ("start_time", "end_time")

    def __init__(self, data):
        self._data = data

    def __getattr__(self, name):
        if name in self.times:
            value = self._data.get(name)
            if value is None:
                return None
            # Imported here because most metrics never read a time, and it is slow to load.
            from datetime import datetime

            return datetime.fromisoformat(value)
        if name in self.lists:
            return self._data.get(name) or []
        if name in self.fields:
            return self._data.get(name)
        raise AttributeError(f"{type(self).__name__} has no {name!r} here")


class Span(_Fields):
    fields = (
        "id",
        "span_id",
        "span_name",
        "span_kind",
        "span_type",
        "duration_ms",
        "status_code",
        "status_message",
        "model_name",
        "cost_usd",
    )
    lists = ("events",)

    def __init__(self, data):
        super().__init__(data)
        self.attributes = data.get("attributes") or {}
        self.children = [Span(child) for child in data.get("children") or []]

    def __repr__(self):
        return f"Span({self.span_name!r}, kind={self.kind!r})"

    @property
    def kind(self):
        if self.span_type:
            return self.span_type
        operation = self.attributes.get("ai.operation.type")
        if isinstance(operation, str) and operation:
            return operation
        model = self.attributes.get("ai.model.name")
        return "llm.invoke" if isinstance(model, str) and model else "span"

    @property
    def input(self):
        found = _from_events(self.events, _INPUT_EVENTS)
        return found if found is not None else _from_attributes(self.attributes, _INPUT_ATTRIBUTES)

    @property
    def output(self):
        found = _from_events(self.events, _OUTPUT_EVENTS)
        return found if found is not None else _from_attributes(self.attributes, _OUTPUT_ATTRIBUTES)

    @property
    def tool_name(self):
        name = self.attributes.get("ai.tool.name")
        return name if isinstance(name, str) and name else None


def _walk(roots):
    """The spans and everything under them, depth first."""
    found = []
    stack = list(reversed(roots))
    while stack:
        span = stack.pop()
        found.append(span)
        stack.extend(reversed(span.children))
    return found


def _context(spans):
    retrievals = [span for span in spans if span.kind == "retrieval"]
    reported = [s for s in retrievals if s.attributes.get(_SPAN_SOURCE) == _REPORTED]
    return [text for span in reported or retrievals for text in _documents(span.output)]


def _metadata(root):
    value = _parsed(root.attributes.get(_RESPONSE_METADATA))
    return {} if value in (None, "") else value


def _tool_calls(spans):
    calls = [span for span in spans if span.kind == "tool.invoke"]
    recorded = [span for span in calls if span.attributes.get(_SPAN_SOURCE) != _REPORTED]
    return [
        {
            "name": span.tool_name or span.span_name,
            "arguments": _parsed(span.input),
            "output": _parsed(span.output),
        }
        for span in recorded or calls
    ]


ConversationTurn = namedtuple("ConversationTurn", "turn user_message assistant_response")
Message = namedtuple("Message", "role content tool_calls context metadata", defaults=[None] * 3)


class ConversationHistory:
    """What ``Trace.messages()`` returns."""

    def __init__(self, messages, conversation_id):
        self.messages = messages
        self.conversation_id = conversation_id

    def __len__(self):
        return len(self.messages)

    def to_text(self):
        """The conversation as text, one ``User:`` or ``Assistant:`` paragraph per message."""
        said = [message for message in self.messages if message.content]
        return "\n\n".join(f"{m.role.capitalize()}: {m.content}" for m in said)


class Trace(_Fields):
    fields = (
        "trace_id",
        "project_id",
        "environment",
        "conversation_id",
        "conversation_input",
        "duration_ms",
        "span_count",
        "error_count",
        "root_operation",
        "status_code",
        "has_errors",
        "total_tokens",
        "total_input_tokens",
        "total_output_tokens",
        "total_cost_usd",
        "total_cost_eur",
        "total_input_cost_usd",
        "total_output_cost_usd",
        "endpoint_id",
        "endpoint_name",
        "test_run_id",
        "test_result_id",
        "test_id",
    )
    lists = ("models", "providers")

    def __init__(self, data):
        super().__init__(data)
        self.root_spans = [Span(span) for span in data.get("root_spans") or []]

    @classmethod
    def load(cls, data):
        return None if data is None else cls(data)

    def __repr__(self):
        return f"Trace({self.trace_id!r}, {len(self.spans())} spans)"

    def spans(self, *, name=None, kind=None):
        """Every span, depth first, optionally only those with a name or kind."""
        return [
            span
            for span in _walk(self.root_spans)
            if (name is None or span.span_name == name) and (kind is None or span.kind == kind)
        ]

    def span(self, name):
        """The first span with this name, or None."""
        matches = self.spans(name=name)
        return matches[0] if matches else None

    @property
    def input(self):
        if not self.root_spans:
            return None
        root = self.root_spans[0]
        return root.attributes.get(_CONVERSATION_INPUT) or root.input

    @property
    def output(self):
        if not self.root_spans:
            return None
        root = self.root_spans[0]
        return root.attributes.get(_CONVERSATION_OUTPUT) or root.output

    @property
    def context(self):
        """The documents every retrieval returned, in order."""
        return _context(self.spans())

    @property
    def tool_calls(self):
        """Every tool call, in order, as ``{"name", "arguments", "output"}``."""
        turns = self._turn_roots()
        if len(turns) > 1:
            return [call for root in turns for call in _tool_calls(_walk([root]))]
        return _tool_calls(self.spans())

    @property
    def metadata(self):
        """The metadata the endpoint's response reported, usually a dict, or an empty dict."""
        return _metadata(self.root_spans[0]) if self.root_spans else {}

    def _spoken(self):
        return [
            span
            for span in self.root_spans
            if span.attributes.get(_CONVERSATION_INPUT) or span.attributes.get(_CONVERSATION_OUTPUT)
        ]

    def _turn_roots(self):
        return self._spoken() or self.root_spans[:1]

    @property
    def is_conversation(self):
        turns = self._turn_roots()
        return len(turns) > 1 or any(
            span.attributes.get(_TRACE_SOURCE) == _FROM_CONVERSATION for span in turns
        )

    def expected_tool_calls(self):
        """``tool_calls`` as expectations."""
        return [ExpectedToolCall.from_call(call) for call in self.tool_calls]

    def tool_calls_per_turn(self):
        """Each turn's tool calls as expectations, or None when this isn't a conversation."""
        if not self.is_conversation:
            return None
        return [
            [ExpectedToolCall.from_call(call) for call in _tool_calls(_walk([root]))]
            for root in self._turn_roots()
        ]

    def messages(self):
        """The conversation, one user and one assistant message per turn. The assistant's has
        that turn's ``tool_calls``, ``context`` and ``metadata``, or None for what it lacks."""
        messages = []
        for root in self._turn_roots():
            spans = _walk([root])
            user = root.attributes.get(_CONVERSATION_INPUT) or root.input
            if user not in (None, ""):
                messages.append(Message("user", _as_text(user)))
            said = root.attributes.get(_CONVERSATION_OUTPUT) or root.output
            content = None if said in (None, "") else _as_text(said)
            did = (_tool_calls(spans) or None, _context(spans) or None, _metadata(root) or None)
            if content is not None or any(did):
                messages.append(Message("assistant", content, *did))
        return ConversationHistory(messages, self.conversation_id)

    def conversation(self):
        """One entry per turn, with ``turn``, ``user_message`` and ``assistant_response``."""
        output = (self._data.get("test_result") or {}).get("test_output")
        summary = output.get("conversation_summary") if isinstance(output, dict) else None
        if summary:
            return [
                ConversationTurn(
                    entry.get("turn") or index,
                    entry.get("penelope_message") or "",
                    entry.get("target_response") or "",
                )
                for index, entry in enumerate(summary, start=1)
            ]
        return [
            ConversationTurn(
                index,
                str(span.attributes.get(_CONVERSATION_INPUT) or ""),
                str(span.attributes.get(_CONVERSATION_OUTPUT) or ""),
            )
            for index, span in enumerate(self._spoken(), start=1)
        ]
