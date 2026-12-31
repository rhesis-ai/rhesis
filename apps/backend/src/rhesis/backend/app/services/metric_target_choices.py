"""The metrics to offer for a target: those that can judge its kind first."""

from typing import List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric import get_metric_target_traits, get_metrics_in_order
from rhesis.backend.app.schemas.metric import named_expectations, supported_target_values


def metrics_for_target(
    db: Session,
    on: str,
    *,
    search: Optional[str],
    limit: int,
    organization_id: str,
    user_id: Optional[str],
) -> List[models.Metric]:
    """At most ``limit`` metrics whose name holds ``search``: the ones that can judge
    ``on`` first, then the rest, each by name. On a core install, by name only."""
    traits = get_metric_target_traits(db, search)

    def cannot_take(row) -> bool:
        supported = supported_target_values(
            row.class_name,
            ground_truth_required=bool(row.ground_truth_required),
            names=named_expectations(row),
            evaluation_examples=row.evaluation_examples,
            score_type=row.score_type,
        )
        return supported is not None and on not in supported

    # A stable sort keeps the name order within each group.
    chosen = sorted(traits, key=cannot_take)[:limit]
    return get_metrics_in_order(db, [row.id for row in chosen], organization_id, user_id)
