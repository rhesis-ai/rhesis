"""A conversation's turns are stored together, and each keeps what belongs to it."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from rhesis.backend.app.services.invokers.tracing import (
    DeferredConversationLink,
    DeferredTraceData,
    persist_deferred_traces,
)

TRACING = "rhesis.backend.app.services.invokers.tracing"
ENRICH = "rhesis.backend.app.services.telemetry.enrichment.EnrichmentService"
LINK = "rhesis.backend.app.services.endpoint.service.EndpointService._link_first_turn_trace"


def _turn(n, **fields):
    span = SimpleNamespace(trace_id="trace", span_id=f"span-{n}")
    values = {"otel_span": span, "organization_id": "org", "project_id": "project"}
    return DeferredTraceData(**{"trace_id": "trace", **values, **fields})


def _persist(traces):
    def store(spans, organization_id, project_id):
        rows = [SimpleNamespace(id=f"row of {s.span_id}", **vars(s)) for s in reversed(spans)]
        return rows, None, None

    with (
        patch(ENRICH) as enrich,
        patch(f"{TRACING}._store_trace_files") as files,
        patch(LINK) as link,
    ):
        enrich.return_value.create_and_enrich_spans.side_effect = store
        persist_deferred_traces(MagicMock(), traces)
    return enrich.return_value.create_and_enrich_spans, files, link


def test_turns_are_stored_in_one_go_with_their_own_files_and_link():
    first_link = {"trace_id": "trace", "conversation_id": "talk", "endpoint_id": "endpoint"}
    store, files, link = _persist(
        [_turn(1, first_turn_link=first_link), _turn(2, file_data=["file"]), _turn(3)]
    )

    store.assert_called_once()
    assert [s.span_id for s in store.call_args.kwargs["spans"]] == ["span-1", "span-2", "span-3"]
    files.assert_called_once()
    assert files.call_args.kwargs["trace_id"] == "row of span-2"
    link.assert_called_once()
    assert link.call_args.kwargs["conversation_id"] == "talk"


def test_a_link_alone_stores_no_spans():
    """An SDK endpoint exports its own spans and leaves only the link to write."""
    store, _files, link = _persist(
        [
            DeferredConversationLink(
                trace_id="trace",
                conversation_id="talk",
                organization_id="org",
                project_id="project",
                endpoint_id="endpoint",
            )
        ]
    )
    store.assert_not_called()
    link.assert_called_once()
