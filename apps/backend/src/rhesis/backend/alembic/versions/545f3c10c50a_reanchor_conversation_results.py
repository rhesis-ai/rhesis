"""Hang each trace's conversation result rows off its first root span

A conversation's ``metric_result`` rows (``source = 'trace'``, no ``subject_span_id``) hang
off the trace's first root span (the earliest root, by ``start_time`` then ``id``) through
``span_row_id``. 8cce560cced1's backfill anchored them on the earliest root that held
``conversation_metrics``, which was a later turn's root when the first root lacked them.
Those rows still showed in the trace view, but went with the later root on deletion.

This moves them to the first root:
- every ``metric`` row, and
- every ``unit`` row that hung off the anchor rather than its own span (no ``span_row_id``,
  or one that isn't the unit's span). A unit row on the span it judged stays there.

A trace with no root span, or rows with an empty trace id, are left as they are. Rerunning
finds nothing to move.

Walks every project of every organization (``iter_tenant_scopes``), a page of traces per
statement.

Revision ID: 545f3c10c50a
Revises: b4147911f053
Create Date: 2026-11-30
"""

from typing import List, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes
from rhesis.backend.app.constants import MetricResultLevel, MetricResultSource

revision: str = "545f3c10c50a"
down_revision: Union[str, None] = "b4147911f053"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BATCH_SIZE = 500

_IN_SCOPE = """{alias}.organization_id = CAST(:org_id AS uuid)
      AND {alias}.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""

# OTel trace ids are hex, so the first page's cursor "" sorts before every real id; an
# empty id would sort with it and be skipped, so it is left out.
_CONVERSATION_ROW = """{alias}.source = :trace_source
      AND {alias}.subject_span_id IS NULL
      AND {alias}.trace_id IS NOT NULL
      AND {alias}.trace_id <> ''"""

# Traces with conversation rows in scope, a page after :after.
_PENDING = sa.text(f"""
    SELECT DISTINCT r.trace_id
    FROM metric_result r
    WHERE {_IN_SCOPE.format(alias="r")}
      AND {_CONVERSATION_ROW.format(alias="r")}
      AND r.trace_id > :after
    ORDER BY r.trace_id
    LIMIT :limit
""")

_REANCHOR = sa.text(f"""
    WITH first AS (
        SELECT DISTINCT ON (f.trace_id) f.id, f.trace_id
        FROM trace f
        WHERE {_IN_SCOPE.format(alias="f")}
          AND f.trace_id = ANY(:trace_ids)
          AND f.parent_span_id IS NULL
        ORDER BY f.trace_id, f.start_time, f.id
    )
    UPDATE metric_result r
    SET span_row_id = first.id
    FROM first
    WHERE {_IN_SCOPE.format(alias="r")}
      AND {_CONVERSATION_ROW.format(alias="r")}
      AND r.trace_id = first.trace_id
      AND r.span_row_id IS DISTINCT FROM first.id
      AND (
          r.level = :metric_level
          OR r.span_row_id IS NULL
          OR NOT EXISTS (
              SELECT 1 FROM trace s
              WHERE s.id = r.span_row_id AND s.span_id = r.unit_span_id)
      )
    RETURNING r.id
""")


def reanchor_scope(
    conn, org_id: str, project_id: Optional[str], batch_size: int = BATCH_SIZE
) -> int:
    """Move one tenant scope's conversation rows to their trace's first root, a page of
    traces at a time. Returns the rows moved. The scope's GUCs must be bound on ``conn``."""
    scope = {
        "org_id": org_id,
        "project_id": project_id,
        "trace_source": MetricResultSource.TRACE.value,
    }
    moved = 0
    after = ""
    while True:
        page: List[str] = [
            row[0] for row in conn.execute(_PENDING, {**scope, "after": after, "limit": batch_size})
        ]
        if not page:
            return moved
        batch = {**scope, "trace_ids": page, "metric_level": MetricResultLevel.METRIC.value}
        moved += len(conn.execute(_REANCHOR, batch).all())
        after = page[-1]


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        reanchor_scope(conn, org_id, project_id)


def downgrade() -> None:
    # The old anchors aren't kept, and the previous release reads these rows by trace id,
    # not by the span they hang off.
    pass
