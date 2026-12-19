"""Drop the test statuses nothing uses

Tests no longer carry a status, so every status of the ``Test`` entity type is left over:
the seeded ``Test``, ``New`` and ``Review`` and any an organization added. Each is deleted
unless some row still points at it.

Downgrade leaves them deleted: nothing reads them.

Revision ID: a6dd68a61b3d
Revises: b37df114a85a
Create Date: 2026-12-19
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.exc import IntegrityError

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "a6dd68a61b3d"
down_revision: Union[str, None] = "b37df114a85a"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TEST_STATUSES = sa.text("""
    SELECT s.id FROM status s
    JOIN type_lookup tl ON tl.id = s.entity_type_id
    WHERE tl.type_name = 'EntityType' AND tl.type_value = 'Test'
      AND s.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")
_DELETE = sa.text("DELETE FROM status WHERE id = :id")


def upgrade() -> None:
    conn = op.get_bind()
    for _, project_id in iter_tenant_scopes(conn):
        for status_id in conn.execute(_TEST_STATUSES, {"project_id": project_id}).scalars().all():
            # A row out of this scope's sight may still point at it; the foreign key says so.
            savepoint = conn.begin_nested()
            try:
                conn.execute(_DELETE, {"id": status_id})
                savepoint.commit()
            except IntegrityError:
                savepoint.rollback()


def downgrade() -> None:
    pass
