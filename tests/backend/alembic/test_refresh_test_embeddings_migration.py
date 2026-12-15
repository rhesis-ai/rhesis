"""The dcbf595044b7 migration: test embeddings go stale so they are made again.

Seeds embeddings at head and runs the data step again on ``admin_test_db``; everything
rolls back at teardown.
"""

import importlib.util
import uuid
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

_PATH = (
    Path(__file__).parents[3]
    / "apps/backend/src/rhesis/backend/alembic/versions/dcbf595044b7_refresh_test_embeddings.py"
)
_spec = importlib.util.spec_from_file_location("refresh_test_embeddings_under_test", _PATH)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

_VECTOR = "[" + ",".join(["0.1"] * 384) + "]"


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        yield connection


def _one(conn, sql: str, **params):
    return conn.execute(sa.text(sql), params).scalar_one()


def _statuses(conn, org, user) -> dict:
    entity_type = _one(
        conn,
        "INSERT INTO type_lookup (type_name, type_value, organization_id, user_id) "
        "VALUES ('EntityType', 'Embedding', :org, :user) RETURNING id",
        org=org,
        user=user,
    )
    return {
        name: _one(
            conn,
            "INSERT INTO status (name, entity_type_id, organization_id, user_id) "
            "VALUES (:name, :et, :org, :user) RETURNING id",
            name=name,
            et=entity_type,
            org=org,
            user=user,
        )
        for name in ("active", "stale")
    }


def _embedding(conn, org, user, model, status, entity_type="Test", entity_id=None):
    return _one(
        conn,
        """
        INSERT INTO embedding (entity_id, entity_type, model_id, embedding_config, config_hash,
            searchable_text, text_hash, status_id, embedding_384, organization_id, user_id)
        VALUES (:entity, :type, :model, '{"dimension": 384}', 'cfg', 'old words', 'txt',
            :status, CAST(:vector AS vector), :org, :user)
        RETURNING id
        """,
        entity=entity_id or uuid.uuid4(),
        type=entity_type,
        model=model,
        status=status,
        vector=_VECTOR,
        org=org,
        user=user,
    )


@pytest.mark.unit
def test_test_embeddings_go_stale_once(conn, test_org_id, authenticated_user_id):
    org, user = test_org_id, authenticated_user_id
    status = _statuses(conn, org, user)
    model = _one(
        conn,
        "INSERT INTO model (name, model_name, key, organization_id, user_id) "
        "VALUES ('Embedder', 'embed', 'k', :org, :user) RETURNING id",
        org=org,
        user=user,
    )
    plain = _embedding(conn, org, user, model, status["active"])
    twin_entity = uuid.uuid4()
    twin_stale = _embedding(conn, org, user, model, status["stale"], entity_id=twin_entity)
    twin_active = _embedding(conn, org, user, model, status["active"], entity_id=twin_entity)
    chunk = _embedding(conn, org, user, model, status["active"], entity_type="Chunk")

    _migration.upgrade()

    rows = dict(
        conn.execute(
            sa.text("SELECT id, status_id FROM embedding WHERE id IN (:a, :b, :c, :d)"),
            {"a": plain, "b": twin_stale, "c": twin_active, "d": chunk},
        ).all()
    )
    assert rows == {plain: status["stale"], twin_stale: status["stale"], chunk: status["active"]}
