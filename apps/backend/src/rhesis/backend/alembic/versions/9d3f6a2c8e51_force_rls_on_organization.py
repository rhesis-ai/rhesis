"""Force row level security on organization

Applies the organization policy to a table owner too, as for every other tenant
table. The policy itself is unchanged.

Revision ID: 9d3f6a2c8e51
Revises: 5c9e2b7d4a13
Create Date: 2026-12-16
"""

from typing import Sequence, Union

from alembic import op

revision: str = "9d3f6a2c8e51"
down_revision: Union[str, None] = "5c9e2b7d4a13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE organization FORCE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.execute("ALTER TABLE organization NO FORCE ROW LEVEL SECURITY")
