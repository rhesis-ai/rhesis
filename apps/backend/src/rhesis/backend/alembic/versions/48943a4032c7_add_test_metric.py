"""Attach project metrics to one test

``test_metric`` links a test to project metrics it is judged with, on top of its test set's
or requirement's. Scoped like ``test_set_metric``, with the current RLS policy bodies.

Revision ID: 48943a4032c7
Revises: d072a99a1844
Create Date: 2026-12-21
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision: str = "48943a4032c7"
down_revision: Union[str, None] = "d072a99a1844"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "test_metric"


def _create_table() -> None:
    op.create_table(
        _TABLE,
        sa.Column(
            "test_id", UUID(), sa.ForeignKey("test.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "metric_id", UUID(), sa.ForeignKey("metric.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column("user_id", UUID(), sa.ForeignKey("user.id"), nullable=False),
        sa.Column("organization_id", UUID(), sa.ForeignKey("organization.id"), nullable=False),
        sa.Column("project_id", UUID(), sa.ForeignKey("project.id"), nullable=True),
    )
    op.create_index(f"ix_{_TABLE}_metric_id", _TABLE, ["metric_id"])
    op.create_index(f"ix_{_TABLE}_organization_id", _TABLE, ["organization_id"])
    op.create_index(f"ix_{_TABLE}_project_id", _TABLE, ["project_id"])


def _enable_rls() -> None:
    # Current policy bodies: tenant_isolation from f4a91c3e7b52, project_isolation
    # from b8d2f3e4a5c6.
    op.execute(f"ALTER TABLE {_TABLE} ENABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER TABLE {_TABLE} FORCE ROW LEVEL SECURITY")
    op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
    op.execute(f"""
        CREATE POLICY tenant_isolation ON {_TABLE} AS PERMISSIVE FOR ALL TO public
            USING (organization_id = (SELECT NULLIF(
                current_setting('app.current_organization', true), '')::uuid))
    """)
    op.execute(f"DROP POLICY IF EXISTS project_isolation ON {_TABLE}")
    op.execute(f"""
        CREATE POLICY project_isolation ON {_TABLE}
            AS RESTRICTIVE
            FOR ALL
            USING (
                project_id = (SELECT NULLIF(current_setting('app.current_project', true), '')::uuid)
                OR project_id IS NULL
                OR (SELECT current_setting('app.current_organization', true)) = ''
            )
    """)


def upgrade() -> None:
    if _TABLE not in inspect(op.get_bind()).get_table_names():
        _create_table()
    # Outside the guard, so a table made some other way gets the policies too.
    _enable_rls()


def downgrade() -> None:
    if _TABLE in inspect(op.get_bind()).get_table_names():
        op.execute(f"DROP POLICY IF EXISTS project_isolation ON {_TABLE}")
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation ON {_TABLE}")
        op.drop_table(_TABLE)
