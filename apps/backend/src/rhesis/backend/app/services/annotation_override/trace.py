"""Override writer for annotations on a Trace.

The trace equivalent of the test_result writer: its verdict lives in
``trace_metrics_status_id`` and its metrics are split into ``turn_metrics`` and
``conversation_metrics``, with turn verdicts kept in a ``turn_overrides`` map.
"""

import logging
from datetime import datetime, timezone
from typing import Any, Dict, Optional, Tuple

from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    AnnotationTarget,
    EntityType,
    MetricEntryKey,
    TraceMetricsSection,
)
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.outcomes import (
    Execution,
    Verdict,
    classify_metrics,
    outcome_of,
    outcome_to_test_result_status_name,
)
from rhesis.backend.app.services.annotation_override.common import (
    annotation_passed,
    is_passed_status,
    parse_turn_number,
)
from rhesis.backend.app.services.metric_results import (
    ORIGINAL_VALUE_KEY,
    OVERRIDE_KEY,
    mirror_override,
    owning_session,
)
from rhesis.backend.app.services.test_result_status import test_result_status_id

logger = logging.getLogger(__name__)

#: Keys of a metric entry's error, and of the error an override set aside.
ERROR_KEY = "error"
ORIGINAL_ERROR_KEY = "original_error"


def _status_id(db: Session, organization_id: Any, name: str) -> Optional[str]:
    """The org's TestResult status *name*, created if missing, without committing: callers
    hold the span's row lock. Cached, so a settled verdict costs no query here."""
    try:
        return test_result_status_id(db, str(organization_id), name)
    except ValueError:
        logger.warning(f"No status {name!r} for organization {organization_id}; left unset")
        return None


def _apply_outcome(
    db_trace: models.Trace, execution: Execution, verdict: Optional[Verdict]
) -> None:
    db = Session.object_session(db_trace)
    if db is None:
        return
    status_name = outcome_to_test_result_status_name(outcome_of(execution, verdict))
    db_trace.trace_metrics_status_id = _status_id(db, db_trace.organization_id, status_name)
    db_trace.execution = execution.value
    db_trace.verdict = verdict.value if verdict else None


def _set_pass_fail_status(db_trace: models.Trace, passed: bool) -> None:
    _apply_outcome(db_trace, Execution.OK, Verdict.PASS if passed else Verdict.FAIL)


def _clear_outcome(db_trace: models.Trace) -> None:
    """Back to never evaluated: the list shows neither pass nor fail."""
    db_trace.trace_metrics_status_id = None
    db_trace.execution = Execution.NOT_RUN.value
    db_trace.verdict = None


def has_metrics(db_trace: models.Trace) -> bool:
    trace_metrics = db_trace.trace_metrics
    return isinstance(trace_metrics, dict) and bool(_get_all_trace_metric_values(trace_metrics))


def _get_all_trace_metric_values(trace_metrics: Dict[str, Any]) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    for section in TraceMetricsSection:
        section_data = trace_metrics.get(section.value)
        metrics = section_data.get("metrics") if isinstance(section_data, dict) else None
        for name, m in (metrics if isinstance(metrics, dict) else {}).items():
            if isinstance(m, dict):
                merged[f"{section.value}.{name}"] = m
    return merged


def apply_override(
    db_trace: models.Trace,
    annotation: models.Annotation,
    status_details: Dict[str, Any],
) -> None:
    passed = is_passed_status(status_details.get("name", ""))
    now = datetime.now(timezone.utc).isoformat()
    annotation_id = str(annotation.id)
    user_id = str(annotation.user_id)

    target_type = annotation.target_type
    target_reference = annotation.target_reference

    if target_type == AnnotationTarget.METRIC and target_reference:
        _apply_metric_override(db_trace, target_reference, passed, annotation_id, user_id, now)
        _recalculate_if_evaluated(db_trace)
    elif target_type == AnnotationTarget.TURN:
        _apply_turn_override(db_trace, target_reference, passed, annotation_id, user_id, now)
        _recalculate_if_evaluated(db_trace)
    elif target_type == AnnotationTarget.TRACE:
        _set_pass_fail_status(db_trace, passed)


def _apply_metric_override(
    db_trace: models.Trace,
    metric_name: str,
    passed: bool,
    annotation_id: str,
    user_id: str,
    now: str,
) -> None:
    trace_metrics = db_trace.trace_metrics
    if not trace_metrics or not isinstance(trace_metrics, dict):
        return

    for section in ("turn_metrics", "conversation_metrics"):
        section_data = trace_metrics.get(section, {})
        metrics = section_data.get("metrics", {})
        metric = metrics.get(metric_name)
        if metric is None:
            continue
        _override_entry(metric, passed, annotation_id, user_id, now)
        _mirror(db_trace, section, metric_name, metric)

    flag_modified(db_trace, "trace_metrics")


def _override_entry(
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


def _mirror(db_trace: models.Trace, section: str, metric_name: str, metric: Dict) -> None:
    db = owning_session(db_trace)
    if db is None:
        return
    # Turn results are keyed by the turn's root span, conversation results by the trace.
    subject_span_id = db_trace.span_id if section == "turn_metrics" else None
    key = SubjectKey.for_trace(db_trace.project_id, db_trace.trace_id, subject_span_id)
    mirror_override(db, key, metric_name, metric)


def _apply_turn_override(
    db_trace: models.Trace,
    target_reference: Optional[str],
    passed: bool,
    annotation_id: str,
    user_id: str,
    now: str,
) -> None:
    if not target_reference:
        return
    turn_num = parse_turn_number(target_reference)
    if turn_num is None:
        return

    trace_metrics = db_trace.trace_metrics
    if not trace_metrics or not isinstance(trace_metrics, dict):
        return

    turn_section = trace_metrics.get("turn_metrics", {})
    metrics = turn_section.get("metrics", {})
    turn_execution, turn_verdict = classify_metrics(metrics)
    automated_passed = turn_execution == Execution.OK and turn_verdict == Verdict.PASS

    if "turn_overrides" not in trace_metrics:
        trace_metrics["turn_overrides"] = {}

    turn_key = str(turn_num)
    existing = trace_metrics["turn_overrides"].get(turn_key, {})
    existing_override = existing.get("override")
    original_val = existing_override["original_value"] if existing_override else automated_passed

    if passed == original_val:
        trace_metrics["turn_overrides"].pop(turn_key, None)
        if not trace_metrics["turn_overrides"]:
            trace_metrics.pop("turn_overrides", None)
    else:
        trace_metrics["turn_overrides"][turn_key] = {
            "success": passed,
            "override": {
                "original_value": original_val,
                "annotation_id": annotation_id,
                "overridden_by": user_id,
                "overridden_at": now,
            },
        }

    flag_modified(db_trace, "trace_metrics")


def revert_override(
    db: Session,
    db_trace: models.Trace,
    target_type: str,
    target_reference: Optional[str],
    deleted_annotation_id: str,
    replacement: Optional[models.Annotation],
) -> None:
    if target_type == AnnotationTarget.TRACE:
        if replacement:
            passed = annotation_passed(db, replacement)
            _set_pass_fail_status(db_trace, passed)
        else:
            recalculate_overall_status(db_trace)
        return

    if target_type == AnnotationTarget.TURN:
        _revert_turn_override(db, db_trace, target_reference, deleted_annotation_id, replacement)
        _recalculate_if_evaluated(db_trace)
        return

    if not target_reference:
        return

    if target_type == AnnotationTarget.METRIC:
        _revert_metric_override(db, db_trace, target_reference, deleted_annotation_id, replacement)

    _recalculate_if_evaluated(db_trace)


def _revert_metric_override(
    db: Session,
    db_trace: models.Trace,
    metric_name: str,
    deleted_annotation_id: str,
    replacement: Optional[models.Annotation],
) -> None:
    trace_metrics = db_trace.trace_metrics
    if not trace_metrics or not isinstance(trace_metrics, dict):
        return

    for section in ("turn_metrics", "conversation_metrics"):
        section_data = trace_metrics.get(section, {})
        metrics = section_data.get("metrics", {})
        metric = metrics.get(metric_name)
        if metric is None:
            continue

        override = metric.get("override")
        if not override or override.get("annotation_id") != deleted_annotation_id:
            continue

        original_val = override["original_value"]
        original_error = override.get("original_error")

        if replacement:
            passed = annotation_passed(db, replacement)
            if passed == original_val:
                metric["is_successful"] = original_val
                metric.pop("override", None)
                if original_error is not None:
                    metric["error"] = original_error
            else:
                now = datetime.now(timezone.utc).isoformat()
                metric["is_successful"] = passed
                new_override = {
                    "original_value": original_val,
                    "annotation_id": str(replacement.id),
                    "overridden_by": str(replacement.user_id),
                    "overridden_at": now,
                }
                if original_error is not None:
                    new_override["original_error"] = original_error
                metric["override"] = new_override
        else:
            metric["is_successful"] = original_val
            metric.pop("override", None)
            if original_error is not None:
                metric["error"] = original_error
        _mirror(db_trace, section, metric_name, metric)

    flag_modified(db_trace, "trace_metrics")


def _revert_turn_override(
    db: Session,
    db_trace: models.Trace,
    target_reference: Optional[str],
    deleted_annotation_id: str,
    replacement: Optional[models.Annotation],
) -> None:
    if not target_reference:
        return
    turn_num = parse_turn_number(target_reference)
    if turn_num is None:
        return

    trace_metrics = db_trace.trace_metrics
    if not trace_metrics or not isinstance(trace_metrics, dict):
        return

    turn_overrides = trace_metrics.get("turn_overrides", {})
    turn_key = str(turn_num)
    existing = turn_overrides.get(turn_key)
    if not existing:
        return

    override = existing.get("override")
    if not override or override.get("annotation_id") != deleted_annotation_id:
        return

    original_val = override["original_value"]

    if replacement:
        passed = annotation_passed(db, replacement)
        if passed == original_val:
            turn_overrides.pop(turn_key, None)
        else:
            now = datetime.now(timezone.utc).isoformat()
            turn_overrides[turn_key] = {
                "success": passed,
                "override": {
                    "original_value": original_val,
                    "annotation_id": str(replacement.id),
                    "overridden_by": str(replacement.user_id),
                    "overridden_at": now,
                },
            }
    else:
        turn_overrides.pop(turn_key, None)

    if not turn_overrides:
        trace_metrics.pop("turn_overrides", None)

    flag_modified(db_trace, "trace_metrics")


def _recalculate_if_evaluated(db_trace: models.Trace) -> None:
    """Recalculate after a turn or metric annotation, which on a trace without metrics
    has nothing to change -- and recalculating would wipe a human verdict on the trace.
    A live verdict on the whole trace stays on top of the recalculated one."""
    if not has_metrics(db_trace):
        return
    recalculate_overall_status(db_trace)
    db = owning_session(db_trace)
    if db is not None:
        _keep_trace_verdict(db, db_trace, _latest_verdict_annotations(db, db_trace))


def combined_outcome(trace_metrics: Any) -> Optional[Tuple[Execution, Optional[Verdict]]]:
    """The outcome of a span's turn and conversation results together, with the turn
    verdicts a reviewer set; None when the span holds no metric."""
    if not isinstance(trace_metrics, dict):
        return None
    all_metrics = _get_all_trace_metric_values(trace_metrics)
    if not all_metrics:
        return None

    execution, verdict = classify_metrics(all_metrics)

    turn_overrides = trace_metrics.get("turn_overrides", {})
    if turn_overrides:
        turns_passed = all(entry.get("success", True) for entry in turn_overrides.values())
        if execution == Execution.OK and turns_passed is False:
            verdict = Verdict.FAIL
    return execution, verdict


def recalculate_overall_status(db_trace: models.Trace) -> None:
    outcome = combined_outcome(db_trace.trace_metrics)
    if outcome is None:
        # No metric and no remaining human verdict: neither passed nor failed.
        _clear_outcome(db_trace)
        return
    _apply_outcome(db_trace, *outcome)


def _latest_verdict_annotations(db: Session, db_trace: models.Trace) -> Dict[Tuple, Any]:
    """The newest live annotation with a verdict per target on this span, as
    ``(target_type, target_reference)``."""
    from rhesis.backend.app.crud.annotation import get_annotations_for_entities

    latest: Dict[Tuple, Any] = {}
    rows = get_annotations_for_entities(db, EntityType.TRACE.value, [db_trace.id])
    for annotation in rows.get(db_trace.id, []):
        if annotation.status_id is None:
            continue
        latest.setdefault((annotation.target_type, annotation.target_reference), annotation)
    return latest


def _reapply_metric_overrides(
    db: Session,
    db_trace: models.Trace,
    section: TraceMetricsSection,
    annotations: Dict[Tuple, Any],
) -> None:
    """Put reviewers' metric verdicts back on the entries an evaluation just replaced, over
    the new automated values."""
    section_data = (db_trace.trace_metrics or {}).get(section.value)
    metrics = section_data.get("metrics") if isinstance(section_data, dict) else None
    if not isinstance(metrics, dict):
        return
    changed = False
    for (target_type, reference), annotation in annotations.items():
        metric = metrics.get(reference) if target_type == AnnotationTarget.METRIC else None
        if not isinstance(metric, dict):
            continue
        overridden_at = (annotation.updated_at or datetime.now(timezone.utc)).isoformat()
        passed = annotation_passed(db, annotation)
        _override_entry(metric, passed, str(annotation.id), str(annotation.user_id), overridden_at)
        _mirror(db_trace, section.value, reference, metric)
        changed = True
    if changed:
        flag_modified(db_trace, "trace_metrics")


def settle_after_evaluation(
    db: Session, db_trace: models.Trace, section: TraceMetricsSection
) -> None:
    """Set a span's verdict from the results it stores, after an evaluation wrote *section*.

    The caller holds the span's row lock, so a turn and a conversation evaluation finishing
    together each see what the other committed. The evaluation replaced *section*, which
    dropped reviewers' metric overrides: they go back on top of the new automated values. A
    reviewer's verdict on the whole trace stays, over the new automated verdict.
    """
    db.refresh(db_trace)
    annotations = _latest_verdict_annotations(db, db_trace)
    _reapply_metric_overrides(db, db_trace, section, annotations)

    # An evaluation that stored no metric is an error, as classify_metrics({}) says.
    outcome = combined_outcome(db_trace.trace_metrics) or classify_metrics({})
    _apply_outcome(db_trace, *outcome)

    _keep_trace_verdict(db, db_trace, annotations)
    db.flush()


def settle_after_removal(db: Session, db_trace: models.Trace) -> None:
    """Set a span's verdict after a re-score removed some of its results: from what is left,
    or back to not evaluated when nothing is. A whole-trace verdict stays on top."""
    recalculate_overall_status(db_trace)
    _keep_trace_verdict(db, db_trace, _latest_verdict_annotations(db, db_trace))
    db.flush()


def _keep_trace_verdict(db: Session, db_trace: models.Trace, annotations: Dict[Tuple, Any]) -> None:
    """Put a live whole-trace verdict back over the one just set, and keep
    ``original_status_id`` on the automated verdict reviewers are compared with."""
    trace_verdict = next(
        (a for (target, _), a in annotations.items() if target == AnnotationTarget.TRACE), None
    )
    # Once snapshotted, it follows every recalculation, so it never goes stale.
    if trace_verdict is not None or db_trace.original_status_id is not None:
        db_trace.original_status_id = _automated_status_id(db, db_trace)
    if trace_verdict is not None:
        _set_pass_fail_status(db_trace, annotation_passed(db, trace_verdict))


def _automated_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """A stored metric entry as the judge left it, before any reviewer's override."""
    override = entry.get(OVERRIDE_KEY)
    if not isinstance(override, dict) or ORIGINAL_VALUE_KEY not in override:
        return entry
    automated = {**entry, MetricEntryKey.IS_SUCCESSFUL.value: override[ORIGINAL_VALUE_KEY]}
    if override.get(ORIGINAL_ERROR_KEY) is not None:
        automated[ERROR_KEY] = override[ORIGINAL_ERROR_KEY]
    return automated


def automated_outcome(trace_metrics: Any) -> Optional[Tuple[Execution, Optional[Verdict]]]:
    """The outcome of a span's results as judged, without reviewers' metric or turn
    verdicts; None when the span holds no metric."""
    if not isinstance(trace_metrics, dict):
        return None
    metrics = _get_all_trace_metric_values(trace_metrics)
    if not metrics:
        return None
    return classify_metrics({name: _automated_entry(entry) for name, entry in metrics.items()})


def _automated_status_id(db: Session, db_trace: models.Trace) -> Optional[str]:
    outcome = automated_outcome(db_trace.trace_metrics)
    if outcome is None:
        return None
    name = outcome_to_test_result_status_name(outcome_of(*outcome))
    return _status_id(db, db_trace.organization_id, name)
