"""Give saved Architect plan metrics a target in place of metric_scope

Plans saved before targets keep ``metric_scope`` on each metric in
``architect_session.plan_data``. Each such metric gets the target the SDK read from it:
a metric scoped to Multi-Turn alone judges the conversation, every other one each turn.
A target the metric already has is kept. ``metric_scope`` is removed either way, so the
SDK no longer needs to read it. Rows whose plan isn't an object with a list of metrics
are left alone. The downgrade changes nothing: the SDK at the previous revision reads a
target when there is one.

Revision ID: 67a5b243551e
Revises: a7c4e2f9b318
Create Date: 2026-11-30
"""

import json
from typing import Any, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "67a5b243551e"
down_revision: Union[str, None] = "a7c4e2f9b318"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SELECT = sa.text("""
    SELECT id, plan_data
    FROM architect_session
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND jsonb_typeof(plan_data) = 'object'
      AND jsonb_typeof(plan_data -> 'metrics') = 'array'
      AND EXISTS (
          SELECT 1 FROM jsonb_array_elements(plan_data -> 'metrics') AS m
          WHERE jsonb_typeof(m) = 'object' AND m -> 'metric_scope' IS NOT NULL
      )
""")
_UPDATE = sa.text("""
    UPDATE architect_session SET plan_data = CAST(:plan AS jsonb) WHERE id = CAST(:id AS uuid)
""")


def migrate_metric(metric: Any) -> Optional[dict]:
    """The metric with a target and no scope, or None when there is nothing to change."""
    if not isinstance(metric, dict) or "metric_scope" not in metric:
        return None
    metric = dict(metric)
    scope = metric.pop("metric_scope")
    if "target" not in metric:
        metric["target"] = "conversation" if scope == ["Multi-Turn"] else "turn"
    return metric


def migrate_plan(plan: dict) -> dict:
    return {**plan, "metrics": [migrate_metric(m) or m for m in plan["metrics"]]}


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        rows = conn.execute(_SELECT, {"org_id": org_id, "project_id": project_id}).all()
        for session_id, plan in rows:
            conn.execute(_UPDATE, {"id": str(session_id), "plan": json.dumps(migrate_plan(plan))})


def downgrade() -> None:
    pass
