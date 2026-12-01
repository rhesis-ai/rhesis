"""The migration that moves project-less SDK metrics into a project.

Runs as the suite's RLS-enforced role, so test sets in a project are only seen when
the migration binds that project. Each test uses a fresh organization so its project
count is known.
"""

import importlib.util
import json
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.ee.rbac._rbac_helpers import _create_org, _create_project, _create_user
from tests.backend.fixtures.rls import TEST_GUC_KEY, scope_to_org, scope_to_project

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "c3f8a1d6e9b2_move_sdk_metrics_into_projects.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("move_sdk_metrics_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def migration_ops(test_db):
    with Operations.context(MigrationContext.configure(test_db.connection())):
        yield


class _Org:
    def __init__(self, db):
        self.db = db
        self.id = _create_org(db)
        self.user = _create_user(db, self.id)
        self.sdk_type = self._insert(
            "INSERT INTO type_lookup (organization_id, user_id, type_name, type_value) "
            "VALUES (:org, :usr, 'BackendType', 'sdk') RETURNING id"
        )

    def _insert(self, sql, scope=None, **params):
        scope_to_org(self.db, self.id)
        scope_to_project(self.db, scope)
        params.setdefault("project", scope)
        row_id = (
            self.db.connection()
            .execute(sa.text(sql), {"org": str(self.id), "usr": str(self.user), **params})
            .scalar()
        )
        scope_to_project(self.db, None)
        return row_id

    def project(self):
        return str(_create_project(self.db, self.id))

    def delete_project(self, project):
        scope_to_org(self.db, self.id)
        self.db.connection().execute(
            sa.text("UPDATE project SET deleted_at = now() WHERE id = CAST(:id AS uuid)"),
            {"id": project},
        )

    def metric(self, name, project=None, sdk=True):
        examples = json.dumps({"sdk_connection": {"metric_name": name}}) if sdk else None
        return self._insert(
            "INSERT INTO metric (organization_id, user_id, project_id, name, evaluation_prompt, "
            "backend_type_id, evaluation_examples, score_type) "
            "VALUES (:org, :usr, CAST(:project AS uuid), :name, 'p', :bt, :examples, 'numeric') "
            "RETURNING id",
            project,
            name=name,
            bt=self.sdk_type,
            examples=examples,
        )

    def link(self, metric_id, project):
        test_set = self._insert(
            "INSERT INTO test_set (organization_id, user_id, project_id, name, visibility) "
            "VALUES (:org, :usr, CAST(:project AS uuid), 'ts', 'organization') RETURNING id",
            project,
        )
        self._insert(
            "INSERT INTO test_set_metric (test_set_id, metric_id, organization_id, user_id) "
            "VALUES (:ts, :metric, :org, :usr) RETURNING metric_id",
            project,
            ts=test_set,
            metric=metric_id,
        )

    def project_of(self, metric_id):
        scope_to_org(self.db, self.id)
        scope_to_project(self.db, None)
        # Moved rows sit in a project, so look past project isolation with the org's own scopes.
        for project in [None, *self._projects()]:
            scope_to_project(self.db, project)
            found = (
                self.db.connection()
                .execute(
                    sa.text(
                        "SELECT project_id FROM metric WHERE id = :id AND project_id "
                        "IS NOT DISTINCT FROM CAST(:project AS uuid)"
                    ),
                    {"id": metric_id, "project": project},
                )
                .first()
            )
            if found:
                return str(found[0]) if found[0] else None
        raise AssertionError("metric not found")

    def _projects(self):
        rows = self.db.connection().execute(
            sa.text("SELECT id FROM project WHERE organization_id = :org"), {"org": str(self.id)}
        )
        return [str(r[0]) for r in rows]


def _upgrade(test_db):
    _migration.upgrade()
    # The migration leaves the GUCs on whichever scope it walked last.
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, None)


@pytest.mark.integration
class TestMoveSdkMetricsIntoProjects:
    def test_moves_to_the_project_its_test_sets_sit_in(self, test_db, migration_ops):
        org = _Org(test_db)
        a, _ = org.project(), org.project()
        metric = org.metric("linked")
        org.link(metric, a)

        _upgrade(test_db)

        assert org.project_of(metric) == a

    def test_moves_to_the_organizations_only_project(self, test_db, migration_ops):
        org = _Org(test_db)
        only = org.project()
        metric = org.metric("unlinked")

        _upgrade(test_db)

        assert org.project_of(metric) == only

    def test_leaves_a_metric_whose_project_cant_be_told(self, test_db, migration_ops):
        org = _Org(test_db)
        a, b = org.project(), org.project()
        two_projects = org.metric("two")
        org.link(two_projects, a)
        org.link(two_projects, b)
        unlinked = org.metric("unlinked")

        _upgrade(test_db)

        assert org.project_of(two_projects) is None
        assert org.project_of(unlinked) is None

    def test_leaves_a_metric_the_project_already_has(self, test_db, migration_ops):
        org = _Org(test_db)
        only = org.project()
        org.metric("dup", project=only)
        legacy = org.metric("dup")

        _upgrade(test_db)

        assert org.project_of(legacy) is None

    def test_ignores_links_into_a_deleted_project(self, test_db, migration_ops):
        org = _Org(test_db)
        live, gone, _ = org.project(), org.project(), org.project()
        metric = org.metric("linked")
        org.link(metric, live)
        org.link(metric, gone)
        org.delete_project(gone)

        _upgrade(test_db)

        assert org.project_of(metric) == live

    def test_leaves_other_metrics_alone(self, test_db, migration_ops):
        org = _Org(test_db)
        org.project()
        not_sdk = org.metric("plain", sdk=False)

        _upgrade(test_db)

        assert org.project_of(not_sdk) is None
