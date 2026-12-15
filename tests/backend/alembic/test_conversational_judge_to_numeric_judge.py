"""Data-level checks for the migration that turns ConversationalJudge metrics into NumericJudge.

Each test seeds rows inside the ``admin_test_db`` transaction and runs ``upgrade()``.
Everything rolls back at teardown.
"""

import importlib.util
import json
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "d8e2a4c6f1b9_conversational_judge_to_numeric_judge.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("judge_class_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def conn(admin_test_db):
    return admin_test_db.connection()


@pytest.fixture
def migration_ops(conn):
    with Operations.context(MigrationContext.configure(conn)):
        yield


@pytest.fixture
def make_metric(conn, test_org_id, authenticated_user_id):
    def _make(class_name, prompt="Judge the tone", steps=None, config=None):
        return conn.execute(
            sa.text(
                """
                INSERT INTO metric (name, evaluation_prompt, evaluation_steps, score_type,
                                    class_name, config, organization_id, user_id)
                VALUES (:name, :prompt, :steps, 'numeric', :class_name, CAST(:config AS jsonb),
                        CAST(:org AS uuid), CAST(:usr AS uuid))
                RETURNING id
                """
            ),
            {
                "name": f"metric {uuid.uuid4().hex[:8]}",
                "prompt": prompt,
                "steps": steps,
                "class_name": class_name,
                "config": json.dumps(config) if config is not None else None,
                "org": test_org_id,
                "usr": authenticated_user_id,
            },
        ).scalar()

    return _make


def _row(conn, metric_id):
    return (
        conn.execute(
            sa.text(
                "SELECT class_name, evaluation_prompt, evaluation_steps, reasoning, config "
                "FROM metric WHERE id = :id"
            ),
            {"id": metric_id},
        )
        .mappings()
        .one()
    )


@pytest.mark.unit
class TestConversationalJudgeToNumericJudge:
    def test_a_conversational_judge_becomes_a_numeric_judge_of_the_conversation(
        self, conn, make_metric, migration_ops
    ):
        metric = make_metric(
            "ConversationalJudge",
            steps="  Read every turn.\n",
            config={"target": {"on": "conversation"}, "judge_input": "input_output"},
        )

        _migration.upgrade()

        row = _row(conn, metric)
        assert row["class_name"] == "NumericJudge"
        assert row["evaluation_prompt"] == "Judge the tone"
        assert row["evaluation_steps"] == "  Read every turn.\n"
        assert row["config"] == {
            "target": {"on": "conversation"},
            "judge_input": "input_output",
        }

    def test_empty_fields_get_the_text_the_old_prompt_used(self, conn, make_metric, migration_ops):
        metric = make_metric("ConversationalJudge", prompt=" ")

        _migration.upgrade()

        row = _row(conn, metric)
        assert row["evaluation_prompt"] == _migration.DEFAULT_CRITERIA
        assert row["evaluation_steps"] == _migration.DEFAULT_STEPS
        assert row["reasoning"] == _migration.DEFAULT_REASONING
        assert row["config"] == {"target": {"on": "conversation"}}

    def test_other_classes_are_left_alone(self, conn, make_metric, migration_ops):
        goal = make_metric("GoalAchievementJudge", config={"target": {"on": "conversation"}})
        turn = make_metric("NumericJudge", config={"target": {"on": "turn"}})

        _migration.upgrade()

        assert _row(conn, goal)["class_name"] == "GoalAchievementJudge"
        assert _row(conn, goal)["evaluation_steps"] is None
        assert _row(conn, turn)["config"] == {"target": {"on": "turn"}}
