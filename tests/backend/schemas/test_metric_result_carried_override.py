"""A reviewer's verdict a re-score carried is flagged only when its new judge reached the
other verdict."""

import uuid
from datetime import datetime, timezone

import pytest

from rhesis.backend.app.schemas.metric_result import MetricResultRead


def _row(automated, reviewer, carried=True):
    override = {"original_value": automated, **({"carried_from": "row-1"} if carried else {})}
    return MetricResultRead(
        id=uuid.uuid4(),
        source="test",
        level="metric",
        metric_name="Accuracy",
        is_successful=reviewer,
        automated_success=automated,
        has_override=True,
        override=override,
        occurred_at=datetime.now(timezone.utc),
    )


@pytest.mark.parametrize(
    "automated, reviewer, carried, flagged",
    [
        (False, True, True, True),
        (True, True, True, False),
        (None, True, True, False),
        (False, True, False, False),
    ],
    ids=["disagrees", "agrees", "inconclusive judge", "not carried"],
)
def test_override_disagrees(automated, reviewer, carried, flagged):
    assert _row(automated, reviewer, carried).override_disagrees is flagged
