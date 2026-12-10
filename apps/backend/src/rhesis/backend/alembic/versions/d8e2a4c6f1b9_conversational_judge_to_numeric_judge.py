"""Turn ConversationalJudge metrics into NumericJudge ones

A metric's target says what it judges, so a judge no longer needs its own class to judge a
conversation: a NumericJudge with the ``conversation`` target sends the same transcript and
goal. ConversationalJudge could take no other target, so its metrics couldn't be pointed at a
turn or a step. Each one becomes a NumericJudge with the ``conversation`` target (the metric
scope migration already gave them that target). Criteria, steps or reasoning left empty get
the ones ConversationalJudge used in their place, so the metric is judged as before.

Goal Achievement keeps its own class. The downgrade leaves the rows as they are: older code
judges a NumericJudge on a conversation the same way.

Revision ID: d8e2a4c6f1b9
Revises: c5d1e9a7b3f2
Create Date: 2026-12-10
"""

import json
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "d8e2a4c6f1b9"
down_revision: Union[str, None] = "c5d1e9a7b3f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# What ConversationalJudge's prompt said when a field was empty, as of this revision.
DEFAULT_CRITERIA = """Evaluate how well the conversation achieves its stated goal.

Consider:
- Did the assistant understand the user's objective?
- Were the responses relevant and helpful?
- Did the conversation progress logically toward the goal?
- Was the goal ultimately achieved or close to being achieved?"""
DEFAULT_STEPS = """1. Identify the stated or implied goal of the conversation
2. Analyze each turn to see how it contributes to achieving the goal
3. Evaluate the final state: was the goal achieved, partially achieved, or not achieved?
4. Consider the quality and relevance of the assistant's contributions
5. Assign a score reflecting the overall goal achievement"""
DEFAULT_REASONING = """When evaluating, consider:
- Goal clarity: Is the goal clearly defined or easily inferred?
- Progress: Does the conversation make steady progress toward the goal?
- Completeness: Is the goal fully achieved by the end?
- Efficiency: Could the goal have been achieved more quickly?
- Quality: Are the responses accurate and helpful?"""

_CONVERSATION = json.dumps({"target": {"on": "conversation"}})

_UPDATE = sa.text("""
    UPDATE metric
    SET class_name = 'NumericJudge',
        evaluation_prompt = CASE WHEN TRIM(evaluation_prompt) = '' THEN :criteria
                                 ELSE evaluation_prompt END,
        evaluation_steps = CASE WHEN TRIM(COALESCE(evaluation_steps, '')) = '' THEN :steps
                                ELSE evaluation_steps END,
        reasoning = CASE WHEN TRIM(COALESCE(reasoning, '')) = '' THEN :reasoning
                         ELSE reasoning END,
        config = CASE
            WHEN config -> 'target' IS NOT NULL THEN config
            ELSE COALESCE(config, '{}'::jsonb) || CAST(:conversation AS jsonb)
        END
    WHERE class_name = 'ConversationalJudge'
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def upgrade() -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        conn.execute(
            _UPDATE,
            {
                "org_id": org_id,
                "project_id": project_id,
                "criteria": DEFAULT_CRITERIA,
                "steps": DEFAULT_STEPS,
                "reasoning": DEFAULT_REASONING,
                "conversation": _CONVERSATION,
            },
        )


def downgrade() -> None:
    pass
