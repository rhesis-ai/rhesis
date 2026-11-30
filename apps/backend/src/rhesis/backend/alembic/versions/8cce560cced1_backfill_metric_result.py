"""Backfill metric_result from test_metrics and trace_metrics

Every stored metric result becomes rows, as the write paths now write them: one ``metric`` row
per entry carrying ``is_successful`` (the rule ``v_metric_stats`` used) and one ``unit`` row per
entry of its ``spans`` array.

- Test results: from ``test_result.test_metrics``. The trace is the result's first root span.
- Production turns: from ``turn_metrics`` on the root spans that carry it.
- Production conversations: from ``conversation_metrics`` on the first root span of each trace
  only. Every span holds a copy, and only one is counted.

``span_kind`` and ``agent_name`` fall back to the judged span when it is still stored;
``agent_name`` reads ``trace.agent_path`` when that column exists. A result outside any project
gives rows outside any project, as it is. A subject that already has rows is skipped, so a rerun
writes nothing twice. Soft-deleted results and spans give soft-deleted rows.

Walks every project of every organization (``iter_tenant_scopes``) and writes a batch of
subjects per statement. The work lives in ``alembic/utils/metric_result_backfill.py``, which
the ``reconcile_metric_results`` job reuses for results written after this ran (by a pod still
on the previous release, or a row write that failed). It only reads the source tables and
inserts into the new one, so it takes no lock that blocks writes.

Revision ID: 8cce560cced1
Revises: ca5d566349e8
Create Date: 2026-11-30
"""

from typing import Sequence, Union

from alembic import op

from rhesis.backend.alembic.utils.metric_result_backfill import backfill

revision: str = "8cce560cced1"
down_revision: Union[str, None] = "ca5d566349e8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    backfill(op.get_bind())


def downgrade() -> None:
    # The rows are derived from the JSONB, which stays; the table's own downgrade drops them.
    pass
