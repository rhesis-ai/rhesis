"""The ``delete_user_and_organization_data`` procedure against the head schema.

The seeding reads the catalog, so every table that exists gets a row in each org
with every foreign key filled in, and a new table is covered without editing this
file. Runs on the ``admin_test_db`` connection, so everything rolls back.
"""

import importlib.util
import os
import uuid
from graphlib import TopologicalSorter
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic.operations import Operations
from alembic.runtime.migration import MigrationContext
from sqlalchemy.exc import DBAPIError

pytestmark = pytest.mark.skipif(
    os.environ.get("RHESIS_SKIP_MIGRATIONS", "").lower() in ("1", "true", "yes"),
    reason="Depends on the head schema; skipped when RHESIS_SKIP_MIGRATIONS is set.",
)

_ALEMBIC = Path(__file__).parents[3] / "apps/backend/src/rhesis/backend/alembic"
_spec = importlib.util.spec_from_file_location(
    "org_deletion_under_test",
    _ALEMBIC / "versions/b77fefdf5475_delete_dev_sessions_with_user.py",
)
_migration = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_migration)

_NOT_SEEDED = {"alembic_version", "permission", "organization", "user"}
# Columns a check constraint ties to specific values.
_OVERRIDES = {
    ("auth_client", "allowed_scopes"): "{read}",
    ("auth_client", "default_scope"): "read",
    ("embedding", "embedding_384"): "[" + ",".join(["0"] * 384) + "]",
    ("metric_result", "source"): "trace",
    ("metric_result", "level"): "metric",
    ("dev_session_event", "kind"): "note",
    ("dev_session_item", "role"): "created",
    ("probe_read", "phase"): "before",
    ("run_comparison", "baseline_kind"): "merged",
    ("run_comparison", "verdict"): "better",
}
_TYPE_DEFAULTS = {
    "integer": "1",
    "bigint": "1",
    "smallint": "1",
    "double precision": "1",
    "numeric": "1",
    "boolean": "false",
    "date": "2026-01-01",
    "timestamp with time zone": "2026-01-01T00:00:00Z",
    "timestamp without time zone": "2026-01-01T00:00:00",
    "json": "{}",
    "jsonb": "{}",
    "text[]": "{x}",
}

_COLUMNS = """
SELECT c.relname AS tbl, a.attname AS col, format_type(a.atttypid, a.atttypmod) AS type,
       a.attnotnull AS notnull,
       a.attnotnull AND d.adbin IS NULL AND a.attidentity = '' AND a.attgenerated = '' AS required,
       (SELECT min(e.enumlabel) FROM pg_enum e WHERE e.enumtypid = a.atttypid) AS enum_label
FROM pg_class c
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
LEFT JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND NOT c.relispartition
"""

_FOREIGN_KEYS = """
SELECT s.relname AS tbl, a.attname AS col, t.relname AS target, ta.attname AS target_col
FROM pg_constraint k
JOIN pg_class s ON s.oid = k.conrelid
JOIN pg_class t ON t.oid = k.confrelid
JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
JOIN pg_attribute ta ON ta.attrelid = k.confrelid AND ta.attnum = k.confkey[1]
WHERE k.contype = 'f' AND k.conparentid = 0 AND s.relnamespace = 'public'::regnamespace
"""

_REQUIRED_USER_KEYS = """
SELECT s.relname AS tbl, a.attname AS col
FROM pg_constraint k
JOIN pg_class s ON s.oid = k.conrelid
JOIN pg_attribute a ON a.attrelid = k.conrelid AND a.attnum = k.conkey[1]
WHERE k.contype = 'f' AND k.conparentid = 0 AND k.confrelid = 'public.user'::regclass
  AND k.confdeltype IN ('a', 'r') AND cardinality(k.conkey) = 1 AND a.attnotnull
"""

# In an org that stays, these rows pass to the org's owner when the user who made them goes
# (experiments only when shared).
_KEPT_FOR_OWNER = {
    ("experiment", "owner_user_id"),
    ("report_requirement", "user_id"),
    ("report_test_run", "user_id"),
    ("requirement_metric", "user_id"),
    ("requirement_source", "user_id"),
    ("test_set_metric", "user_id"),
}
# The user's own credentials and chats, deleted with them everywhere.
_DELETED_WITH_USER = {
    ("architect_session", "user_id"),
    ("dev_session", "user_id"),
    ("subscription", "user_id"),
    ("token", "user_id"),
}


@pytest.fixture
def conn(admin_test_db):
    return admin_test_db.connection()


def _scalar(conn, sql, **params):
    return conn.execute(sa.text(sql), params).scalar_one()


class _Schema:
    def __init__(self, conn):
        self.columns: dict[str, list] = {}
        for row in conn.execute(sa.text(_COLUMNS)).mappings():
            self.columns.setdefault(row["tbl"], []).append(row)
        self.fks: dict[tuple[str, str], tuple[str, str]] = {
            (r.tbl, r.col): (r.target, r.target_col) for r in conn.execute(sa.text(_FOREIGN_KEYS))
        }
        notnull = {(t, c["col"]) for t, cols in self.columns.items() for c in cols if c["notnull"]}
        deps = {t: set() for t in self.columns if t not in _NOT_SEEDED}
        # Nullable keys can close a cycle (project <-> status), so only NOT NULL ones order inserts.
        for (tbl, col), (target, _) in self.fks.items():
            if tbl in deps and target in deps and target != tbl and (tbl, col) in notnull:
                deps[tbl].add(target)
        self.order = list(TopologicalSorter(deps).static_order())
        self.org_tables = [
            t
            for t, cols in self.columns.items()
            if any(c["col"] == "organization_id" for c in cols)
        ]


def _insert(conn, table, values, columns):
    types = {c["col"]: c["type"] for c in columns}
    names = list(values)
    sql = 'INSERT INTO "{}" ({}) VALUES ({}) RETURNING *, ctid::text AS row_ctid'.format(
        table,
        ", ".join(f'"{n}"' for n in names),
        ", ".join(f"CAST(:v{i} AS {types[n]})" for i, n in enumerate(names)),
    )
    params = {f"v{i}": values[n] for i, n in enumerate(names)}
    return conn.execute(sa.text(sql), params).mappings().one()


def _make_user(conn, org_id=None):
    return _scalar(
        conn,
        'INSERT INTO "user" (email, organization_id) VALUES (:e, :o) RETURNING id',
        e=f"{uuid.uuid4().hex}@example.com",
        o=org_id,
    )


def _column_value(conn, schema, table, col, org, rows):
    """The value to seed, or ``None`` to leave the column to its default."""
    if (table, col["col"]) in _OVERRIDES:
        return _OVERRIDES[(table, col["col"])]
    # By name, since some tables (trace, audit_event) carry it without a foreign key.
    if col["col"] == "organization_id":
        return org["id"]
    fk = schema.fks.get((table, col["col"]))
    if fk is None:
        if not col["required"]:
            return None
        if col["enum_label"] is not None:
            return col["enum_label"]
        if col["type"] == "uuid":
            return str(uuid.uuid4())
        if col["type"].startswith(("character varying", "text")):
            return uuid.uuid4().hex[:12]
        if col["type"] not in _TYPE_DEFAULTS:
            raise KeyError(f"add a _TYPE_DEFAULTS entry for {col['type']} ({table}.{col['col']})")
        return _TYPE_DEFAULTS[col["type"]]
    target, target_col = fk
    if target == "user":
        # user_id is the member who created the row; owner/assignee columns point at the owner.
        return org["member"] if col["col"] == "user_id" else org["owner"]
    if target == table:
        return None
    if target in rows:
        return rows[target][target_col]
    if target in schema.columns and target not in _NOT_SEEDED:
        org["pending"].append((table, col["col"], target, target_col))
        return None
    return _scalar(conn, f'SELECT "{target_col}" FROM "{target}" LIMIT 1')


def _seed_org(conn, schema):
    """An org owned by one user, with a second member, and a row in every table."""
    owner = _make_user(conn)
    org_id = _scalar(
        conn,
        "INSERT INTO organization (name, owner_id, user_id) VALUES ('o', :u, :u) RETURNING id",
        u=owner,
    )
    conn.execute(
        sa.text('UPDATE "user" SET organization_id = :o WHERE id = :u'), {"o": org_id, "u": owner}
    )
    org = {"id": org_id, "owner": owner, "member": _make_user(conn, org_id), "pending": []}
    rows = {}
    for table in schema.order:
        columns = schema.columns[table]
        values = {}
        for col in columns:
            value = _column_value(conn, schema, table, col, org, rows)
            if value is not None:
                values[col["col"]] = value
        rows[table] = _insert(conn, table, values, columns)
    # Fill the nullable keys whose target table was seeded later, one UPDATE per row.
    later: dict[str, dict] = {}
    for table, col, target, target_col in org["pending"]:
        later.setdefault(table, {})[col] = rows[target][target_col]
    for table, values in later.items():
        sets = ", ".join(f'"{c}" = :{c}' for c in values)
        conn.execute(
            sa.text(f'UPDATE "{table}" SET {sets} WHERE ctid = CAST(:row_ctid AS tid)'),
            {**values, "row_ctid": rows[table]["row_ctid"]},
        )
    return org, rows


def _snapshot(conn, schema, org_id, skip=()):
    """Per org-scoped table: rows inside ``org_id``, and a hash of every row outside it."""
    sql = (
        "SELECT count(*) FILTER (WHERE organization_id = :o), "
        "md5(string_agg(t::text, ',' ORDER BY t::text) "
        "FILTER (WHERE organization_id IS DISTINCT FROM :o)) "
        'FROM "{}" t'
    )
    return {
        t: tuple(conn.execute(sa.text(sql.format(t)), {"o": org_id}).one())
        for t in schema.org_tables
        if t not in skip
    }


def _delete(conn, user_id):
    email = _scalar(conn, 'SELECT email FROM "user" WHERE id = :u', u=user_id)
    conn.execute(sa.text("CALL delete_user_and_organization_data(:e)"), {"e": email})


def _users_left(conn, *ids):
    return _scalar(conn, 'SELECT count(*) FROM "user" WHERE id = ANY(:ids)', ids=list(ids))


def _required_user_keys(conn, schema):
    """Org-scoped NOT NULL keys to "user" that block its delete."""
    rows = conn.execute(sa.text(_REQUIRED_USER_KEYS))
    return {(r.tbl, r.col) for r in rows if r.tbl in schema.org_tables}


def test_deletes_the_org_and_leaves_other_orgs_alone(conn):
    schema = _Schema(conn)
    doomed, doomed_rows = _seed_org(conn, schema)
    other, other_rows = _seed_org(conn, schema)
    # The cross-links below change on purpose, so these two are checked by hand.
    before = _snapshot(conn, schema, doomed["id"], skip={"test", "token"})

    # Another org pointing at the doomed org's lookups and people, which must be NULLed.
    conn.execute(
        sa.text("UPDATE test SET status_id = :s, owner_id = :o, assignee_id = :m WHERE id = :t"),
        {
            "s": doomed_rows["status"]["id"],
            "o": doomed["owner"],
            "m": doomed["member"],
            "t": other_rows["test"]["id"],
        },
    )
    conn.execute(
        sa.text("UPDATE organization SET owner_id = :m WHERE id = :o"),
        {"m": doomed["member"], "o": other["id"]},
    )
    # A token the doomed member kept in the other org (user_id is NOT NULL) goes with them.
    conn.execute(
        sa.text("UPDATE token SET user_id = :m WHERE id = :t"),
        {"m": doomed["member"], "t": other_rows["token"]["id"]},
    )
    # A user of the other org who is also a member of the doomed org keeps their account.
    conn.execute(
        sa.text(
            "INSERT INTO organization_member (organization_id, user_id, role_id) "
            "VALUES (:o, :u, :r)"
        ),
        {"o": doomed["id"], "u": other["member"], "r": doomed_rows["role"]["id"]},
    )

    _delete(conn, doomed["owner"])

    after = _snapshot(conn, schema, doomed["id"], skip={"test", "token"})
    assert after == {t: (0, outside) for t, (_, outside) in before.items()}
    assert _scalar(conn, "SELECT count(*) FROM organization WHERE id = :o", o=doomed["id"]) == 0
    assert _users_left(conn, doomed["owner"], doomed["member"]) == 0
    assert _users_left(conn, other["owner"], other["member"]) == 2
    # oauth_grant has no organization_id; it goes with its user.
    assert (
        _scalar(
            conn,
            "SELECT count(*) FROM oauth_grant WHERE user_id = ANY(:ids)",
            ids=[doomed["owner"], doomed["member"]],
        )
        == 0
    )
    test = conn.execute(
        sa.text("SELECT status_id, owner_id, assignee_id FROM test WHERE id = :t"),
        {"t": other_rows["test"]["id"]},
    ).one()
    assert tuple(test) == (None, None, None)
    assert _scalar(conn, "SELECT owner_id FROM organization WHERE id = :o", o=other["id"]) is None
    assert (
        _scalar(conn, "SELECT count(*) FROM token WHERE id = :t", t=other_rows["token"]["id"]) == 0
    )


def test_deletes_a_member_who_owns_no_org(conn):
    schema = _Schema(conn)
    org, rows = _seed_org(conn, schema)

    _delete(conn, org["member"])

    assert _users_left(conn, org["member"]) == 0
    assert _scalar(conn, "SELECT count(*) FROM organization WHERE id = :o", o=org["id"]) == 1
    # Shared content the member created stays, without its creator.
    assert _scalar(conn, "SELECT user_id FROM test WHERE id = :t", t=rows["test"]["id"]) is None


def test_every_required_user_key_is_classified(conn):
    # A new NOT NULL user key must be sorted: content moves to the owner, credentials never do.
    assert _required_user_keys(conn, _Schema(conn)) == _KEPT_FOR_OWNER | _DELETED_WITH_USER


def test_no_unique_index_holds_a_moved_key(conn):
    # A moved key in a unique index could clash with the heir's own row and stop the deletion.
    rows = conn.execute(
        sa.text(
            "SELECT c.relname AS tbl, a.attname AS col, i.relname AS idx, "
            "pg_get_expr(x.indpred, x.indrelid) AS pred "
            "FROM pg_index x JOIN pg_class c ON c.oid = x.indrelid "
            "JOIN pg_class i ON i.oid = x.indexrelid "
            "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = ANY(x.indkey) "
            "WHERE x.indisunique AND c.relnamespace = 'public'::regnamespace"
        )
    )
    held = {
        r.idx
        for r in rows
        if (r.tbl, r.col) in _KEPT_FOR_OWNER
        # Private experiments are deleted with their owner, never moved.
        and not (r.tbl == "experiment" and "'private'" in (r.pred or ""))
    }
    assert held == set()


def test_keeps_what_the_user_created_in_an_org_that_stays(conn):
    schema = _Schema(conn)
    doomed, _ = _seed_org(conn, schema)
    other, other_rows = _seed_org(conn, schema)
    user = doomed["owner"]
    conn.execute(
        sa.text(
            "INSERT INTO organization_member (organization_id, user_id, role_id) "
            "VALUES (:o, :u, :r)"
        ),
        {"o": other["id"], "u": user, "r": other_rows["role"]["id"]},
    )
    keys = _required_user_keys(conn, schema)
    for table, col in keys:
        conn.execute(
            sa.text(f'UPDATE "{table}" SET "{col}" = :u WHERE organization_id = :o'),
            {"u": user, "o": other["id"]},
        )
    # The seeded experiment is shared and passes on; a private one goes with the user.
    conn.execute(
        sa.text("UPDATE experiment SET visibility = 'shared' WHERE organization_id = :o"),
        {"o": other["id"]},
    )
    private = _scalar(
        conn,
        "INSERT INTO experiment (organization_id, project_id, owner_user_id, name) "
        "SELECT organization_id, project_id, owner_user_id, 'mine' FROM experiment "
        "WHERE organization_id = :o RETURNING id",
        o=other["id"],
    )

    _delete(conn, user)

    assert _scalar(conn, "SELECT count(*) FROM experiment WHERE id = :e", e=private) == 0

    def values(table, col, org_id):
        return _scalar(
            conn, f'SELECT array_agg("{col}") FROM "{table}" WHERE organization_id = :o', o=org_id
        )

    assert {k: values(*k, other["id"]) for k in keys} == {
        **{k: [other["owner"]] for k in _KEPT_FOR_OWNER},
        **{k: None for k in _DELETED_WITH_USER},
    }
    assert {k: values(*k, doomed["id"]) for k in keys} == {k: None for k in keys}


def test_refuses_a_role_that_row_level_security_applies_to(conn):
    owner = _make_user(conn)
    nested = conn.begin_nested()
    conn.execute(sa.text('SET LOCAL ROLE "rhesis-app"'))
    with pytest.raises(DBAPIError, match="Row-level security applies"):
        _delete(conn, owner)
    nested.rollback()


def test_sql_file_matches_the_migration():
    sql = (_ALEMBIC / "delete_user_and_organization_data.sql").read_text()
    assert _migration.PROCEDURE.strip() in sql


def test_downgrade_restores_the_previous_body(conn):
    def body():
        return _scalar(
            conn, "SELECT prosrc FROM pg_proc WHERE proname = 'delete_user_and_organization_data'"
        )

    with Operations.context(MigrationContext.configure(conn)):
        _migration.downgrade()
        assert f"$${body()}$$" in _migration.previous_migration().PROCEDURE
        _migration.upgrade()
    assert f"$${body()}$$" in _migration.PROCEDURE
