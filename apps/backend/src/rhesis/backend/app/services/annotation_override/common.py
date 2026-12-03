"""Helpers shared by the TestResult and Trace override writers."""

import re
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import OverallTestResult, categorize_test_result_status


def is_passed_status(status_name: str) -> bool:
    return categorize_test_result_status(status_name) == OverallTestResult.PASSED


def annotation_passed(db: Session, annotation: models.Annotation) -> bool:
    """Whether an annotation's verdict is a pass, loading its status if not eager-loaded."""
    status = annotation.status or db.get(models.Status, annotation.status_id)
    return is_passed_status(status.name if status else "")


def parse_turn_number(reference: str) -> Optional[int]:
    digits = re.sub(r"\D", "", reference)
    return int(digits) if digits else None


def normalize_metric_name(name: str) -> str:
    """A metric name reduced to a comparable form: lowercase, non-alphanumerics to dashes."""
    return re.sub(r"(^-|-$)", "", re.sub(r"[^a-z0-9]+", "-", name.lower()))


def find_metric_key(metrics: dict, metric_name: str) -> Optional[str]:
    """The key this metric is stored under in a result's ``metrics`` blob.

    An annotation names a metric as a person sees it while the blob is keyed by
    whatever the run wrote, and the two differ by punctuation and case often
    enough that an exact match alone loses real annotations.
    """
    if metric_name in metrics:
        return metric_name
    normalized_target = normalize_metric_name(metric_name)
    for key in metrics:
        if isinstance(key, str) and normalize_metric_name(key) == normalized_target:
            return key
    return None


def override_entry(
    metric: Dict[str, Any], passed: bool, annotation_id: str, user_id: str, now: str
) -> None:
    """Put a reviewer's verdict on one stored metric entry, over its automated one."""
    current_val = metric.get("is_successful", False)
    existing_override = metric.get("override")
    original_val = existing_override["original_value"] if existing_override else current_val

    if passed == original_val:
        metric["is_successful"] = original_val
        metric.pop("override", None)
        original_error = (existing_override or {}).get("original_error")
        if original_error is not None:
            metric["error"] = original_error
        return

    metric["is_successful"] = passed
    override_data = {
        "original_value": original_val,
        "annotation_id": annotation_id,
        "overridden_by": user_id,
        "overridden_at": now,
    }
    stashed_error = metric.pop("error", None)
    if stashed_error is None and existing_override:
        stashed_error = existing_override.get("original_error")
    if stashed_error is not None:
        override_data["original_error"] = stashed_error
    metric["override"] = override_data


def revert_entry(
    db: Session, metric: Dict[str, Any], replacement: Optional[models.Annotation]
) -> None:
    """Take a deleted annotation's verdict off one stored metric entry, putting back the
    automated one, or ``replacement``'s (the next newest annotation) when there is one."""
    override = metric.pop("override")
    metric["is_successful"] = override["original_value"]
    if override.get("original_error") is not None:
        metric["error"] = override["original_error"]
    if replacement:
        now = datetime.now(timezone.utc).isoformat()
        passed = annotation_passed(db, replacement)
        override_entry(metric, passed, str(replacement.id), str(replacement.user_id), now)
