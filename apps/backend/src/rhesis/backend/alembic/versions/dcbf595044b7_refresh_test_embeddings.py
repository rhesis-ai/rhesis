"""Mark test embeddings stale so they are made again from the new test text

The test shape change rewrote what a test's searchable text is built from, so every stored
test embedding holds the old wording. A stale embedding counts as missing, and the
embedding graph makes it again from the test as it is now. An active one whose stale twin
already exists is deleted instead, since the twin holds the same text.

Downgrade leaves them stale.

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

_IN_SCOPE = """
    {t}.organization_id = CAST(:org_id AS uuid)
    AND {t}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

# Row-level security hides another project's statuses, so every scope's are gathered first.
_STATUSES = "CREATE TEMP TABLE _embedding_status (organization_id uuid, name text, id uuid)"
_GATHER = f"""
INSERT INTO _embedding_status
SELECT s.organization_id, s.name, s.id FROM status s
JOIN type_lookup tl ON tl.id = s.entity_type_id
WHERE tl.type_name = 'EntityType' AND tl.type_value = 'Embedding'
  AND s.name IN ('active', 'stale') AND {_IN_SCOPE.format(t="s")}
"""

_STALE = """(SELECT st.id FROM _embedding_status st
    WHERE st.organization_id = e.organization_id AND st.name = 'stale' ORDER BY st.id LIMIT 1)"""

_ACTIVE_TEST = f"""
    {_IN_SCOPE.format(t="e")} AND e.entity_type = 'Test'
    AND e.status_id IN (SELECT st.id FROM _embedding_status st WHERE st.name = 'active')
"""

_STALE_TWIN = f"""EXISTS (
    SELECT 1 FROM embedding d
    WHERE d.organization_id = e.organization_id AND d.entity_type = e.entity_type
      AND d.entity_id = e.entity_id AND d.config_hash = e.config_hash
      AND d.text_hash = e.text_hash AND d.status_id = {_STALE})"""

_MARK_STALE = f"""
UPDATE embedding e SET status_id = {_STALE}
WHERE {_ACTIVE_TEST} AND {_STALE} IS NOT NULL AND NOT {_STALE_TWIN}
"""

_DROP_TWINS = f"DELETE FROM embedding e WHERE {_ACTIVE_TEST} AND {_STALE_TWIN}"


def _each_scope(*statements: str) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})


def upgrade() -> None:
    op.execute(_STATUSES)
    _each_scope(_GATHER)
    _each_scope(_MARK_STALE, _DROP_TWINS)
    op.execute("DROP TABLE _embedding_status")


def downgrade() -> None:
    pass
