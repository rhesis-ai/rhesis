"""Store metric tuning cases as turns

A tuning case kept what its metric judges as one payload in ``test.test_parameters``:
``input``, ``output`` and ``reference_answer`` (``expected_output`` on older cases). A case is
now a conversation stored as the test's turns, so each payload becomes one turn with
``input`` and ``reply``, and ``test_parameters`` keeps only the reference answer, NULL when
there is none. Tuning cases are the tests with a ``metric_id``.

The downgrade writes the last turn back into the payload; earlier turns stay in ``turns``.

Each tenant scope is bound in turn and walked in keyset pages that commit one at a time,
as in ``d460475bf111``.

Revision ID: 19cc6211b55c
Revises: d460475bf111
Create Date: 2026-12-19
"""

import logging
from contextlib import contextmanager
from typing import Iterator, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "19cc6211b55c"
down_revision: Union[str, None] = "d460475bf111"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_PAGE_SIZE = 500
_LOCK_TIMEOUT = "120s"
_ZERO_ID = "00000000-0000-0000-0000-000000000000"

_SCOPE = """
    organization_id = CAST(:org_id AS uuid)
    AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
    AND metric_id IS NOT NULL
    AND id > CAST(:after AS uuid)
"""

_UPGRADE_PAGE = sa.text(f"""
    SELECT CAST(id AS text) AS id FROM test
    WHERE {_SCOPE} AND jsonb_typeof(test_parameters) = 'object'
      AND (test_parameters ? 'input' OR test_parameters ? 'output')
    ORDER BY id
    LIMIT :limit
""")

_UPGRADE = sa.text("""
    UPDATE test SET
        -- Several turns are a conversation a downgrade left behind: its earlier turns stay,
        -- and the payload, which an older release may have edited, is its last turn.
        turns = CASE WHEN jsonb_typeof(turns) = 'array' AND jsonb_array_length(turns) > 1
            THEN turns - -1
            ELSE CAST('[]' AS jsonb)
        END || jsonb_build_array(jsonb_build_object(
            'input', COALESCE(test_parameters ->> 'input', ''),
            'reply', COALESCE(test_parameters ->> 'output', '')
        )),
        test_parameters = NULLIF(
            jsonb_strip_nulls(jsonb_build_object('reference_answer', COALESCE(
                NULLIF(test_parameters ->> 'reference_answer', ''),
                NULLIF(test_parameters ->> 'expected_output', '')
            ))),
            CAST('{}' AS jsonb)
        )
    WHERE id = ANY(CAST(:ids AS uuid[]))
""")

_DOWNGRADE_PAGE = sa.text(f"""
    SELECT CAST(id AS text) AS id FROM test
    WHERE {_SCOPE} AND jsonb_array_length(turns) > 0
      AND NOT COALESCE(test_parameters ? 'input', false)
    ORDER BY id
    LIMIT :limit
""")

_DOWNGRADE = sa.text("""
    UPDATE test SET test_parameters = COALESCE(test_parameters, CAST('{}' AS jsonb))
        || jsonb_build_object('input', turns -> -1 ->> 'input', 'output', turns -> -1 ->> 'reply')
    WHERE id = ANY(CAST(:ids AS uuid[]))
""")

_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def _walk(conn, page: sa.TextClause, change: sa.TextClause, page_size: int) -> int:
    changed = 0
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            changed += _walk_scope(conn, page, change, org_id, project_id, page_size)
    finally:
        conn.execute(_UNBIND)
    return changed


def _walk_scope(
    conn,
    page: sa.TextClause,
    change: sa.TextClause,
    org_id: str,
    project_id: Optional[str],
    page_size: int,
) -> int:
    changed = 0
    after = _ZERO_ID
    scope = {"org_id": org_id, "project_id": project_id, "limit": page_size}
    while True:
        ids = [row.id for row in conn.execute(page, {**scope, "after": after})]
        if not ids:
            return changed
        conn.execute(change, {"ids": ids})
        changed += len(ids)
        after = ids[-1]


def migrate(conn, page_size: int = _PAGE_SIZE) -> int:
    """Move every tuning case's payload into its turns; returns how many cases changed."""
    changed = _walk(conn, _UPGRADE_PAGE, _UPGRADE, page_size)
    logger.info("Tuning cases stored as turns: %s", changed)
    return changed


def revert(conn, page_size: int = _PAGE_SIZE) -> int:
    """Write every tuning case's last turn back as its payload."""
    changed = _walk(conn, _DOWNGRADE_PAGE, _DOWNGRADE, page_size)
    logger.info("Tuning cases given back their payload: %s", changed)
    return changed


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
    with _autocommit_with_lock_timeout() as conn:
        revert(conn)
