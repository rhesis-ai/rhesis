"""Mark the metric links of a requirement that a test set file made

A sync takes back the links it made and leaves the ones people made.

Revision ID: a3c7e1f5b9d2
Revises: d4b8f2a6c1e7
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a3c7e1f5b9d2"
down_revision: Union[str, None] = "d4b8f2a6c1e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "requirement_metric",
        sa.Column("from_file", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("requirement_metric", "from_file")
