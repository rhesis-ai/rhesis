"""Store test sets kept as files

A test set can be kept as a YAML file in a repository. ``test_set.key`` is the file's name
and ``test_set.file_source`` says which repository, path, branch and commit it came from.

Each edited version of a test is its own row, so two branches can run different versions at
the same time and a run is never compared with an older version of a test. A version is found
by its test set, the test's key and a hash of its content. A metric defined in a file is
versioned the same way, by a hash of its name and settings.

Every column is nullable without a default: existing rows stay as they are, and the previous
release's images keep working.

Revision ID: d4b8f2a6c1e7
Revises: b1f7a3c9e204
Create Date: 2026-12-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

from rhesis.backend.alembic.utils.idempotency import column_exists, fk_exists, index_exists
from rhesis.backend.app.models.guid import GUID

revision: str = "d4b8f2a6c1e7"
down_revision: Union[str, None] = "b1f7a3c9e204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_COLUMNS = (
    ("test_set", "key", sa.String(100)),
    ("test_set", "file_source", JSONB()),
    ("test", "key", sa.String(100)),
    ("test", "content_hash", sa.String(64)),
    ("test", "file_test_set_id", GUID()),
    ("metric", "content_hash", sa.String(64)),
)
_FK = "fk_test_file_test_set_id"
# (name, table, columns, rows it covers). Deleted rows count too, so a sync brings one back
# with its history, and restoring one from the recycle bin can't clash with a newer copy.
_INDEXES = (
    (
        "uq_test_set_file",
        "test_set",
        "project_id, coalesce(file_source->>'repo', ''), key",
        "key IS NOT NULL",
    ),
    (
        "uq_test_version",
        "test",
        "file_test_set_id, key, content_hash",
        "file_test_set_id IS NOT NULL",
    ),
    (
        "uq_metric_version",
        "metric",
        "project_id, content_hash",
        "content_hash IS NOT NULL",
    ),
)


def upgrade() -> None:
    conn = op.get_bind()
    for table, name, column_type in _COLUMNS:
        if not column_exists(conn, table, name):
            op.add_column(table, sa.Column(name, column_type, nullable=True))
    if not fk_exists(conn, _FK, "test"):
        # NOT VALID first: test is a hot table, and validating takes a weaker lock.
        op.execute(
            f"ALTER TABLE test ADD CONSTRAINT {_FK} FOREIGN KEY (file_test_set_id) "
            "REFERENCES test_set (id) ON DELETE SET NULL NOT VALID"
        )
        op.execute(f"ALTER TABLE test VALIDATE CONSTRAINT {_FK}")
    for name, table, columns, rows in _INDEXES:
        op.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {name} ON {table} ({columns}) WHERE {rows}")


def downgrade() -> None:
    conn = op.get_bind()
    for name, table, _, _ in _INDEXES:
        if index_exists(conn, name):
            op.drop_index(name, table_name=table)
    if fk_exists(conn, _FK, "test"):
        op.drop_constraint(_FK, "test", type_="foreignkey")
    for table, name, _ in reversed(_COLUMNS):
        if column_exists(conn, table, name):
            op.drop_column(table, name)
