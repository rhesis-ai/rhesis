"""Annotation writes, with the status override they imply on the parent.

Creating, retargeting or deleting an annotation on a TestResult or Trace applies
or reverts the parent's status override (see ``services.annotation_override``),
so those writes go through here rather than straight to CRUD.
"""

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import ENTITY_LEVEL_TARGETS, EntityType
from rhesis.backend.app.crud import annotation as annotation_crud
from rhesis.backend.app.crud.requirement import get_requirement_names
from rhesis.backend.app.crud.status import get_status_with_entity_type
from rhesis.backend.app.crud.telemetry import get_first_root_id, lock_span
from rhesis.backend.app.crud.test import get_test_requirement_id
from rhesis.backend.app.services.annotation_override import apply_override, revert_override
from rhesis.backend.app.services.annotation_override.trace import has_metrics
from rhesis.backend.app.services.metric_tuning.judgement import is_tuning_case, is_tuning_status
from rhesis.backend.app.services.verdict_matrix_cache import get_verdict_matrix_cache

_PARENT_MODELS = {
    EntityType.TEST_RESULT.value: models.TestResult,
    EntityType.TRACE.value: models.Trace,
    EntityType.TEST.value: models.Test,
}

# Parents whose automated status an annotation can override.
_OVERRIDABLE = (models.TestResult, models.Trace)


def _load_parent(db: Session, entity_type: str, entity_id: uuid.UUID):
    model = _PARENT_MODELS.get(entity_type)
    if model is None:
        raise HTTPException(
            status_code=400,
            detail=f"Cannot annotate '{entity_type}'. Must be one of: {', '.join(_PARENT_MODELS)}",
        )
    if model is models.Trace:
        # Held until the annotation commits: evaluations rewrite the same span's results.
        parent = lock_span(db, entity_id)
    else:
        parent = db.query(model).filter(model.id == entity_id).first()
    if parent is None:
        raise HTTPException(status_code=404, detail=f"{entity_type} {entity_id} not found")
    return parent


def _resolve_trace_id(db: Session, trace_id: str) -> uuid.UUID:
    """Find the span row a caller's OTEL trace id refers to.

    An instrumented application knows the trace it produced and nothing about
    how the platform stored it, so the root span is looked up for it here. A
    conversation has one root per turn under a shared trace id; its first root
    carries the verdict, so that is the one annotated.

    Ingestion is asynchronous, so "not found" usually means the spans have not
    arrived yet rather than that the id is wrong, and the message says so --
    retrying is the right response, and a bare 404 reads as a bad id.
    """
    # A turn moved onto its conversation's trace keeps its own root there.
    root_id = get_first_root_id(db, trace_id) or get_first_root_id(
        db, trace_id, by=models.Trace.source_trace_id
    )
    if root_id is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"No trace {trace_id} in this project yet. Spans are ingested "
                f"asynchronously, so a trace recorded moments ago may not be "
                f"queryable yet."
            ),
        )
    return root_id


def _validate_status(
    db: Session,
    status_id: uuid.UUID,
    entity_type: str,
    target_type: str | None,
) -> None:
    """The status must exist and be one this kind of annotation is read by.

    The override writers read any status that is not a pass as a fail, so a tuning
    decision on a result or trace would mark it failed; and tuning reads only its
    own decisions, so a Pass/Fail on a tuning case would be stored and ignored.
    """
    status = get_status_with_entity_type(db, status_id)
    if status is None:
        raise HTTPException(status_code=404, detail="Status not found")

    tuning_case = is_tuning_case(entity_type, target_type)
    if tuning_case and not is_tuning_status(status):
        raise HTTPException(
            status_code=400,
            detail=(
                f"A Test annotation targeting a metric is a metric tuning judgement, which "
                f"takes the 'Accepted' or 'Rejected' status, not '{status.name}'."
            ),
        )
    if not tuning_case and is_tuning_status(status):
        raise HTTPException(
            status_code=400,
            detail=(
                f"'{status.name}' is a metric tuning status, which only a Test annotation "
                f"targeting a metric takes. Use 'Pass' or 'Fail'."
            ),
        )


def _refuse_new_tuning_case(entity_type: str, target_type: str | None) -> None:
    # Tuning also records the verdict a judgement was made against, which only its own
    # endpoints write; one filed here would read as stale the moment it landed.
    if is_tuning_case(entity_type, target_type):
        raise HTTPException(
            status_code=400,
            detail=(
                "A Test annotation targeting a metric is a metric tuning judgement. "
                "Record it through POST /metrics/{metric_id}/tuning/cases/{case_id}/annotate."
            ),
        )


def _snapshot_original_status(db: Session, parent) -> None:
    """Record the automated verdict before the first annotation overwrites it.

    Without it ``matches_annotation`` would compare an annotation against a status
    the annotation itself just set, and every override would look like agreement.
    """
    if parent.original_status_id is not None:
        return
    # Without metrics a trace's status is an earlier human verdict, not an automated one.
    if isinstance(parent, models.Trace) and not has_metrics(parent):
        return
    current = getattr(parent, "status_id", None) or getattr(parent, "trace_metrics_status_id", None)
    if current is not None:
        parent.original_status_id = current
        db.flush()


def _validate_requirement(db: Session, requirement_id: uuid.UUID | None) -> None:
    # The ambient tenant filter keeps another org's requirement out of reach.
    if requirement_id is not None and not get_requirement_names(db, [requirement_id]):
        raise HTTPException(status_code=404, detail="Requirement not found")


def _default_requirement(db: Session, parent) -> uuid.UUID | None:
    """A test result's annotation is an example of its test's requirement unless told otherwise."""
    if isinstance(parent, models.TestResult) and parent.test_id is not None:
        return get_test_requirement_id(db, parent.test_id)
    return None


def _commit(db: Session, parent) -> None:
    # Explicit commit: FastAPI's dependency cleanup would otherwise race the next
    # request. Cache invalidation follows it so no reader repopulates stale rows.
    db.commit()
    test_run_id = getattr(parent, "test_run_id", None)
    if test_run_id is not None:
        get_verdict_matrix_cache().invalidate(str(test_run_id))


def _org_id(current_user: models.User) -> str | None:
    return str(current_user.organization_id) if current_user.organization_id else None


def _fetch(db: Session, annotation_id: uuid.UUID, current_user: models.User):
    return annotation_crud.get_annotation(
        db,
        annotation_id,
        organization_id=_org_id(current_user),
        user_id=str(current_user.id),
    )


def _require(db: Session, annotation_id: uuid.UUID, current_user: models.User):
    annotation = _fetch(db, annotation_id, current_user)
    if annotation is None:
        raise HTTPException(status_code=404, detail="Annotation not found")
    return annotation


def create_annotation(
    db: Session,
    data: schemas.AnnotationCreate,
    current_user: models.User,
) -> models.Annotation:
    entity_type = EntityType.get_value(data.entity_type)
    # The schema guarantees exactly one of the two, and the hex is Trace-only.
    entity_id = data.entity_id or _resolve_trace_id(db, data.trace_id)
    parent = _load_parent(db, entity_type, entity_id)
    target = data.target
    target_type = target.type if target else ENTITY_LEVEL_TARGETS[entity_type]
    _refuse_new_tuning_case(entity_type, target_type)
    _validate_status(db, data.status_id, entity_type, target_type)
    _validate_requirement(db, data.requirement_id)

    annotation = annotation_crud.create_annotation(
        db,
        {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "target_type": target_type,
            "target_reference": target.reference if target else None,
            "status_id": data.status_id,
            "comments": data.comments,
            "attributes": data.attributes,
            "requirement_id": data.requirement_id or _default_requirement(db, parent),
            "resolved": data.resolved,
            "resolved_at": datetime.now(timezone.utc) if data.resolved else None,
            "resolved_by_id": current_user.id if data.resolved else None,
        },
        organization_id=_org_id(current_user),
        user_id=str(current_user.id),
    )

    if isinstance(parent, _OVERRIDABLE):
        _snapshot_original_status(db, parent)
        apply_override(db, parent, annotation)

    _commit(db, parent)
    return _fetch(db, annotation.id, current_user)


def update_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    data: schemas.AnnotationUpdate,
    current_user: models.User,
) -> models.Annotation:
    annotation = _require(db, annotation_id, current_user)
    old_target = (annotation.target_type, annotation.target_reference)
    old_status_id, old_updated_at = annotation.status_id, annotation.updated_at

    fields = data.model_dump(exclude_unset=True)
    target = fields.pop("target", None)
    if target:
        if is_tuning_case(annotation.entity_type, annotation.target_type):
            # Its stored judged verdict belongs to the metric it names.
            raise HTTPException(
                status_code=400,
                detail=(
                    "A metric tuning judgement cannot be retargeted; change its decision instead."
                ),
            )
        _refuse_new_tuning_case(annotation.entity_type, target["type"])
    if data.status_id is not None or target:
        _validate_status(
            db,
            data.status_id or annotation.status_id,
            annotation.entity_type,
            target["type"] if target else annotation.target_type,
        )

    if fields.get("requirement_id") is not None:
        _validate_requirement(db, fields["requirement_id"])

    if target:
        fields["target_type"] = target["type"]
        fields["target_reference"] = target.get("reference")
    if data.resolved is not None and data.resolved != annotation.resolved:
        fields["resolved_at"] = datetime.now(timezone.utc) if data.resolved else None
        fields["resolved_by_id"] = current_user.id if data.resolved else None

    annotation_crud.update_annotation(db, annotation_id, fields, _org_id(current_user))
    annotation = _require(db, annotation_id, current_user)

    parent = _load_parent(db, annotation.entity_type, annotation.entity_id)
    new_target = (annotation.target_type, annotation.target_reference)
    if (annotation.status_id, new_target) == (old_status_id, old_target):
        # The annotation updated last decides, so resolving or rewording an older one
        # must not put it ahead of a newer verdict.
        annotation.updated_at = old_updated_at
    elif isinstance(parent, _OVERRIDABLE):
        if new_target != old_target:
            revert_override(db, parent, old_target[0], old_target[1], annotation_id)
        apply_override(db, parent, annotation)

    _commit(db, parent)
    return _fetch(db, annotation_id, current_user)


def delete_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    current_user: models.User,
) -> models.Annotation:
    annotation = _require(db, annotation_id, current_user)
    parent = _load_parent(db, annotation.entity_type, annotation.entity_id)

    if isinstance(parent, _OVERRIDABLE):
        revert_override(
            db, parent, annotation.target_type, annotation.target_reference, annotation_id
        )

    deleted = annotation_crud.delete_annotation(db, annotation_id, _org_id(current_user))
    _commit(db, parent)
    return deleted
