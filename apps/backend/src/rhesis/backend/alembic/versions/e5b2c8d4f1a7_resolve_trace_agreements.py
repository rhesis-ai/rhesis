"""Resolve existing agreements with a trace's automated result

"Agree" on a trace's evaluation records an annotation that only agrees with
the automated result. Those are now created resolved, as verdict
confirmations on test results are (84de22e9850a). This resolves the ones made
before, recognised by the comment the app has always written for them.

Revision ID: e5b2c8d4f1a7
Revises: 926f479a7454
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "e5b2c8d4f1a7"
down_revision: Union[str, None] = "926f479a7454"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_RESOLVE_AGREEMENTS = sa.text("""
    UPDATE annotation
    SET resolved = true,
        resolved_at = COALESCE(updated_at, created_at, now()),
        resolved_by_id = user_id
    WHERE entity_type = 'Trace'
      AND resolved = false
      AND comments = 'Agreed with the automated result.'
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    conn = op.get_bind()
    # annotation carries project_id: without walking projects, project_isolation
    # hides every project row from a role without BYPASSRLS.
    for org_id, project_id in iter_tenant_scopes(conn):
        conn.execute(_RESOLVE_AGREEMENTS, {"org_id": org_id, "project_id": project_id})


def downgrade() -> None:
    # Not reversible: an agreement resolved here can't be told apart from one
    # resolved by hand.
    pass
