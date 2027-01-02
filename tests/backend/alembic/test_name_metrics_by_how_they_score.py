"""Data-level checks for the migration that names metrics by how they score.

Each test seeds rows inside the ``admin_test_db`` transaction and runs ``upgrade()``.
Everything rolls back at teardown.
"""

import importlib.util
import os
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from rhesis.backend.app.schemas.metric import metric_type_of

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "e7b2c4d8f1a6_name_metrics_by_how_they_score.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("metric_types_under_test", _MIGRATION_PATH)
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
def lookup(conn, test_org_id):
    def _lookup(type_name, value):
        row = {"name": type_name, "value": value, "org": test_org_id}
        found = conn.execute(
            sa.text(
                "SELECT id FROM type_lookup WHERE type_name = :name AND type_value = :value "
                "AND organization_id = CAST(:org AS uuid) LIMIT 1"
            ),
            row,
        ).scalar()
        return (
            found
            or conn.execute(
                sa.text(
                    "INSERT INTO type_lookup (type_name, type_value, organization_id) "
                    "VALUES (:name, :value, CAST(:org AS uuid)) RETURNING id"
                ),
                row,
            ).scalar()
        )

    return _lookup


@pytest.fixture
def before(conn, test_org_id):
    """The organization's types as they were before this revision."""
    for new, old in (("judge", "custom-prompt"), ("code", "custom-code")):
        conn.execute(
            sa.text(
                "UPDATE type_lookup SET type_value = :old WHERE type_name = 'MetricType' "
                "AND type_value = :new AND organization_id = CAST(:org AS uuid)"
            ),
            {"old": old, "new": new, "org": test_org_id},
        )


@pytest.fixture
def make_metric(conn, lookup, test_org_id, authenticated_user_id):
    def _make(class_name, backend="custom", metric_type=None, score_type="numeric", project=None):
        return conn.execute(
            sa.text(
                """
                INSERT INTO metric (name, evaluation_prompt, score_type, class_name,
                                    metric_type_id, backend_type_id, project_id,
                                    organization_id, user_id)
                VALUES (:name, 'p', :score_type, :class_name, :type_id, :backend_id, :project,
                        CAST(:org AS uuid), CAST(:usr AS uuid))
                RETURNING id
                """
            ),
            {
                "name": f"metric {uuid.uuid4().hex[:8]}",
                "score_type": score_type,
                "class_name": class_name,
                "type_id": metric_type and lookup("MetricType", metric_type),
                "backend_id": backend and lookup("BackendType", backend),
                "project": project,
                "org": test_org_id,
                "usr": authenticated_user_id,
            },
        ).scalar()

    return _make


@pytest.fixture
def make_project(conn, test_org_id, authenticated_user_id):
    def _make():
        return conn.execute(
            sa.text(
                "INSERT INTO project (name, organization_id, user_id) "
                "VALUES ('p', CAST(:org AS uuid), CAST(:usr AS uuid)) RETURNING id"
            ),
            {"org": test_org_id, "usr": authenticated_user_id},
        ).scalar()

    return _make


def _row(conn, metric_id):
    return tuple(
        conn.execute(
            sa.text(
                "SELECT m.class_name, t.type_value FROM metric m "
                "LEFT JOIN type_lookup t ON t.id = m.metric_type_id WHERE m.id = :id"
            ),
            {"id": metric_id},
        ).one()
    )


def _types(conn, org_id):
    rows = conn.execute(
        sa.text(
            "SELECT type_value FROM type_lookup WHERE type_name = 'MetricType' "
            "AND organization_id = CAST(:org AS uuid)"
        ),
        {"org": org_id},
    )
    return sorted(row[0] for row in rows)


@pytest.mark.unit
@pytest.mark.usefixtures("before", "migration_ops")
class TestNameMetricsByHowTheyScore:
    @pytest.mark.parametrize(
        "class_name, backend, stored, expected",
        [
            ("NumericJudge", "custom", "custom-prompt", ("Judge", "judge")),
            ("CategoricalJudge", "custom", "rag", ("Judge", "judge")),
            ("ConversationalJudge", "rhesis", "classification", ("Judge", "judge")),
            ("NumericJudge", None, None, ("Judge", "judge")),
            (None, "custom", "grading", (None, "judge")),
            ("GoalAchievementJudge", "rhesis", "api-call", ("GoalAchievementJudge", "judge")),
            ("FieldRule", "rhesis", "custom-code", ("FieldRule", "rule")),
            ("CodeMetric", "rhesis", "custom-prompt", ("CodeMetric", "code")),
            ("my_check", "sdk", "custom-code", ("my_check", "code")),
            ("DeepEvalBias", "deepeval", "generation", ("DeepEvalBias", "framework")),
            ("DeepEvalBias", "custom", None, ("DeepEvalBias", "framework")),
            ("DeepTeamSafety", None, None, ("DeepTeamSafety", "framework")),
            ("mitigation.Bypass", "garak", "framework", ("mitigation.Bypass", "framework")),
        ],
    )
    def test_a_metric_gets_the_type_the_server_would_set(
        self, conn, make_metric, class_name, backend, stored, expected
    ):
        metric = make_metric(class_name, backend, stored)

        _migration.upgrade()

        assert _row(conn, metric) == expected
        assert metric_type_of(expected[0], backend) == expected[1]

    def test_a_score_judge_called_categorical_keeps_giving_a_score(self, conn, make_metric):
        metric = make_metric("NumericJudge", score_type="categorical")
        category = make_metric("CategoricalJudge", score_type="categorical")

        _migration.upgrade()

        kinds = [
            conn.execute(
                sa.text("SELECT score_type FROM metric WHERE id = :id"), {"id": found}
            ).scalar()
            for found in (metric, category)
        ]
        assert kinds == ["numeric", "categorical"]

    def test_only_the_four_types_are_left(self, conn, lookup, test_org_id):
        for value in _migration.RETIRED:
            lookup("MetricType", value)

        _migration.upgrade()

        assert _types(conn, test_org_id) == ["code", "framework", "judge", "rule"]

    def test_metrics_move_to_a_judge_type_that_is_there_already(
        self, conn, lookup, make_metric, test_org_id
    ):
        metric = make_metric("NumericJudge", metric_type="custom-prompt")
        lookup("MetricType", "judge")

        _migration.upgrade()

        assert _row(conn, metric) == ("Judge", "judge")
        assert _types(conn, test_org_id) == ["code", "framework", "judge", "rule"]

    def test_a_metric_in_a_project(self, conn, make_metric, make_project):
        project = make_project()
        metric = make_metric("CategoricalJudge", metric_type="rag", project=project)

        _migration.upgrade()

        assert _row(conn, metric) == ("Judge", "judge")

    def test_metrics_never_get_another_projects_type(
        self, conn, make_metric, make_project, test_org_id
    ):
        conn.execute(
            sa.text(
                "UPDATE type_lookup SET project_id = :project WHERE type_name = 'MetricType' "
                "AND organization_id = CAST(:org AS uuid)"
            ),
            {"project": make_project(), "org": test_org_id},
        )
        metrics = [
            make_metric("NumericJudge", metric_type="custom-prompt", project=project)
            for project in (None, make_project())
        ]

        _migration.upgrade()

        for metric in metrics:
            assert _row(conn, metric) == ("Judge", "judge")
            owner = conn.execute(
                sa.text(
                    "SELECT t.project_id FROM metric m JOIN type_lookup t "
                    "ON t.id = m.metric_type_id WHERE m.id = :id"
                ),
                {"id": metric},
            ).scalar()
            assert owner is None

    def test_the_downgrade_puts_the_names_back(self, conn, make_metric):
        score = make_metric("NumericJudge", metric_type="custom-prompt")
        category = make_metric(
            "CategoricalJudge", metric_type="custom-prompt", score_type="categorical"
        )
        code = make_metric("my_check", "sdk", "custom-code")

        _migration.upgrade()
        _migration.downgrade()

        assert _row(conn, score) == ("NumericJudge", "custom-prompt")
        assert _row(conn, category) == ("CategoricalJudge", "custom-prompt")
        assert _row(conn, code) == ("my_check", "custom-code")
