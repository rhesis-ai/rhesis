"""Override writer for annotations on a TestResult.

Entity-level annotations set the row's status directly; metric annotations
rewrite the matching metric_result row. A turn annotation is itself the
reviewer's verdict on that turn, as on a production trace: the overall status
is recalculated from the metric rows and the latest turn annotations.
"""

from datetime import datetime, timezone
from typing import Any, Collection, Dict, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import AnnotationTarget, EntityType
from rhesis.backend.app.crud.metric_result import SubjectKey
from rhesis.backend.app.crud.test_run import test_has_planned_metrics
from rhesis.backend.app.outcomes import (
    Execution,
    Verdict,
    classify_metrics,
    outcome_of,
    outcome_to_test_result_status_name,
)
from rhesis.backend.app.services.annotation_override.common import (
    annotation_passed,
    find_metric_key,
    is_passed_status,
    normalize_metric_name,
    override_entry,
    revert_entry,
)
from rhesis.backend.app.services.metric_results import (
    owning_session,
    save_override,
    subject_entries,
)

# Kept as module-level names because the override writers and their tests read
# them from here. The implementations moved to common.py when metric improvement
# started matching annotation names against the same blob.
_normalize_metric_name = normalize_metric_name
_find_metric_key = find_metric_key


def _apply_outcome(
    db_test_result: models.TestResult, execution: Execution, verdict: Optional[Verdict]
) -> None:
    from rhesis.backend.app.utils.crud_utils import get_or_create_status

    db = Session.object_session(db_test_result)
    if db is None:
        return
    status_name = outcome_to_test_result_status_name(outcome_of(execution, verdict))
    status = get_or_create_status(
        db, status_name, "TestResult", organization_id=str(db_test_result.organization_id)
    )
    db_test_result.status_id = status.id
    db_test_result.execution = execution.value
    db_test_result.verdict = verdict.value if verdict else None


def _set_pass_fail_status(db_test_result: models.TestResult, passed: bool) -> None:
    _apply_outcome(db_test_result, Execution.OK, Verdict.PASS if passed else Verdict.FAIL)


def _key(db_test_result: models.TestResult) -> SubjectKey:
    return SubjectKey.for_test_result(db_test_result.id)


def _stored_metrics(db_test_result: models.TestResult) -> Dict[str, Any]:
    """The result's stored metrics dict, read from its rows."""
    db = owning_session(db_test_result)
    return subject_entries(db, _key(db_test_result)) if db is not None else {}


def _no_metrics_applied(db_test_result: models.TestResult) -> bool:
    """The run's plan gave this test no metric, so no verdict is not an error."""
    db = owning_session(db_test_result)
    if db is None or not db_test_result.test_run_id or not db_test_result.test_id:
        return False
    planned = test_has_planned_metrics(db, db_test_result.test_run_id, db_test_result.test_id)
    return planned is False


def _has_evaluable_content(db_test_result: models.TestResult) -> bool:
    # No metric judged it, but the endpoint answered: a reviewer can.
    if _stored_metrics(db_test_result) or _no_metrics_applied(db_test_result):
        return True
    # Imported here: old migrations import this module and run without the SDK.
    from rhesis.backend.app.services.test_output import stored_output

    output = stored_output(db_test_result.test_output)
    return output is not None and any(
        not m.is_user and m.content is not None for m in output.messages
    )


def apply_override(
    db_test_result: models.TestResult,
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
        _apply_metric_override(
            db_test_result, target_reference, passed, annotation_id, user_id, now
        )
        recalculate_overall_status(db_test_result)
    elif target_type == AnnotationTarget.REPLY and target_reference:
        recalculate_overall_status(db_test_result)
    elif target_type == AnnotationTarget.TEST_RESULT:
        if _has_evaluable_content(db_test_result):
            _set_pass_fail_status(db_test_result, passed)
        else:
            _apply_outcome(db_test_result, Execution.ERROR, None)


def _apply_metric_override(
    db_test_result: models.TestResult,
    metric_name: str,
    passed: bool,
    annotation_id: str,
    user_id: str,
    now: str,
) -> None:
    metrics = _stored_metrics(db_test_result)
    metric_key = _find_metric_key(metrics, metric_name) if metrics else None
    if metric_key is None:
        return
    metric = metrics[metric_key]

    override_entry(metric, passed, annotation_id, user_id, now)
    _save(db_test_result, metric_key, metric)


def _save(db_test_result: models.TestResult, metric_key: str, metric: Dict[str, Any]) -> None:
    db = owning_session(db_test_result)
    if db is not None:
        save_override(db, _key(db_test_result), metric_key, metric)


def revert_override(
    db: Session,
    db_test_result: models.TestResult,
    target_type: str,
    target_reference: Optional[str],
    deleted_annotation_id: str,
    replacement: Optional[models.Annotation],
) -> None:
    if target_type == AnnotationTarget.TEST_RESULT:
        if replacement:
            _set_pass_fail_status(db_test_result, annotation_passed(db, replacement))
        else:
            recalculate_overall_status(db_test_result)
        return

    if not target_reference:
        return

    if target_type == AnnotationTarget.METRIC:
        _revert_metric_override(
            db, db_test_result, target_reference, deleted_annotation_id, replacement
        )

    recalculate_overall_status(db_test_result, ignore={deleted_annotation_id})


def _revert_metric_override(
    db: Session,
    db_test_result: models.TestResult,
    metric_name: str,
    deleted_annotation_id: str,
    replacement: Optional[models.Annotation],
) -> None:
    metrics = _stored_metrics(db_test_result)
    metric_key = _find_metric_key(metrics, metric_name) if metrics else None
    if metric_key is None:
        return
    metric = metrics[metric_key]

    override = metric.get("override")
    if not override or override.get("annotation_id") != deleted_annotation_id:
        return

    revert_entry(db, metric, replacement)
    _save(db_test_result, metric_key, metric)


def turn_verdicts(
    db: Session, db_test_result: models.TestResult, ignore: Collection[str] = ()
) -> Dict[str, bool]:
    """Each turn's newest reviewer verdict, passed or not, by its reference ("Reply 2"),
    leaving out ``ignore`` (an annotation being deleted)."""
    from rhesis.backend.app.crud.annotation import get_annotations_for_entities

    rows = get_annotations_for_entities(db, EntityType.TEST_RESULT.value, [db_test_result.id])
    latest: Dict[str, models.Annotation] = {}
    for annotation in rows.get(db_test_result.id, []):
        if (
            annotation.target_type == AnnotationTarget.REPLY
            and annotation.target_reference
            and annotation.status_id is not None
            and str(annotation.id) not in ignore
        ):
            latest.setdefault(annotation.target_reference, annotation)
    return {reference: annotation_passed(db, a) for reference, a in latest.items()}


def _turns_all_passed(db_test_result: models.TestResult, ignore: Collection[str]) -> Optional[bool]:
    """Whether every turn a reviewer judged passed; None when no turn is judged."""
    db = owning_session(db_test_result)
    verdicts = turn_verdicts(db, db_test_result, ignore) if db is not None else {}
    return all(verdicts.values()) if verdicts else None


def recalculate_overall_status(
    db_test_result: models.TestResult, ignore: Collection[str] = ()
) -> None:
    metrics = _stored_metrics(db_test_result)
    turns_passed = _turns_all_passed(db_test_result, ignore)

    from rhesis.backend.app.services.test_output import stored_output

    # A run that stopped on an error stays Error when a turn or metric annotation changes;
    # an annotation on the whole result is how a reviewer sets its verdict.
    output = stored_output(db_test_result.test_output)
    if not metrics and output is not None and not output.scoreable:
        _apply_outcome(db_test_result, Execution.ERROR, None)
        return

    if not metrics:
        if turns_passed is None:
            execution, verdict = classify_metrics(
                metrics, no_metrics_applied=_no_metrics_applied(db_test_result)
            )
            _apply_outcome(db_test_result, execution, verdict)
            return
        execution, verdict = Execution.OK, (Verdict.PASS if turns_passed else Verdict.FAIL)
    else:
        execution, verdict = classify_metrics(metrics)
        if execution == Execution.OK and turns_passed is False:
            verdict = Verdict.FAIL

    _apply_outcome(db_test_result, execution, verdict)
