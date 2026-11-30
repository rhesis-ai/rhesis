"""default user.is_active in the database

``is_active`` only had an ORM default, so a user inserted with SQL got NULL. The app
reads NULL three ways: refresh and the WebSocket membership check treat it as
inactive, ``other_org_member_exists`` as active, and ``get_organization_users`` leaves
it out. Every user the app creates starts active, so NULL rows become ``true`` and
the column gets a server default and NOT NULL.

Revision ID: e79d2f032d81
Revises: a3c8e1f5b7d2
Create Date: 2026-11-30

"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "e79d2f032d81"
down_revision: Union[str, None] = "a3c8e1f5b7d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute('UPDATE "user" SET is_active = true WHERE is_active IS NULL')
    op.alter_column(
        "user",
        "is_active",
        existing_type=sa.Boolean(),
        server_default=sa.true(),
        nullable=False,
    )


def downgrade() -> None:
    # The backfilled rows keep ``true``; NULL carried no meaning to restore.
    op.alter_column(
        "user",
        "is_active",
        existing_type=sa.Boolean(),
        server_default=None,
        nullable=True,
    )
