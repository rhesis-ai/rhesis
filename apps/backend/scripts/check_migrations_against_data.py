#!/usr/bin/env python3
"""Replay a branch's new migrations over a database that already holds rows.

CI replays the whole chain against an empty database, where a backfill that loops over
organizations finds none and a per-row statement never runs. A data migration is therefore
only really exercised once it meets production, which is how 77c1daaba46d shipped: it built
SQL from a model whose column did not exist yet at that revision, failed on every row, and
nothing before production had a row to fail on.

This seeds the schema as it stands on the base branch, then applies only the revisions the
branch adds, so a new data migration runs against rows the first time it is proposed.

The seed is read from the schema rather than written by hand, so a new table is covered
without anyone remembering to add it here.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import uuid
from pathlib import Path

import psycopg
from psycopg import sql

BACKEND = Path(__file__).resolve().parents[1]
ALEMBIC_DIR = BACKEND / "src" / "rhesis" / "backend"
VERSIONS = ALEMBIC_DIR / "alembic" / "versions"
REPO_ROOT = BACKEND.parents[1]

HOST = os.environ.get("PGHOST", "localhost")
PORT = os.environ.get("PGPORT", "5432")
SUPERUSER = os.environ.get("PGUSER", "postgres")
SUPERPASS = os.environ.get("PGPASSWORD", "postgres")
BASE_REF = os.environ.get("BASE_REF", "origin/main")
DB = "migration_replay"
EXTENSIONS = ['"uuid-ossp"', "vector", "pg_stat_statements"]

# Seeding every table is not the point; these are the ones a data migration is most likely to
# walk. If none of them ends up with rows the seed has silently stopped working, and a green
# run would mean nothing.
MUST_SEED = ("organization", "project")

ROWS_PER_TABLE = 2

# Alembic's own bookkeeping. A seeded row here is read as a revision id and the next
# upgrade cannot find it, which looks exactly like a broken migration.
SKIP_TABLES = frozenset({"alembic_version"})


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, **kw)


def _revision_ids(source: str) -> tuple[str | None, tuple[str, ...]]:
    """A revision file's own id and its parents, read with ast.

    Merge revisions write `down_revision` as a tuple, so a regex for one quoted string
    silently loses those links and makes their parents look like heads.
    """
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None, ()

    found: dict[str, object] = {}
    for node in tree.body:
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            names = [node.target.id]
        elif isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        else:
            continue
        if not any(n in ("revision", "down_revision") for n in names):
            continue
        try:
            value = ast.literal_eval(node.value)
        except ValueError:
            continue
        for n in names:
            found[n] = value

    rev = found.get("revision")
    down = found.get("down_revision")
    parents: tuple[str, ...]
    if isinstance(down, str):
        parents = (down,)
    elif isinstance(down, (list, tuple)):
        parents = tuple(d for d in down if isinstance(d, str))
    else:
        parents = ()
    return (rev if isinstance(rev, str) else None), parents


def _head_of(files: dict[str, str]) -> str | None:
    """The one revision nothing else builds on."""
    revs, parents = {}, set()
    for name, source in files.items():
        rev, down = _revision_ids(source)
        if rev:
            revs[rev] = name
            parents |= set(down)
    heads = sorted(set(revs) - parents)
    if len(heads) != 1:
        print(f"Expected a single head, found {len(heads)}: {heads[:5]}")
        return None
    return heads[0]


def _versions_at(ref: str) -> dict[str, str] | None:
    rel = str(VERSIONS.relative_to(REPO_ROOT))
    listing = run(["git", "ls-tree", "-r", "--name-only", ref, "--", rel], cwd=REPO_ROOT)
    if listing.returncode != 0:
        print(f"Could not read {rel} at {ref}: {listing.stderr.strip()}")
        return None
    files = {}
    for path in listing.stdout.split():
        if path.endswith(".py"):
            shown = run(["git", "show", f"{ref}:{path}"], cwd=REPO_ROOT)
            if shown.returncode == 0:
                files[path] = shown.stdout
    return files


def new_revisions() -> tuple[set[str], str | None]:
    """The revisions this branch adds, and the base branch's head to seed at."""
    base_files = _versions_at(BASE_REF)
    if base_files is None:
        return set(), None
    head_files = {
        str(f.relative_to(REPO_ROOT)): f.read_text(encoding="utf-8")
        for f in sorted(VERSIONS.glob("*.py"))
    }

    base_revs = {r for src in base_files.values() if (r := _revision_ids(src)[0])}
    head_revs = {r for src in head_files.values() if (r := _revision_ids(src)[0])}
    added = head_revs - base_revs
    if not added:
        return set(), None

    return added, _head_of(base_files)


def connect(dbname: str = DB) -> psycopg.Connection:
    return psycopg.connect(
        host=HOST, port=PORT, user=SUPERUSER, password=SUPERPASS, dbname=dbname, autocommit=True
    )


def recreate_database() -> None:
    with connect("postgres") as conn:
        conn.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(DB)))
        conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(DB)))
    with connect() as conn:
        for ext in EXTENSIONS:
            conn.execute(f"CREATE EXTENSION IF NOT EXISTS {ext}")


def alembic(target: str) -> bool:
    env = dict(os.environ)
    env.update(
        {
            "BACKEND_ENV": "production",
            "DB_DRIVER": "postgresql+psycopg",
            "DB_HOST": HOST,
            "DB_PORT": PORT,
            "DB_NAME": DB,
            "ADMIN_DB_USER": SUPERUSER,
            "ADMIN_DB_PASS": SUPERPASS,
            # Some migrations import app modules that build the runtime engine at import
            # time; they still write through the migration connection.
            "APP_DB_USER": SUPERUSER,
            "APP_DB_PASS": SUPERPASS,
            "OTEL_RHESIS_TELEMETRY_ENABLED": "false",
        }
    )
    # Throwaway database: any valid Fernet key will do.
    env.setdefault("DB_ENCRYPTION_KEY", "cmhlc2lzLXJscy1jaGVjay1rZXktMzItYnl0ZXMhISE=")
    exe = str(Path(sys.executable).with_name("alembic"))
    print(f">>> alembic upgrade {target}", flush=True)
    return subprocess.run([exe, "upgrade", target], cwd=ALEMBIC_DIR, env=env).returncode == 0


def read_schema(conn: psycopg.Connection) -> tuple[dict, dict, dict]:
    """Columns, foreign keys and primary keys of every public table."""
    columns: dict[str, list[dict]] = {}
    for table, name, dtype, nullable, default, udt in conn.execute("""
        SELECT c.table_name, c.column_name, c.data_type, c.is_nullable,
               c.column_default, c.udt_name
        FROM information_schema.columns c
        JOIN information_schema.tables t
          ON t.table_schema = c.table_schema AND t.table_name = c.table_name
        WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
        ORDER BY c.table_name, c.ordinal_position
    """):
        columns.setdefault(table, []).append(
            {
                "name": name,
                "type": dtype,
                "nullable": nullable == "YES",
                "default": default,
                "udt": udt,
            }
        )

    fks: dict[str, dict[str, tuple[str, str]]] = {}
    for table, col, ref_table, ref_col in conn.execute("""
        SELECT tc.table_name, kcu.column_name, ccu.table_name, ccu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name = tc.constraint_name
        JOIN information_schema.constraint_column_usage ccu
          ON ccu.constraint_name = tc.constraint_name
        WHERE tc.constraint_type = 'FOREIGN KEY' AND tc.table_schema = 'public'
    """):
        fks.setdefault(table, {})[col] = (ref_table, ref_col)

    pks: dict[str, str] = {}
    for table, col in conn.execute("""
        SELECT tc.table_name, kcu.column_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON kcu.constraint_name = tc.constraint_name
        WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema = 'public'
    """):
        pks.setdefault(table, col)

    return columns, fks, pks


def order_tables(columns: dict, fks: dict) -> list[str]:
    """Parents before children, so a foreign key always has something to point at."""
    pending = set(columns)
    ordered: list[str] = []
    while pending:
        ready = [
            t
            for t in sorted(pending)
            if all(ref in ordered or ref == t for ref, _ in fks.get(t, {}).values())
        ]
        if not ready:  # a cycle; take the rest in name order and let failures be skipped
            ordered += sorted(pending)
            break
        ordered += ready
        pending -= set(ready)
    return ordered


def enum_label(conn: psycopg.Connection, udt: str) -> str | None:
    row = conn.execute(
        "SELECT e.enumlabel FROM pg_enum e JOIN pg_type t ON t.oid = e.enumtypid"
        " WHERE t.typname = %s ORDER BY e.enumsortorder LIMIT 1",
        (udt,),
    ).fetchone()
    return row[0] if row else None


def value_for(conn: psycopg.Connection, col: dict, row_index: int):
    """A plausible value for one column, chosen from its type alone."""
    dtype, udt = col["type"], col["udt"]
    tag = f"seed-{row_index}-{col['name']}"[:40]

    if dtype == "uuid":
        return uuid.uuid4()
    if dtype in ("character varying", "text", "character"):
        return tag
    if dtype in ("integer", "bigint", "smallint"):
        return row_index + 1
    if dtype in ("numeric", "double precision", "real"):
        return float(row_index + 1)
    if dtype == "boolean":
        return False
    if dtype in ("timestamp with time zone", "timestamp without time zone"):
        return "now()"
    if dtype == "date":
        return "current_date"
    if dtype in ("json", "jsonb"):
        return "{}"
    if dtype == "ARRAY":
        return "{}"
    if dtype == "USER-DEFINED":
        return enum_label(conn, udt)
    return None


def seed(conn: psycopg.Connection) -> dict[str, int]:
    columns, fks, pks = read_schema(conn)
    made: dict[str, list] = {}
    counts: dict[str, int] = {}

    for table in order_tables(columns, fks):
        if table in SKIP_TABLES:
            continue
        table_fks = fks.get(table, {})
        pk = pks.get(table)
        inserted = []
        for i in range(ROWS_PER_TABLE):
            names, values, placeholders = [], [], []
            ok = True
            for col in columns[table]:
                name = col["name"]
                ref = table_fks.get(name)
                if ref and ref[0] != table and made.get(ref[0]):
                    val = made[ref[0]][i % len(made[ref[0]])]
                elif ref:
                    if not col["nullable"]:
                        ok = False  # nothing to point at
                        break
                    continue
                elif col["default"] is not None or col["nullable"]:
                    continue  # let the default stand, or leave it null
                else:
                    val = value_for(conn, col, i)
                    if val is None:
                        ok = False
                        break
                names.append(name)
                if val in ("now()", "current_date"):
                    placeholders.append(val)
                else:
                    placeholders.append("%s")
                    values.append(val)
            if not ok:
                break

            stmt = sql.SQL("INSERT INTO {} ({}) VALUES ({}){} ").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, names)),
                sql.SQL(", ").join(sql.SQL(p) for p in placeholders),
                sql.SQL(f" RETURNING {pk}") if pk else sql.SQL(""),
            )
            try:
                with conn.transaction():
                    row = conn.execute(stmt, values).fetchone() if pk else None
                if row:
                    inserted.append(row[0])
            except Exception:
                break  # a check or unique constraint this generic seed cannot satisfy

        if inserted or (table in made):
            made[table] = inserted
        if inserted:
            counts[table] = len(inserted)

    return counts


def main() -> int:
    revs, seed_point = new_revisions()
    if not revs:
        print("OK: this branch adds no migrations (nothing to replay against data).")
        return 0
    if seed_point is None:
        print("Could not work out where the new revisions attach to the chain.")
        return 1

    print(f"New revisions: {', '.join(sorted(revs))}")
    print(f"Seeding at:    {seed_point}\n")

    recreate_database()
    if not alembic(seed_point):
        print("\nFAILED: could not migrate to the revision the branch builds on.")
        return 1

    with connect() as conn:
        counts = seed(conn)
    total = sum(counts.values())
    print(f"\nSeeded {total} rows across {len(counts)} tables.")

    missing = [t for t in MUST_SEED if not counts.get(t)]
    if missing:
        print(f"FAILED: nothing seeded into {', '.join(missing)}; the replay would prove nothing.")
        return 1

    if not alembic("head"):
        print("\nFAILED: the branch's migrations do not survive a database that holds rows.")
        print("Replaying on an empty database hides this: a backfill finds no rows to touch.")
        return 1

    with connect() as conn:
        after = {t: conn.execute(f'SELECT count(*) FROM "{t}"').fetchone()[0] for t in MUST_SEED}
    print(f"\nOK: {len(revs)} new revision(s) applied over seeded data. Core rows after: {after}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
