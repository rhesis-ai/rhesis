"""Keep conversation results on each trace's first root span only

The conversation evaluation used to copy ``trace_metrics.conversation_metrics`` onto every
span of the trace. It now writes the trace's first root span (the earliest root, by
``start_time`` then ``id``) and nothing else, so this drops the copies on the other spans.

For each trace with a copy off its first root:
- If the first root has no ``conversation_metrics`` of its own, it takes the copy from the
  earliest root that has one (the one 8cce560cced1's backfill read), else from the earliest
  span. A first root whose ``trace_metrics`` isn't a JSON object or null is left alone.
- The copies on other spans are then dropped, but only once the first root holds the
  result, so nothing is lost. A span left with ``{}`` goes back to NULL.

A trace with no root span is left as it is. Statuses copied with the result stay: the
traces list and the trace view read the verdict from the first root.

Walks every project of every organization (``iter_tenant_scopes``), a page of traces per
statement. Rerunning finds nothing to do.

Revision ID: a496337971e6
Revises: 80adc3d3a157
Create Date: 2026-11-30
"""

from typing import List, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "a496337971e6"
down_revision: Union[str, None] = "80adc3d3a157"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BATCH_SIZE = 500

_KEY = "conversation_metrics"

_IN_SCOPE = """{alias}.organization_id = CAST(:org_id AS uuid)
      AND {alias}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""

_HAS_KEY = "(jsonb_typeof({alias}.trace_metrics) = 'object' AND {alias}.trace_metrics ? :key)"

# The first root of each of the page's traces, in scope.
_FIRST_ROOTS = f"""
    SELECT DISTINCT ON (f.trace_id) f.id, f.trace_id
    FROM trace f
    WHERE {_IN_SCOPE.format(alias="f")}
      AND f.trace_id = ANY(:trace_ids)
      AND f.parent_span_id IS NULL
    ORDER BY f.trace_id, f.start_time, f.id"""

# Traces with a copy on a span that isn't their first root, a page after :after.
_PENDING = sa.text(f"""
    SELECT DISTINCT s.trace_id
    FROM trace s
    WHERE {_IN_SCOPE.format(alias="s")}
      AND {_HAS_KEY.format(alias="s")}
      AND s.trace_id > :after
      AND s.id <> (
          SELECT f.id FROM trace f
          WHERE f.organization_id = s.organization_id
            AND f.project_id IS NOT DISTINCT FROM s.project_id
            AND f.trace_id = s.trace_id
            AND f.parent_span_id IS NULL
          ORDER BY f.start_time, f.id
          LIMIT 1)
    ORDER BY s.trace_id
    LIMIT :limit
""")

_MOVE_TO_FIRST_ROOT = sa.text(f"""
    WITH first AS ({_FIRST_ROOTS}),
    donor AS (
        SELECT DISTINCT ON (d.trace_id) d.trace_id, d.trace_metrics -> :key AS value
        FROM trace d
        JOIN first ON d.trace_id = first.trace_id
        WHERE {_IN_SCOPE.format(alias="d")}
          AND d.id <> first.id
          AND {_HAS_KEY.format(alias="d")}
        ORDER BY d.trace_id, (d.parent_span_id IS NULL) DESC, d.start_time, d.id
    )
    UPDATE trace t
    SET trace_metrics = CASE WHEN jsonb_typeof(t.trace_metrics) = 'object'
            THEN t.trace_metrics ELSE '{{}}'::jsonb END
        || jsonb_build_object(CAST(:key AS text), donor.value)
    FROM first
    JOIN donor ON donor.trace_id = first.trace_id
    WHERE t.id = first.id
      AND COALESCE(jsonb_typeof(t.trace_metrics), 'null') IN ('null', 'object')
      AND NOT COALESCE({_HAS_KEY.format(alias="t")}, false)
""")

_DROP_COPIES = sa.text(f"""
    WITH first AS ({_FIRST_ROOTS})
    UPDATE trace t
    SET trace_metrics = NULLIF(t.trace_metrics - CAST(:key AS text), '{{}}'::jsonb)
    FROM first
    JOIN trace k ON k.id = first.id
    WHERE {_IN_SCOPE.format(alias="t")}
      AND t.trace_id = first.trace_id
      AND t.id <> first.id
      AND {_HAS_KEY.format(alias="t")}
      AND {_HAS_KEY.format(alias="k")}
""")


def clear_scope(conn, org_id: str, project_id: Optional[str], batch_size: int = BATCH_SIZE) -> int:
    """Move and drop one tenant scope's copies, a page of traces at a time. Returns the
    number of spans whose copy was dropped. The scope's GUCs must be bound on ``conn``."""
    scope = {"org_id": org_id, "project_id": project_id, "key": _KEY}
    dropped = 0
    after = ""
    while True:
        page: List[str] = [
            row[0] for row in conn.execute(_PENDING, {**scope, "after": after, "limit": batch_size})
        ]
        if not page:
            return dropped
        batch = {**scope, "trace_ids": page}
        conn.execute(_MOVE_TO_FIRST_ROOT, batch)
        dropped += conn.execute(_DROP_COPIES, batch).rowcount
        # Paged by trace id: a trace whose first root can't take the result keeps its copies
        # and would otherwise be read again forever.
        after = page[-1]


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        clear_scope(conn, org_id, project_id)


def downgrade() -> None:
    # The copies held the same result as the first root; the previous release reads the
    # first root for the list's verdict and rewrites every span on the next evaluation.
    pass
