"""Index a project's newest roots, and spans by endpoint and agent

Three reads on ``trace`` had no index they could use.

``ix_trace_project_root_time``: the metric editor's target preview reads a project's 50
newest traces by their latest root span. Only ``idx_trace_project_time`` covers the project
and start time, and it holds every span, so Postgres read the whole table (all projects).
This one holds only live roots and carries ``trace_id`` and ``organization_id``.

``ix_trace_endpoint_id`` and ``ix_trace_agent_name``: the traces list's endpoint filter, the
endpoint report and target availability find an endpoint's root spans by ``endpoint.id``,
and the agent filter finds spans by ``ai.agent.name``. They used JSON containment for the
GIN index on ``attributes``, but under row-level security the planner can't use that index
for ``@>`` (it isn't leakproof), so each read scanned the project's spans. They now compare
``attributes ->> key`` as text, which these expression indexes serve. Each holds only the
spans carrying the key.

Measured as a NOBYPASSRLS role on 5,200 traces and 133k spans in one project (180k in the
table), medians of 5, with the query changes that come with them:

    preview's newest trace ids    113 ms (Seq Scan, 44k buffers) ->  4 ms (index-only)
    traces list, endpoint filter  1,543 ms                       -> 28 ms
    traces list, agent filter       535 ms                       -> 55 ms

The two expression indexes are 88 kB and 192 kB there.

All three build CONCURRENTLY, outside the migration transaction.

Revision ID: f2a8c4e6b1d3
Revises: b7e4c1a9d320
Create Date: 2026-12-01
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "f2a8c4e6b1d3"
down_revision: Union[str, None] = "b7e4c1a9d320"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

#: index name -> its definition after ``ON trace``.
INDEXES = {
    "ix_trace_project_root_time": (
        "(project_id, start_time DESC) INCLUDE (trace_id, organization_id) "
        "WHERE is_root IS TRUE AND deleted_at IS NULL"
    ),
    "ix_trace_endpoint_id": (
        "((attributes ->> 'endpoint.id'), project_id) "
        "WHERE (attributes ->> 'endpoint.id') IS NOT NULL"
    ),
    "ix_trace_agent_name": (
        "((attributes ->> 'ai.agent.name'), project_id) "
        "WHERE (attributes ->> 'ai.agent.name') IS NOT NULL"
    ),
}


def _drop_if_invalid(name: str) -> None:
    # A failed CONCURRENTLY build leaves an INVALID index, which IF NOT EXISTS would keep.
    invalid = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT 1 FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
                "WHERE NOT i.indisvalid AND c.relname = :name"
            ),
            {"name": name},
        )
        .first()
    )
    if invalid:
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')


def upgrade() -> None:
    with op.get_context().autocommit_block():
        for name, definition in INDEXES.items():
            _drop_if_invalid(name)
            op.execute(f'CREATE INDEX CONCURRENTLY IF NOT EXISTS "{name}" ON trace {definition}')


def downgrade() -> None:
    with op.get_context().autocommit_block():
        for name in INDEXES:
            op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{name}"')
