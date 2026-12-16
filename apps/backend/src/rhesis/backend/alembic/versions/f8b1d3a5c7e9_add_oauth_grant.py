"""Add the oauth_grant table for browser sign-in

One row per consent a user gives an OAuth client. Like ``refresh_token`` it has
no tenant columns and no RLS: it is read while authenticating, before a tenant is
bound, and every query filters by the user.

Revision ID: f8b1d3a5c7e9
Revises: 5c9e2b7d4a13
Create Date: 2026-12-07
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect
from sqlalchemy.dialects.postgresql import UUID

revision: str = "f8b1d3a5c7e9"
down_revision: Union[str, None] = "5c9e2b7d4a13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "oauth_grant"
_INDEXES = [
    ("ix_oauth_grant_id", ["id"], True),
    ("ix_oauth_grant_deleted_at", ["deleted_at"], False),
    ("ix_oauth_grant_user_id", ["user_id"], False),
]


def upgrade() -> None:
    if _TABLE in inspect(op.get_bind()).get_table_names():
        return
    op.create_table(
        _TABLE,
        sa.Column("id", UUID(), server_default=sa.text("gen_random_uuid()"), primary_key=True),
        sa.Column("nano_id", sa.String(), nullable=True, unique=True),
        sa.Column(
            "created_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "updated_at", sa.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("deleted_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("user_id", UUID(), sa.ForeignKey("user.id", ondelete="CASCADE"), nullable=False),
        sa.Column("client_id", sa.String(2048), nullable=False),
        sa.Column("client_name", sa.String(255), nullable=False),
        sa.Column("scope", sa.String(255), nullable=False),
        sa.Column("token_epoch", sa.TIMESTAMP(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.TIMESTAMP(timezone=True), nullable=True),
    )
    for name, columns, unique in _INDEXES:
        op.create_index(name, _TABLE, columns, unique=unique)


def downgrade() -> None:
    if _TABLE not in inspect(op.get_bind()).get_table_names():
        return
    for name, _, _ in reversed(_INDEXES):
        op.drop_index(name, table_name=_TABLE)
    op.drop_table(_TABLE)
