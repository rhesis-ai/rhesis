"""Add token.issued_for: what software a key was minted for

``oauth:<grant id>`` for an agent key enrolled through a browser sign-in, so
revoking the grant revokes the key; ``local_instance`` for a local instance's
cloud link, so a new link replaces the old key. NULL for keys a person made.

Revision ID: c5e7a9b1d3f2
Revises: a2c4e6f8b0d1
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect

revision: str = "c5e7a9b1d3f2"
down_revision: Union[str, None] = "a2c4e6f8b0d1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_token_issued_for"


def _has_column() -> bool:
    return "issued_for" in [c["name"] for c in inspect(op.get_bind()).get_columns("token")]


def upgrade() -> None:
    if not _has_column():
        op.add_column("token", sa.Column("issued_for", sa.String(64), nullable=True))
        op.create_index(_INDEX, "token", ["issued_for"])


def downgrade() -> None:
    if _has_column():
        op.drop_index(_INDEX, table_name="token")
        op.drop_column("token", "issued_for")
