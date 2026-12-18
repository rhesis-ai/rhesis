"""Store conversation and run metric results against their own target

A metric judging the whole conversation or run returned its result without naming its
target, so the row was stored as a turn's (``target = 'turn'``). A metric-level row with no
unit rows whose metric judges the conversation or the run gets that target: the metric's own
target, else its class's default (frozen below). Rows posted without a metric stay as they are.

Each tenant scope is bound in turn, as in ``21092829fe9f``. The downgrade leaves the targets.

Revision ID: 5c2e8f1a9b3d
Revises: 21092829fe9f
Create Date: 2026-12-17
"""

import logging
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "5c2e8f1a9b3d"
down_revision: Union[str, None] = "21092829fe9f"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

# The classes whose default target is the conversation or the run, as of this revision.
CONVERSATION_CLASSES = [
    "ConversationalJudge",
    "DeepEvalConversationCompleteness",
    "DeepEvalGoalAccuracy",
    "DeepEvalKnowledgeRetention",
    "DeepEvalRoleAdherence",
    "DeepEvalToolUse",
    "DeepEvalTurnRelevancy",
    "GoalAchievementJudge",
]
RUN_CLASSES = ["ToolCallTrajectory", "TrajectoryJudge"]
GOAL_ACHIEVEMENT = "Goal Achievement"

_FIX = sa.text("""
    WITH judged AS (
        SELECT r.id,
            COALESCE(
                CASE jsonb_typeof(pm.config -> 'target')
                    WHEN 'object' THEN pm.config -> 'target' ->> 'on'
                    WHEN 'string' THEN pm.config ->> 'target'
                END,
                CASE jsonb_typeof(tm.e -> 'target')
                    WHEN 'object' THEN tm.e -> 'target' ->> 'on'
                    WHEN 'string' THEN tm.e ->> 'target'
                END,
                CASE
                    WHEN COALESCE(pm.class_name, tm.e ->> 'class_name')
                        = ANY(CAST(:conversation AS text[])) THEN 'conversation'
                    WHEN COALESCE(pm.class_name, tm.e ->> 'class_name')
                        = ANY(CAST(:run AS text[])) THEN 'run'
                    WHEN pm.id IS NULL AND tm.e IS NULL AND r.metric_name = :goal
                        THEN 'conversation'
                END
            ) AS target
        FROM metric_result r
        LEFT JOIN metric pm ON pm.id = r.metric_id
        LEFT JOIN test_result tr ON tr.id = r.test_result_id
        LEFT JOIN test t ON t.id = tr.test_id
        LEFT JOIN LATERAL (
            SELECT e FROM jsonb_array_elements(
                CASE
                    WHEN jsonb_typeof(tr.test_spec -> 'metrics') = 'array'
                        THEN tr.test_spec -> 'metrics'
                    WHEN jsonb_typeof(t.metrics) = 'array' THEN t.metrics
                    ELSE CAST('[]' AS jsonb)
                END
            ) AS e
            WHERE e ->> 'id' = CAST(r.metric_id AS text)
            LIMIT 1
        ) AS tm ON pm.id IS NULL
        WHERE r.organization_id = CAST(:org_id AS uuid)
          AND r.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
          AND r.level = 'metric'
          AND r.target = 'turn'
          AND r.deleted_at IS NULL
          AND NOT EXISTS (
              SELECT 1 FROM metric_result u
              WHERE u.level = 'unit'
                AND u.deleted_at IS NULL
                AND u.metric_name = r.metric_name
                AND u.metric_id IS NOT DISTINCT FROM r.metric_id
                AND u.test_result_id IS NOT DISTINCT FROM r.test_result_id
                AND u.trace_id IS NOT DISTINCT FROM r.trace_id
                AND u.subject_span_id IS NOT DISTINCT FROM r.subject_span_id
          )
    )
    UPDATE metric_result SET target = judged.target
    FROM judged
    WHERE metric_result.id = judged.id AND judged.target IN ('conversation', 'run')
""")

_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def migrate(conn) -> int:
    """Correct every scope's rows; returns how many changed."""
    fixed = 0
    params = {"conversation": CONVERSATION_CLASSES, "run": RUN_CLASSES, "goal": GOAL_ACHIEVEMENT}
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            scope = {"org_id": org_id, "project_id": project_id}
            fixed += conn.execute(_FIX, {**params, **scope}).rowcount or 0
    finally:
        conn.execute(_UNBIND)
    logger.info("metric results given their whole-trace target: %s", fixed)
    return fixed


def upgrade() -> None:
    with op.get_context().autocommit_block():
        migrate(op.get_bind())


def downgrade() -> None:
    pass
