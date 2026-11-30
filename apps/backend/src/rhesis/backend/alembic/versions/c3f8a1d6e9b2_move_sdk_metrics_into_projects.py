"""Move SDK metrics written without a project into one

The SDK connector used to register metrics with no project, which made them org-wide:
every project's connector then updated them and marked them inactive. A connector now
always runs in its API key's project and syncs only that project's metrics, so nothing
maintains a project-less SDK metric any more.

Each one moves to a project when one can be told: the only live project its test sets and
requirements sit in, or else the organization's only live project. A metric whose project
can't be told, or whose project already has an SDK metric of that name, is left alone.
The downgrade changes nothing.

Revision ID: c3f8a1d6e9b2
Revises: 67a5b243551e
Create Date: 2026-11-30
"""

from collections import defaultdict
from typing import Dict, Optional, Sequence, Set, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "c3f8a1d6e9b2"
down_revision: Union[str, None] = "67a5b243551e"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SDK_METRIC = """
    m.organization_id = CAST(:org_id AS uuid)
    AND m.project_id IS NULL
    AND m.evaluation_examples LIKE '%"sdk_connection"%'
    AND EXISTS (
        SELECT 1 FROM type_lookup bt
        WHERE bt.id = m.backend_type_id
          AND bt.type_name = 'BackendType' AND bt.type_value = 'sdk'
    )
"""

_ORPHANS = sa.text(f"SELECT m.id FROM metric m WHERE {_SDK_METRIC}")

# Run once per project scope, which shows that project's test sets and requirements.
_LINKED_IN_PROJECT = sa.text(f"""
    SELECT m.id FROM metric m
    WHERE {_SDK_METRIC}
      AND (
          EXISTS (
              SELECT 1 FROM test_set_metric l JOIN test_set t ON t.id = l.test_set_id
              WHERE l.metric_id = m.id AND t.project_id = CAST(:project_id AS uuid)
          )
          OR EXISTS (
              SELECT 1 FROM requirement_metric l JOIN requirement r ON r.id = l.requirement_id
              WHERE l.metric_id = m.id AND r.project_id = CAST(:project_id AS uuid)
          )
      )
""")

_LIVE_PROJECTS = sa.text("""
    SELECT id FROM project
    WHERE organization_id = CAST(:org_id AS uuid) AND deleted_at IS NULL
""")

_MOVE = sa.text(f"""
    UPDATE metric m SET project_id = CAST(:project_id AS uuid)
    WHERE m.id = CAST(:metric_id AS uuid)
      AND {_SDK_METRIC}
      AND NOT EXISTS (
          SELECT 1 FROM metric o
          WHERE o.organization_id = m.organization_id
            AND o.project_id = CAST(:project_id AS uuid)
            AND o.backend_type_id = m.backend_type_id
            AND o.name = m.name
      )
""")


def _plan(conn) -> Dict[str, Dict[str, str]]:
    """``{org_id: {metric_id: project_id}}`` for the metrics whose project can be told."""
    orphans: Dict[str, Set[str]] = defaultdict(set)
    linked: Dict[str, Dict[str, Set[str]]] = defaultdict(lambda: defaultdict(set))
    live: Dict[str, list] = {}
    for org_id, project_id in iter_tenant_scopes(conn):
        params = {"org_id": org_id, "project_id": project_id}
        if project_id is None:
            orphans[org_id] = {str(r[0]) for r in conn.execute(_ORPHANS, params)}
            live[org_id] = [str(r[0]) for r in conn.execute(_LIVE_PROJECTS, params)]
            continue
        if not orphans[org_id]:
            continue
        for row in conn.execute(_LINKED_IN_PROJECT, params):
            linked[org_id][str(row[0])].add(project_id)

    plan: Dict[str, Dict[str, str]] = {}
    for org_id, metric_ids in orphans.items():
        only_project: Optional[str] = live[org_id][0] if len(live[org_id]) == 1 else None
        for metric_id in metric_ids:
            # Links into a deleted project say nothing about where the metric lives now.
            projects = linked[org_id].get(metric_id, set()) & set(live[org_id])
            target = next(iter(projects)) if len(projects) == 1 else None
            if not projects:
                target = only_project
            if target:
                plan.setdefault(org_id, {})[metric_id] = target
    return plan


def upgrade() -> None:
    conn = op.get_bind()
    plan = _plan(conn)
    if not plan:
        return
    for org_id, project_id in iter_tenant_scopes(conn):
        # The project's own scope shows the project-less row and accepts the new project.
        for metric_id, target in plan.get(org_id, {}).items():
            if target == project_id:
                conn.execute(
                    _MOVE, {"org_id": org_id, "project_id": project_id, "metric_id": metric_id}
                )


def downgrade() -> None:
    pass
