"""A metric target read from a description, against a project's latest traces.

The traces are read as the preview reads them, so the catalogue the model sees, the checks on
its answer, the per-phrase counts and the preview all come from the same traces.
"""

from typing import Any, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.schemas.metric import (
    TargetDescribeRequest,
    TargetDescription,
    read_target,
)
from rhesis.backend.app.services.telemetry.target_preview import preview_on, recent_traces


def describe_target(
    db: Session,
    model: Any,
    organization_id: str,
    user_id: str,
    project_id: str,
    body: TargetDescribeRequest,
) -> TargetDescription:
    """Read ``body.description`` as a target with ``model`` over the project's latest traces
    (or one endpoint's), and preview it on the same traces.

    Raises the SDK's ``NoTracesToRead`` when there are none, ``DescriptionRejected`` when the
    model's answer broke its schema twice, and ``RuntimeError`` when the model failed."""
    from rhesis.sdk.metrics.target_description import DescriptionRejected
    from rhesis.sdk.metrics.target_description import describe_target as read_description

    endpoint_id: Optional[UUID] = body.endpoint_id
    with temporary_project_scope(db, organization_id, user_id, project_id):
        traces = recent_traces(db, project_id, body.traces, organization_id, endpoint_id)
    read = [trace for trace in traces if trace is not None]
    described = read_description(body.description, read, model)
    target = described.target
    if target is not None:
        # The platform's own check, as a save would run it.
        try:
            target = read_target(target.to_config())
        except ValueError as e:
            raise DescriptionRejected(str(e)) from e
    return TargetDescription(
        target=target.to_config() if target is not None else None,
        target_summary=target.describe() if target is not None else None,
        readings=[reading.model_dump() for reading in described.readings],
        not_mapped=[phrase.model_dump() for phrase in described.not_mapped],
        traces=described.traces,
        problem=described.problem,
        # The same traces the readings counted, so their numbers agree.
        preview=preview_on(read, target) if target is not None else None,
    )
