"""Turn an annotated exchange into a metric tuning case.

The case copies the conversation through the turn the annotation judged, or the whole
conversation for a metric that judges conversations. Like every tuning case
it carries no expected verdict (see ``metric_tuning.cases``): the reviewer judges
what the metric says about it after a run. The new case is remembered on the
annotation's ``attributes["tuning_cases"]``.
"""

import uuid
from typing import Optional

from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import EntityType
from rhesis.backend.app.crud.annotation import add_tuning_case_reference, get_annotation
from rhesis.backend.app.crud.metric import get_metric
from rhesis.backend.app.crud.test_result import get_test_results_with_tests
from rhesis.backend.app.schemas.annotation import AnnotationTuningCase, AnnotationTuningCaseCreate
from rhesis.backend.app.schemas.metric_tuning import (
    MetricTuningCaseCreate,
    MetricTuningCaseTurnWritten,
)
from rhesis.backend.app.services import metric_tuning
from rhesis.backend.app.services.annotation_exchange import conversations_for
from rhesis.backend.app.services.metric_tuning.payload import judges_conversation


def _tunable_metric(
    db: Session, metric_id: uuid.UUID, organization_id: str, user_id: str
) -> models.Metric:
    metric = get_metric(db, metric_id=metric_id, organization_id=organization_id, user_id=user_id)
    if metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")
    if not metric_tuning.is_tunable(metric):
        raise HTTPException(status_code=400, detail="Only custom metrics can be tuned.")
    return metric


def _tested_goal(db: Session, annotation: models.Annotation) -> Optional[str]:
    """The goal of the test an annotated result ran, if it had one."""
    if annotation.entity_type != EntityType.TEST_RESULT.value:
        return None
    result = get_test_results_with_tests(db, [annotation.entity_id]).get(annotation.entity_id)
    test = result.test if result is not None else None
    return test.goal if test is not None else None


def create_tuning_case_from_annotation(
    db: Session,
    annotation_id: uuid.UUID,
    body: AnnotationTuningCaseCreate,
    organization_id: str,
    user_id: str,
) -> AnnotationTuningCase:
    annotation = get_annotation(db, annotation_id, organization_id, user_id)
    if annotation is None:
        raise HTTPException(status_code=404, detail="Annotation not found")
    metric = _tunable_metric(db, body.metric_id, organization_id, user_id)

    whole = judges_conversation(metric)
    conversation = conversations_for(db, [annotation], whole=whole)[annotation.id]
    judged = conversation[-1] if conversation else (None, None)
    # An earlier turn the endpoint never answered is left out, not copied blank.
    turns = [
        (ask, reply) for ask, reply in conversation if (ask or "").strip() and (reply or "").strip()
    ]
    if not turns or turns[-1] != judged:
        raise HTTPException(
            status_code=400,
            detail="This annotation has no input and output to copy into a tuning case.",
        )

    try:
        case = metric_tuning.create_tuning_case(
            db,
            metric,
            MetricTuningCaseCreate(
                turns=[MetricTuningCaseTurnWritten(input=ask, reply=reply) for ask, reply in turns],
                goal=_tested_goal(db, annotation) if whole else None,
            ),
            organization_id,
            user_id,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    add_tuning_case_reference(db, annotation, metric.id, case.id)
    db.commit()
    return AnnotationTuningCase(metric_id=metric.id, case_id=case.id)
