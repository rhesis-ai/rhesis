"""Add tool.oauth, what renews the access of a tool connected with OAuth

Revision ID: d7b2e4f81c36
Revises: c3f7a9e15d82
Create Date: 2026-12-28
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d7b2e4f81c36"
down_revision: Union[str, None] = "c3f7a9e15d82"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # EncryptedString in the model; the column holds the ciphertext.
    op.add_column("tool", sa.Column("oauth", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("tool", "oauth")
