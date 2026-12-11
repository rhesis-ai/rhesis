"""Retrieval spans record their documents as a JSON list of texts."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rhesis.telemetry.attributes import AIAttributes, AIEvents

from rhesis.sdk.telemetry.retrieval import (
    document_text,
    documents_json,
    record_documents,
    record_query,
    retrieval_query,
)


def test_document_text_reads_each_framework_shape():
    assert document_text(SimpleNamespace(page_content="LangChain doc")) == "LangChain doc"
    assert document_text(SimpleNamespace(content="Haystack doc")) == "Haystack doc"
    assert document_text({"page_content": "dict doc"}) == "dict doc"
    assert document_text({"text": "text doc"}) == "text doc"
    assert document_text("plain doc") == "plain doc"


def test_document_text_falls_back_to_json_or_str():
    assert document_text({"id": 1}) == '{"id": 1}'
    assert document_text(42) == "42"


def test_documents_json_keeps_whole_documents():
    assert json.loads(documents_json(["one", "two"])) == ["one", "two"]


def test_an_empty_retrieval_records_an_empty_list():
    assert documents_json([]) == "[]"
    assert documents_json(None) == "[]"


def test_the_first_document_that_overflows_is_shortened_and_the_rest_dropped():
    recorded = documents_json(["a" * 10, "b" * 50, "c" * 10], limit=40)

    texts = json.loads(recorded)
    assert len(recorded) <= 40
    assert texts[0] == "a" * 10
    assert texts[1] and set(texts[1]) == {"b"}
    assert len(texts) == 2


def test_escapes_never_push_the_list_past_the_limit():
    recorded = documents_json(['"quoted"\n' * 20], limit=50)

    assert len(recorded) <= 50
    assert isinstance(json.loads(recorded), list)


def test_a_document_too_long_for_any_room_is_dropped():
    recorded = documents_json(["first", "x" * 100], limit=len('["first"]') + 1)

    assert json.loads(recorded) == ["first"]


def test_record_documents_adds_the_results_event():
    span = MagicMock()

    record_documents(span, [SimpleNamespace(page_content="doc")])

    span.add_event.assert_called_once_with(
        AIEvents.RETRIEVAL_RESULTS, {AIAttributes.COMPLETION_CONTENT: '["doc"]'}
    )


@pytest.fixture
def tracer():
    from rhesis.sdk.telemetry.tracer import Tracer

    with patch("rhesis.sdk.telemetry.tracer.get_tracer_provider"):
        return Tracer(api_key="key", project_id="project", environment="test", base_url="http://x")


def test_observe_retrieval_records_what_the_function_returned(tracer):
    span = MagicMock()
    span.attributes = {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_RETRIEVAL}

    tracer._capture_function_result(span, ["doc one", "doc two"])

    span.add_event.assert_called_once_with(
        AIEvents.RETRIEVAL_RESULTS, {AIAttributes.COMPLETION_CONTENT: '["doc one", "doc two"]'}
    )


@pytest.mark.parametrize(
    ("result", "recorded"),
    [
        (None, "[]"),
        ({"documents": ["doc one"]}, '["doc one"]'),
        ("one doc", '["one doc"]'),
    ],
)
def test_observe_retrieval_reads_documents_from_other_shapes(tracer, result, recorded):
    """Nothing found is an empty retrieval, not a document called "None"."""
    span = MagicMock()
    span.attributes = {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_RETRIEVAL}

    tracer._capture_function_result(span, result)

    span.add_event.assert_called_once_with(
        AIEvents.RETRIEVAL_RESULTS, {AIAttributes.COMPLETION_CONTENT: recorded}
    )


def test_other_spans_record_no_documents(tracer):
    span = MagicMock()
    span.attributes = {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_LLM_INVOKE}

    tracer._capture_function_result(span, ["doc"])

    span.add_event.assert_not_called()


def test_retrieval_query_reads_the_argument_named_like_a_query():
    def search(self, top_k: int, query: str):
        pass

    assert retrieval_query(search, (object(), 5), {"query": "refund policy"}) == "refund policy"


def test_retrieval_query_falls_back_to_the_first_argument():
    def search(terms, k=3):
        pass

    assert retrieval_query(search, ("refund policy",), {}) == "refund policy"
    assert retrieval_query(search, (["a", "b"],), {}) == '["a", "b"]'


def test_observe_retrieval_records_the_query(tracer):
    def search_docs(query: str) -> list:
        return []

    span = MagicMock()
    tracer._setup_span_attributes(
        span,
        "search_docs",
        ("refund policy",),
        {},
        {AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_RETRIEVAL},
        func=search_docs,
    )

    span.add_event.assert_called_once_with(
        AIEvents.RETRIEVAL_QUERY, {AIAttributes.PROMPT_CONTENT: "refund policy"}
    )


def test_a_recorded_query_is_the_retrieval_spans_input():
    from rhesis.sdk.entities.trace import Span

    span = Span.model_validate(
        {
            "span_id": "0" * 16,
            "span_name": "ai.retrieval",
            "events": [
                {
                    "name": AIEvents.RETRIEVAL_QUERY,
                    "attributes": {AIAttributes.PROMPT_CONTENT: "refund policy"},
                }
            ],
        }
    )

    assert span.input == "refund policy"


@pytest.mark.parametrize("value", ["1", "true", "YES", "on"])
def test_no_query_or_documents_are_recorded_with_content_capture_off(monkeypatch, value):
    monkeypatch.setenv("RHESIS_DISABLE_CONTENT_CAPTURE", value)
    span = MagicMock()

    record_query(span, "what is the refund window?")
    record_documents(span, ["thirty days"])

    span.add_event.assert_not_called()


@pytest.mark.parametrize("value", [None, "", "0", "false"])
def test_query_and_documents_are_recorded_unless_the_variable_is_truthy(monkeypatch, value):
    if value is None:
        monkeypatch.delenv("RHESIS_DISABLE_CONTENT_CAPTURE", raising=False)
    else:
        monkeypatch.setenv("RHESIS_DISABLE_CONTENT_CAPTURE", value)
    span = MagicMock()

    record_query(span, "what is the refund window?")
    record_documents(span, ["thirty days"])

    assert [call.args[0] for call in span.add_event.call_args_list] == [
        AIEvents.RETRIEVAL_QUERY,
        AIEvents.RETRIEVAL_RESULTS,
    ]
