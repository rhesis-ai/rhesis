"""A conversation's turns are stored in one go, each turn's files and first-turn link still
landing on that turn's own span."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rhesis.backend.app.services.invokers.tracing import (
    DeferredConversationLink,
    DeferredTraceData,
    persist_deferred_traces,
)

_ENRICH = (
    "rhesis.backend.app.services.telemetry.enrichment.EnrichmentService.create_and_enrich_spans"
)
_LINK = "rhesis.backend.app.services.endpoint.service.EndpointService._link_first_turn_trace"
_FILES = "rhesis.backend.app.services.invokers.tracing._store_trace_files"


def _turn(span_id, project="p1", **extra):
    span = SimpleNamespace(span_id=span_id)
    return DeferredTraceData(
        otel_span=span, trace_id="t" * 32, project_id=project, organization_id="org", **extra
    )


def _write(deferred, stored_span_ids):
    def _store(spans, organization_id, project_id, commit=True):
        rows = [
            SimpleNamespace(span_id=span.span_id, id=f"row-{span.span_id}")
            for span in spans
            if span.span_id in stored_span_ids
        ]
        return rows, 0, 0

    with (
        patch(_ENRICH, side_effect=_store) as store,
        patch(_LINK) as link,
        patch(_FILES) as files,
    ):
        persist_deferred_traces(MagicMock(), deferred)
    return store, link, files


def test_every_turn_of_a_project_is_stored_at_once():
    first = _turn(
        "s1", file_data=[{"name": "a"}], first_turn_link={"trace_id": "t", "conversation_id": "c"}
    )
    second = _turn("s2", file_data=[{"name": "b"}])
    other = _turn("s3", project="p2")

    store, link, files = _write([first, second, other], {"s1", "s2", "s3"})

    assert [len(c.kwargs["spans"]) for c in store.call_args_list] == [2, 1]
    assert [(c.kwargs["trace_id"], c.kwargs["files"]) for c in files.call_args_list] == [
        ("row-s1", [{"name": "a"}]),
        ("row-s2", [{"name": "b"}]),
    ]
    link.assert_called_once()
    assert link.call_args.kwargs["conversation_id"] == "c"


def test_a_turn_already_stored_gets_no_files_or_link():
    first = _turn(
        "s1", file_data=[{"name": "a"}], first_turn_link={"trace_id": "t", "conversation_id": "c"}
    )

    _, link, files = _write([first], set())

    files.assert_not_called()
    link.assert_not_called()


def test_an_sdk_link_is_applied_without_storing_spans():
    link_data = DeferredConversationLink(trace_id="t", conversation_id="c", organization_id="org")

    store, link, _ = _write([link_data], set())

    store.assert_not_called()
    link.assert_called_once()
