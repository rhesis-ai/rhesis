"""Drop five trace indexes another index already covers

Every span write updates all of ``trace``'s 35 indexes. These five add nothing a read can
use, because another index on the same leading column serves every lookup they could:

    idx_trace_test          (test_id)           same columns as ix_trace_test_id
    idx_trace_test_result   (test_result_id)    same columns as ix_trace_test_result_id
    ix_trace_environment    (environment)       leading column of idx_trace_environment_time
    ix_trace_span_name      (span_name)         leading column of idx_trace_span_name_time
    ix_trace_status_code    (status_code)       leading column of idx_trace_status_time

None of the five had a scan in a recorded evidence run (49 journeys, cold and warm), and no
query or hint names them. Together they are 11.8 MB on a 57k-span table.

Indexes that had no scans there but no twin either are kept until production usage is
checked; so are single-column indexes that did get scans, though a wider index covers them.

Both directions run CONCURRENTLY, outside the migration transaction.

Revision ID: c3d9e1f7a2b4
Revises: f2a8c4e6b1d3
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op

revision: str = "c3d9e1f7a2b4"
down_revision: Union[str, None] = "f2a8c4e6b1d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: index name -> its definition after ``ON trace``, to put it back.
INDEXES = {
    "idx_trace_test": "(test_id)",
    "idx_trace_test_result": "(test_result_id)",
    "ix_trace_environment": "(environment)",
    "ix_trace_span_name": "(span_name)",
    "ix_trace_status_code": "(status_code)",
}


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name, definition in INDEXES.items():
            op.execute(f'CREATE INDEX CONCURRENTLY IF NOT EXISTS "{name}" ON trace {definition}')
