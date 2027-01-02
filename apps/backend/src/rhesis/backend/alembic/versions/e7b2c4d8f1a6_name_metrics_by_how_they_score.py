"""Name metrics by how they score, and give judges one class

A metric's type now says how it scores: judge, rule, code or framework. It follows from what the
metric runs, so every metric gets the type its class and backend make it. ``custom-prompt``
becomes ``judge`` and ``custom-code`` becomes ``code``; the types that said something else
(``rag``, ``generation``, ``classification``, ``grading``, ``api-call``) go.

``NumericJudge`` and ``CategoricalJudge`` become ``Judge``, whose score type says which of the
two it is.

The downgrade puts the old names back. It doesn't bring back the types that went.

Revision ID: e7b2c4d8f1a6
Revises: c5d9e3b7a1f4
Create Date: 2027-01-01
"""

from typing import Dict, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "e7b2c4d8f1a6"
down_revision: Union[str, None] = "c5d9e3b7a1f4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

RENAMED = {"custom-prompt": "judge", "custom-code": "code"}
RETIRED = [*RENAMED, "rag", "generation", "classification", "grading", "api-call"]
DESCRIPTIONS = {
    "judge": "LLM-as-a-Judge: a model scores against the metric's criteria",
    "rule": "Rule with no model: a field of the trace or an expectation, checked against a fixed "
    "value",
    "code": "Custom code: Python that scores, run by the platform or by your application",
    "framework": "Metric from an evaluation framework",
}

_IN_SCOPE = """organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)"""

# The organization's own row. Metrics of any other row, such as a project's, move to it below, as
# they do where the new name is there already.
_RENAME_TYPE = sa.text("""
    UPDATE type_lookup SET type_value = :new, description = :description
    WHERE type_name = 'MetricType' AND type_value = :old
      AND organization_id = CAST(:org_id AS uuid) AND project_id IS NULL
      AND NOT EXISTS (
          SELECT 1 FROM type_lookup there
          WHERE there.type_name = 'MetricType' AND there.type_value = :new
            AND there.organization_id = CAST(:org_id AS uuid) AND there.project_id IS NULL
            AND there.deleted_at IS NULL
      )
""")

_FIND_TYPE = sa.text("""
    SELECT id FROM type_lookup
    WHERE type_name = 'MetricType' AND type_value = :value
      AND organization_id = CAST(:org_id AS uuid) AND project_id IS NULL
      AND deleted_at IS NULL
    ORDER BY created_at
    LIMIT 1
""")

_ADD_TYPE = sa.text("""
    INSERT INTO type_lookup (type_name, type_value, description, organization_id)
    VALUES ('MetricType', :value, :description, CAST(:org_id AS uuid))
    RETURNING id
""")

# What schemas.metric.metric_type_of says, as of this revision.
_SET_TYPE = sa.text(f"""
    UPDATE metric SET metric_type_id = typed.type_id
    FROM (
        SELECT m.id, CASE
            WHEN b.backend = 'sdk' THEN CAST(:code AS uuid)
            WHEN m.class_name IN ('Judge', 'GoalAchievementJudge', 'TrajectoryJudge')
                THEN CAST(:judge AS uuid)
            WHEN m.class_name IN ('FieldRule', 'ResponseRule', 'ToolCallTrajectory')
                THEN CAST(:rule AS uuid)
            WHEN m.class_name = 'CodeMetric' THEN CAST(:code AS uuid)
            WHEN m.class_name LIKE 'DeepEval%' OR m.class_name LIKE 'DeepTeam%'
                THEN CAST(:framework AS uuid)
            WHEN b.backend NOT IN ('rhesis', 'custom') THEN CAST(:framework AS uuid)
            WHEN COALESCE(m.class_name, '') <> '' THEN CAST(:code AS uuid)
            ELSE CAST(:judge AS uuid)
        END AS type_id
        FROM metric m
        LEFT JOIN LATERAL (
            SELECT LOWER(type_value) AS backend FROM type_lookup WHERE id = m.backend_type_id
        ) b ON TRUE
        WHERE m.{_IN_SCOPE.replace("AND project_id", "AND m.project_id")}
    ) typed
    WHERE metric.id = typed.id AND metric.metric_type_id IS DISTINCT FROM typed.type_id
""")

# A NumericJudge called categorical, but without categories, gave a score; it still does.
_JUDGE_CLASS = sa.text(f"""
    UPDATE metric
    SET class_name = 'Judge',
        score_type = CASE
            WHEN class_name <> 'CategoricalJudge' AND score_type = 'categorical'
                 AND (categories IS NULL OR jsonb_typeof(categories) <> 'array')
            THEN 'numeric' ELSE score_type END
    WHERE class_name IN ('NumericJudge', 'CategoricalJudge', 'ConversationalJudge')
      AND {_IN_SCOPE}
""")

_DROP_TYPES = sa.text("""
    DELETE FROM type_lookup
    WHERE type_name = 'MetricType' AND type_value = ANY(:values)
      AND organization_id = CAST(:org_id AS uuid)
""")

_OLD_JUDGE_CLASSES = sa.text(f"""
    UPDATE metric
    SET class_name = CASE WHEN score_type = 'categorical' THEN 'CategoricalJudge'
                          ELSE 'NumericJudge' END
    WHERE class_name = 'Judge' AND {_IN_SCOPE}
""")


def _types(conn, org_id: str) -> Dict[str, str]:
    found = {}
    for value, description in DESCRIPTIONS.items():
        row = {"org_id": org_id, "value": value}
        type_id = conn.execute(_FIND_TYPE, row).scalar()
        if type_id is None:
            type_id = conn.execute(_ADD_TYPE, {**row, "description": description}).scalar()
        found[value] = str(type_id)
    return found


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for old, new in RENAMED.items():
            names = {"old": old, "new": new, "description": DESCRIPTIONS[new]}
            conn.execute(_RENAME_TYPE, {"org_id": org_id, **names})
        scope = {"org_id": org_id, "project_id": project_id}
        conn.execute(_JUDGE_CLASS, scope)
        conn.execute(_SET_TYPE, {**scope, **_types(conn, org_id)})
    # Only once no project's metrics use them.
    for org_id, _ in iter_tenant_scopes(conn):
        conn.execute(_DROP_TYPES, {"org_id": org_id, "values": RETIRED})


def downgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for old, new in RENAMED.items():
            names = {"old": new, "new": old, "description": None}
            conn.execute(_RENAME_TYPE, {"org_id": org_id, **names})
        conn.execute(_OLD_JUDGE_CLASSES, {"org_id": org_id, "project_id": project_id})
