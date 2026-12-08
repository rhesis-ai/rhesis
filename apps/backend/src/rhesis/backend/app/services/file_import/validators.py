"""Row-level validation for imported test data.

Validates each parsed row against the expected test data schema,
producing per-row errors and warnings plus an aggregate summary.
"""

from typing import Any, Dict, List, Optional, Tuple

from pydantic import ValidationError

from rhesis.backend.app.services.file_import.transforms import has_goal
from rhesis.sdk.spec import TestSpec, Turn, spec_problems

# Fields that must have a non-empty value
REQUIRED_FIELDS = ["topic", "requirement"]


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


def _validate_single_row(
    row: Dict[str, Any],
    index: int,
) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    """Validate a single row, returning (errors, warnings)."""
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []

    # Check required fields
    for field in REQUIRED_FIELDS:
        value = row.get(field)
        if not value or (isinstance(value, str) and not value.strip()):
            errors.append(
                {
                    "type": "missing_required",
                    "field": field,
                    "message": f"Missing required field: {field}",
                }
            )

    turns_error = _turns_error(row.get("turns"))
    if turns_error:
        errors.append({"type": "invalid_turns", "field": "turns", "message": turns_error})

    if row.get("turns") and str(_input_of(row) or "").strip():
        warnings.append(
            {
                "type": "input_ignored",
                "field": "input",
                "message": "The input is ignored: the row's turns are used instead",
            }
        )

    # A question has an input, a written conversation turns, a simulated one a goal.
    if not str(_input_of(row) or "").strip() and not row.get("turns") and not has_goal(row):
        errors.append(
            {
                "type": "missing_required",
                "field": "input",
                "message": "Missing input, turns or goal: a row needs one of them",
            }
        )

    return errors, warnings


def _turns_error(turns: Any) -> Optional[str]:
    """Why a ``turns`` value can't be imported, or None when it can (or is absent)."""
    if turns is None:
        return None
    if not isinstance(turns, list) or not all(isinstance(turn, dict) for turn in turns):
        return 'turns must be a JSON array of turns, such as [{"input": "..."}]'
    written = []
    for place, turn in enumerate(turns, start=1):
        try:
            written.append(Turn.model_validate(turn))
        except ValidationError as exc:
            problem = exc.errors()[0]
            where = ".".join(str(part) for part in problem["loc"])
            return (
                f"Turn {place}: {where}: {problem['msg']}"
                if where
                else f"Turn {place}: {problem['msg']}"
            )
    if not written:
        return None
    # The spec's rules on turns (a given turn expects nothing, goals sit on the test).
    problems = spec_problems(TestSpec.model_construct(turns=written, metrics=[], simulation=None))
    return "; ".join(problems) or None


def _input_of(row: Dict[str, Any]) -> Any:
    prompt = row.get("prompt")
    return prompt.get("content") if isinstance(prompt, dict) else row.get("input")
