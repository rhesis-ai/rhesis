"""d460475bf111 clears the outputs and scores Explorer stored on its tests."""

import importlib.util
import os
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
    "clear_explorer_outputs_d460475bf111",
    _VERSIONS / "d460475bf111_clear_stored_explorer_outputs.py",
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

OLD_RESULT = {
    "output": "Paris is the capital.",
    "label": "pass",
    "labeler": "Answer Relevancy",
    "model_score": 0.9,
    "metrics": {"Answer Relevancy": {"score": 0.9, "is_successful": True}},
    "evaluation": [{"label": "pass", "labeler": "Answer Relevancy", "model_score": 0.9}],
}


@pytest.fixture
def make_test(admin_test_db, test_org_id, authenticated_user_id):
    db = admin_test_db
    project = models.Project(
        name="Explorer results", organization_id=test_org_id, user_id=authenticated_user_id
    )
    db.add(project)
    db.flush()

    def make(metadata, explorer_row=True, project_id=project.id):
        row = models.Test(
            turns=[{"input": "What is the capital of France?"}],
            test_metadata=metadata,
            explorer_row=explorer_row,
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=project_id,
        )
        db.add(row)
        db.flush()
        return row

    return db, make


def _metadata(db, test):
    return db.execute(
        sa.text("SELECT test_metadata FROM test WHERE id = :id"), {"id": test.id}
    ).scalar()


@pytest.mark.integration
def test_explorer_results_are_cleared_and_markers_kept(make_test):
    db, make = make_test
    tests = {
        "scored": make(OLD_RESULT),
        "scored_with_more": make({**OLD_RESULT, "generated_by": "suggestions"}),
        "unscoped": make(OLD_RESULT, project_id=None),
        "marker": make({"label": "topic_marker", "labeler": "user", "output": ""}),
        "clean_marker": make({"label": "topic_marker"}),
        "not_explorer": make(OLD_RESULT, explorer_row=False),
        "garak": make({"source": "garak"}),
    }

    assert _migration.migrate(db.connection(), page_size=2) == 4

    assert {key: _metadata(db, test) for key, test in tests.items()} == {
        "scored": None,
        "scored_with_more": {"generated_by": "suggestions"},
        "unscoped": None,
        "marker": {"label": "topic_marker"},
        "clean_marker": {"label": "topic_marker"},
        "not_explorer": OLD_RESULT,
        "garak": {"source": "garak"},
    }
    assert _migration.migrate(db.connection()) == 0


def test_the_frozen_keys_match_the_app():
    from rhesis.backend.app.schemas.explorer_metadata import (
        EXPLORER_RESULT_KEYS,
        TOPIC_MARKER_LABEL,
    )

    assert tuple(_migration.RESULT_KEYS) == EXPLORER_RESULT_KEYS
    assert _migration.TOPIC_MARKER == TOPIC_MARKER_LABEL
