"""Trace creation for REST/WebSocket endpoint invocations."""

import base64
import json
import logging
import secrets
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.constants import TestExecutionContext as TestContextConstants
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.schemas.test_execution import TestExecutionContext
from rhesis.backend.app.services.invokers.conversation.tracker import CONVERSATION_FIELD_NAMES
from rhesis.sdk.telemetry.reported_spans import reported_attributes, reported_spans
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import ConversationContext as ConversationConstants
from rhesis.telemetry.schemas import OTELSpan, SpanKind, StatusCode

logger = logging.getLogger(__name__)


@dataclass
class DeferredTraceData:
    """In-memory trace data collected during deferred mode, written later."""

    otel_span: OTELSpan
    trace_id: str
    project_id: str
    organization_id: str
    conversation_id: Optional[str] = None
    file_data: Optional[List[Dict[str, Any]]] = None
    first_turn_link: Optional[Dict[str, str]] = field(default=None)
    # Children of otel_span, from the tool calls and context the response reported.
    reported_spans: List[OTELSpan] = field(default_factory=list)

    @property
    def spans(self) -> List[OTELSpan]:
        """The invocation span first, then its reported children: the order they are written."""
        return [self.otel_span, *self.reported_spans]


@dataclass
class DeferredConversationLink:
    """First-turn conversation link for an SDK endpoint, applied once a session exists.

    The SDK ships its own spans, so there is no DeferredTraceData to carry the link.
    """

    trace_id: str
    conversation_id: str
    organization_id: str
    project_id: Optional[str] = None
    endpoint_id: Optional[str] = None


def pop_deferred_trace(result: Any) -> Any:
    """Take the in-memory trace off an invoker result before it is serialized.

    A successful invocation carries it under ``_deferred_trace``; an
    ``ErrorResponse`` carries it as the extra field ``deferred_trace``.
    """
    if isinstance(result, dict):
        return result.pop("_deferred_trace", None)
    extra = getattr(result, "__pydantic_extra__", None)
    if isinstance(extra, dict):
        return extra.pop("deferred_trace", None)
    return None


def persist_deferred_trace(
    db: Session, trace_data: DeferredTraceData | DeferredConversationLink
) -> None:
    """Write deferred trace data to DB using a live session."""
    persist_deferred_traces(db, [trace_data])


def persist_deferred_traces(
    db: Session,
    deferred: Iterable[DeferredTraceData | DeferredConversationLink],
    commit: bool = True,
) -> None:
    """Write a conversation's deferred traces: every turn's spans in one store per project,
    then each turn's files on its own invocation span, then the first-turn links. ``commit``
    False leaves the spans to the caller's transaction."""
    from rhesis.backend.app.services.endpoint.service import EndpointService
    from rhesis.backend.app.services.telemetry.enrichment import EnrichmentService

    turns: Dict[tuple, List[DeferredTraceData]] = {}
    for item in deferred:
        if isinstance(item, DeferredConversationLink):
            EndpointService._link_first_turn_trace(
                db=db,
                trace_id=item.trace_id,
                conversation_id=item.conversation_id,
                organization_id=item.organization_id,
                project_id=item.project_id,
                endpoint_id=item.endpoint_id,
            )
        else:
            turns.setdefault((item.organization_id, item.project_id), []).append(item)

    for (organization_id, project_id), group in turns.items():
        stored, _, _ = EnrichmentService(db).create_and_enrich_spans(
            spans=[span for turn in group for span in turn.spans],
            organization_id=organization_id,
            project_id=project_id,
            commit=commit,
        )
        row_ids = {row.span_id: row.id for row in stored}
        for turn in group:
            row_id = row_ids.get(turn.otel_span.span_id)
            if row_id is None:
                continue
            if turn.file_data:
                _store_trace_files(
                    db=db,
                    trace_id=row_id,
                    files=turn.file_data,
                    organization_id=organization_id,
                    commit=commit,
                )
            if turn.first_turn_link:
                EndpointService._link_first_turn_trace(
                    db=db,
                    trace_id=turn.first_turn_link["trace_id"],
                    conversation_id=turn.first_turn_link["conversation_id"],
                    organization_id=organization_id,
                    project_id=project_id,
                    endpoint_id=turn.first_turn_link.get("endpoint_id"),
                )


class EndpointAttributes:
    """
    Semantic attributes for endpoint invocations.

    Following OpenTelemetry semantic conventions with custom endpoint namespace.
    """

    # Endpoint metadata
    ENDPOINT_ID = ENDPOINT_ID_SPAN_ATTRIBUTE
    ENDPOINT_NAME = "endpoint.name"
    ENDPOINT_TYPE = "endpoint.type"
    ENDPOINT_URL = "endpoint.url"
    ENDPOINT_METHOD = "endpoint.method"  # For REST
    # Version of the client's system behind this endpoint. Recorded per invocation because a
    # trace can outlive the endpoint's configuration, and standalone invocations have no test
    # run to carry the snapshot.
    VERSION_INFO = "endpoint.version_info"

    # Request/response
    REQUEST_SIZE = "endpoint.request.size"
    RESPONSE_SIZE = "endpoint.response.size"
    RESPONSE_STATUS = "endpoint.response.status"
    RESPONSE_HAS_OUTPUT = "endpoint.response.has_output"
    RESPONSE_OUTPUT_PREVIEW = "endpoint.response.output_preview"
    # The mapped response metadata, as JSON text; read back as ``Trace.metadata``. Each key is
    # also its own attribute (``rhesis.reported.metadata.<key>``), see reported_attributes.
    RESPONSE_METADATA = "endpoint.response.metadata"

    # Test context - use constants from TestContextConstants.SpanAttributes
    TEST_RUN_ID = TestContextConstants.SpanAttributes.TEST_RUN_ID
    TEST_RESULT_ID = TestContextConstants.SpanAttributes.TEST_RESULT_ID
    TEST_ID = TestContextConstants.SpanAttributes.TEST_ID

    # Conversation I/O - use constants from ConversationConstants.SpanAttributes
    CONVERSATION_INPUT = ConversationConstants.SpanAttributes.CONVERSATION_INPUT
    CONVERSATION_OUTPUT = ConversationConstants.SpanAttributes.CONVERSATION_OUTPUT


# Response fields with their own place in the trace: everything else the mapping exposes
# becomes a ``rhesis.reported.<name>`` attribute on the invocation span.
_PLACED_RESPONSE_FIELDS = frozenset(
    {
        "output",
        "context",
        "tool_calls",
        "metadata",
        "usage",
        "version_info",
        "status",
        "error",
        "message",
        *CONVERSATION_FIELD_NAMES,
    }
)


def _other_mapped_fields(endpoint: Endpoint) -> List[str]:
    mapping = getattr(endpoint, "response_mapping", None)
    if not isinstance(mapping, dict):
        return []
    return [name for name in mapping if name not in _PLACED_RESPONSE_FIELDS]


def _request_size(result: Optional[Dict[str, Any]], input_data: Optional[Dict]) -> Optional[int]:
    """Characters in the request body sent, or in the mapped input when the invoker didn't
    record the body (WebSocket, errors)."""
    request = result.get("raw_request") if isinstance(result, dict) else None
    body = request.get("body") if isinstance(request, dict) else None
    if body is None and input_data:
        body = {key: value for key, value in input_data.items() if key != "files"}
    if body in (None, "", {}):
        return None
    return len(body if isinstance(body, str) else json.dumps(body, default=str))


def _response_attributes(result: Dict[str, Any], endpoint: Endpoint) -> Dict[str, Any]:
    """Attributes the invocation span takes from the mapped response."""
    attributes: Dict[str, Any] = {
        EndpointAttributes.RESPONSE_STATUS: result.get("status", "unknown"),
        EndpointAttributes.RESPONSE_HAS_OUTPUT: result.get("output") is not None,
    }

    # Validated before it reaches the span: unlike the configured value, this one comes
    # straight from the client's response and is written on every single invocation, so an
    # unbounded object here would bloat telemetry per call.
    reported_version = _serialize_version_info(result.get("version_info"))
    if reported_version is not None:
        attributes[EndpointAttributes.VERSION_INFO] = reported_version

    metadata = result.get("metadata")
    if isinstance(metadata, dict) and metadata:
        metadata_str = json.dumps(metadata, default=str)
        # Skipped rather than cut: truncated JSON reads back as nothing. The keys are also
        # recorded one by one below, each cut on its own, so a long map still leaves them.
        if len(metadata_str) <= ConversationConstants.MAX_IO_LENGTH:
            attributes[EndpointAttributes.RESPONSE_METADATA] = metadata_str
    attributes.update(reported_attributes(result, _other_mapped_fields(endpoint)))

    output = result.get("output")
    if output:
        output_str = json.dumps(output) if isinstance(output, (dict, list)) else str(output)
        attributes[EndpointAttributes.RESPONSE_OUTPUT_PREVIEW] = output_str[:1000]
        attributes[EndpointAttributes.RESPONSE_SIZE] = len(output_str)
    return attributes


def turn_attributes(index: Optional[int], source: Optional[str]) -> Dict[str, Any]:
    """The stamps a turn's root span carries: its place in the test and who wrote it."""
    if index is None or source is None:
        return {}
    return {
        TestContextConstants.SpanAttributes.TURN_INDEX: index,
        TestContextConstants.SpanAttributes.TURN_SOURCE: source,
    }


def generate_trace_id() -> str:
    """Generate OTEL trace ID (32 hex chars)."""
    return secrets.token_hex(16)


def generate_span_id() -> str:
    """Generate OTEL span ID (16 hex chars)."""
    return secrets.token_hex(8)


def _serialize_version_info(value: Any) -> Optional[str]:
    """Serialize a version_info object for a span attribute, or None if unusable.

    Applies the same bounds as the API so a value that is too large, too deeply nested or
    not an object never reaches telemetry. Compact separators keep the attribute small.
    """
    from rhesis.backend.app.schemas.validators import validate_version_info

    if not isinstance(value, dict) or not value:
        return None
    try:
        validate_version_info(value)
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    except ValueError as e:
        logger.warning(f"Skipping version_info on span: {e}")
        return None


def create_endpoint_attributes(
    endpoint: Endpoint, test_execution_context: Optional[Dict[str, str]] = None, **kwargs
) -> Dict[str, Any]:
    """
    Create standard attributes for endpoint invocations.

    Args:
        endpoint: Endpoint model
        test_execution_context: Optional test execution IDs (test_run_id, test_result_id, etc.)
        **kwargs: Additional attributes (e.g., request_size, response_data)

    Returns:
        Dictionary of attributes following semantic conventions
    """
    attrs = {
        AIAttributes.OPERATION_TYPE: AIAttributes.OPERATION_ENDPOINT_INVOKE,
        EndpointAttributes.ENDPOINT_ID: str(endpoint.id),
        EndpointAttributes.ENDPOINT_NAME: endpoint.name,
        EndpointAttributes.ENDPOINT_TYPE: endpoint.connection_type,
        EndpointAttributes.ENDPOINT_URL: endpoint.url,
    }

    # Add test context attributes if available
    if test_execution_context:
        # Validate and ensure proper types
        context = TestExecutionContext(**test_execution_context)
        attrs[EndpointAttributes.TEST_RUN_ID] = str(context.test_run_id)
        attrs[EndpointAttributes.TEST_ID] = str(context.test_id)
        if context.test_result_id:
            attrs[EndpointAttributes.TEST_RESULT_ID] = str(context.test_result_id)
        attrs.update(turn_attributes(context.turn_index, context.turn_source))
        if context.repeat_index:
            attrs[TestContextConstants.SpanAttributes.REPEAT_INDEX] = context.repeat_index

    # Add method for REST endpoints
    if hasattr(endpoint, "method") and endpoint.method:
        attrs[EndpointAttributes.ENDPOINT_METHOD] = endpoint.method

    # The version configured on the endpoint. A version the endpoint reports in its own
    # response overrides this once the result is known; see create_invocation_trace.
    configured_version = _serialize_version_info(getattr(endpoint, "version_info", None))
    if configured_version is not None:
        attrs[EndpointAttributes.VERSION_INFO] = configured_version

    # Add any additional attributes
    attrs.update(kwargs)
    return attrs


def given_turn_trace(
    endpoint: Endpoint,
    organization_id: str,
    test_execution_context: Optional[Dict[str, Any]],
    trace_id: str,
    conversation_id: Optional[str],
    message: str,
    reply: str,
) -> Optional[DeferredTraceData]:
    """A given turn's root span: the written exchange the endpoint is handed, with no children.

    Not an invocation, so it carries no operation type: call counts and latency leave it out.
    """
    if endpoint.project_id is None:
        return None
    attributes = create_endpoint_attributes(endpoint, test_execution_context)
    attributes.pop(AIAttributes.OPERATION_TYPE)
    attributes[EndpointAttributes.CONVERSATION_INPUT] = message[
        : ConversationConstants.MAX_IO_LENGTH
    ]
    attributes[EndpointAttributes.CONVERSATION_OUTPUT] = reply[
        : ConversationConstants.MAX_IO_LENGTH
    ]
    now = datetime.now(timezone.utc)
    span = OTELSpan(
        trace_id=trace_id,
        span_id=generate_span_id(),
        parent_span_id=None,
        project_id=str(endpoint.project_id),
        environment=endpoint.environment or "development",
        conversation_id=conversation_id,
        span_name="function.given_turn",
        span_kind=SpanKind.INTERNAL,
        start_time=now,
        end_time=now,
        status_code=StatusCode.OK,
        attributes=attributes,
        events=[],
        links=[],
        resource={},
    )
    return DeferredTraceData(
        otel_span=span,
        trace_id=trace_id,
        project_id=str(endpoint.project_id),
        organization_id=organization_id,
        conversation_id=conversation_id,
    )


@asynccontextmanager
async def create_invocation_trace(
    db: Optional[Session],
    endpoint: Endpoint,
    organization_id: str,
    test_execution_context: Optional[Dict[str, str]] = None,
    conversation_id: Optional[str] = None,
    input_data: Optional[Dict] = None,
    deferred: bool = False,
    trace_id: Optional[str] = None,
):
    """
    Create a trace span for REST/WebSocket invocations.

    Args:
        db: Database session (can be None when deferred=True)
        endpoint: Endpoint model
        organization_id: Organization ID
        test_execution_context: Optional test execution IDs
        conversation_id: Optional conversation ID for multi-turn traces
        input_data: Optional input data dict for capturing mapped I/O
        deferred: When True, collect trace data in-memory instead of writing to DB.
            The DeferredTraceData is stored in trace_context["_deferred_trace"].
        trace_id: When provided, reuse this trace_id instead of looking up from DB
            (used for in-memory trace tracking across multi-turn conversations).

    Yields:
        Dict that executor can update with result data
    """
    from rhesis.backend.app.crud.telemetry import get_trace_id_for_conversation

    existing_trace_id = trace_id
    if not existing_trace_id and conversation_id and endpoint.project_id and db:
        existing_trace_id = get_trace_id_for_conversation(
            db=db,
            conversation_id=conversation_id,
            project_id=str(endpoint.project_id),
            organization_id=organization_id,
            endpoint_id=endpoint.id,
        )

        if existing_trace_id is None:
            from rhesis.backend.app.services.telemetry.conversation_linking import (
                get_trace_id_from_pending_links,
            )

            existing_trace_id = get_trace_id_from_pending_links(
                conversation_id, organization_id, endpoint.project_id, endpoint.id
            )
            if existing_trace_id:
                logger.debug(f"Found trace_id from pending links cache: {existing_trace_id}")

    final_trace_id = existing_trace_id or generate_trace_id()
    span_id = generate_span_id()
    start_time = datetime.now(timezone.utc)

    attributes = create_endpoint_attributes(endpoint, test_execution_context)

    trace_context: Dict[str, Any] = {
        "result": None,
        "error": None,
    }

    # Nothing below the yield can run without a project to attach the span to, so
    # skip tracing up front. Returning out of the finally instead would cancel the
    # re-raise below and report a failed invocation as a success (B012).
    if endpoint.project_id is None:
        logger.debug(f"Skipping trace creation for endpoint {endpoint.id} - no project_id assigned")
        yield trace_context
        return

    trace_context["traceparent"] = f"00-{final_trace_id}-{span_id}-01"

    try:
        yield trace_context
    except Exception as e:
        trace_context["error"] = e
        raise
    finally:
        end_time = datetime.now(timezone.utc)
        result = trace_context.get("result")
        error = trace_context.get("error")

        if result is not None and isinstance(result, dict):
            result["trace_id"] = final_trace_id

        if result and hasattr(result, "model_dump"):
            result = result.model_dump(exclude_none=True)

        if result and isinstance(result, dict):
            attributes.update(_response_attributes(result, endpoint))

        request_size = _request_size(result if isinstance(result, dict) else None, input_data)
        if request_size is not None:
            attributes[EndpointAttributes.REQUEST_SIZE] = request_size

        if input_data:
            mapped_input = str(input_data.get("input", ""))
            if mapped_input:
                attributes[EndpointAttributes.CONVERSATION_INPUT] = mapped_input[
                    : ConversationConstants.MAX_IO_LENGTH
                ]
        if result and isinstance(result, dict):
            raw_output = result.get("output", "")
            mapped_output = (
                json.dumps(raw_output) if isinstance(raw_output, (dict, list)) else str(raw_output)
            )
            if mapped_output:
                attributes[EndpointAttributes.CONVERSATION_OUTPUT] = mapped_output[
                    : ConversationConstants.MAX_IO_LENGTH
                ]

        otel_span = OTELSpan(
            trace_id=final_trace_id,
            span_id=span_id,
            parent_span_id=None,
            project_id=str(endpoint.project_id),
            environment=endpoint.environment or "development",
            conversation_id=conversation_id,
            span_name=f"function.endpoint_{endpoint.connection_type.lower()}_invoke",
            span_kind=SpanKind.CLIENT,
            start_time=start_time,
            end_time=end_time,
            status_code=StatusCode.ERROR if error else StatusCode.OK,
            status_message=str(error) if error else None,
            attributes=attributes,
            events=[],
            links=[],
            resource={},
        )

        if deferred:
            file_data = input_data.get("files") if input_data else None
            deferred_data = DeferredTraceData(
                otel_span=otel_span,
                trace_id=final_trace_id,
                project_id=str(endpoint.project_id),
                organization_id=organization_id,
                conversation_id=conversation_id,
                file_data=file_data,
                reported_spans=reported_spans(result, otel_span),
            )
            trace_context["_deferred_trace"] = deferred_data
            logger.debug(f"Deferred invocation trace {final_trace_id} (will persist later)")
        else:
            from rhesis.backend.app.services.telemetry.enrichment import EnrichmentService

            enrichment_service = EnrichmentService(db)
            stored_spans, _, _ = enrichment_service.create_and_enrich_spans(
                spans=[otel_span, *reported_spans(result, otel_span)],
                organization_id=organization_id,
                project_id=str(endpoint.project_id),
            )

            if stored_spans:
                logger.debug(f"Created and enriched invocation trace {stored_spans[0].trace_id}")

                files = input_data.get("files") if input_data else None
                if files:
                    _store_trace_files(
                        db=db,
                        trace_id=stored_spans[0].id,
                        files=files,
                        organization_id=organization_id,
                    )


def _store_trace_files(
    db: Session,
    trace_id: UUID,
    files,
    organization_id: str,
    commit: bool = True,
) -> None:
    """Link or create File records for input files attached to a Trace.

    For FileReference entries (test-execution path): the File row already exists
    — only entity_id/entity_type are updated to point at the Trace.  No bytes,
    no storage writes.

    For legacy inline-base64 dicts (playground path): uploads to storage and
    creates the File row (backward compat).
    """
    from rhesis.backend.app import schemas
    from rhesis.backend.app.crud import file as file_crud

    for idx, file_data in enumerate(files):
        if not isinstance(file_data, dict):
            continue

        # FileReference path: link existing row to this Trace
        file_id = file_data.get("id")
        if file_id:
            try:
                import uuid as _uuid

                file_crud.link_file_to_entity(
                    db,
                    file_id=_uuid.UUID(file_id),
                    entity_id=trace_id,
                    entity_type="Trace",
                    commit=commit,
                )
            except Exception as exc:
                logger.warning(f"Failed to link file_id={file_id} to trace {trace_id}: {exc}")
            continue

        # Legacy inline-base64 dict
        content_b64 = file_data.get("data")
        if not content_b64:
            continue

        try:
            content = base64.b64decode(content_b64)
        except Exception:
            logger.warning(f"Failed to decode base64 for trace file {idx}")
            continue

        file_create = schemas.FileCreate(
            filename=file_data.get("filename", f"file_{idx}"),
            content_type=file_data.get("content_type", "application/octet-stream"),
            size_bytes=len(content),
            entity_id=trace_id,
            entity_type="Trace",
            position=idx,
        )
        file_crud.create_file(db, file_create, organization_id=organization_id)

    logger.debug(f"Processed {len(files)} input file(s) for trace_id={trace_id}")
