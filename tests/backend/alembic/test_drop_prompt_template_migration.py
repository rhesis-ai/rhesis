"""The 8d847ef9c1a7 migration: the prompt_template table and what hangs off it go.

Downgrades first to get the table back, seeds it, then upgrades over it. Runs on
``admin_test_db`` for the DDL; everything rolls back at teardown.
"""

import uuid

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.alembic.old_test_shape import drop_prompt_template


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        drop_prompt_template.downgrade()
        yield connection


def _insert(conn, sql: str, **values) -> uuid.UUID:
    return conn.execute(sa.text(f"{sql} RETURNING id"), values).scalar_one()


def _exists(conn, table: str) -> bool:
    return conn.execute(sa.text("SELECT to_regclass(:t)"), {"t": table}).scalar() is not None


def _gone(conn, table: str, row: uuid.UUID) -> bool:
    return (
        conn.execute(sa.text(f"SELECT 1 FROM {table} WHERE id = :id"), {"id": row}).first() is None
    )


@pytest.mark.unit
def test_drops_the_table_and_the_rows_on_it(conn, test_org_id, authenticated_user_id):
    rows = {"org": test_org_id, "user": authenticated_user_id}
    template = _insert(
        conn,
        "INSERT INTO prompt_template (content, organization_id, user_id)"
        " VALUES ('Hi {name}', :org, :user)",
        **rows,
    )
    comment = _insert(
        conn,
        "INSERT INTO comment (content, entity_id, entity_type, organization_id, user_id)"
        " VALUES ('old', :entity, 'PromptTemplate', :org, :user)",
        entity=template,
        **rows,
    )
    tasks = [
        _insert(
            conn,
            "INSERT INTO task (title, entity_id, entity_type, status_id, organization_id, user_id)"
            " VALUES ('Review', :entity, :type, (SELECT id FROM status LIMIT 1), :org, :user)",
            entity=entity,
            type=entity_type,
            **rows,
        )
        for entity, entity_type in ((template, "PromptTemplate"), (comment, "Comment"))
    ]
    tag = _insert(
        conn,
        "INSERT INTO tag (name, organization_id, user_id) VALUES (:name, :org, :user)",
        name=f"old {uuid.uuid4()}",
        **rows,
    )
    tagged = _insert(
        conn,
        "INSERT INTO tagged_item (tag_id, entity_id, entity_type, organization_id, user_id)"
        " VALUES (:tag, :entity, 'PromptTemplate', :org, :user)",
        tag=tag,
        entity=template,
        **rows,
    )

    drop_prompt_template.upgrade()

    assert not _exists(conn, "prompt_template")
    assert _gone(conn, "comment", comment)
    assert _gone(conn, "tagged_item", tagged)
    for task in tasks:
        assert conn.execute(
            sa.text("SELECT entity_id, entity_type FROM task WHERE id = :id"), {"id": task}
        ).one() == (None, None)
    procedure = conn.execute(
        sa.text(
            "SELECT pg_get_functiondef(to_regprocedure('delete_user_and_organization_data(text)'))"
        )
    ).scalar()
    assert procedure is None or "prompt_template WHERE" not in procedure


@pytest.mark.unit
def test_retires_the_capabilities_and_downgrade_brings_them_back(conn):
    def live() -> set:
        return set(
            conn.execute(
                sa.text(
                    "SELECT name FROM permission"
                    " WHERE name LIKE 'prompt_template:%' AND NOT is_retired"
                )
            ).scalars()
        )

    drop_prompt_template.upgrade()
    assert live() == set()

    drop_prompt_template.downgrade()
    assert _exists(conn, "prompt_template")
    assert live() == {f"prompt_template:{a}" for a in ("create", "delete", "read", "update")}
    assert conn.execute(
        sa.text("SELECT relforcerowsecurity FROM pg_class WHERE relname = 'prompt_template'")
    ).scalar()
