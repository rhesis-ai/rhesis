"""Move a project's trace sampling rate to its own attribute

A project kept its evaluation sampling rate inside ``attributes.trace_metrics`` when that
was an object. It now lives in ``attributes.trace_sampling_rate``, next to the retention
window, and the org can set a default. This moves each stored rate out. A rate of 0 meant
"judge nothing", which ``trace_metrics.enabled = false`` already says, so it becomes that.

Revision ID: c5d1e9a7b3f2
Revises: b4e8d2f6a9c1
Create Date: 2026-12-09
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "c5d1e9a7b3f2"
down_revision: Union[str, None] = "b4e8d2f6a9c1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_MOVE = sa.text("""
    UPDATE project
    SET attributes = CASE
        WHEN (attributes #>> '{trace_metrics,sampling_rate}')::numeric <= 0
            THEN jsonb_set(
                attributes #- '{trace_metrics,sampling_rate}',
                '{trace_metrics,enabled}',
                'false'::jsonb
            )
        ELSE (attributes #- '{trace_metrics,sampling_rate}')
            || jsonb_build_object(
                'trace_sampling_rate',
                LEAST((attributes #>> '{trace_metrics,sampling_rate}')::numeric, 1)
            )
    END
    WHERE id = CAST(:project_id AS uuid)
      AND jsonb_typeof(attributes #> '{trace_metrics,sampling_rate}') = 'number'
      AND NOT attributes ? 'trace_sampling_rate'
""")

# Only drops a rate a project already overrides; the attribute wins either way.
_DROP_SHADOWED = sa.text("""
    UPDATE project
    SET attributes = attributes #- '{trace_metrics,sampling_rate}'
    WHERE id = CAST(:project_id AS uuid)
      AND attributes #> '{trace_metrics,sampling_rate}' IS NOT NULL
""")


def upgrade() -> None:
    conn = op.get_bind()
    for _org_id, project_id in iter_tenant_scopes(conn):
        if project_id is None:
            continue
        conn.execute(_MOVE, {"project_id": project_id})
        conn.execute(_DROP_SHADOWED, {"project_id": project_id})


def downgrade() -> None:
    # The rate stays in trace_sampling_rate, which the previous release ignores; projects
    # then judge every trace until a rate is set again.
    pass
