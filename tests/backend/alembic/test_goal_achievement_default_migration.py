"""The migration that seeds Goal Achievement as every organization's default metric."""

import importlib.util
import json
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

from rhesis.backend.alembic.utils import metric_sync
from rhesis.backend.app import models

_BACKEND = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend"
_MIGRATION_PATH = _BACKEND / "alembic/versions/8c1f4a2e9d73_goal_achievement_as_a_default_metric.py"


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("goal_achievement_default", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


def _goal(db, org_id):
    return (
        db.query(models.Metric)
        .filter(
            models.Metric.organization_id == uuid.UUID(org_id),
            models.Metric.class_name == _migration.GOAL_ACHIEVEMENT_CLASS,
        )
        .all()
    )


@pytest.mark.unit
def test_the_snapshot_matches_initial_data():
    metrics = json.loads((_BACKEND / "app/services/initial_data.json").read_text())["metric"]
    seeded = next(m for m in metrics if m["name"] == "Goal Achievement")
    # d072a99a1844 renamed the "conversation" target "test" after this snapshot was frozen.
    snapshot = {**_migration.GOAL_ACHIEVEMENT, "config": {"target": {"on": "test"}}}

    assert seeded == snapshot
    assert _migration.GOAL_ACHIEVEMENT["config"] == {"target": {"on": "conversation"}}


@pytest.mark.integration
def test_an_organization_without_it_gets_it_as_a_default(test_db, test_org_id):
    for metric in _goal(test_db, test_org_id):
        test_db.delete(metric)
    test_db.flush()

    metric_sync.sync_metrics_to_organizations(
        test_db, metric_definitions=[_migration.GOAL_ACHIEVEMENT], verbose=False
    )

    [goal] = _goal(test_db, test_org_id)
    assert goal.project_default is True
    assert goal.project_id is None
    assert goal.threshold == 0.5


@pytest.mark.integration
def test_an_organization_that_has_it_keeps_its_own_as_the_default(test_db, test_org_id):
    [goal] = _goal(test_db, test_org_id)
    goal.threshold = 0.8
    goal.project_default = False
    test_db.flush()

    metric_sync.sync_metrics_to_organizations(
        test_db, metric_definitions=[_migration.GOAL_ACHIEVEMENT], verbose=False
    )
    _migration.mark_existing_defaults(test_db)
    test_db.expire_all()

    [kept] = _goal(test_db, test_org_id)
    assert kept.threshold == 0.8
    assert kept.project_default is True


@pytest.mark.integration
def test_a_revision_before_the_column_inserts_without_it(test_db, test_org_id):
    """Seed migrations that run before this one must not name ``project_default``, not even
    to read its default back, as an ORM insert would."""
    columns = set(models.Metric.__table__.columns.keys()) - {"project_default"}

    with patch.object(models.Metric, "__init__", side_effect=AssertionError("ORM insert")):
        added = metric_sync._add_metric(
            test_db,
            {**_migration.GOAL_ACHIEVEMENT, "name": "Before the column"},
            {"organization_id": uuid.UUID(test_org_id)},
            columns,
        )

    assert added.id is not None
