"""Resolve existing confirmations of an automated verdict

"Confirm verdict" on a test result records an annotation that only agrees with
the automated outcome. Those are now created resolved, since they leave nothing
open to act on. This resolves the ones made before, recognised by the comment
the app has always written for them, by the person who confirmed.

Revision ID: 84de22e9850a
Revises: b4147911f053
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "84de22e9850a"
down_revision: Union[str, None] = "b4147911f053"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RESOLVE_CONFIRMATIONS = sa.text("""
    UPDATE annotation
    SET resolved = true,
        resolved_at = COALESCE(updated_at, created_at, now()),
        resolved_by_id = user_id
    WHERE entity_type = 'TestResult'
      AND resolved = false
      AND comments IN (
        'Confirmed automated pass result.',
        'Confirmed automated fail result.'
      )
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    conn = op.get_bind()
    # annotation carries project_id: without walking projects, project_isolation
    # hides every project row from a role without BYPASSRLS.
    for org_id, project_id in iter_tenant_scopes(conn):
        conn.execute(_RESOLVE_CONFIRMATIONS, {"org_id": org_id, "project_id": project_id})


def downgrade() -> None:
    # Not reversible: a confirmation resolved here can't be told apart from one
    # resolved by hand, so reopening any of them would guess.
    pass
