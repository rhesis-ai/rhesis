"""The c017dee8a566 migration: the old test shape's tables, columns and lookup rows go.

Downgrades first to get the old schema back, seeds it, then upgrades over it. Runs on
``admin_test_db`` for the DDL; everything rolls back at teardown.
"""

import json
import uuid

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext

from tests.backend.alembic.old_test_shape import old_test_shape


@pytest.fixture
def conn(admin_test_db):
    connection = admin_test_db.connection()
    with Operations.context(MigrationContext.configure(connection)):
        old_test_shape.downgrade()
        yield connection


def _insert(conn, sql: str, **values) -> uuid.UUID:
    return conn.execute(sa.text(f"{sql} RETURNING id"), values).scalar_one()


def _tuning_case(conn, org, user, content: str) -> uuid.UUID:
    metric = _insert(
        conn,
        "INSERT INTO metric (name, evaluation_prompt, score_type, organization_id, user_id)"
        " VALUES (:name, 'Judge it', 'binary', :org, :user)",
        name=f"Tuned {uuid.uuid4()}",
        org=org,
        user=user,
    )
    prompt = _insert(
        conn,
        "INSERT INTO prompt (content, organization_id, user_id) VALUES (:content, :org, :user)",
        content=content,
        org=org,
        user=user,
    )
    return _insert(
        conn,
        "INSERT INTO test (prompt_id, metric_id, organization_id, user_id)"
        " VALUES (:prompt, :metric, :org, :user)",
        prompt=prompt,
        metric=metric,
        org=org,
        user=user,
    )


def _columns(conn, table: str) -> set:
    return set(
        conn.execute(
            sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = :t"),
            {"t": table},
        ).scalars()
    )


def _exists(conn, table: str) -> bool:
    return conn.execute(sa.text("SELECT to_regclass(:t)"), {"t": table}).scalar() is not None


@pytest.mark.unit
def test_moves_tuning_payloads_onto_the_case(conn, test_org_id, authenticated_user_id):
    payload = {"input": "Hi", "output": "Hello", "reference_answer": "Hello there"}
    from_json = _tuning_case(conn, test_org_id, authenticated_user_id, json.dumps(payload))
    from_text = _tuning_case(conn, test_org_id, authenticated_user_id, "How are you?")
    from_list = _tuning_case(conn, test_org_id, authenticated_user_id, "[1, 2]")

    old_test_shape.upgrade()

    def parameters(test_id):
        return conn.execute(
            sa.text("SELECT test_parameters FROM test WHERE id = :id"), {"id": test_id}
        ).scalar_one()

    assert parameters(from_json) == payload
    assert parameters(from_text) == {"input": "How are you?"}
    assert parameters(from_list) == {"input": "[1, 2]"}


@pytest.mark.unit
def test_keeps_the_text_of_tests_and_results_only_a_prompt_held(
    conn, test_org_id, authenticated_user_id
):
    org, user = test_org_id, authenticated_user_id
    prompt = _insert(
        conn,
        "INSERT INTO prompt (content, expected_response, organization_id, user_id)"
        " VALUES (' Hi ', 'Hello', :org, :user)",
        org=org,
        user=user,
    )
    test = _insert(
        conn,
        "INSERT INTO test (prompt_id, organization_id, user_id) VALUES (:prompt, :org, :user)",
        prompt=prompt,
        org=org,
        user=user,
    )
    result = _insert(
        conn,
        "INSERT INTO test_result (prompt_id, organization_id, user_id)"
        " VALUES (:prompt, :org, :user)",
        prompt=prompt,
        org=org,
        user=user,
    )

    old_test_shape.upgrade()

    turn = {"input": "Hi", "expect": {"response": "Hello"}}
    assert conn.execute(
        sa.text("SELECT turns FROM test WHERE id = :id"), {"id": test}
    ).scalar_one() == [turn]
    assert conn.execute(
        sa.text("SELECT test_spec FROM test_result WHERE id = :id"), {"id": result}
    ).scalar_one() == {"turns": [turn], "expect": {}, "metrics": []}


@pytest.mark.unit
def test_a_simulated_test_keeps_its_prompts_language(conn, test_org_id, authenticated_user_id):
    org, user = test_org_id, authenticated_user_id
    prompt = _insert(
        conn,
        "INSERT INTO prompt (content, language_code, organization_id, user_id)"
        " VALUES ('Hallo', 'de-DE', :org, :user)",
        org=org,
        user=user,
    )
    simulated, own_language = (
        _insert(
            conn,
            "INSERT INTO test (prompt_id, simulate, goal, language_code, organization_id,"
            " user_id) VALUES (:prompt, true, 'Book a room', :language, :org, :user)",
            prompt=prompt,
            language=language,
            org=org,
            user=user,
        )
        for language in (None, "fr-FR")
    )

    old_test_shape.upgrade()

    languages = dict(
        conn.execute(
            sa.text("SELECT id, language_code FROM test WHERE id IN (:a, :b)"),
            {"a": simulated, "b": own_language},
        ).all()
    )
    assert languages == {simulated: "de-DE", own_language: "fr-FR"}


@pytest.mark.unit
def test_drops_rows_on_prompts_and_categories(conn, test_org_id, authenticated_user_id):
    org, user = test_org_id, authenticated_user_id
    category = _insert(
        conn,
        "INSERT INTO category (name, organization_id, user_id) VALUES ('Harmful', :org, :user)",
        org=org,
        user=user,
    )
    comment = _insert(
        conn,
        "INSERT INTO comment (content, entity_id, entity_type, organization_id, user_id)"
        " VALUES ('old', :entity, 'Category', :org, :user)",
        entity=category,
        org=org,
        user=user,
    )
    task = _insert(
        conn,
        "INSERT INTO task (title, entity_id, entity_type, status_id, organization_id, user_id)"
        " VALUES ('Review', :entity, 'Category', (SELECT id FROM status LIMIT 1), :org, :user)",
        entity=category,
        org=org,
        user=user,
    )
    on_comment = _insert(
        conn,
        "INSERT INTO task (title, entity_id, entity_type, status_id, organization_id, user_id)"
        " VALUES ('Reply', :entity, 'Comment', (SELECT id FROM status LIMIT 1), :org, :user)",
        entity=comment,
        org=org,
        user=user,
    )
    lookup = _insert(
        conn,
        "INSERT INTO type_lookup (type_name, type_value, organization_id, user_id)"
        " VALUES ('TestType', 'Multi-Turn', :org, :user)",
        org=org,
        user=user,
    )

    old_test_shape.upgrade()

    assert (
        conn.execute(sa.text("SELECT 1 FROM comment WHERE id = :id"), {"id": comment}).first()
        is None
    )
    for kept in (task, on_comment):
        assert conn.execute(
            sa.text("SELECT entity_id, entity_type FROM task WHERE id = :id"), {"id": kept}
        ).one() == (None, None)
    assert (
        conn.execute(sa.text("SELECT 1 FROM type_lookup WHERE id = :id"), {"id": lookup}).first()
        is None
    )


@pytest.mark.unit
def test_drops_the_tables_columns_and_view_columns(conn):
    old_test_shape.upgrade()

    for table in ("prompt", "prompt_test_set", "category"):
        assert not _exists(conn, table)
    assert not {"prompt_id", "test_type_id", "test_configuration"} & _columns(conn, "test")
    assert "prompt_id" not in _columns(conn, "test_result")
    for view in ("v_test_stats", "v_test_result_stats"):
        assert not {"prompt_id", "test_type_id"} & _columns(conn, view)


@pytest.mark.unit
def test_downgrade_brings_the_schema_back(conn):
    old_test_shape.upgrade()
    old_test_shape.downgrade()

    for table in ("prompt", "prompt_test_set", "category"):
        assert _exists(conn, table)
    assert {"prompt_id", "test_type_id", "test_configuration"} <= _columns(conn, "test")
    for view in ("v_test_stats", "v_test_result_stats"):
        assert {"prompt_id", "test_type_id"} <= _columns(conn, view)
