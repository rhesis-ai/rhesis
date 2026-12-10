"""Add monday.com ToolProviderType.

Revision ID: a7c4e9d2b6f1
Revises: d8e2a4c6f1b9
Create Date: 2026-12-11
"""

from typing import Sequence, Union

from alembic import op

from rhesis.backend.alembic.utils.template_loader import (
    load_cleanup_type_lookup_template,
    load_type_lookup_template,
)

revision: str = "a7c4e9d2b6f1"
down_revision: Union[str, None] = "d8e2a4c6f1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    provider_type_values = """
        ('ToolProviderType', 'monday', 'monday.com integration')
    """
    op.execute(load_type_lookup_template(provider_type_values))


def downgrade() -> None:
    op.execute(
        """
        DELETE FROM tool
        WHERE tool_provider_type_id IN (
            SELECT id FROM type_lookup
            WHERE type_name = 'ToolProviderType' AND type_value = 'monday'
        );
        """
    )
    op.execute(load_cleanup_type_lookup_template("ToolProviderType", "'monday'"))
