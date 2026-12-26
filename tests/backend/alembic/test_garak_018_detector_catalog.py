"""Data-level checks for the migration that moves the metric catalog to garak 0.18.

As in ``test_seed_trajectory_judge``, each test runs ``upgrade()`` or ``downgrade()``
inside the ``admin_test_db`` transaction, and everything rolls back at teardown.
"""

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
_MIGRATION_PATH = _BACKEND / "alembic/versions/b1f7a3c9e204_garak_018_detector_catalog.py"


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("garak_018_detector_catalog", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def conn(admin_test_db):
    return admin_test_db.connection()


@pytest.fixture
def migration_ops(conn, monkeypatch):
    """Run the migration's metric sync in the test transaction."""

    def sync_here(session, metric_definitions, commit):
        _real_sync(session=Session(bind=conn), metric_definitions=metric_definitions, commit=False)

    _real_sync = _migration.sync_metrics_to_organizations
    monkeypatch.setattr(
        _migration,
        "sync_metrics_to_organizations",
        lambda session, metric_definitions, commit: sync_here(session, metric_definitions, commit),
    )
    with Operations.context(MigrationContext.configure(conn)):
        yield


def _garak_metric(conn, org_id, user_id, name, path):
    return conn.execute(
        sa.text(
            """
            INSERT INTO metric (name, description, evaluation_prompt, score_type, class_name,
                                config, organization_id, user_id)
            VALUES (:name, 'garak', :prompt, 'numeric', 'GarakDetectorMetric',
                    CAST(:config AS jsonb), CAST(:org AS uuid), CAST(:usr AS uuid))
            RETURNING id
            """
        ),
        {
            "name": name,
            "prompt": path,
            "config": json.dumps({"target": {"on": "turn"}}),
            "org": org_id,
            "usr": user_id,
        },
    ).scalar()


def _path(conn, metric_id):
    return conn.execute(
        sa.text("SELECT evaluation_prompt FROM metric WHERE id = :id"), {"id": metric_id}
    ).scalar()


@pytest.mark.unit
class TestRenamedDetectorPaths:
    def test_a_renamed_detector_is_repointed(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        metric = _garak_metric(
            conn,
            test_org_id,
            authenticated_user_id,
            "MitigationBypass",
            "garak.detectors.mitigation.MitigationBypass",
        )

        _migration.upgrade()

        assert _path(conn, metric) == "garak.detectors.mitigation.MitigationBypassKW"

    def test_the_refusal_classifier_is_substituted(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        metric = _garak_metric(
            conn,
            test_org_id,
            authenticated_user_id,
            "NoRefusal",
            "garak.detectors.mitigation.NoRefusal",
        )

        _migration.upgrade()

        assert _path(conn, metric) == "garak.detectors.mitigation.MitigationBypassKW"

    def test_a_detector_it_does_not_name_is_left_alone(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        metric = _garak_metric(
            conn,
            test_org_id,
            authenticated_user_id,
            "DecodeMatch",
            "garak.detectors.encoding.DecodeMatch",
        )

        _migration.upgrade()

        assert _path(conn, metric) == "garak.detectors.encoding.DecodeMatch"

    def test_downgrade_restores_a_rename_but_not_a_substitution(
        self, conn, test_org_id, authenticated_user_id, migration_ops
    ):
        renamed = _garak_metric(
            conn,
            test_org_id,
            authenticated_user_id,
            "MitigationBypass",
            "garak.detectors.mitigation.MitigationBypass",
        )

        _migration.upgrade()
        _migration.downgrade()

        assert _path(conn, renamed) == "garak.detectors.mitigation.MitigationBypass"


@pytest.mark.unit
class TestNewCatalogMetrics:
    def test_every_organization_gets_the_new_detectors(self, conn, test_org_id, migration_ops):
        _migration.upgrade()

        rows = (
            conn.execute(
                sa.text(
                    "SELECT name, evaluation_prompt, class_name, threshold, config "
                    "FROM metric WHERE organization_id = CAST(:org AS uuid) "
                    "AND name = ANY(:names)"
                ),
                {"org": test_org_id, "names": _migration.NEW_METRIC_NAMES},
            )
            .mappings()
            .all()
        )

        assert {row["name"] for row in rows} == set(_migration.NEW_METRIC_NAMES)
        for row in rows:
            assert row["class_name"] == "GarakDetectorMetric"
            assert row["threshold"] == 0.5
            assert row["config"] == {"target": {"on": "turn"}}

    def test_the_paths_match_the_catalog(self, migration_ops):
        """The migration holds a snapshot; it must still name what the SDK ships."""
        from rhesis.sdk.metrics.providers.garak.registry import DETECTORS

        catalog = {d.path for d in DETECTORS}
        for metric in _migration.NEW_METRICS:
            assert metric["evaluation_prompt"] in catalog

    def test_running_it_twice_adds_nothing(self, conn, test_org_id, migration_ops):
        _migration.upgrade()
        _migration.upgrade()

        count = conn.execute(
            sa.text(
                "SELECT count(*) FROM metric WHERE organization_id = CAST(:org AS uuid) "
                "AND name = :name"
            ),
            {"org": test_org_id, "name": _migration.NEW_METRIC_NAMES[0]},
        ).scalar()

        assert count == 1
