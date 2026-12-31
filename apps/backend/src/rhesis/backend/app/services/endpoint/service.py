"""Core endpoint service — orchestrates endpoint invocation."""

import json
import logging
import os
import socket
from typing import AbstractSet, Any, Dict, Optional
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app.crud.telemetry import (
    get_first_root_id,
    update_conversation_id_for_trace,
)
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.schemas.endpoint import EndpointTestRequest
from rhesis.backend.app.services.invokers import create_invoker
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.invokers.common.timeouts import CALL_TIMEOUT_ERROR_TYPE
from rhesis.backend.app.services.invokers.context import InvocationContext
from rhesis.backend.app.services.invokers.conversation import (
    ConversationTracker,
    conversation_scope,
    find_conversation_id,
    get_conversation_store,
)

from . import sdk_sync
from .files import (
    endpoint_supports_files,
    enrich_files_with_extraction,
    inject_file_content_into_input,
)
from .off_loop import invoke_endpoint_off_loop as _invoke_endpoint_off_loop
from .testing import test_endpoint as _test_endpoint
from .testing import test_endpoint_mapping as _test_endpoint_mapping

logger = logging.getLogger(__name__)


class EndpointService:
    """Orchestrates endpoint invocation across all connection types.

    The service is intentionally thin: it enriches input data, manages
    stateless conversation history, delegates file handling to ``files.py``,
    and hands off to the appropriate ``BaseEndpointInvoker`` subclass.

    Endpoint testing (transient configs) is handled by ``testing.py``.
    SDK endpoint sync is handled by ``sdk_sync.py``.
    """

    def __init__(self, schema_path: str | None = None):
        if schema_path:
            self.schema_path = schema_path
        else:
            services_dir = os.path.dirname(os.path.dirname(__file__))
            self.schema_path = os.path.join(services_dir, "endpoint_schema.json")

    async def invoke_endpoint(
        self,
        db: Optional[Session],
        endpoint_id: str,
        input_data: Dict[str, Any],
        organization_id: str | None = None,
        user_id: str | None = None,
        test_execution_context: Optional[Dict[str, str]] = None,
        endpoint: Optional[Endpoint] = None,
        deferred_trace: bool = False,
        trace_id: Optional[str] = None,
        project_id: str | None = None,
    ) -> Dict[str, Any]:
        """Invoke an endpoint with the given input data.

        Args:
            db: Database session (can be None when endpoint is pre-fetched and
                deferred_trace=True for DB-free batch mode).
            endpoint_id: ID of the endpoint to invoke.
            input_data: Input data mapped to the endpoint's request template.
            organization_id: Organization ID for security filtering (CRITICAL).
            user_id: User ID for context injection (CRITICAL).
            test_execution_context: Optional dict with test_run_id, test_result_id, test_id.
            endpoint: Optional pre-fetched Endpoint model (skips DB lookup).
            deferred_trace: When True, trace data is collected in-memory and
                returned in the result dict under ``_deferred_trace``.
            trace_id: Optional trace_id to reuse (for in-memory multi-turn tracking).
            project_id: Project ID for explicit filtering (defense-in-depth).

        Returns:
            Dict containing the mapped response from the endpoint.

        Raises:
            HTTPException: If endpoint is not found or invocation fails.
        """
        if endpoint is None:
            endpoint = self._get_endpoint(db, endpoint_id, organization_id, project_id)
        logger.debug(f"Invoking endpoint {endpoint.name} ({endpoint.connection_type})")

        # Without an id, an agent with a memory puts every new conversation in its default one,
        # and one test answers another.
        if (
            not find_conversation_id(input_data)
            and ConversationTracker.takes_our_conversation_id(endpoint)
            and ConversationTracker.sends_conversation_id(endpoint)
        ):
            input_data = {**input_data, "conversation_id": str(uuid4())}

        try:
            # ------------------------------------------------------------------
            # Input enrichment — inject server-side context fields
            # ------------------------------------------------------------------
            # organization_id and user_id are injected by the backend, NOT from
            # user input (SECURITY CRITICAL).
            enriched_input_data = input_data.copy()
            if organization_id:
                enriched_input_data["organization_id"] = organization_id
            if user_id:
                enriched_input_data["user_id"] = user_id
            if test_execution_context:
                for key in ("test_id", "test_run_id", "test_configuration_id"):
                    value = test_execution_context.get(key)
                    if value is not None:
                        enriched_input_data[key] = value

            # ------------------------------------------------------------------
            # File handling
            # ------------------------------------------------------------------
            # Must run BEFORE stateless message building so that Case B text
            # injection into ``input`` is picked up when the messages list is
            # assembled below.
            #
            # A) Endpoint supports {{ files }}:
            #    - FileReference list (test-execution path): materialise bytes
            #      from StorageService only when the endpoint contract needs them
            #      (i.e. {{ files }} in request_mapping with a 'data' field).
            #      extracted_text is already on the row — enrich is skipped.
            #    - Inline base64 dicts (playground path): enrich with extraction
            #      as before.
            # B) Endpoint has no {{ files }}: inject extracted_text into input.
            if enriched_input_data.get("files"):
                supports_files = endpoint_supports_files(endpoint)
                files = enriched_input_data.get("files", [])
                is_file_reference_list = _is_file_reference_list(files)

                if supports_files:
                    if is_file_reference_list:
                        # Materialise bytes from storage on-demand for this invocation
                        enriched_input_data["files"] = await _materialise_file_references(
                            files, db=db, user_id=user_id
                        )
                    else:
                        enriched_input_data["files"] = enrich_files_with_extraction(
                            files, db=db, user_id=user_id
                        )
                    logger.debug(
                        "Endpoint '%s' supports files — forwarding %d file(s)",
                        endpoint.name,
                        len(enriched_input_data["files"]),
                    )
                else:
                    if is_file_reference_list:
                        # Build enriched dicts from FileReference metadata (no storage fetch)
                        enriched_files = _refs_to_enriched_dicts(files)
                    else:
                        enriched_files = enrich_files_with_extraction(
                            enriched_input_data.pop("files"),
                            db=db,
                            user_id=user_id,
                        )
                    enriched_input_data.pop("files", None)
                    # ``enriched_files`` is always a list of dicts at this
                    # point (both branches above produce dicts), so no
                    # polymorphic guards are needed here.
                    enriched_input_data["files_metadata"] = [
                        {
                            "filename": f.get("filename", ""),
                            "content_type": f.get("content_type", ""),
                        }
                        for f in enriched_files
                    ]
                    if "input" in enriched_input_data and isinstance(
                        enriched_input_data["input"], str
                    ):
                        enriched_input_data["input"] = inject_file_content_into_input(
                            enriched_input_data["input"], enriched_files
                        )
                        logger.info(
                            "Endpoint '%s' has no file support — injected %d file(s) into input",
                            endpoint.name,
                            len(enriched_files),
                        )
                    else:
                        logger.warning(
                            "Endpoint '%s' has no file support and no 'input' field — "
                            "file content cannot be injected",
                            endpoint.name,
                        )

            # ------------------------------------------------------------------
            # Stateless conversation management
            # ------------------------------------------------------------------
            # For stateless endpoints (detected via {{ messages }} in
            # request_mapping) the backend manages conversation history
            # server-side.  Callers use ``conversation_id`` exactly like they
            # would for stateful endpoints — the difference is transparent.
            #
            # Two-phase commit: the user message is appended to a *temporary*
            # messages list for the request body, but is only committed to the
            # store after a successful invocation.  This avoids leaving the
            # conversation in an inconsistent state when the endpoint errors.
            is_stateless = ConversationTracker.detect_stateless_mode(endpoint)
            stateless_conversation_id = None
            stateless_user_input = None

            if is_stateless and "messages" not in enriched_input_data:
                store = get_conversation_store()
                scope = conversation_scope(endpoint)
                incoming_cid = enriched_input_data.get("conversation_id")
                # Read input *after* any file injection so file content is
                # included in the user message appended to the messages list.
                stateless_user_input = enriched_input_data.get("input", "")

                if incoming_cid and store.exists(incoming_cid, scope=scope):
                    stateless_conversation_id = incoming_cid
                else:
                    system_prompt = ConversationTracker.extract_system_prompt(endpoint)
                    stateless_conversation_id = store.create(
                        system_prompt=system_prompt, scope=scope
                    )
                    if incoming_cid:
                        logger.warning(
                            f"Conversation {incoming_cid} not found, "
                            f"created new: {stateless_conversation_id}"
                        )

                messages = store.get_messages(stateless_conversation_id, scope=scope)
                if stateless_user_input:
                    messages.append({"role": "user", "content": stateless_user_input})
                enriched_input_data["messages"] = messages

                # Remove conversation_id — it's an internal tracking field and
                # must not leak into the external request body.
                enriched_input_data.pop("conversation_id", None)

                logger.debug(
                    "Stateless conversation %s: %d message(s)",
                    stateless_conversation_id,
                    len(messages),
                )

            # ------------------------------------------------------------------
            # Prompt preprocessing
            # ------------------------------------------------------------------
            if "input" in enriched_input_data and isinstance(enriched_input_data["input"], str):
                from rhesis.backend.app.services.prompt_preprocessor import prompt_preprocessor

                enriched_input_data["input"] = prompt_preprocessor.process(
                    enriched_input_data["input"],
                    endpoint=endpoint,
                )

            # ------------------------------------------------------------------
            # Invocation
            # ------------------------------------------------------------------
            trace_conversation_id = stateless_conversation_id or find_conversation_id(input_data)

            context = InvocationContext(
                db=db,
                endpoint=endpoint,
                input_data=enriched_input_data,
                test_execution_context=test_execution_context,
                trace_id=trace_id,
            )
            invoker = create_invoker(context)

            if not invoker.automatic_tracing:
                if endpoint.disable_tracing:
                    result = await invoker.invoke()
                else:
                    from rhesis.backend.app.services.invokers.tracing import create_invocation_trace

                    async with create_invocation_trace(
                        db,
                        endpoint,
                        organization_id,
                        test_execution_context,
                        conversation_id=trace_conversation_id,
                        input_data=enriched_input_data,
                        deferred=deferred_trace,
                        trace_id=trace_id,
                    ) as trace_ctx:
                        context.traceparent = trace_ctx.get("traceparent")
                        result = await invoker.invoke()
                        trace_ctx["result"] = result

                    if deferred_trace:
                        deferred_data = trace_ctx.get("_deferred_trace")
                        if deferred_data and isinstance(result, dict):
                            result["_deferred_trace"] = deferred_data
                        elif deferred_data is not None and isinstance(result, ErrorResponse):
                            # A failed invocation is the one you most want a trace for.
                            # ErrorResponse allows extra fields; the batch caller pops this
                            # off before the result is stored. Without it, every errored
                            # batch test lost its trace, because the dict branch above
                            # silently skipped anything that wasn't a dict.
                            result.deferred_trace = deferred_data
            else:
                result = await invoker.invoke()

            # ------------------------------------------------------------------
            # Post-invocation: commit stateless conversation on success
            # ------------------------------------------------------------------
            if is_stateless and stateless_conversation_id and result:
                result_dict = result if isinstance(result, dict) else None
                if result_dict is not None:
                    store = get_conversation_store()
                    scope = conversation_scope(endpoint)
                    if stateless_user_input:
                        store.add_user_message(
                            stateless_conversation_id, stateless_user_input, scope=scope
                        )
                    output = result_dict.get("output", "")
                    if output:
                        output_text = (
                            json.dumps(output) if isinstance(output, (dict, list)) else str(output)
                        )
                        store.add_assistant_message(
                            stateless_conversation_id,
                            output_text,
                            tool_calls=result_dict.get("tool_calls"),
                            scope=scope,
                        )
                    result_dict["conversation_id"] = stateless_conversation_id

            # ------------------------------------------------------------------
            # Guarantee conversation_id in every dict response
            # ------------------------------------------------------------------
            if not is_stateless and isinstance(result, dict) and not find_conversation_id(result):
                incoming_conversation_id = input_data.get("conversation_id")
                if incoming_conversation_id:
                    result["conversation_id"] = incoming_conversation_id

            # ------------------------------------------------------------------
            # First-turn trace linking
            # ------------------------------------------------------------------
            if not trace_conversation_id and isinstance(result, dict) and result.get("trace_id"):
                response_conversation_id = find_conversation_id(result)
                endpoint_project_id = str(endpoint.project_id) if endpoint.project_id else None
                if response_conversation_id:
                    if deferred_trace:
                        deferred_data = result.get("_deferred_trace")
                        if deferred_data:
                            deferred_data.first_turn_link = {
                                "trace_id": result["trace_id"],
                                "conversation_id": response_conversation_id,
                                "endpoint_id": str(endpoint.id),
                            }
                        elif invoker.automatic_tracing:
                            from rhesis.backend.app.services.invokers.tracing import (
                                DeferredConversationLink,
                            )

                            result["_deferred_trace"] = DeferredConversationLink(
                                trace_id=result["trace_id"],
                                conversation_id=response_conversation_id,
                                organization_id=organization_id,
                                project_id=endpoint_project_id,
                                endpoint_id=str(endpoint.id),
                            )
                    elif db:
                        self._link_first_turn_trace(
                            db=db,
                            trace_id=result["trace_id"],
                            conversation_id=response_conversation_id,
                            organization_id=organization_id,
                            project_id=endpoint_project_id,
                            endpoint_id=str(endpoint.id),
                        )

            logger.debug(f"Endpoint invocation completed: {endpoint.name}")
            return result

        # Nothing is logged here: every caller records the failure once -- the
        # router through `internal_error` or the global handler, the batch runner
        # with its own traceback -- and error_type says whose fault it was.
        except EndpointInvocationError:
            raise
        except HTTPException:
            # An invoker's configuration error ("Unsupported HTTP method: PATCH")
            # is the caller's to fix and already carries the right status; the
            # broad handler below would relabel it as ours and make it a 500.
            raise
        except ValueError as e:
            raise EndpointInvocationError(
                str(e), transient=False, status_code=400, error_type="validation_error"
            ) from e
        except TimeoutError as e:
            # Not transient: the call may have reached the endpoint, which may not be idempotent.
            raise EndpointInvocationError(
                str(e) or "Endpoint call timed out",
                transient=False,
                status_code=504,
                error_type=CALL_TIMEOUT_ERROR_TYPE,
            ) from e
        except (ConnectionError, socket.gaierror) as e:
            # Not OSError as a whole: FileNotFoundError and PermissionError from
            # the storage and file-extraction code above are also OSErrors, and a
            # network_error detail is passed through to the client unmasked --
            # which would answer a storage failure with one of our server paths.
            raise EndpointInvocationError(
                str(e), transient=True, status_code=502, error_type="network_error"
            ) from e
        except Exception as e:
            raise EndpointInvocationError(
                str(e), transient=False, status_code=500, error_type="internal_error"
            ) from e

    @staticmethod
    def _link_first_turn_trace(
        db: Session,
        trace_id: str,
        conversation_id: str,
        organization_id: str,
        project_id: str | None,
        endpoint_id: str | None = None,
    ) -> None:
        """Retroactively set conversation_id on a first-turn trace.

        For stateful endpoints the first turn has no conversation_id at
        invocation time — the endpoint generates it in its response.  This
        stamps the discovered ID onto the already-stored trace spans so future
        turns can find and reuse the same trace_id.

        Until the trace's root span is stored (SDK spans arrive in batches, and
        the root ends last), the mapping is also parked: the next turn finds the
        trace through it, and it is applied when the root arrives.
        """
        updated_count = update_conversation_id_for_trace(
            db=db,
            trace_id=trace_id,
            conversation_id=conversation_id,
            organization_id=organization_id,
        )
        if updated_count == 0 or get_first_root_id(db, trace_id) is None:
            from rhesis.backend.app.services.telemetry.conversation_linking import (
                register_pending_conversation_link,
            )

            register_pending_conversation_link(
                trace_id=trace_id,
                conversation_id=conversation_id,
                organization_id=organization_id,
                project_id=project_id,
                endpoint_id=endpoint_id,
            )

    def _get_endpoint(
        self,
        db: Session,
        endpoint_id: str,
        organization_id: str | None = None,
        project_id: str | None = None,
    ) -> Endpoint:
        """Fetch an endpoint by ID, applying organization and project security filtering."""
        from rhesis.backend.app.crud import endpoint as endpoint_crud
        from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

        try:
            endpoint = endpoint_crud.get_endpoint(
                db, endpoint_id, organization_id, None, project_id=project_id
            )
        except ItemDeletedException:
            raise HTTPException(status_code=410, detail="Endpoint has been deleted")
        if not endpoint:
            raise HTTPException(status_code=404, detail="Endpoint not found or not accessible")
        return endpoint

    def get_schema(self) -> Dict[str, Any]:
        """Return the endpoint schema definition from disk."""
        with open(self.schema_path, "r") as f:
            return json.load(f)

    async def test_endpoint(
        self,
        test_config: EndpointTestRequest,
        organization_id: str | None = None,
        user_id: str | None = None,
    ) -> Dict[str, Any]:
        """Test a transient endpoint configuration without persisting it.

        Takes no session: see the module docstring of ``testing.py``.
        Delegates to ``testing.test_endpoint``.
        """
        return await _test_endpoint(
            test_config=test_config,
            organization_id=organization_id,
            user_id=user_id,
        )

    async def test_endpoint_mapping(
        self,
        draft_endpoint: Endpoint,
        input_data: Dict[str, Any],
        organization_id: str | None = None,
        user_id: str | None = None,
    ) -> Dict[str, Any]:
        """Test draft mappings against a stored endpoint using its stored credentials.

        ``draft_endpoint`` is built by ``testing.build_mapping_test_endpoint``,
        which the caller runs off the event loop because it reads the stored
        endpoint's columns.
        """
        return await _test_endpoint_mapping(
            draft_endpoint=draft_endpoint,
            input_data=input_data,
            organization_id=organization_id,
            user_id=user_id,
        )

    async def invoke_endpoint_off_loop(
        self,
        db: Session,
        endpoint_id: str,
        input_data: Dict[str, Any],
        organization_id: str | None = None,
        user_id: str | None = None,
        project_id: str | None = None,
    ) -> Any:
        """``invoke_endpoint`` for an ``async def`` caller holding a live session.

        Same result, with every database segment in a worker thread.
        Delegates to ``off_loop.invoke_endpoint_off_loop``.
        """
        return await _invoke_endpoint_off_loop(
            self,
            db,
            endpoint_id,
            input_data,
            organization_id=organization_id,
            user_id=user_id,
            project_id=project_id,
        )

    async def sync_sdk_endpoints(
        self,
        db: Session,
        project_id: str,
        environment: str,
        functions_data: list,
        organization_id: str,
        user_id: str,
        still_served: AbstractSet[str] = frozenset(),
    ) -> Dict[str, Any]:
        """Sync SDK endpoints — delegates to ``sdk_sync``."""
        return await sdk_sync.sync_sdk_endpoints(
            db=db,
            project_id=project_id,
            environment=environment,
            functions_data=functions_data,
            organization_id=organization_id,
            user_id=user_id,
            still_served=still_served,
        )


# ---------------------------------------------------------------------------
# File-handling helpers
# ---------------------------------------------------------------------------


def _is_file_reference_list(files) -> bool:
    """Return True when every entry in ``files`` is a FileReference instance.

    Heterogeneous lists (mix of FileReference and dict) are unsupported and
    treated as the dict branch with a loud warning so they cannot silently
    drop the FileReference entries through ``isinstance(f, dict)`` checks
    in :func:`enrich_files_with_extraction`.
    """
    if not files:
        return False
    try:
        from rhesis.sdk.connector.types import FileReference
    except ImportError:
        return False

    ref_count = sum(1 for f in files if isinstance(f, FileReference))
    if ref_count == 0:
        return False
    if ref_count == len(files):
        return True
    logger.warning(
        "Heterogeneous file list received: %d FileReference + %d non-reference "
        "entries — treating the whole list as legacy dicts. FileReference "
        "entries that lack inline 'data' may not be delivered. Caller should "
        "normalise to a single shape upstream.",
        ref_count,
        len(files) - ref_count,
    )
    return False


def _ref_to_enriched_dict(ref, data: Optional[str] = None) -> Dict[str, Any]:
    """Build the legacy enriched-dict shape from a FileReference.

    The dict shape is the lingua franca for downstream code (text injection,
    metadata extraction, vision-fallback enrichment).  When ``data`` is
    provided it is added as base64-encoded bytes; otherwise the dict
    carries metadata only.
    """
    out: Dict[str, Any] = {
        "filename": ref.filename,
        "content_type": ref.content_type,
        "extracted_text": ref.extracted_text or "",
    }
    if data is not None:
        out["data"] = data
    return out


def _refs_to_enriched_dicts(file_refs) -> list:
    """Convert List[FileReference] to the legacy enriched-dict shape (no bytes)."""
    return [_ref_to_enriched_dict(ref) for ref in file_refs]


async def _materialise_file_references(file_refs, db=None, user_id=None) -> list:
    """Fetch bytes from storage for each FileReference and return enriched dicts.

    This is the on-demand materialisation path: bytes are fetched only when the
    endpoint contract requires them (``{{ files }}`` in request_mapping with data).
    The dicts are not retained past the current invocation.

    Failures (missing ``storage_path`` or transient storage errors) fall
    back to the metadata-only dict so the request still goes out with
    file metadata visible to the endpoint.
    """
    import base64

    from rhesis.backend.app.services.storage_service import StorageService

    storage = StorageService()
    result: list = []
    for ref in file_refs:
        if not ref.storage_path:
            result.append(_ref_to_enriched_dict(ref))
            continue

        try:
            chunks = []
            stream = await storage.get_object_stream(ref.storage_path)
            async for chunk in stream:
                chunks.append(chunk)
            raw = b"".join(chunks)
            result.append(_ref_to_enriched_dict(ref, data=base64.b64encode(raw).decode("ascii")))
        except Exception as exc:
            logger.warning(
                "Failed to materialise FileReference %s from storage: %s",
                ref.id,
                exc,
            )
            result.append(_ref_to_enriched_dict(ref))
    return result
