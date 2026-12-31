"""Tell regular runs of `rhesis run` from its development runs

Revision ID: c5d9e3b7a1f4
Revises: a3c7e1f5b9d2
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c5d9e3b7a1f4"
down_revision: Union[str, None] = "a3c7e1f5b9d2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _allow(*origins: str) -> None:
    op.drop_constraint("ck_test_run_origin", "test_run", type_="check")
    listed = ",".join(f"'{origin}'" for origin in origins)
    op.create_check_constraint("ck_test_run_origin", "test_run", f"origin IN ({listed})")


def upgrade() -> None:
    _allow("local", "cli", "platform")
    # Before --dev existed every `rhesis run` was stored as local, and nobody had marked it.
    op.execute("UPDATE test_run SET origin = 'cli' WHERE origin = 'local'")


def downgrade() -> None:
    op.execute("UPDATE test_run SET origin = 'local' WHERE origin = 'cli'")
    _allow("local", "platform")
