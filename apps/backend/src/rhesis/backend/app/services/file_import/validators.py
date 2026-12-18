"""Row-level validation for imported test data.

Validates each parsed row against the expected test data schema,
producing per-row errors and warnings plus an aggregate summary.
"""

from enum import Enum
from typing import Any, Dict, List, Tuple

from rhesis.backend.app.services.file_import.builder import read_row, turns_with_files
from rhesis.sdk.entities.records import unread_keys

# Fields that must have a non-empty value; a category column alone files a test too.
REQUIRED_FIELDS = ["topic"]


class RowIssue(str, Enum):
    """What a row's error or warning is about."""

    MISSING_REQUIRED = "missing_required"
    INVALID_TEST = "invalid_test"
    UNREAD_COLUMN = "unread_column"
    TURN_FILES = "turn_files"


def _issue(kind: RowIssue, field: str, message: str) -> Dict[str, str]:
    return {"type": kind.value, "field": field, "message": message}


def validate_rows(
    rows: List[Dict[str, Any]],
) -> Tuple[
    List[List[Dict[str, str]]],
    List[List[Dict[str, str]]],
    Dict[str, Any],
]:
    """Validate all parsed rows.

    Returns:
        (row_errors, row_warnings, validation_summary)

        row_errors:   list (one per row) of error dicts
        row_warnings: list (one per row) of warning dicts
        validation_summary: aggregate counts
    """
    all_errors: List[List[Dict[str, str]]] = []
    all_warnings: List[List[Dict[str, str]]] = []
    rows_with_errors = 0
    rows_with_warnings = 0
    error_types: Dict[str, int] = {}

    for i, row in enumerate(rows):
        errors, warnings = _validate_single_row(row, i)
        all_errors.append(errors)
        all_warnings.append(warnings)

        # Count rows with at least one error/warning, not total error messages
        if len(errors) > 0:
            rows_with_errors += 1
        if len(warnings) > 0:
            rows_with_warnings += 1

        for e in errors:
            etype = e.get("type", "unknown")
            error_types[etype] = error_types.get(etype, 0) + 1

    valid_rows = sum(1 for errs in all_errors if len(errs) == 0)

    summary = {
        "total_rows": len(rows),
        "valid_rows": valid_rows,
        "error_count": rows_with_errors,
        "warning_count": rows_with_warnings,
        "error_types": error_types,
    }

    return all_errors, all_warnings, summary


def _missing(row: Dict[str, Any]) -> List[Dict[str, str]]:
    return [
        _issue(RowIssue.MISSING_REQUIRED, field, f"Missing required field: {field}")
        for field in REQUIRED_FIELDS
        if not str(row.get(field) or "").strip() and not str(row.get("category") or "").strip()
    ]


def _validate_single_row(
    row: Dict[str, Any],
    index: int,
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Validate a single row, returning (errors, warnings)."""
    errors = _missing(row)
    test, problem = read_row(row)
    if problem:
        errors.append(_issue(RowIssue.INVALID_TEST, "test", problem))
    elif test is None:
        errors.append(_issue(RowIssue.INVALID_TEST, "test", "The row is empty"))
    warnings = [
        _issue(
            RowIssue.UNREAD_COLUMN,
            column,
            f"Column {column} isn't a test field and won't be imported",
        )
        for column in unread_keys(row)
    ]
    for place in turns_with_files(test) if test is not None else []:
        warnings.append(
            _issue(
                RowIssue.TURN_FILES,
                "turns",
                f"Turn {place} had files; attach them on the test page after import",
            )
        )
    return errors, warnings
