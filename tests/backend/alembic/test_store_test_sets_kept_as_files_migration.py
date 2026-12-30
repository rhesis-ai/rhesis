"""Columns and uniqueness for test sets kept as files: round-trips, and allows versions."""

import importlib.util
import os
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.autogenerate import compare_metadata
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import IntegrityError

from rhesis.backend.app.models import Metric, Project, Test, TestSet
from rhesis.backend.app.models.base import Base

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_VERSIONS = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic/versions"
_spec = importlib.util.spec_from_file_location(
    "test_sets_as_files_migration", _VERSIONS / "d4b8f2a6c1e7_store_test_sets_kept_as_files.py"
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

_INDEXES = {name: table for name, table, _, _ in _migration._INDEXES}


def _state(conn) -> tuple[set, dict]:
    columns = conn.execute(
        sa.text(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public'"
        )
    )
    indexes = conn.execute(
        sa.text("SELECT indexname, indexdef FROM pg_indexes WHERE indexname = ANY(:names)"),
        {"names": list(_INDEXES)},
    )
    ours = {(table, name) for table, name, _ in _migration._COLUMNS}
    return ours & {tuple(row) for row in columns}, dict(indexes.all())


def test_round_trip(admin_test_db):
    conn = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(conn)):
        at_head = _state(conn)
        assert len(at_head[0]) == len(_migration._COLUMNS)
        assert set(at_head[1]) == set(_INDEXES)
        _migration.downgrade()
        assert _state(conn) == (set(), {})
        _migration.upgrade()
        _migration.upgrade()  # safe to repeat
        assert _state(conn) == at_head


def test_the_models_match_the_migration(admin_test_db):
    context = MigrationContext.configure(admin_test_db.connection(), opts={"compare_type": True})
    ours = {*_INDEXES, "content_hash", "file_source", "file_test_set_id"}
    differences = [str(diff) for diff in compare_metadata(context, Base.metadata)]
    assert not [diff for diff in differences if any(name in diff for name in ours)]


@pytest.fixture
def project_id(admin_test_db, test_org_id, authenticated_user_id):
    project = Project(name="Files", organization_id=test_org_id, user_id=authenticated_user_id)
    admin_test_db.add(project)
    admin_test_db.flush()
    return project.id


@pytest.fixture
def add(admin_test_db, test_org_id, project_id):
    def _add(model, **fields):
        fields = {"organization_id": test_org_id, "project_id": project_id, **fields}
        row = model(**fields)
        with admin_test_db.begin_nested():
            admin_test_db.add(row)
        return row

    return _add


def _refused(add, *args, **fields) -> None:
    with pytest.raises(IntegrityError):
        add(*args, **fields)


def test_a_file_has_one_test_set_per_repository(add, admin_test_db):
    first = add(TestSet, name="Prices", key="pricing", file_source={"repo": "github.com/a/one"})
    add(TestSet, name="Prices", key="pricing", file_source={"repo": "github.com/a/two"})
    add(TestSet, name="Prices", key="pricing", file_source={"repo": None})
    _refused(add, TestSet, name="Prices", key="pricing", file_source=None)
    _refused(add, TestSet, name="P", key="pricing", file_source={"repo": "github.com/a/one"})
    # A deleted one still counts: a sync brings it back instead of adding another.
    first.deleted_at = sa.func.now()
    admin_test_db.flush()
    _refused(add, TestSet, name="P", key="pricing", file_source={"repo": "github.com/a/one"})


def test_each_version_of_a_test_is_stored_once(add):
    pricing, refunds = (add(TestSet, name=key, key=key) for key in ("pricing", "refunds"))
    add(Test, key="starter", content_hash="a" * 64, file_test_set_id=pricing.id)
    add(Test, key="starter", content_hash="b" * 64, file_test_set_id=pricing.id)
    add(Test, key="starter", content_hash="a" * 64, file_test_set_id=refunds.id)
    _refused(add, Test, key="starter", content_hash="a" * 64, file_test_set_id=pricing.id)


def test_each_version_of_a_metric_is_stored_once(add):
    fields = {"name": "Tone", "evaluation_prompt": "x", "score_type": "numeric"}
    add(Metric, content_hash="a" * 64, **fields)
    add(Metric, content_hash="b" * 64, **fields)
    _refused(add, Metric, content_hash="a" * 64, **fields)


def test_other_tests_test_sets_and_metrics_are_not_affected(add):
    for _ in range(2):
        add(TestSet, name="Same name")
        add(Test)
        add(Metric, name="Tone", evaluation_prompt="x", score_type="numeric")


def test_deleting_the_test_set_for_good_keeps_its_versions(add, admin_test_db):
    test_set = add(TestSet, name="Prices", key="pricing")
    test = add(Test, key="starter", content_hash="a" * 64, file_test_set_id=test_set.id)
    admin_test_db.execute(sa.text("DELETE FROM test_set WHERE id = :id"), {"id": test_set.id})
    admin_test_db.refresh(test)
    assert (test.file_test_set_id, test.key) == (None, "starter")


def test_deleting_a_test_set_finds_its_versions_by_index(admin_test_db):
    conn = admin_test_db.connection()
    conn.execute(sa.text("SET LOCAL enable_seqscan = off"))
    plan = conn.execute(
        sa.text("EXPLAIN SELECT 1 FROM test WHERE file_test_set_id = gen_random_uuid()")
    )
    assert "uq_test_version" in "".join(plan.scalars())
