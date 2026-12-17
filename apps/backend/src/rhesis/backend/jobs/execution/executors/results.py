"""Result processing and storage utilities."""

import base64
import hashlib
import json
import logging
import uuid as _uuid
from datetime import datetime
from typing import Any, Dict, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app import schemas
from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.crud import file as file_crud
from rhesis.backend.app.crud import test_result as test_result_crud
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.crud.test_run import add_left_out_metrics, test_has_planned_metrics
from rhesis.backend.app.models.test import Test
from rhesis.backend.app.outcomes import (
    classify_metrics,
    outcome_of,
    outcome_to_test_result_status_name,
)
from rhesis.backend.app.services.metric_results import (
    store_test_result_rows,
    subject_entries,
    test_result_subject,
)
from rhesis.backend.app.services.test_result_status import test_result_status_id
from rhesis.backend.app.services.test_spec import SpecError, spec_of
from rhesis.backend.app.utils.response_extractor import (
    has_endpoint_failure_in_result,
    is_unfinished_conversation,
)
from rhesis.backend.metrics.applicability import NOT_JUDGED

logger = logging.getLogger(__name__)


def result_spec_of(test: Any) -> Optional[Dict[str, Any]]:
    """The test as it runs, stored on its result; None for a test breaking a spec rule (a few
    carried over from before the rules, such as a simulation without a goal)."""
    try:
        return spec_of(test).model_dump(mode="json", exclude_none=True)
    except SpecError as error:
        logger.warning(f"Test {test.id} doesn't read as a test spec; stored none: {error}")
        return None


# Arguments larger than this are extracted out of test_output JSONB and stored
# as files. Sized to keep typical tool-call payloads inline while preventing
# multi-MB image attachments from blowing up JSONB rows. A single oversize
# argument turned an entire test set page into a 4+ minute load.
_TOOL_CALL_ARGUMENTS_MAX_INLINE_BYTES = 32 * 1024


def serialize_for_json(obj: Any) -> Any:
    """
    Recursively convert to JSON-serializable format.

    Handles datetime objects by converting them to ISO format strings.
    Recursively processes dicts, lists, and other nested structures.

    Args:
        obj: Object to serialize

    Returns:
        JSON-serializable version of the object

    Example:
        >>> data = {"timestamp": datetime.now(), "nested": {"date": datetime.now()}}
        >>> serialized = serialize_for_json(data)
        >>> # All datetime objects are now ISO strings
    """
    if isinstance(obj, datetime):
        return obj.isoformat()
    elif isinstance(obj, dict):
        return {key: serialize_for_json(value) for key, value in obj.items()}
    elif isinstance(obj, (list, tuple)):
        return [serialize_for_json(item) for item in obj]
    elif hasattr(obj, "__dict__"):
        # Handle Pydantic models and other objects with __dict__
        return serialize_for_json(obj.__dict__)
    else:
        return obj


def check_existing_result(
    db: Session,
    test_run_id: str,
    test_id: str,
    organization_id: str | None = None,
    user_id: str | None = None,
    repeat_index: int = 0,
) -> Optional[Dict[str, Any]]:
    """The stored result of this test and repeat in this run, if it already has one."""
    filter_str = (
        f"test_run_id eq {test_run_id} and test_id eq {test_id} and "
        f"repeat_index eq {int(repeat_index)}"
    )
    existing_results = test_result_crud.get_test_results(
        db, limit=1, filter=filter_str, organization_id=organization_id, user_id=user_id
    )

    if not existing_results:
        return None

    existing_result = existing_results[0]
    return {
        "test_id": test_id,
        "metrics": subject_entries(db, SubjectKey.for_test_result(existing_result.id)),
    }


def _dedupe_target_interaction(processed_result: Dict) -> int:
    """Collapse ``target_interaction`` into a marker when it equals
    ``executions[-1]``.

    Multi-turn test runs emit a history where each turn carries both an
    ``executions`` list and a ``target_interaction`` object that is, in
    practice, a deep copy of the final execution. Storing both doubles
    every turn's payload (~330 KB per turn in chatbot tests with image
    attachments). Replace the duplicate with a one-key reference so the
    field is still present but cheap.

    Returns the number of entries that were collapsed.
    """
    history = processed_result.get("history") if isinstance(processed_result, dict) else None
    if not isinstance(history, list):
        return 0

    collapsed = 0
    for entry in history:
        if not isinstance(entry, dict):
            continue
        executions = entry.get("executions")
        target = entry.get("target_interaction")
        if (
            isinstance(executions, list)
            and executions
            and isinstance(target, dict)
            and not target.get("__same_as_last_execution__")
            and executions[-1] == target
        ):
            entry["target_interaction"] = {"__same_as_last_execution__": True}
            collapsed += 1
    return collapsed


def _extract_oversize_tool_call_arguments(processed_result: Dict, file_position_start: int) -> int:
    """Move oversize ``tool_calls[*].function.arguments`` payloads out of the
    JSONB into ``processed_result['output_files']`` so they get stored via
    object storage rather than inflating the test_output row.

    The inline ``arguments`` field is replaced with a JSON-envelope string
    (so callers that treat it as a string keep working). The envelope
    carries the filename, byte length, sha256, and a short preview.

    Returns the number of payloads extracted.
    """
    if not isinstance(processed_result, dict):
        return 0

    output_files = processed_result.setdefault("output_files", [])
    if not isinstance(output_files, list):
        return 0

    extracted = 0
    next_position = file_position_start
    # When two tool_call argument blobs hash to the same value within a
    # single test_result, point both inline markers at the same File row
    # rather than creating two storage objects for identical content. This
    # is especially common for multi-turn tests that re-pass the same
    # attachment on every turn.
    sha_to_file_id: Dict[str, str] = {}

    def _walk(node: Any) -> None:
        nonlocal extracted, next_position
        if isinstance(node, dict):
            args = node.get("arguments")
            if isinstance(args, str) and len(args) > _TOOL_CALL_ARGUMENTS_MAX_INLINE_BYTES:
                # Looks like a tool_call.function payload — extract it.
                raw = args.encode("utf-8")
                sha = hashlib.sha256(raw).hexdigest()
                tool_name = node.get("name") if isinstance(node.get("name"), str) else None
                base = tool_name.replace("/", "_") if tool_name else "tool_call_arguments"
                filename = f"{base}_{sha[:12]}.json"
                if sha in sha_to_file_id:
                    file_id = sha_to_file_id[sha]
                else:
                    file_id = str(_uuid.uuid4())
                    sha_to_file_id[sha] = file_id
                    output_files.append(
                        {
                            "file_id": file_id,
                            "data": base64.b64encode(raw).decode("ascii"),
                            "filename": filename,
                            "content_type": "application/json",
                            "position": next_position,
                        }
                    )
                    next_position += 1
                node["arguments"] = json.dumps(
                    {
                        "__file_attached__": True,
                        "file_id": file_id,
                        "filename": filename,
                        "byte_length": len(raw),
                        "sha256": sha,
                        "preview": args[:200],
                    }
                )
                extracted += 1
            for v in node.values():
                if isinstance(v, (dict, list)):
                    _walk(v)
        elif isinstance(node, list):
            for v in node:
                if isinstance(v, (dict, list)):
                    _walk(v)

    _walk(processed_result)
    if not output_files:
        # Don't leave an empty key around — let the existing pop() return None.
        processed_result.pop("output_files", None)
    return extracted


def _no_metrics_applied(
    db: Session,
    test_run_id: str,
    test_id: str,
    metrics_results: Dict,
    processed_result: Dict,
    planned: Optional[Dict[str, Optional[bool]]] = None,
) -> bool:
    """True when a test got usable output but no metric was ever meant to judge it.

    Asks the dispatch-time metric plan rather than trusting an empty dict: a
    metric that should have run and didn't is a real Error. An output the
    pipeline itself marked as an error (e.g. an unusable multi-turn contract,
    which carries no ``error_type`` and so isn't an endpoint failure) stays
    Error too.
    """
    if any(isinstance(v, dict) for v in (metrics_results or {}).values()):
        return False
    if isinstance(processed_result, dict) and processed_result.get("status") == "error":
        return False
    if planned is not None and test_id in planned:
        return planned[test_id] is False
    return test_has_planned_metrics(db, test_run_id, test_id) is False


def not_judged_entries(metrics_results: Dict) -> List[Dict[str, Any]]:
    """The metrics a test's trace couldn't be judged by, as the run's ``left_out`` lists them."""
    return [
        {
            "id": result.get(MetricEntryKey.METRIC_ID.value),
            "name": result.get("name") or name,
            "reason": result.get("reason"),
        }
        for name, result in (metrics_results or {}).items()
        if isinstance(result, dict) and result.get(NOT_JUDGED)
    ]


def _record_left_out(
    db: Session, test_run_id: str, entries: List[Dict[str, Any]], known: Optional[set]
) -> None:
    """Add ``entries`` to the run's left-out metrics, skipping those ``known`` to be there
    already: adding one locks the run's row."""
    if known is not None:
        entries = [e for e in entries if (e.get("id") or e.get("name")) not in known]
    if not entries:
        return
    add_left_out_metrics(db, test_run_id, entries)
    if known is not None:
        known.update(e.get("id") or e.get("name") for e in entries)


def create_test_result_record(
    db: Session,
    test: Test,
    test_run_id: str,
    test_id: str,
    organization_id: Optional[str],
    user_id: Optional[str],
    metrics_results: Dict,
    processed_result: Dict,
    trace_id: Optional[str] = None,
    repeat_index: int = 0,
    planned: Optional[Dict[str, Optional[bool]]] = None,
    left_out_known: Optional[set] = None,
) -> Optional[UUID]:
    """
    Create and store test result record in database.

    After creating the test result, this function automatically links
    any traces from the test execution to the new test result record.

    Args:
        db: Database session
        test: Test model instance
        test_run_id: UUID string of the test run
        test_id: UUID string of the test
        organization_id: UUID string of the organization (optional)
        user_id: UUID string of the user (optional)
        metrics_results: Dictionary of metric evaluation results, stored as metric_result rows
        processed_result: Processed endpoint response / Penelope trace
        trace_id: The trace a re-score judged, which stays linked to the run that produced it
        planned: Each test's ``test_has_planned_metrics``, when the run read them up front
        left_out_known: Left-out metrics this run already recorded; updated in place

    Returns:
        UUID of the created test result
    """
    # A failed invocation, or a conversation Penelope stopped early, must never become
    # Pass/Fail from metric scores.
    endpoint_error = has_endpoint_failure_in_result(processed_result)
    if endpoint_error or is_unfinished_conversation(processed_result):
        metrics_results = {}
    no_metrics_applied = not endpoint_error and _no_metrics_applied(
        db, test_run_id, test_id, metrics_results, processed_result, planned
    )

    execution, verdict = classify_metrics(
        metrics_results,
        endpoint_error=endpoint_error,
        no_metrics_applied=no_metrics_applied,
    )
    outcome = outcome_of(execution, verdict)
    status_value = outcome_to_test_result_status_name(outcome)

    status_id = test_result_status_id(db, organization_id, status_value)

    collapsed = _dedupe_target_interaction(processed_result)
    if collapsed:
        logger.info(
            f"[TEST_RESULT] Collapsed {collapsed} duplicate target_interaction "
            f"entries for test_id={test_id}"
        )

    existing_output_files = (
        processed_result.get("output_files") if isinstance(processed_result, dict) else None
    )
    start_position = len(existing_output_files) if isinstance(existing_output_files, list) else 0
    extracted = _extract_oversize_tool_call_arguments(processed_result, start_position)
    if extracted:
        logger.info(
            f"[TEST_RESULT] Extracted {extracted} oversize tool_call arguments "
            f"to output files for test_id={test_id}"
        )

    # Extract output files before storing in JSONB (avoid base64 blobs in JSONB)
    output_files_data = processed_result.pop("output_files", None)

    test_result_data = {
        "test_run_id": UUID(test_run_id),
        "test_id": UUID(test_id),
        "repeat_index": repeat_index,
        "status_id": UUID(status_id),
        "execution": execution.value,
        "verdict": verdict.value if verdict else None,
        "user_id": UUID(user_id) if user_id else None,
        "organization_id": UUID(organization_id) if organization_id else None,
        "test_output": processed_result,
        "test_spec": result_spec_of(test),
    }

    try:
        result_id = test_result_crud.insert_run_test_result(
            db,
            schemas.TestResultCreate(**test_result_data),
            organization_id=organization_id,
            user_id=user_id,
        )
        rows_subject = (
            test_result_subject(db, result_id, organization_id, test_run_id) if result_id else None
        )
        logger.debug(
            f"[TEST_RESULT] Successfully created test result with ID: {result_id} "
            f"for test_id={test_id}, test_run_id={test_run_id}"
        )

        # Store output files on the test result
        if output_files_data:
            try:
                _store_output_files(db, result_id, output_files_data, organization_id, user_id)
            except Exception as file_error:
                logger.error(
                    f"[TEST_RESULT] Failed to store output files for "
                    f"test_result_id={result_id}: {file_error}",
                    exc_info=True,
                )

        # Link traces to this test result
        try:
            from rhesis.backend.app.services.telemetry.linking_service import (
                TraceLinkingService,
            )

            updated_count, linked_trace = TraceLinkingService(db).link_new_test_result(
                test_run_id, test_id, str(result_id), organization_id, repeat_index
            )
            trace_id = trace_id or linked_trace
            # The one INFO line per stored result.
            logger.info(
                f"[TEST_RESULT] Stored test result {result_id} for test_id={test_id}, "
                f"test_run_id={test_run_id}; {updated_count} traces linked"
            )
        except Exception as trace_error:
            # Don't fail test result creation if trace linking fails
            logger.error(
                f"[TEST_RESULT] Failed to link traces to test result {result_id}: {trace_error}",
                exc_info=True,
            )

        store_test_result_rows(db, rows_subject, metrics_results, trace_id, fresh=True)
        _record_left_out(db, test_run_id, not_judged_entries(metrics_results), left_out_known)

        return result_id

    except Exception as e:
        logger.error(f"[TEST_RESULT] Failed to create test result: {str(e)}", exc_info=True)
        raise


def _is_safe_attachment_storage_path(
    storage_path: Optional[str],
    organization_id: Optional[str],
    test_result_id: UUID,
) -> bool:
    """Return True iff ``storage_path`` is the relative attachments key we'd
    have produced for this org + test result.

    Rejects anything that could be used by an untrusted endpoint output to
    point at storage objects outside its own scope:

    - Absent / non-string values.
    - Absolute paths, scheme-qualified URIs (``file://``, ``gs://``, …),
      or values with backslashes (Windows-style separators).
    - Path traversal segments (``..``, ``.``, empty segments).
    - Anything that doesn't begin with the expected per-entity prefix
      ``attachments/{organization_id}/TestResult/{test_result_id}/``.

    The prefix is rebuilt from server-trusted ``organization_id`` and
    ``test_result_id`` and compared verbatim, so callers cannot smuggle in
    a different org's prefix.
    """
    if not storage_path or not isinstance(storage_path, str):
        return False
    if not organization_id:
        # Without a known org we have no prefix to match — refuse Path A.
        return False
    if storage_path.startswith("/") or "\\" in storage_path:
        return False
    if "://" in storage_path:
        return False
    # Reject traversal / empty segments.
    parts = storage_path.split("/")
    if any(part in ("", ".", "..") for part in parts):
        return False

    expected_prefix = f"attachments/{organization_id}/TestResult/{test_result_id}/"
    return storage_path.startswith(expected_prefix)


def _store_output_files(
    db: Session,
    test_result_id: UUID,
    output_files_data: List[Dict[str, Any]],
    organization_id: Optional[str],
    user_id: Optional[str],
) -> None:
    """Persist endpoint output files to object storage + File metadata rows.

    Each item in ``output_files_data`` is one of:

    Path A — pre-uploaded:
        ``{signed_url, storage_path, filename, content_type, size_bytes,
        content_hash, file_id?}``.  Only accepted when ``storage_path``
        passes :func:`_is_safe_attachment_storage_path` (relative key under
        ``attachments/{org}/TestResult/{test_result_id}/``).  Anything else
        is dropped with a loud warning — endpoints cannot register
        arbitrary object keys this way (cross-tenant disclosure guard).

    Path B — inline bytes:
        ``{data: base64, filename, content_type, file_id?}``.  Bytes are
        decoded and written through :meth:`StorageService.put_object_bytes`
        (sync — this function may run inside an async task body, so we
        cannot open a fresh event loop here).
    """
    from rhesis.backend.app.services.storage_service import StorageService

    if not isinstance(output_files_data, list):
        logger.warning(
            f"[TEST_RESULT] output_files is not a list, skipping: {type(output_files_data)}"
        )
        return

    storage = StorageService()

    for idx, file_data in enumerate(output_files_data):
        if not isinstance(file_data, dict):
            continue

        filename = file_data.get("filename", f"output_{idx}")
        content_type = file_data.get("content_type", "application/octet-stream")
        # Sanitiser pre-generates a file_id so it can embed it in the inline
        # marker; honour it here so the marker resolves to a real File row.
        prebound_file_id = file_data.get("file_id")

        # Path A: pre-uploaded file with a signed_url.  We MUST validate that
        # the supplied ``storage_path`` is inside this entity's prefix —
        # otherwise a malicious endpoint output could register arbitrary
        # object keys (or absolute paths on file:// backends) and read them
        # back via ``GET /files/{id}/content``.
        if file_data.get("signed_url") and not file_data.get("data"):
            candidate_path = file_data.get("storage_path")
            if not _is_safe_attachment_storage_path(
                candidate_path, organization_id, test_result_id
            ):
                logger.warning(
                    "[TEST_RESULT] Refusing pre-uploaded output file with "
                    "unsafe storage_path=%r for test_result_id=%s — endpoint "
                    "output may only register files under its own attachments "
                    "prefix.",
                    candidate_path,
                    test_result_id,
                )
                continue

            file_create = schemas.FileCreate(
                id=UUID(prebound_file_id) if prebound_file_id else None,
                filename=filename,
                content_type=content_type,
                size_bytes=file_data.get("size_bytes", 0),
                entity_id=test_result_id,
                entity_type="TestResult",
                position=idx,
                storage_path=candidate_path,
                content_hash=file_data.get("content_hash"),
                extraction_status="pending",
            )
            file_crud.create_file(db, file_create, organization_id=organization_id, user_id=user_id)
            continue

        # Path B: base64-encoded bytes — decode and write to storage.
        content_b64 = file_data.get("data")
        if not content_b64:
            continue

        try:
            content = base64.b64decode(content_b64)
        except Exception:
            logger.warning(f"[TEST_RESULT] Failed to decode base64 for output file {idx}")
            continue

        file_id = UUID(prebound_file_id) if prebound_file_id else _uuid.uuid4()
        dest_path = storage.get_attachment_original_path(
            organization_id=organization_id or "",
            entity_type="TestResult",
            entity_id=str(test_result_id),
            file_id=str(file_id),
            filename=filename,
        )

        try:
            storage_path, content_hash = storage.put_object_bytes(
                content=content,
                dest_path=dest_path,
                content_type=content_type,
            )
        except Exception as exc:
            logger.error(f"[TEST_RESULT] Failed to upload output file {idx}: {exc}")
            continue

        file_create = schemas.FileCreate(
            id=file_id,
            filename=filename,
            content_type=content_type,
            size_bytes=len(content),
            entity_id=test_result_id,
            entity_type="TestResult",
            position=idx,
            storage_path=storage_path,
            content_hash=content_hash,
            extraction_status="pending",
        )
        file_crud.create_file(db, file_create, organization_id=organization_id, user_id=user_id)

    logger.info(
        f"[TEST_RESULT] Stored {len(output_files_data)} output files "
        f"for test_result_id={test_result_id}"
    )
