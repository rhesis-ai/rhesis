"""The migration that gives saved Architect plan metrics a target in place of metric_scope.

Runs as the suite's RLS-enforced role, so a plan in a project is only reached when the
migration binds that project.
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

from rhesis.backend.app import models
from tests.backend.fixtures.rls import TEST_GUC_KEY, scope_to_org, scope_to_project

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_MIGRATION_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions"
    / "67a5b243551e_architect_plans_use_targets.py"
)


def _load_migration_module():
    spec = importlib.util.spec_from_file_location("architect_plans_under_test", _MIGRATION_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_migration = _load_migration_module()


@pytest.fixture
def migration_ops(test_db):
    with Operations.context(MigrationContext.configure(test_db.connection())):
        yield


@pytest.fixture
def project_id(test_db, test_org_id, authenticated_user_id):
    project = models.Project(
        name=f"Architect plans {uuid.uuid4().hex[:8]}",
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(project)
    test_db.flush()
    return str(project.id)


@pytest.fixture
def make_session(test_db, test_org_id, authenticated_user_id):
    def _make(plan, project_id=None):
        scope_to_project(test_db, project_id)
        session_id = (
            test_db.connection()
            .execute(
                sa.text(
                    """
                    INSERT INTO architect_session
                        (nano_id, organization_id, user_id, project_id, mode, plan_data)
                    VALUES (:nano_id, CAST(:org AS uuid), CAST(:usr AS uuid),
                            CAST(:project AS uuid), 'discovery', CAST(:plan AS jsonb))
                    RETURNING id
                    """
                ),
                {
                    "nano_id": uuid.uuid4().hex[:12],
                    "org": test_org_id,
                    "usr": authenticated_user_id,
                    "project": project_id,
                    "plan": json.dumps(plan),
                },
            )
            .scalar()
        )
        scope_to_project(test_db, None)
        return session_id

    return _make


def _plan(test_db, session_id, project_id=None):
    # The migration leaves the GUCs on whichever scope it walked last.
    scope_to_org(test_db, test_db.info[TEST_GUC_KEY]["org_id"])
    scope_to_project(test_db, project_id)
    return (
        test_db.connection()
        .execute(
            sa.text("SELECT plan_data FROM architect_session WHERE id = :id"), {"id": session_id}
        )
        .scalar()
    )


def _metric(name, **fields):
    return {"name": name, "description": "d", **fields}


@pytest.mark.integration
class TestArchitectPlansUseTargets:
    def test_each_scope_becomes_a_target(self, test_db, make_session, migration_ops):
        plan = {
            "mode": "kept",
            "metrics": [
                _metric("single", metric_scope=["Single-Turn"]),
                _metric("both", metric_scope=["Single-Turn", "Multi-Turn"]),
                _metric("multi", metric_scope=["Multi-Turn"]),
                _metric("chosen", metric_scope=["Multi-Turn"], target="tool_call"),
                _metric("new", target="retrieval"),
            ],
        }
        session_id = make_session(plan)

        _migration.upgrade()

        assert _plan(test_db, session_id) == {
            "mode": "kept",
            "metrics": [
                _metric("single", target="turn"),
                _metric("both", target="turn"),
                _metric("multi", target="conversation"),
                _metric("chosen", target="tool_call"),
                _metric("new", target="retrieval"),
            ],
        }

    def test_reaches_plans_in_a_project(self, test_db, make_session, migration_ops, project_id):
        session_id = make_session(
            {"metrics": [_metric("multi", metric_scope=["Multi-Turn"])]}, project_id
        )

        _migration.upgrade()

        assert _plan(test_db, session_id, project_id) == {
            "metrics": [_metric("multi", target="conversation")]
        }

    @pytest.mark.parametrize(
        "plan",
        [
            None,
            "not a plan",
            {"metrics": "not a list"},
            {"metrics": ["not a metric", 3, None]},
            {"test_sets": []},
        ],
    )
    def test_leaves_malformed_plans_alone(self, test_db, make_session, migration_ops, plan):
        session_id = make_session(plan)

        _migration.upgrade()

        assert _plan(test_db, session_id) == plan

    def test_skips_odd_entries_and_migrates_the_rest(self, test_db, make_session, migration_ops):
        session_id = make_session(
            {"metrics": ["not a metric", _metric("multi", metric_scope=["Multi-Turn"])]}
        )

        _migration.upgrade()

        assert _plan(test_db, session_id) == {
            "metrics": ["not a metric", _metric("multi", target="conversation")]
        }

    def test_can_run_twice(self, test_db, make_session, migration_ops):
        session_id = make_session({"metrics": [_metric("multi", metric_scope=["Multi-Turn"])]})

        _migration.upgrade()
        first = _plan(test_db, session_id)
        _migration.upgrade()

        assert (
            _plan(test_db, session_id)
            == first
            == {"metrics": [_metric("multi", target="conversation")]}
        )
