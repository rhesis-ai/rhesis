"""Rename repeats to trials

One play of a test within a run is a trial, everywhere. Renames the two columns, their
indexes, and the ``repeats`` key of runs, configurations, batch schedules and stored comparisons.

The columns come last: their rename locks out readers until the commit.

Revision ID: c8e4a2d6b1f9
Revises: b6d3f9a1c7e2
Create Date: 2027-01-02
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "c8e4a2d6b1f9"
down_revision: Union[str, None] = "b6d3f9a1c7e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    organization_id = CAST(:org_id AS uuid)
    AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""
# A schedule's own "repeats" ("Every weekday at 09:00") is worked out when read, never stored.
_TOP_LEVEL = """
    UPDATE {table}
    SET attributes = (attributes - '{old}') || jsonb_build_object('{new}', attributes -> '{old}')
    WHERE attributes ? '{old}' AND
"""
_NESTED = """
    UPDATE {table}
    SET {column} = jsonb_set(
        {column} #- '{{{path},{old}}}', '{{{path},{new}}}', {column} #> '{{{path},{old}}}'
    )
    WHERE {column} #> '{{{path}}}' ? '{old}' AND
"""
_NESTED_IN = (
    ("test_configuration", "attributes", "group_run_settings,execution_options"),
    ("run_comparison", "result", "run"),
    ("run_comparison", "result", "baseline"),
)
_INDEXES = ("ix_test_result_run_test_{}", "ix_probe_read_run_test_{}")


def _rename(old: str, new: str) -> None:
    conn = op.get_bind()
    keys = {"old": f"{old}s", "new": f"{new}s"}
    updates = [_TOP_LEVEL.format(table=t, **keys) for t in ("test_run", "test_configuration")]
    updates += [
        _NESTED.format(table=table, column=column, path=path, **keys)
        for table, column, path in _NESTED_IN
    ]
    statements = [sa.text(update + _IN_SCOPE) for update in updates]
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(statement, {"org_id": org_id, "project_id": project_id})
    for name in _INDEXES:
        op.execute(f"ALTER INDEX {name.format(old)} RENAME TO {name.format(new)}")
    for table in ("probe_read", "test_result"):
        op.alter_column(table, f"{old}_index", new_column_name=f"{new}_index")


def upgrade() -> None:
    _rename("repeat", "trial")


def downgrade() -> None:
    _rename("trial", "repeat")
