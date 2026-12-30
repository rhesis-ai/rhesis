from __future__ import annotations

import json
import os
from datetime import datetime
from typing import (
    TYPE_CHECKING,
    Any,
    ClassVar,
    Dict,
    List,
    Literal,
    NoReturn,
    Optional,
    Sequence,
    Tuple,
    Union,
)

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, PrivateAttr, model_validator

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors
from rhesis.sdk.entities.metric_result import (
    SpanVerdicts,
    StoredMetricResults,
    StoredMetricResultsField,
)
from rhesis.sdk.entities.project import Project
from rhesis.sdk.entities.run_metrics import metric_list, resolve_metric_id
from rhesis.sdk.entities.test_result import TestResult
from rhesis.sdk.entities.test_run import TestRun
from rhesis.sdk.enums import TestOrigin
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.metrics.expectations import ExpectedToolCall
from rhesis.telemetry.constants import TestExecutionContext

if TYPE_CHECKING:
    from rhesis.sdk.entities.annotation import Annotation, Verdict
    from rhesis.sdk.entities.endpoint import Endpoint
    from rhesis.sdk.entities.file import File
    from rhesis.sdk.entities.test import Test
    from rhesis.sdk.metrics.conversational.types import ConversationHistory
    from rhesis.sdk.metrics.metric import Metric

ENDPOINT = Endpoints.TELEMETRY_TRACES

# One page of the list route, whose own maximum is 1000. Paging continues past
# this, so a filter matching more traces than one page is read whole.
_PAGE_SIZE = 100

# The list route returns ids flat; the detail route returns the same relations as
# nested objects and no ids at all. Normalising on the way in means
# ``trace.test_run_id`` is populated whichever call produced the trace, rather
# than being None on exactly the half of cases a caller did not anticipate.
_NESTED_IDS = {
    "endpoint_id": "endpoint",
    "test_run_id": "test_run",
    "test_result_id": "test_result",
    "test_id": "test",
    "project_id": "project",
}

_NOT_WRITABLE = (
    "Traces are produced by instrumentation, not written through the API. "
    "Instrument your application with rhesis.sdk.telemetry to record one. "
    "What you can do to an existing trace is annotate it: "
    "trace.annotate('fail', 'The retrieval step returned nothing.')"
)


_CONVERSATION_INPUT = "rhesis.conversation.input"
_CONVERSATION_OUTPUT = "rhesis.conversation.output"

# The message limit the platform's create-test drawer offers when the draft names none.
_DEFAULT_MAX_MESSAGES = 5


def _draft_test(extraction: Dict[str, Any]) -> Test:
    """An unsaved Test from what the extraction route drafted: messages, or a simulation."""
    # Lazy: the Test entity imports this module
    from rhesis.sdk.entities.test import Test

    simulation = extraction.get("simulation")
    if simulation is not None:
        simulation = {k: v for k, v in simulation.items() if v}
        simulation.setdefault("max_messages", _DEFAULT_MAX_MESSAGES)
    return Test(
        topic=extraction.get("topic") or None,
        requirement=extraction.get("requirement") or None,
        messages=extraction.get("messages") or [],
        simulation=simulation,
        expect=extraction.get("expect") or {},
        origin=TestOrigin.TRACE,
    )


# Where a span keeps what went in and what came out, best source first. Events are what the
# SDK and its framework integrations record; the attributes cover hand-set spans, the
# endpoint invocation span (rhesis.conversation.*) and older conventions (gen_ai.*).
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


# Set on the invocation span by the platform, as JSON text, when the response mapping
# exposes ``metadata``.
RESPONSE_METADATA_ATTRIBUTE = "endpoint.response.metadata"
# Marks spans the platform made from tool calls and context the response reported.
_SPAN_SOURCE = "rhesis.span.source"
_REPORTED = "reported"
TURN_INDEX_ATTRIBUTE = TestExecutionContext.SpanAttributes.TURN_INDEX
TURN_SOURCE_ATTRIBUTE = TestExecutionContext.SpanAttributes.TURN_SOURCE
# MessageSource.GIVEN; rhesis.sdk.spec imports this module, so it can't be imported here.
GIVEN_TURN = "given"


def turn_stamp(span: Span) -> Optional[int]:
    """The turn's place in its test (0 for the first) that a test run stamps on the turn's
    root span; None on an unstamped span."""
    value = span.attributes.get(TURN_INDEX_ATTRIBUTE)
    if isinstance(value, bool):
        return None
    try:
        return int(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def is_given_turn(span: Span) -> bool:
    """Whether the turn was written into the test as history and never sent to the endpoint."""
    return span.attributes.get(TURN_SOURCE_ATTRIBUTE) == GIVEN_TURN


def _carries_turn(span: Span) -> bool:
    return bool(
        span.attributes.get(_CONVERSATION_INPUT) or span.attributes.get(_CONVERSATION_OUTPUT)
    )


def _failed(span: Span) -> bool:
    return (span.status_code or "").lower().endswith("error")


def _parsed(value: Any) -> Any:
    """A JSON object or array recorded as text, decoded; anything else as it is."""
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _documents(value: Any) -> List[str]:
    value = _parsed(value)
    if value in (None, ""):
        return []
    if isinstance(value, list):
        return [item if isinstance(item, str) else json.dumps(item, default=str) for item in value]
    return [value if isinstance(value, str) else json.dumps(value, default=str)]


def _from_events(events: List[Dict[str, Any]], sources: Sequence[tuple]) -> Any:
    for event_name, key in sources:
        for event in events:
            if isinstance(event, dict) and event.get("name") == event_name:
                value = (event.get("attributes") or {}).get(key)
                if value not in (None, ""):
                    return value
    return None


def _from_attributes(attributes: Dict[str, Any], keys: Sequence[str]) -> Any:
    for key in keys:
        value = attributes.get(key)
        if value not in (None, ""):
            return value
    return None


def _as_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str)


def _recorded(spans: List["Span"], kind: str) -> List["Span"]:
    """Spans of one kind, preferring those the endpoint recorded over those it only
    reported in its response, so a call that is both counts once."""
    of_kind = [s for s in spans if s.kind == kind]
    recorded = [s for s in of_kind if s.attributes.get(_SPAN_SOURCE) != _REPORTED]
    return recorded or of_kind


def _context(spans: List["Span"]) -> List[str]:
    # Context the response itself reported comes first: it is the full text, while a recorded
    # retrieval keeps what fits the content cap (and older LangChain traces only previews).
    retrievals = [s for s in spans if s.kind == "retrieval"]
    reported = [s for s in retrievals if s.attributes.get(_SPAN_SOURCE) == _REPORTED]
    found: List[str] = []
    for span in reported or retrievals:
        found.extend(_documents(span.output))
    return found


def _tool_calls(spans: List["Span"]) -> List[Dict[str, Any]]:
    return [
        {
            "name": span.tool_name or span.span_name,
            "arguments": _parsed(span.input),
            "output": _parsed(span.output),
        }
        for span in _recorded(spans, "tool.invoke")
    ]


def _metadata(root: "Span") -> Any:
    value = _parsed(root.attributes.get(RESPONSE_METADATA_ATTRIBUTE))
    return {} if value in (None, "") else value


def _subtree(root: "Span") -> List["Span"]:
    """A span and everything under it, depth first."""
    found: List[Span] = []
    stack = [root]
    while stack:
        span = stack.pop()
        found.append(span)
        stack.extend(reversed(span.children))
    return found


def _as_timestamp(value: Optional[Union[str, datetime]]) -> Optional[str]:
    """A time filter as the route wants it, accepting a datetime or an ISO string."""
    if isinstance(value, datetime):
        return value.isoformat()
    return value


class Span(BaseModel):
    """One span within a trace: a single operation, with its children.

    ``id`` is the span's row id and ``span_id`` its OpenTelemetry hex id. Only
    the row id addresses a span in the platform, which is what annotating one
    takes.
    """

    id: Optional[str] = None
    span_id: Optional[str] = None
    span_name: Optional[str] = None
    span_kind: Optional[str] = None
    # The operation this span is ("llm.invoke", "tool.invoke", "retrieval", ...), as the
    # platform classified it at ingest. Read it through ``kind``.
    span_type: Optional[str] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    duration_ms: Optional[float] = None
    status_code: Optional[str] = None
    status_message: Optional[str] = None
    model_name: Optional[str] = None
    # None when this span was not priced, zero when it was and the model is
    # free. See the note on Trace.total_cost_usd.
    cost_usd: Optional[float] = None
    attributes: Dict[str, Any] = Field(default_factory=dict)
    events: List[Dict[str, Any]] = Field(default_factory=list)
    trace_metrics: Optional[Dict[str, Any]] = None
    execution: Optional[str] = None
    verdict: Optional[str] = None
    # The stored results about this span: per-span metrics' verdicts on it, and on a root
    # span its turn's and the conversation's results.
    metric_results: StoredMetricResultsField = Field(default_factory=StoredMetricResults)
    # Read-only projections of the annotations on this span, embedded by the
    # backend so a caller can see the verdict without a second request.
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: Optional[bool] = None
    annotation_summary: Optional[Dict[str, Any]] = None
    children: List["Span"] = Field(default_factory=list)

    @model_validator(mode="after")
    def _no_duration_when_reported(self) -> "Span":
        # A reported span stands in for one the endpoint did not send, at its parent's time:
        # its timing is unknown, not zero.
        if self.attributes.get(_SPAN_SOURCE) == _REPORTED:
            self.duration_ms = None
        return self

    @property
    def kind(self) -> str:
        """What this span did: ``"llm.invoke"``, ``"tool.invoke"``, ``"retrieval"``,
        ``"agent.invoke"`` and so on, or ``"span"`` when nothing says.

        A span built outside the platform has no ``span_type``, so this applies the
        platform's rule (``apps/backend/.../telemetry/span_types.py``): the operation
        type if set, else a model call if the span names a model.
        """
        if self.span_type:
            return self.span_type
        operation = self.attributes.get("ai.operation.type")
        if isinstance(operation, str) and operation:
            return operation
        model = self.attributes.get("ai.model.name")
        if isinstance(model, str) and model:
            return "llm.invoke"
        return "span"

    @property
    def input(self) -> Any:
        """What went into this span: a model call's prompt, a tool call's arguments,
        a retrieval's query, an agent's task. None when the span recorded none."""
        found = _from_events(self.events, _INPUT_EVENTS)
        return found if found is not None else _from_attributes(self.attributes, _INPUT_ATTRIBUTES)

    @property
    def output(self) -> Any:
        """What came out of this span: a completion, a tool result, retrieved
        documents, an agent's answer. None when the span recorded none."""
        found = _from_events(self.events, _OUTPUT_EVENTS)
        return found if found is not None else _from_attributes(self.attributes, _OUTPUT_ATTRIBUTES)

    @property
    def tool_name(self) -> Optional[str]:
        """The tool a tool span called, or None."""
        name = self.attributes.get("ai.tool.name")
        return name if isinstance(name, str) and name else None

    def _row_id(self) -> str:
        if not self.id:
            raise ValueError(
                f"Span {self.span_name or self.span_id} carries no row id, so there is "
                "nothing to annotate. Spans read from a trace detail always carry one."
            )
        return self.id

    def get_annotations(self) -> List["Annotation"]:
        """Every annotation on this span."""
        from rhesis.sdk.entities.annotation import Annotations

        return Annotations.for_trace(self._row_id())

    def get_files(self) -> List["File"]:
        """Files attached to this span, such as an audio or image input."""
        from rhesis.sdk.entities.file import File

        return [File.model_validate(row) for row in Spans.get_files(self._row_id())]

    def annotate(
        self,
        verdict: Union["Verdict", str],
        comment: Optional[str] = None,
        *,
        metric: Optional[str] = None,
        turn: Optional[Union[int, str]] = None,
    ) -> "Annotation":
        """Record a human verdict on this span.

        The narrow judgement: "this LLM call is where it went wrong", as opposed
        to ``Trace.annotate``, which judges the trace as a whole.

            trace.span("ai.llm.invoke").annotate("fail", "Ignored the retrieved context.")
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        return Annotations.create(
            AnnotatableEntity.TRACE,
            self._row_id(),
            verdict,
            comment,
            metric=metric,
            turn=turn,
        )


class ConversationTurn(BaseModel):
    """One exchange in a conversation: what the user sent and what came back."""

    turn: int
    user_message: str = ""
    assistant_response: str = ""

    def _messages(self) -> List[Dict[str, str]]:
        # Empty sides are dropped, so a turn that errored before the reply still
        # yields its user message.
        messages = []
        if self.user_message.strip():
            messages.append({"role": "user", "content": self.user_message})
        if self.assistant_response.strip():
            messages.append({"role": "assistant", "content": self.assistant_response})
        return messages


class TraceTurn(BaseModel):
    """One turn of a trace as metrics read it: what went in, what came back, and what the
    endpoint did to answer."""

    place: int
    """Its place in the test, 0 for the first; by position on an unstamped trace."""
    input: str = ""
    reply: Optional[str] = None
    given: bool = False
    """Written into the test as history, never sent."""
    context: List[str] = Field(default_factory=list)
    metadata: Any = None
    tool_calls: List[Dict[str, Any]] = Field(default_factory=list)


class Trace(BaseEntity):
    """One trace: what an instrumented application did to serve a request.

    A trace has two ids and they are not interchangeable. ``trace_id`` is the
    OpenTelemetry hex id, which reads a trace back. ``db_id`` is the root span's
    row id, which is what comments, tasks and platform links take. The SDK resolves
    the second from the first, so a caller never has to know which one a call
    wants.

    Traces are read-mostly: the only write is ingestion, from
    ``rhesis.sdk.telemetry``. ``push()`` and ``delete()`` therefore raise.
    """

    endpoint: ClassVar[Endpoints] = ENDPOINT

    trace_id: Optional[str] = None
    project_id: Optional[str] = None
    environment: Optional[str] = None
    conversation_id: Optional[str] = None
    conversation_input: Optional[str] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    duration_ms: Optional[float] = None
    span_count: Optional[int] = None
    error_count: Optional[int] = None
    root_operation: Optional[str] = None
    status_code: Optional[str] = None
    has_errors: Optional[bool] = None

    total_tokens: Optional[int] = None
    total_input_tokens: Optional[int] = None
    total_output_tokens: Optional[int] = None
    # None means nothing in the trace was priced -- no price is held for the
    # model, or the span reported no model name. Zero is reserved for a model
    # that really is free, so the two never share a figure. Summing these
    # treating None as zero under-reports and reads as a complete total.
    total_cost_usd: Optional[float] = None
    total_cost_eur: Optional[float] = None
    total_input_cost_usd: Optional[float] = None
    total_output_cost_usd: Optional[float] = None
    models: List[str] = Field(default_factory=list)
    providers: List[str] = Field(default_factory=list)

    trace_metrics_status: Optional[str] = None
    execution: Optional[str] = None
    verdict: Optional[str] = None

    # Read-only projections of the annotations on this trace.
    has_annotations: Optional[bool] = None
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: Optional[bool] = None
    annotation_summary: Optional[Dict[str, Any]] = None
    tags_count: Optional[int] = None
    comments_count: Optional[int] = None

    # What produced the trace. The list route gives the ids, the detail route the
    # objects; the ids are filled in from either. There is deliberately no
    # ``endpoint`` field: that name is the API route pointer on every entity, so
    # the endpoint is reachable as ``endpoint_id`` / ``endpoint_name`` and through
    # ``get_endpoint()``.
    endpoint_id: Optional[str] = None
    endpoint_name: Optional[str] = None
    test_run_id: Optional[str] = None
    test_result_id: Optional[str] = None
    test_id: Optional[str] = None
    project: Optional[Project] = None
    test_run: Optional[TestRun] = None
    test_result: Optional[TestResult] = None
    test: Optional[Test] = None

    # Detail only. Empty on a trace that came from a listing, which is why
    # anything reading them goes through _ensure_detail() first.
    root_spans: List[Span] = Field(default_factory=list)
    # Detail only, read through the span_verdicts and trace_results properties, which load
    # the detail like metric_results does.
    stored_span_verdicts: SpanVerdicts = Field(
        default_factory=dict, validation_alias=AliasChoices("span_verdicts", "stored_span_verdicts")
    )
    stored_trace_results: StoredMetricResultsField = Field(
        default_factory=StoredMetricResults,
        validation_alias=AliasChoices("trace_results", "stored_trace_results"),
    )

    # Set once the detail route has answered, so a trace that genuinely has no
    # spans is not fetched again on every call that reads them.
    _detail_loaded: bool = PrivateAttr(default=False)
    # Built in memory from a response or a conversation: its ids are made up, and name
    # nothing stored.
    _built_in_memory: bool = PrivateAttr(default=False)
    # The number of the first span in a judge's trace text. A unit's trace is a subtree of the
    # whole trace, numbered as it is there, so a span has one number in every unit.
    _span_index_base: int = PrivateAttr(default=1)
    # A unit of a target that judges one span or turn: its first root is the span judged.
    _is_unit: bool = PrivateAttr(default=False)
    # The turns before the one a unit is, or sits in, for a judge to read what led to it.
    _turns_before: List[TraceTurn] = PrivateAttr(default_factory=list)
    # The turn a judged step sits in; None for a turn and for a whole trace.
    _turn_around: Optional["Trace"] = PrivateAttr(default=None)

    @model_validator(mode="before")
    @classmethod
    def _flatten_relations(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for flat, nested in _NESTED_IDS.items():
            nested_value = data.get(nested)
            if data.get(flat) is None and isinstance(nested_value, dict):
                data[flat] = nested_value.get("id")
        endpoint = data.get("endpoint")
        if data.get("endpoint_name") is None and isinstance(endpoint, dict):
            data["endpoint_name"] = endpoint.get("name")
        # The detail route describes the root operation and its status per span
        # rather than at the top level, where a listing puts them.
        roots = data.get("root_spans")
        root = roots[0] if isinstance(roots, list) and roots else None
        if isinstance(root, dict):
            for field, key in (("root_operation", "span_name"), ("status_code", "status_code")):
                if data.get(field) is None:
                    data[field] = root.get(key)
        # From the root span's status, the way the list route defines it, and
        # deliberately NOT from error_count. error_count counts every failing
        # span, so deriving from it would make has_errors mean one thing on a
        # listed trace and another on the same object once the detail loaded --
        # flipping False to True under a caller who only asked for the spans.
        # A failing span inside an OK trace is what error_count is for.
        if data.get("has_errors") is None and data.get("status_code") is not None:
            data["has_errors"] = data["status_code"] == "ERROR"
        return data

    def _resolve_project_id(self) -> str:
        """The project the detail route needs, which no other entity has to name."""
        project_id = self.project_id or os.getenv("RHESIS_PROJECT_ID")
        if not project_id:
            raise ValueError(
                f"Reading trace {self.trace_id} needs a project id, which this trace "
                "does not carry. Pass project_id to Traces.pull(), or set "
                "RHESIS_PROJECT_ID."
            )
        return project_id

    @handle_http_errors
    def _fetch_detail(self) -> Dict[str, Any]:
        if not self.trace_id:
            raise ValueError("Trace has no trace_id, so there is nothing to read.")
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=self.trace_id,
            params={"project_id": self._resolve_project_id()},
        )

    def copied_tool_calls(
        self,
    ) -> Tuple[List[ExpectedToolCall], List[List[ExpectedToolCall]]]:
        """The whole run's calls and each turn's, to copy into a test.

        A stored trace (one with a trace and project id) is read by the platform, which also
        leaves out a failed turn its test retried, as evaluation does. A trace
        built in memory is read here.
        """
        if not (self.trace_id and self.project_id):
            return self.expected_tool_calls(), self.tool_calls_per_turn()
        found = APIClient().send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.trace_id}/tool_calls",
            params={"project_id": self.project_id},
        )
        return (
            [ExpectedToolCall.model_validate(call) for call in found.get("tool_calls") or []],
            [
                [ExpectedToolCall.model_validate(c) for c in turn]
                for turn in found.get("per_turn") or []
            ],
        )

    def _ensure_detail(self) -> None:
        """Fill in the span tree, which a listing does not carry."""
        if self.root_spans or self._detail_loaded:
            return
        self._merge(self._fetch_detail())

    def _merge(self, payload: Dict[str, Any]) -> None:
        fresh = Trace.model_validate(payload)
        # Apply exactly the fields the response carried, the ones the validator
        # derives included, and leave the rest alone: a listing carries fields
        # the detail route does not, and re-reading must not blank them.
        # Judging by the value instead (skipping None and []) would let a
        # re-pull keep a span tree the server no longer reports.
        for name in fresh.model_fields_set:
            setattr(self, name, getattr(fresh, name))
        self._detail_loaded = True

    @property
    def span_verdicts(self) -> SpanVerdicts:
        """The worst verdict of the stored results that judged each span, by span id."""
        self._ensure_detail()
        return self.stored_span_verdicts

    @property
    def trace_results(self) -> StoredMetricResults:
        """Stored results about the whole trace rather than one span: a conversation's, a
        test result's own, and per-span metrics' combined verdicts."""
        self._ensure_detail()
        return self.stored_trace_results

    @property
    def metric_results(self) -> StoredMetricResults:
        """Every stored result about this trace: those about the whole trace, then each
        span's, read with the span tree. Empty for a trace no metric judged, and from a
        platform that does not return them."""
        self._ensure_detail()
        rows = StoredMetricResults(self.stored_trace_results)
        stack = list(self.root_spans)
        while stack:
            span = stack.pop(0)
            rows.extend(span.metric_results)
            stack[:0] = span.children
        return rows

    def pull(self) -> "Trace":
        """Re-read this trace, including its full span tree."""
        self._detail_loaded = False
        self._merge(self._fetch_detail())
        return self

    @property
    def db_id(self) -> str:
        """The row id of this trace's root span, which is what addresses a trace.

        Comments, tasks and the platform's own trace URL take this, not the
        OpenTelemetry ``trace_id``. Annotations are stored against it too, but
        ``annotate()`` sends the ``trace_id`` and lets the server resolve it. A
        trace that came from a listing does not carry it, so reading this
        fetches the detail once.
        """
        self._ensure_detail()
        root = self.root_spans[0] if self.root_spans else None
        if root is None or not root.id:
            raise ValueError(
                f"Trace {self.trace_id} has no root span row id, so there is nothing to link to."
            )
        return root.id

    def spans(self, *, name: Optional[str] = None, kind: Optional[str] = None) -> List[Span]:
        """Every span in the trace, depth first, roots included.

        The API returns a tree because that is the shape of a trace, but "find
        the LLM call" is the question people actually have. Pass ``name`` to keep
        only the spans with that operation name, and ``kind`` to keep only one
        kind of span (``"tool.invoke"``, ``"retrieval"``; see ``Span.kind``).

        This fetches the detail once if the trace came from a listing, and that
        response is the large one: each span carries its attributes and events,
        which hold up to 8000 characters of prompt and completion apiece and up
        to 10000 of conversation input and output on the root. Check
        ``span_count`` before walking the spans of many traces in a loop.
        """
        self._ensure_detail()
        found: List[Span] = []
        stack: List[Span] = list(reversed(self.root_spans))
        while stack:
            span = stack.pop()
            if (name is None or span.span_name == name) and (kind is None or span.kind == kind):
                found.append(span)
            stack.extend(reversed(span.children))
        return found

    def span(self, name: str) -> Optional[Span]:
        """The first span with this operation name, depth first, or None."""
        matches = self.spans(name=name)
        return matches[0] if matches else None

    def _root(self) -> Optional[Span]:
        # A trace built in memory has no trace_id to fetch by, only the spans it was given.
        if self.trace_id:
            self._ensure_detail()
        return self.root_spans[0] if self.root_spans else None

    @property
    def input(self) -> Any:
        """What the endpoint was sent: the root span's input. For a conversation, which has
        a root per turn, this is the first turn's; read every turn with ``conversation()``."""
        root = self._root()
        if root is None:
            return None
        return root.attributes.get(_CONVERSATION_INPUT) or root.input

    @property
    def output(self) -> Any:
        """What the endpoint answered: the root span's output (the first turn's, as ``input``)."""
        root = self._root()
        if root is None:
            return None
        return root.attributes.get(_CONVERSATION_OUTPUT) or root.output

    @property
    def context(self) -> List[str]:
        """The documents every retrieval in the trace returned, in order. When the response
        also reported its context, that is used instead: it is the full text."""
        return _context(self.spans() if self._root() else [])

    @property
    def tool_calls(self) -> List[Dict[str, Any]]:
        """Every tool call in the trace, in order, as ``{"name", "arguments", "output"}``.

        A call the endpoint both recorded and reported counts once. On a conversation that is
        decided turn by turn, so the whole conversation's calls are its turns' calls joined."""
        # Reported calls carry no id to match against recorded ones, and are usually the same
        # calls, so a turn with any recorded call counts only its recorded calls.
        if not self._root():
            return []
        turns = self._turn_roots()
        if len(turns) > 1:
            return [call for root in turns for call in _tool_calls(_subtree(root))]
        return _tool_calls(self.spans())

    def expected_tool_calls(self) -> List[ExpectedToolCall]:
        """``tool_calls`` as expectations, for a test that should make these calls again.
        The tool-calls rule compares a whole run with exactly these."""
        return [ExpectedToolCall.from_call(call) for call in self.tool_calls]

    def tool_calls_per_turn(self) -> List[List[ExpectedToolCall]]:
        """Each turn's tool calls as expectations, read the way the tool-calls rule reads a
        turn on "Each turn"."""
        return [
            [ExpectedToolCall.from_call(call) for call in _tool_calls(spans)]
            for _, _, spans in self._turn_spans()
        ]

    @property
    def metadata(self) -> Any:
        """The metadata the endpoint's response reported, usually a dict, or an empty dict."""
        root = self._root()
        return _metadata(root) if root else {}

    @property
    def turns_stamped(self) -> bool:
        """Whether every turn carries its place in the test (``rhesis.turn.index``), as a test
        run's do from rhesis-sdk 0.25.0. Production traces and older SDKs' carry none, and a
        trace stamped only in part (given turns before an older SDK's) counts as unstamped."""
        if self._root() is None:
            return False
        stamped = [turn_stamp(span) is not None for span in self.root_spans]
        return any(stamped) and all(
            is_stamped or not _carries_turn(span)
            for span, is_stamped in zip(self.root_spans, stamped, strict=True)
        )

    def _turn_places(self) -> List[Tuple[int, Span]]:
        """Each turn's place and root span, in order.

        Stamped turns are keyed by their stamp: one root per place, the last that didn't fail
        when a turn was retried. Otherwise the turns are the roots carrying a conversation
        input or output (else the first root), placed by position."""
        if not self._root():
            return []
        if self.turns_stamped:
            stamped: Dict[int, Span] = {}
            for span in self.root_spans:
                place = turn_stamp(span)
                kept = stamped.get(place)
                if place is not None and (kept is None or _failed(kept) or not _failed(span)):
                    stamped[place] = span
            return sorted(stamped.items(), key=lambda item: item[0])
        turns = [span for span in self.root_spans if _carries_turn(span)]
        return list(enumerate(turns or self.root_spans[:1]))

    def _turn_roots(self) -> List[Span]:
        """The root span of each turn, in order; see ``_turn_places``."""
        return [root for _, root in self._turn_places()]

    def _turn_spans(self) -> List[Tuple[int, List[Span], List[Span]]]:
        """Each turn's place, roots and spans. A turn has one root, except on a trace where
        no root marks a turn: there every root is the one turn's."""
        places = self._turn_places()
        if len(places) == 1 and not self.turns_stamped and not _carries_turn(places[0][1]):
            return [(0, list(self.root_spans), self.spans())]
        return [(place, [root], _subtree(root)) for place, root in places]

    def _last_root(self) -> Optional[Span]:
        """The last root of the last turn, or None without spans."""
        turns = self._turn_spans()
        return turns[-1][1][-1] if turns and turns[-1][1] else None

    def turns(self) -> List[TraceTurn]:
        """Every turn, in order: a conversation of one or more turns. A lone response is a
        conversation of one turn."""
        found = []
        for place, roots, spans in self._turn_spans():
            inputs = [root.attributes.get(_CONVERSATION_INPUT) or root.input for root in roots]
            replies = [root.attributes.get(_CONVERSATION_OUTPUT) or root.output for root in roots]
            user = next((value for value in inputs if value not in (None, "")), None)
            reply = next((value for value in reversed(replies) if value not in (None, "")), None)
            metadata = next((_metadata(root) for root in roots if _metadata(root)), None)
            found.append(
                TraceTurn(
                    place=place,
                    input="" if user is None else _as_text(user),
                    reply=None if reply is None else _as_text(reply),
                    given=is_given_turn(roots[0]),
                    context=_context(spans),
                    metadata=metadata,
                    tool_calls=_tool_calls(spans),
                )
            )
        return found

    def messages(self) -> "ConversationHistory":
        """The trace as a conversation of messages, for conversational metrics.

        One user and one assistant message per turn. The assistant's carries that turn's tool
        calls, context and metadata, the way ``ConversationHistory.format_conversation()``
        shows them to a judge.
        """
        from rhesis.sdk.metrics.conversational.types import ConversationHistory

        messages: List[Dict[str, Any]] = []
        for turn in self.turns():
            if turn.input:
                messages.append({"role": "user", "content": turn.input})
            reply: Dict[str, Any] = {"role": "assistant", "content": turn.reply}
            for key, value in (
                ("context", turn.context),
                ("metadata", turn.metadata),
                ("tool_calls", turn.tool_calls),
            ):
                if value:
                    reply[key] = value
            if len(reply) > 2 or reply["content"] is not None:
                messages.append(reply)
        return ConversationHistory.from_messages(messages, conversation_id=self.conversation_id)

    @classmethod
    def from_response(
        cls,
        input: Any,
        output: Any,
        *,
        context: Any = None,
        tool_calls: Any = None,
        metadata: Any = None,
    ) -> "Trace":
        """A trace of one request and response, built in memory, to evaluate without tracing.

        ``context`` becomes a retrieval span and each tool call a tool span, so
        ``trace.context`` and ``trace.tool_calls`` read them back.

            trace = Trace.from_response("Refund order 42", "Done.", tool_calls=[...])
        """
        from rhesis.sdk.entities.trace_builders import trace_from_response

        return trace_from_response(
            input, output, context=context, tool_calls=tool_calls, metadata=metadata
        )

    @classmethod
    def from_conversation(
        cls,
        conversation: Union["ConversationHistory", Sequence[Any]],
        *,
        conversation_id: Optional[str] = None,
    ) -> "Trace":
        """A trace of a conversation, built in memory: one turn per user message and the
        assistant reply after it. A reply's ``tool_calls``, ``context`` and ``metadata``
        become that turn's spans. Accepts a ``ConversationHistory`` or a list of messages.
        """
        from rhesis.sdk.entities.trace_builders import trace_from_conversation

        return trace_from_conversation(conversation, conversation_id=conversation_id)

    def get_endpoint(self) -> Optional["Endpoint"]:
        """The endpoint this trace ran against, or None if it ran against none."""
        from rhesis.sdk.entities.endpoint import Endpoints as EndpointCollection

        if not self.endpoint_id:
            return None
        return EndpointCollection.pull(id=self.endpoint_id)

    def get_annotations(self) -> List["Annotation"]:
        """Every annotation on this trace, including those on its spans, newest first.

        Read by the OTEL ``trace_id``, so a trace from a listing does not fetch
        its span tree to answer.
        """
        from rhesis.sdk.entities.annotation import Annotations

        return Annotations.for_trace_id(self._require_trace_id())

    def annotate(
        self,
        verdict: Union["Verdict", str],
        comment: Optional[str] = None,
        *,
        metric: Optional[str] = None,
        turn: Optional[Union[int, str]] = None,
    ) -> "Annotation":
        """Record a human verdict on this trace.

        ``verdict`` is named rather than looked up: ``"pass"`` or ``"fail"``.
        Target one trace metric by name or one reply by its number to judge just that
        part; name neither to judge the trace as a whole. Use
        ``trace.span(...).annotate(...)`` to judge one span.

            trace.annotate("fail", "Answered from the wrong document.")
            trace.annotate("pass", "Fine once you read the tool call.", metric="Groundedness")

        On a trace with metrics the verdict overrides the automated one. On a
        trace without metrics there is none to override: a whole-trace verdict
        becomes the trace's verdict, and a turn or metric verdict leaves it as it
        was. Deleting the last whole-trace verdict returns the trace to not
        evaluated.

        Sent by the OTEL ``trace_id`` and resolved to the root span server-side,
        so a trace from a listing does not fetch its span tree first. A
        conversation is the exception: its turns share one ``trace_id`` with a
        root span each, so it is annotated on its first root, as the platform does.
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if self.conversation_id:
            return Annotations.create(
                AnnotatableEntity.TRACE, self.db_id, verdict, comment, metric=metric, turn=turn
            )
        return Annotations.create_for_trace_id(
            self._require_trace_id(), verdict, comment, metric=metric, turn=turn
        )

    def _require_trace_id(self) -> str:
        if not self.trace_id:
            raise ValueError("Trace has no trace_id, so there is nothing to address it by.")
        return self.trace_id

    def conversation(self) -> List[ConversationTurn]:
        """The conversation this trace recorded, one entry per turn.

        Read the way the platform's Conversation tab reads it: from the linked
        test result's messages when the trace came from a test run,
        otherwise one turn per root span from its conversation input and output.
        Empty for a trace that recorded no conversation. Fetches the detail once
        if the trace came from a listing.
        """
        self._ensure_detail()
        output = self.test_result.test_output if self.test_result else None
        if output is not None and output.messages:
            return [
                ConversationTurn(
                    turn=user.place + 1,
                    user_message=user.content or "",
                    assistant_response=(reply.content if reply else None) or "",
                )
                for user in output.user_messages
                for reply in [output.reply_to(user.place)]
            ]
        spoken = [
            span
            for span in self.root_spans
            if span.attributes.get(_CONVERSATION_INPUT) or span.attributes.get(_CONVERSATION_OUTPUT)
        ]
        return [
            ConversationTurn(
                turn=index,
                user_message=str(span.attributes.get(_CONVERSATION_INPUT) or ""),
                assistant_response=str(span.attributes.get(_CONVERSATION_OUTPUT) or ""),
            )
            for index, span in enumerate(spoken, start=1)
        ]

    def to_test(self, turn: Optional[int] = None) -> Test:
        """A test drafted from this trace's conversation, not yet saved.

        With no ``turn``, a test with a simulation from the whole conversation; with one,
        a test of the messages up to it: earlier exchanges as history with their replies,
        that turn's message sent and expecting its reply. The platform drafts the requirement,
        topic path and message or goal with your organization's generation model. Review the
        result, then ``push()`` it.

            test = trace.to_test()
            test.push()
        """
        turns = self.conversation()
        if not turns:
            raise ValueError(
                f"Trace {self.trace_id} recorded no conversation, so there is nothing "
                "to make a test from."
            )
        if turn is None:
            messages = [message for entry in turns for message in entry._messages()]
            return _draft_test(self._extract_test(messages, simulated=True))

        picked = next((entry for entry in turns if entry.turn == turn), None)
        if picked is None:
            known = ", ".join(str(entry.turn) for entry in turns)
            raise ValueError(f"Trace {self.trace_id} has no turn {turn}. Its turns: {known}")
        if not picked.user_message.strip():
            raise ValueError(f"Turn {turn} has no user message to make a test from.")
        # A turn with no user message can't be history: its reply would join the one before
        history = [entry for entry in turns if entry.turn < turn and entry.user_message.strip()]
        messages = [message for entry in [*history, picked] for message in entry._messages()]
        return _draft_test(self._extract_test(messages, simulated=False))

    @handle_http_errors
    def _extract_test(self, messages: List[Dict[str, str]], simulated: bool) -> Dict[str, Any]:
        return APIClient().send_request(
            endpoint=Endpoints.TESTS,
            method=Methods.POST,
            url_params="extract-from-conversation",
            data={"messages": messages, "has_simulation": simulated},
        )

    def push(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError(_NOT_WRITABLE)

    def delete(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError(_NOT_WRITABLE)


#: The most traces one re-score covers.
MAX_RESCORE_TRACES = 500


class RescoredMetric(BaseModel):
    id: str
    name: str


class TraceRescore(BaseModel):
    """What a re-score covers, and its run and job once started (``None`` on a dry run).

    The re-score is a test run (``test_run_id``); follow it with ``task_id``
    (``GET /jobs/by-celery-id/{task_id}``) or ``job_id``."""

    model_config = ConfigDict(extra="ignore")

    traces: int
    matched: int
    turns: int
    conversations: int
    metrics: List[RescoredMetric] = Field(default_factory=list)
    #: One line per chosen metric a stored trace cannot feed. The re-score still runs.
    warnings: List[str] = Field(default_factory=list)
    job_id: Optional[str] = None
    task_id: Optional[str] = None
    test_run_id: Optional[str] = None


class Traces(BaseCollection):
    endpoint = ENDPOINT
    entity_class = Trace

    @classmethod
    def _paged(
        cls,
        params: Dict[str, Any],
        limit: Optional[int] = None,
        *,
        endpoint: Optional[Endpoints] = None,
        url_params: Optional[str] = None,
    ) -> List[Trace]:
        """Read pages until ``limit`` traces are collected, or the results run out.

        ``limit`` is the most traces to return in total, not the page size the
        route calls by that name. Omit it to read everything the filters match.

        A row the model cannot read raises rather than being skipped. Dropping
        it would hand back a list that is quietly short, which is the same
        failure as stopping at the first page, and the caller would have no way
        to tell. Every field is optional, so this means the route changed shape.
        """
        client = APIClient()
        found: List[Trace] = []
        offset = 0
        while limit is None or len(found) < limit:
            page_size = _PAGE_SIZE if limit is None else min(_PAGE_SIZE, limit - len(found))
            response = (
                client.send_request(
                    endpoint=endpoint or cls.endpoint,
                    method=Methods.GET,
                    url_params=url_params,
                    params={**params, "offset": offset, "limit": page_size},
                )
                or {}
            )
            page = response.get("traces") or []
            found.extend(Trace.model_validate(item) for item in page)
            # A short page is the last one. Without this an empty page would
            # leave the offset where it was and the walk would never end.
            if len(page) < page_size:
                break
            offset += len(page)
            total = response.get("total")
            if isinstance(total, int) and offset >= total:
                break
        return found

    @classmethod
    def query(
        cls,
        *,
        # Scope
        project_id: Optional[str] = None,
        endpoint_id: Optional[str] = None,
        environment: Optional[str] = None,
        # Provenance
        test_run_id: Optional[str] = None,
        test_result_id: Optional[str] = None,
        test_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        trace_source: Optional[Literal["all", "test", "operation"]] = None,
        trace_type: Optional[Literal["all", "Single-Turn", "Multi-Turn"]] = None,
        # What happened
        search: Optional[str] = None,
        span_name: Optional[str] = None,
        status_code: Optional[str] = None,
        trace_metrics_status: Optional[Literal["Pass", "Fail", "Error", "Inconclusive"]] = None,
        provider: Optional[Union[str, Sequence[str]]] = None,
        # When and how long
        start_time_after: Optional[Union[str, datetime]] = None,
        start_time_before: Optional[Union[str, datetime]] = None,
        duration_min_ms: Optional[float] = None,
        duration_max_ms: Optional[float] = None,
        # Shape of the answer
        root_spans_only: Optional[bool] = None,
        sort_by: Optional[str] = None,
        sort_order: Optional[Literal["asc", "desc"]] = None,
        limit: Optional[int] = None,
    ) -> List[Trace]:
        """Traces matching the given filters, newest first.

        Every filter the route supports, named, so a wrong one fails at the call
        rather than being ignored server-side. Only the arguments actually passed
        are sent, which leaves the route's own defaults in charge: one entry per
        trace (``root_spans_only``), sorted by start time descending.

            Traces.query(test_run_id=run.id)
            Traces.query(status_code="ERROR", start_time_after="2026-09-01")
            Traces.query(endpoint_id=endpoint.id, duration_min_ms=5000, limit=20)

        A note on scope: with no ``project_id`` and no project on the API token,
        the route returns only traces that belong to no project. Pass
        ``project_id`` if you get an empty list you did not expect.

        ``provider`` matches a trace where any priced call used one of the named
        providers. ``limit`` is the most traces to return in total; omitting it
        reads every page, so on a busy project pass one or filter first.

        These rows carry no spans, which keeps them small. Reading the spans is
        what costs: see ``Trace.spans()``.
        """
        if isinstance(provider, str):
            provider = [provider]
        filters: Dict[str, Any] = {
            "project_id": project_id,
            "endpoint_id": endpoint_id,
            "environment": environment,
            "test_run_id": test_run_id,
            "test_result_id": test_result_id,
            "test_id": test_id,
            "conversation_id": conversation_id,
            "trace_source": trace_source,
            "trace_type": trace_type,
            "search": search,
            "span_name": span_name,
            "status_code": status_code,
            "trace_metrics_status": trace_metrics_status,
            "provider": list(provider) if provider is not None else None,
            "start_time_after": _as_timestamp(start_time_after),
            "start_time_before": _as_timestamp(start_time_before),
            "duration_min_ms": duration_min_ms,
            "duration_max_ms": duration_max_ms,
            "root_spans_only": root_spans_only,
            "sort_by": sort_by,
            "sort_order": sort_order,
        }
        # `is not None`, not truthiness: root_spans_only=False and
        # duration_min_ms=0 are real filters, and dropping them as falsy would
        # quietly widen the query instead of failing.
        return cls._paged({k: v for k, v in filters.items() if v is not None}, limit)

    @classmethod
    def all(cls, filter: Optional[str] = None, limit: Optional[int] = None) -> List[Trace]:
        """Every trace in scope, or the ``limit`` newest, newest first.

        The list route takes named filters rather than OData, so ``filter`` is
        refused instead of being sent and ignored.
        """
        if filter is not None:
            raise ValueError(
                "Traces have no OData filter. Use Traces.query() with named filters, "
                "for example Traces.query(test_run_id=...) or "
                "Traces.query(status_code='ERROR')."
            )
        return cls.query(limit=limit)

    @classmethod
    def first(cls) -> Optional[Trace]:
        """The most recent trace in scope, or None if there are none."""
        found = cls.query(limit=1)
        return found[0] if found else None

    @classmethod
    @handle_http_errors
    def rescore(
        cls,
        *,
        project_id: str,
        trace_ids: Optional[Sequence[str]] = None,
        since: Optional[Union[str, datetime]] = None,
        until: Optional[Union[str, datetime]] = None,
        environment: Optional[str] = None,
        test_run_id: Optional[str] = None,
        metrics: Optional[Sequence[Union["Metric", str]]] = None,
        evaluation_model_id: Optional[str] = None,
        limit: int = MAX_RESCORE_TRACES,
        dry_run: bool = False,
    ) -> TraceRescore:
        """Start a re-score: a new test run that judges stored traces again and keeps their
        old results, with reviewers' overrides carried onto the new ones.

        ``test_run_id`` re-scores that test run, its results judged as their tests read
        when they ran; ``metrics`` then picks the metrics (every scope's when left out).
        Otherwise production traces are judged: pick them with ``trace_ids`` or the filters
        (newest first); at most 500, and ``matched`` says how many matched. ``metrics``
        takes a list of any metrics available in the project, each a ``Metric``, its name or
        its id, judged on its saved target. Judging one here does not add it to the project's
        trace metrics, which are used when ``metrics`` is left out. ``evaluation_model_id``
        names the judge model; the project's evaluation model judges otherwise. ``dry_run``
        only counts, and ``warnings`` names any chosen metric a stored trace cannot feed,
        such as one needing a reference answer.

            Traces.rescore(project_id=p, since="2026-11-01", dry_run=True)
            Traces.rescore(project_id=p, trace_ids=[t.trace_id], metrics=["Answer Relevancy"])
        """
        client = APIClient()
        body: Dict[str, Any] = {"project_id": project_id, "limit": limit, "dry_run": dry_run}
        filters = {
            "trace_ids": list(trace_ids) if trace_ids is not None else None,
            "since": _as_timestamp(since),
            "until": _as_timestamp(until),
            "environment": environment,
            "test_run_id": test_run_id,
            "metric_ids": (
                [resolve_metric_id(m, client) for m in metric_list(metrics)] if metrics else None
            ),
            "evaluation_model_id": evaluation_model_id,
        }
        body.update({k: v for k, v in filters.items() if v is not None})
        response = client.send_request(
            endpoint=Endpoints.TELEMETRY_RESCORE, method=Methods.POST, data=body
        )
        return TraceRescore.model_validate(response)

    @classmethod
    def pull(cls, trace_id: str, project_id: Optional[str] = None) -> Trace:
        """One trace with its full span tree, by its OpenTelemetry ``trace_id``.

        Unlike every other entity, the route needs the project: pass
        ``project_id`` or set ``RHESIS_PROJECT_ID``. Traces have no names, so
        there is nothing to look one up by.
        """
        trace = Trace(trace_id=trace_id, project_id=project_id)
        trace._merge(trace._fetch_detail())
        return trace

    @classmethod
    def exists(cls, trace_id: str, project_id: Optional[str] = None) -> bool:
        """Whether a trace has been ingested under this ``trace_id``."""
        from rhesis.sdk.clients import HTTPStatus

        try:
            cls.pull(trace_id, project_id=project_id)
            return True
        except RhesisAPIError as error:
            if error.status_code == HTTPStatus.NOT_FOUND:
                return False
            raise

    @classmethod
    def for_test_run(cls, test_run_id: str, limit: Optional[int] = None) -> List[Trace]:
        """The traces one test run produced.

        Uses the run's own route rather than a filtered list, because that one
        resolves the project from the run. Filtering the list by ``test_run_id``
        needs the caller to be scoped to the right project first, and returns an
        empty list rather than an error when they are not.
        """
        return cls._paged(
            {},
            limit,
            endpoint=Endpoints.TEST_RUNS,
            url_params=f"{test_run_id}/traces",
        )

    @classmethod
    def for_test_result(cls, test_result_id: str, limit: Optional[int] = None) -> List[Trace]:
        """The traces one test result produced."""
        return cls.query(test_result_id=test_result_id, limit=limit)

    @classmethod
    @handle_http_errors
    def providers(cls, project_id: Optional[str] = None) -> List[str]:
        """The LLM providers that appear in this scope's traces.

        The values ``query(provider=...)`` matches on, so filtering never has to
        guess at a name. A trace whose provider neither it nor its model name
        identifies is reported as ``"unknown"``, which is itself filterable.
        """
        client = APIClient()
        return (
            client.send_request(
                endpoint=Endpoints.TELEMETRY_PROVIDERS,
                method=Methods.GET,
                params={"project_id": project_id} if project_id else None,
            )
            or []
        )

    @classmethod
    def for_endpoint(cls, endpoint_id: str, limit: Optional[int] = None) -> List[Trace]:
        """Traces recorded against one endpoint."""
        return cls.query(endpoint_id=endpoint_id, limit=limit)

    @classmethod
    def for_conversation(cls, conversation_id: str, limit: Optional[int] = None) -> List[Trace]:
        """Every turn of one multi-turn conversation, as its own trace."""
        return cls.query(conversation_id=conversation_id, limit=limit)

    @classmethod
    def with_errors(cls, limit: Optional[int] = None, **filters: Any) -> List[Trace]:
        """Traces whose root span failed, the starting point for "what broke"."""
        return cls.query(status_code="ERROR", limit=limit, **filters)

    @classmethod
    def slower_than(
        cls, duration_ms: float, limit: Optional[int] = None, **filters: Any
    ) -> List[Trace]:
        """Traces that took longer than ``duration_ms``, slowest first."""
        return cls.query(
            duration_min_ms=duration_ms,
            sort_by="duration_ms",
            sort_order="desc",
            limit=limit,
            **filters,
        )


class Spans(BaseCollection):
    """Spans addressed on their own, by row id.

    This is the way back from a row id to the thing it names. An annotation on a
    trace records the span's row id (``annotation.context.trace_db_id``), and so
    do comments, tasks and the platform's trace URLs, none of which carry the
    OpenTelemetry ``trace_id`` that reads a trace back.

        span_id = annotation.context.trace_db_id
        trace = Spans.trace_for(span_id)

    Spans otherwise come from the trace that holds them, via ``Trace.spans()``.
    """

    endpoint = Endpoints.TELEMETRY_SPANS
    entity_class = Span

    @classmethod
    @handle_http_errors
    def lookup(cls, span_db_id: str) -> Dict[str, Any]:
        """Resolve a span row id to its ``trace_id``, ``project_id`` and ``span_id``.

        The one call that crosses from a row id to the ids the trace routes take.
        Searches the caller's other projects too, so a span in a project other
        than the active one still resolves.
        """
        client = APIClient()
        return client.send_request(
            endpoint=cls.endpoint,
            method=Methods.GET,
            url_params=f"{span_db_id}/lookup",
        )

    @classmethod
    def trace_for(cls, span_db_id: str) -> Trace:
        """The whole trace a span belongs to, given the span's row id."""
        resolved = cls.lookup(span_db_id)
        return Traces.pull(resolved["trace_id"], project_id=resolved.get("project_id"))

    @classmethod
    def pull(cls, span_db_id: str) -> Span:
        """One span by its row id, with its children.

        There is no route that returns a span on its own, so this resolves the
        span's trace and picks it out of the tree.
        """
        trace = cls.trace_for(span_db_id)
        for span in trace.spans():
            if span.id == span_db_id:
                return span
        raise ValueError(
            f"Span {span_db_id} resolved to trace {trace.trace_id}, but is not in that "
            "trace's span tree."
        )

    @classmethod
    @handle_http_errors
    def get_files(cls, span_db_id: str) -> List[Dict[str, Any]]:
        """Files attached to a span, as raw records. ``Span.get_files()`` types them."""
        client = APIClient()
        return (
            client.send_request(
                endpoint=cls.endpoint,
                method=Methods.GET,
                url_params=f"{span_db_id}/files",
            )
            or []
        )

    @classmethod
    def exists(cls, span_db_id: str) -> bool:
        """Whether a span row id resolves to a span the caller can read."""
        from rhesis.sdk.clients import HTTPStatus

        try:
            cls.lookup(span_db_id)
            return True
        except RhesisAPIError as error:
            if error.status_code == HTTPStatus.NOT_FOUND:
                return False
            raise

    @classmethod
    def all(cls, filter: Optional[str] = None) -> NoReturn:
        raise NotImplementedError(
            "Spans cannot be listed on their own. Read them from the trace that "
            "holds them: Traces.pull(trace_id, project_id).spans(). To list every "
            "span as its own row instead of one row per trace, use "
            "Traces.query(root_spans_only=False)."
        )

    @classmethod
    def first(cls) -> NoReturn:
        raise NotImplementedError(
            "Spans cannot be listed on their own, so there is no first one. See "
            "Spans.all() for what to use instead."
        )
