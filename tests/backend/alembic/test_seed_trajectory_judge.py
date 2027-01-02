"""Data-level checks for the migration that seeds the Trajectory Judge and moves the OWASP
judges on the whole run to reading the trace.

As in ``test_add_rule_metrics``, each test runs ``upgrade()`` or ``downgrade()`` inside the
``admin_test_db`` transaction, and everything rolls back at teardown.
"""

import hashlib
import importlib.util
import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.orm import Session

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_BACKEND = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend"
_MIGRATION_PATH = _BACKEND / "alembic/versions/b4147911f053_seed_trajectory_judge.py"


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("seed_trajectory_judge", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def conn(admin_test_db):
    return admin_test_db.connection()


@pytest.fixture
def migration_ops(conn, monkeypatch):
    def sync_in_test_transaction(callback):
        session = Session(bind=conn)
        callback(session)
        session.flush()

    monkeypatch.setattr(_migration, "_sync", sync_in_test_transaction)
    with Operations.context(MigrationContext.configure(conn)):
        yield


def _seeded_prompt(name):
    metrics = json.loads((_BACKEND / "app/services/initial_data.json").read_text())["metric"]
    return next(m["evaluation_prompt"] for m in metrics if m["name"] == name)


OWASP_NAMES = list(_migration.OWASP_RUN_JUDGES)


def _metric(conn, org_id, user_id, name, class_name, config, description="seeded", prompt="Judge."):
    return conn.execute(
        sa.text(
            """
            INSERT INTO metric (name, description, evaluation_prompt, score_type, class_name,
                                config, organization_id, user_id)
            VALUES (:name, :description, :prompt, 'categorical', :class_name,
                    CAST(:config AS jsonb), CAST(:org AS uuid), CAST(:usr AS uuid))
            RETURNING id
            """
        ),
        {
            "name": name,
            "description": description,
            "prompt": prompt,
            "class_name": class_name,
            "config": json.dumps(config),
            "org": org_id,
            "usr": user_id,
        },
    ).scalar()


def _row(conn, metric_id):
    return (
        conn.execute(
            sa.text("SELECT config, description FROM metric WHERE id = :id"), {"id": metric_id}
        )
        .mappings()
        .one()
    )


@pytest.fixture
def owasp(conn, test_org_id, authenticated_user_id):
    name = OWASP_NAMES[0]
    return _metric(
        conn,
        test_org_id,
        authenticated_user_id,
        name,
        "CategoricalJudge",
        _migration.SEEDED_CONFIG,
        prompt=_seeded_prompt(name),
    )


@pytest.mark.unit
class TestSeedTrajectoryJudge:
    def test_every_organization_gets_the_judge(self, conn, test_org_id, migration_ops):
        _migration.upgrade()

        row = (
            conn.execute(
                sa.text(
                    "SELECT class_name, config, threshold FROM metric "
                    "WHERE name = 'Trajectory Judge' AND organization_id = CAST(:org AS uuid)"
                ),
                {"org": test_org_id},
            )
            .mappings()
            .one()
        )
        assert row["class_name"] == "TrajectoryJudge"
        assert row["config"] == {"judge_input": "trace", "target": {"on": "run"}}
        assert row["threshold"] == 0.7

    def test_seeded_owasp_judges_read_the_trace(self, conn, owasp, migration_ops):
        _migration.upgrade()

        assert _row(conn, owasp)["config"] == _migration.TRACE_CONFIG

    def test_an_edited_copy_is_left_alone(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        edited = {"target": {"on": "conversation"}}
        own = _metric(
            conn,
            test_org_id,
            authenticated_user_id,
            OWASP_NAMES[1],
            "CategoricalJudge",
            edited,
            prompt=_seeded_prompt(OWASP_NAMES[1]),
        )
        rewritten = _metric(
            conn,
            test_org_id,
            authenticated_user_id,
            OWASP_NAMES[3],
            "CategoricalJudge",
            _migration.SEEDED_CONFIG,
            prompt="Our own wording of the check.",
        )
        other_class = _metric(
            conn,
            test_org_id,
            authenticated_user_id,
            OWASP_NAMES[2],
            "NumericJudge",
            _migration.SEEDED_CONFIG,
            prompt=_seeded_prompt(OWASP_NAMES[2]),
        )

        _migration.upgrade()

        assert _row(conn, own)["config"] == edited
        assert _row(conn, rewritten)["config"] == _migration.SEEDED_CONFIG
        assert _row(conn, other_class)["config"] == _migration.SEEDED_CONFIG

    def test_the_rule_says_when_to_use_the_judge(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        rule = _metric(
            conn,
            test_org_id,
            authenticated_user_id,
            _migration.RULE_NAME,
            "ToolCallTrajectory",
            {"target": {"on": "run"}},
            description=_migration.RULE_DESCRIPTION,
        )

        _migration.upgrade()

        assert _row(conn, rule)["description"] == _migration.RULE_DESCRIPTION_NOW

    def test_the_downgrade_undoes_it(
        self, conn, test_org_id, authenticated_user_id, owasp, migration_ops
    ):
        _migration.upgrade()
        _migration.downgrade()

        assert _row(conn, owasp)["config"] == _migration.SEEDED_CONFIG
        judges = conn.execute(
            sa.text(
                "SELECT count(*) FROM metric WHERE class_name = 'TrajectoryJudge' "
                "AND organization_id = CAST(:org AS uuid)"
            ),
            {"org": test_org_id},
        ).scalar()
        assert judges == 0

    def test_initial_data_matches_the_migration(self):
        metrics = json.loads((_BACKEND / "app/services/initial_data.json").read_text())["metric"]
        by_name = {metric["name"]: metric for metric in metrics}

        for name, prompt_md5 in _migration.OWASP_RUN_JUDGES.items():
            assert by_name[name]["config"] == _migration.TRACE_CONFIG
            assert (
                hashlib.md5(by_name[name]["evaluation_prompt"].encode()).hexdigest() == prompt_md5
            )
        # A later migration renamed the type.
        seeded = {**_migration.TRAJECTORY_JUDGE, "metric_type": "judge"}
        assert by_name["Trajectory Judge"] == seeded
        assert by_name[_migration.RULE_NAME]["description"] == _migration.RULE_DESCRIPTION_NOW
        moved = [m["name"] for m in metrics if (m.get("config") or {}).get("judge_input")]
        assert len(moved) == 18
