"""Clear the outputs and scores Explorer stored on its tests

Explorer kept each test's endpoint output, metric scores and pass/fail label in
``test.test_metadata``. Its results now come from test runs, so those keys are dropped from
every Explorer test (``explorer_row``). A topic marker keeps its ``label``, which is what
makes it one. Other keys stay; metadata left empty becomes NULL. The label annotations
people set stay as they are.

Each tenant scope is bound in turn and walked in keyset pages that commit one at a time,
as in ``21092829fe9f``. The downgrade can't restore what was cleared.

Revision ID: d460475bf111
Revises: 5c2e8f1a9b3d
Create Date: 2026-12-18
"""

import logging
from contextlib import contextmanager
from typing import Iterator, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "d460475bf111"
down_revision: Union[str, None] = "5c2e8f1a9b3d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_PAGE_SIZE = 500
_LOCK_TIMEOUT = "120s"
_ZERO_ID = "00000000-0000-0000-0000-000000000000"

# The keys Explorer kept its own results under, and the topic marker label, as of this revision.
RESULT_KEYS = ["output", "label", "labeler", "model_score", "metrics", "evaluation"]
MARKER_KEYS = [key for key in RESULT_KEYS if key != "label"]
TOPIC_MARKER = "topic_marker"

_PAGE = sa.text("""
    SELECT CAST(id AS text) AS id FROM test
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND explorer_row
      AND id > CAST(:after AS uuid)
      AND jsonb_typeof(test_metadata) = 'object'
      AND test_metadata ?| CASE
          WHEN test_metadata ->> 'label' = :marker THEN CAST(:marker_keys AS text[])
          ELSE CAST(:keys AS text[])
      END
    ORDER BY id
    LIMIT :limit
""")

_CLEAR = sa.text("""
    UPDATE test SET test_metadata = NULLIF(
        test_metadata - CASE
            WHEN test_metadata ->> 'label' = :marker THEN CAST(:marker_keys AS text[])
            ELSE CAST(:keys AS text[])
        END,
        CAST('{}' AS jsonb)
    )
    WHERE id = ANY(CAST(:ids AS uuid[]))
""")

_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def _clear_scope(conn, org_id: str, project_id: Optional[str], page_size: int) -> int:
    cleared = 0
    after = _ZERO_ID
    keys = {"marker": TOPIC_MARKER, "marker_keys": MARKER_KEYS, "keys": RESULT_KEYS}
    scope = {"org_id": org_id, "project_id": project_id, "limit": page_size, **keys}
    while True:
        ids = [row.id for row in conn.execute(_PAGE, {**scope, "after": after})]
        if not ids:
            return cleared
        conn.execute(_CLEAR, {"ids": ids, **keys})
        cleared += len(ids)
        after = ids[-1]


def migrate(conn, page_size: int = _PAGE_SIZE) -> int:
    """Clear every scope's Explorer results; returns how many tests changed."""
    cleared = 0
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            cleared += _clear_scope(conn, org_id, project_id, page_size)
    finally:
        conn.execute(_UNBIND)
    logger.info("Explorer tests with stored results cleared: %s", cleared)
    return cleared


@contextmanager
def _autocommit_with_lock_timeout() -> Iterator[sa.engine.Connection]:
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        conn.execute(sa.text(f"SET lock_timeout = '{_LOCK_TIMEOUT}'"))
        try:
            yield conn
        finally:
            conn.execute(sa.text("RESET lock_timeout"))


def upgrade() -> None:
    with _autocommit_with_lock_timeout() as conn:
        migrate(conn)


def downgrade() -> None:
    pass
