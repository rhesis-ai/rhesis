"""Add metric_result.relevant_spans: the spans a judge reading the trace cited

The same list sits in the result's JSONB entry for the drawer and the API; this column is
what the trace view reads, from the rows it already loads. Never filtered on, so no index.
Older results have no citations and are not backfilled.

Revision ID: e6e283848186
Revises: a496337971e6
Create Date: 2026-11-30
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "e6e283848186"
down_revision: Union[str, None] = "a496337971e6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "metric_result",
        sa.Column("relevant_spans", JSONB(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("metric_result", "relevant_spans")
