"""The pg_input_is_valid that e5a1c7d93b42 adds before Postgres 16 answers as the built-in does."""

import importlib.util
import os

import pytest
import sqlalchemy as sa

import rhesis.backend

_PATH = os.path.join(
    os.path.dirname(rhesis.backend.__file__),
    "alembic/versions/e5a1c7d93b42_add_run_duration_to_test_run_stats.py",
)


@pytest.fixture(scope="module")
def migration():
    spec = importlib.util.spec_from_file_location("e5a1c7d93b42", _PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "value, type_name, expected",
    [
        ("1250.5", "double precision", True),
        ("NaN", "double precision", True),
        ("soon", "double precision", False),
        ("", "double precision", False),
        ("1e999", "double precision", False),
        ("2026-12-28T10:00:00+00:00", "timestamptz", True),
        ("2026-12-28", "timestamptz", True),
        ("yesterday-ish", "timestamptz", False),
        ("2026-13-45", "timestamptz", False),
        ("'; DROP TABLE x; --", "timestamptz", False),
        (None, "timestamptz", None),
    ],
)
def test_fallback_matches_the_builtin(admin_test_db, migration, value, type_name, expected):
    conn = admin_test_db.connection()
    conn.execute(sa.text(migration._INPUT_IS_VALID))
    call = "SELECT {}pg_input_is_valid(CAST(:value AS text), CAST(:type_name AS text))"
    params = {"value": value, "type_name": type_name}

    assert conn.execute(sa.text(call.format("public.")), params).scalar() is expected
    if migration._has_input_is_valid(conn):
        assert conn.execute(sa.text(call.format("pg_catalog.")), params).scalar() is expected
