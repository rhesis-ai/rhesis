"""Drop test embeddings so they are made again from the new test text

The test shape change rewrote what a test's searchable text is built from, so every stored
test embedding holds the old wording. The embedding graph makes a missing embedding from
the test as it is now, and saving a test makes its own, so the stored ones are dropped.
Marking them stale instead can collide with the stale rows already there.

Downgrade can't bring them back; they are made again the same way.

Revision ID: dcbf595044b7
Revises: 8d847ef9c1a7
Create Date: 2026-12-15
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "dcbf595044b7"
down_revision: Union[str, None] = "8d847ef9c1a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DROP = sa.text("""
DELETE FROM embedding
WHERE entity_type = 'Test'
  AND organization_id = CAST(:org_id AS uuid)
  AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        conn.execute(_DROP, {"org_id": org_id, "project_id": project_id})


def downgrade() -> None:
    pass
