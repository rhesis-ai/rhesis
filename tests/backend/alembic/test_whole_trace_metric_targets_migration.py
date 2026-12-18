"""5c2e8f1a9b3d gives conversation and run metric rows stored as a turn's their target."""

import importlib.util
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "whole_trace_targets_5c2e8f1a9b3d", _VERSIONS / "5c2e8f1a9b3d_whole_trace_metric_targets.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)


@pytest.fixture
def scope(admin_test_db, test_org_id, authenticated_user_id):
    db = admin_test_db
    project = models.Project(
        name="Targets", organization_id=test_org_id, user_id=authenticated_user_id
    )
    db.add(project)
    db.flush()
    own = dict(organization_id=test_org_id, user_id=authenticated_user_id, project_id=project.id)

    def metric(name, class_name, config=None):
        row = models.Metric(
            name=name,
            class_name=class_name,
            config=config,
            evaluation_prompt="Judge.",
            score_type="numeric",
            **own,
        )
        db.add(row)
        db.flush()
        return row

    def result(test_spec=None):
        row = models.TestResult(test_spec=test_spec, **own)
        db.add(row)
        db.flush()
        return row

    def row(result, name, metric_id=None, level="metric", unit_index=None):
        stored = models.MetricResult(
            organization_id=test_org_id,
            project_id=project.id,
            source="test",
            level=level,
            metric_id=metric_id,
            metric_name=name,
            target="turn",
            test_result_id=result.id,
            unit_index=unit_index,
            occurred_at=datetime.now(timezone.utc),
        )
        db.add(stored)
        db.flush()
        return stored

    return db, metric, result, row


def _target(db, row):
    return db.execute(
        sa.text("SELECT target FROM metric_result WHERE id = :id"), {"id": row.id}
    ).scalar()


@pytest.mark.integration
def test_whole_trace_rows_get_their_metrics_target(scope):
    db, metric, result, row = scope
    goal = metric("Goal", "GoalAchievementJudge")
    judged_run = metric("Run judge", "NumericJudge", {"target": {"on": "run"}})
    per_turn = metric("Per turn", "NumericJudge")
    own_turn = metric("Own turn", "GoalAchievementJudge", {"target": "turn"})
    test_metric = str(uuid.uuid4())
    spec = {
        "turns": [{"input": "Hi"}],
        "metrics": [
            {"id": test_metric, "name": "Inline", "class_name": "TrajectoryJudge"},
        ],
    }
    first, second = result(spec), result()
    rows = {
        "goal": row(first, "Goal", goal.id),
        "run": row(first, "Run judge", judged_run.id),
        "turn": row(first, "Per turn", per_turn.id),
        "own_turn": row(first, "Own turn", own_turn.id),
        "inline": row(first, "Inline", uuid.UUID(test_metric)),
        "unnamed_goal": row(second, "Goal Achievement"),
        "posted": row(second, "Something posted"),
    }
    units = row(second, "Run judge", judged_run.id)
    row(second, "Run judge", judged_run.id, level="unit", unit_index=0)

    assert _migration.migrate(db.connection()) == 4

    targets = {key: _target(db, stored) for key, stored in rows.items()}
    assert targets == {
        "goal": "conversation",
        "run": "run",
        "turn": "turn",
        "own_turn": "turn",
        "inline": "run",
        "unnamed_goal": "conversation",
        "posted": "turn",
    }
    # A row with unit rows judged turns.
    assert _target(db, units) == "turn"
    assert _migration.migrate(db.connection()) == 0
