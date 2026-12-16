"""Delete a deleted user's dev sessions

A dev session is one developer's work log, like their Architect sessions, so
delete_user_and_organization_data deletes it with them instead of passing it to the
organization's owner. Its items and events go with it; the runs and entities it tagged stay.

Revision ID: b77fefdf5475
Revises: f3c5e7a9b1d4
Create Date: 2026-12-16
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "b77fefdf5475"
down_revision: Union[str, None] = "f3c5e7a9b1d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_PERSONAL = "ARRAY['architect_session', 'subscription', 'token']"


def previous_migration():
    spec = importlib.util.spec_from_file_location(
        "keep_rows_in_orgs_that_stay",
        Path(__file__).parent / "5c9e2b7d4a13_keep_rows_in_orgs_that_stay.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# Mirrored in alembic/delete_user_and_organization_data.sql.
PROCEDURE = previous_migration().PROCEDURE.replace(
    _PERSONAL, "ARRAY['architect_session', 'dev_session', 'subscription', 'token']"
)


def upgrade() -> None:
    op.execute(PROCEDURE)


def downgrade() -> None:
    op.execute(previous_migration().PROCEDURE)
