"""``RHESIS_DISABLE_CONTENT_CAPTURE`` keeps LangChain and LangGraph spans free of content.

With it set, the callback's spans keep their names, tree, status, model, tool name, document
count and token counts, but no prompts, completions, tool input or output, retrieval query or
documents, or agent input and output. Unset, they record everything as before. Exceptions are
recorded either way.
"""

import json
from typing import Annotated, List, TypedDict

import pytest
from langchain_core.callbacks import CallbackManagerForRetrieverRun
from langchain_core.documents import Document
from langchain_core.language_models.fake import FakeListLLM
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.retrievers import BaseRetriever
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import tool
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode
from rhesis.telemetry.attributes import AIAttributes

from rhesis.sdk.telemetry.integrations.langchain.callback import create_langchain_callback

DISABLE = "RHESIS_DISABLE_CONTENT_CAPTURE"

# One marker per place content enters a run, so a failure names the path that kept it.
MARKERS = {
    "agent input": "MARK-AGENT-INPUT-1c9e",
    "agent output": "MARK-AGENT-OUTPUT-b7f3",
    "system prompt": "MARK-SYSTEM-PROMPT-52ab",
    "user prompt": "MARK-USER-PROMPT-c61d",
    "chat completion": "MARK-CHAT-COMPLETION-77d0",
    "llm prompt": "MARK-LLM-PROMPT-e410",
    "llm completion": "MARK-LLM-COMPLETION-9b3f",
    "tool input": "MARK-TOOL-INPUT-06c2",
    "tool output": "MARK-TOOL-OUTPUT-d8a5",
    "retrieval query": "MARK-RETRIEVAL-QUERY-3e71",
    "retrieved document": "MARK-RETRIEVED-DOCUMENT-a94c",
}
ERROR_MARKER = "MARK-ERROR-MESSAGE-4f28"


class State(TypedDict):
    messages: Annotated[list[BaseMessage], add_messages]


class StubRetriever(BaseRetriever):
    def _get_relevant_documents(
        self, query: str, *, run_manager: CallbackManagerForRetrieverRun
    ) -> List[Document]:
        return [Document(page_content=MARKERS["retrieved document"]), Document(page_content="b")]


@tool
def lookup(term: str) -> str:
    """Look a term up."""
    return MARKERS["tool output"]


@tool
def failing_lookup(term: str) -> str:
    """Look a term up, and fail."""
    raise ValueError(ERROR_MARKER)


def _researcher(state: State, config: RunnableConfig):
    """One node that retrieves, calls a chat model, a completion model and a tool."""
    StubRetriever().invoke(MARKERS["retrieval query"], config=config)
    reply = AIMessage(
        content=MARKERS["chat completion"],
        usage_metadata={"input_tokens": 3, "output_tokens": 5, "total_tokens": 8},
    )
    GenericFakeChatModel(messages=iter([reply])).invoke(
        [
            SystemMessage(content=MARKERS["system prompt"]),
            HumanMessage(content=MARKERS["user prompt"]),
        ],
        config=config,
    )
    FakeListLLM(responses=[MARKERS["llm completion"]]).invoke(MARKERS["llm prompt"], config=config)
    lookup.invoke({"term": MARKERS["tool input"]}, config=config)
    return {"messages": [AIMessage(content=MARKERS["agent output"])]}


@pytest.fixture
def exporter():
    return InMemorySpanExporter()


@pytest.fixture
def callback(exporter, monkeypatch):
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    handler = create_langchain_callback()
    monkeypatch.setattr(handler, "tracer", provider.get_tracer("test"))

    yield handler

    for run_id in reversed(list(handler._registry._spans)):
        handler._registry.end(run_id)


def _run_graph(callback, exporter):
    graph = StateGraph(State)
    graph.add_node("researcher", _researcher)
    graph.add_edge(START, "researcher")
    graph.add_edge("researcher", END)
    graph.compile().invoke(
        {"messages": [HumanMessage(content=MARKERS["agent input"])]},
        config={"callbacks": [callback]},
    )
    return exporter.get_finished_spans()


def _dump(spans) -> str:
    """Everything the spans carry, as one string."""
    return json.dumps(
        [
            [
                span.name,
                dict(span.attributes or {}),
                [(event.name, dict(event.attributes or {})) for event in span.events],
                span.status.description,
            ]
            for span in spans
        ],
        default=str,
    )


def _shape(spans):
    """What must not depend on content capture: each span's name, parent, status and the
    attributes that describe the call without quoting it."""
    ids = {span.context.span_id: index for index, span in enumerate(spans)}
    kept = (
        AIAttributes.OPERATION_TYPE,
        AIAttributes.AGENT_NAME,
        AIAttributes.MODEL_NAME,
        AIAttributes.LLM_REQUEST_TYPE,
        AIAttributes.LLM_TOKENS_INPUT,
        AIAttributes.LLM_TOKENS_OUTPUT,
        AIAttributes.LLM_TOKENS_TOTAL,
        AIAttributes.TOOL_NAME,
        AIAttributes.TOOL_TYPE,
        AIAttributes.RETRIEVAL_BACKEND,
        AIAttributes.RETRIEVAL_TOP_K,
    )
    return [
        (
            span.name,
            ids.get(span.parent.span_id) if span.parent else None,
            span.status.status_code,
            {name: span.attributes[name] for name in kept if name in span.attributes},
        )
        for span in spans
    ]


def test_every_content_path_is_recorded_by_default(callback, exporter, monkeypatch):
    monkeypatch.delenv(DISABLE, raising=False)

    dump = _dump(_run_graph(callback, exporter))

    assert [path for path, marker in MARKERS.items() if marker not in dump] == []


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_no_content_is_recorded_with_capture_off(callback, exporter, monkeypatch, value):
    monkeypatch.setenv(DISABLE, value)

    dump = _dump(_run_graph(callback, exporter))

    assert [path for path, marker in MARKERS.items() if marker in dump] == []


def test_capture_off_removes_only_content_events(exporter, monkeypatch):
    """Same spans, tree, status, model, tool, document count and token counts either way."""
    monkeypatch.delenv(DISABLE, raising=False)
    with_content = _traced_run(monkeypatch)
    monkeypatch.setenv(DISABLE, "1")
    without_content = _traced_run(monkeypatch)

    assert _shape(without_content) == _shape(with_content)
    assert sum(len(span.events) for span in with_content) > 0
    assert sum(len(span.events) for span in without_content) == 0

    by_operation = {span.attributes[AIAttributes.OPERATION_TYPE]: span for span in without_content}
    retrieval = by_operation[AIAttributes.OPERATION_RETRIEVAL]
    assert retrieval.attributes[AIAttributes.RETRIEVAL_TOP_K] == 2
    assert by_operation[AIAttributes.OPERATION_TOOL_INVOKE].attributes[AIAttributes.TOOL_NAME] == (
        "lookup"
    )
    chat = next(
        span
        for span in without_content
        if span.attributes.get(AIAttributes.LLM_REQUEST_TYPE) == "chat"
    )
    assert chat.attributes[AIAttributes.LLM_TOKENS_TOTAL] == 8
    assert {span.status.status_code for span in without_content} == {StatusCode.OK}


def _traced_run(monkeypatch):
    """One graph run on a fresh handler and exporter."""
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    handler = create_langchain_callback()
    monkeypatch.setattr(handler, "tracer", provider.get_tracer("test"))
    return _run_graph(handler, exporter)


@pytest.mark.parametrize("capture_off", [False, True], ids=["capture_on", "capture_off"])
def test_exceptions_are_recorded_whatever_the_variable_says(
    callback, exporter, monkeypatch, capture_off
):
    if capture_off:
        monkeypatch.setenv(DISABLE, "1")
    else:
        monkeypatch.delenv(DISABLE, raising=False)

    with pytest.raises(ValueError):
        failing_lookup.invoke({"term": MARKERS["tool input"]}, config={"callbacks": [callback]})

    (span,) = exporter.get_finished_spans()
    assert span.status.status_code == StatusCode.ERROR
    assert ERROR_MARKER in span.status.description
    (exception,) = [event for event in span.events if event.name == "exception"]
    assert exception.attributes["exception.type"] == "ValueError"
    assert ERROR_MARKER in exception.attributes["exception.message"]
    assert (MARKERS["tool input"] in _dump([span])) is (not capture_off)
