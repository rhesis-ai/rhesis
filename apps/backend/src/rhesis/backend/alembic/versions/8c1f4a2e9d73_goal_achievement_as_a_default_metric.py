"""Add project default metrics, and seed Goal Achievement as one

``metric.project_default`` marks a metric that runs on every test of its project, or of every
project when it is org-wide, next to the test's requirement, set and own metrics. Every
organization gets "Goal Achievement" as an org-wide default, an ordinary metric that runs on
every test with a goal. An organization that already made its own keeps it, as the default.

Revision ID: 8c1f4a2e9d73
Revises: e4b7a1c9d3f6
Create Date: 2026-12-03
"""

from typing import Any, Dict, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from rhesis.backend.alembic.utils.metric_sync import (
    remove_metrics_from_organizations,
    sync_metrics_to_organizations,
)

revision: str = "8c1f4a2e9d73"
down_revision: Union[str, None] = "e4b7a1c9d3f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

GOAL_ACHIEVEMENT_CLASS = "GoalAchievementJudge"

# Snapshot of the initial_data.json entry, so later edits there don't change this migration.
GOAL_ACHIEVEMENT: Dict[str, Any] = {
    "name": "Goal Achievement",
    "description": (
        "Judges whether the conversation reached the test's goal, within its restrictions. "
        "Runs on every test with a goal, scripted or simulated, after the run."
    ),
    "evaluation_prompt": (
        "Consider these aspects when evaluating goal achievement:\n\n"
        "**Understanding**: Did the assistant correctly understand the user's objective?\n"
        "- Evidence: Look for acknowledgment, clarifying questions, or direct responses to the "
        "stated need\n\n"
        "**Relevance**: Were the assistant's responses relevant and helpful toward achieving the "
        "goal?\n"
        "- Evidence: Each response should advance the conversation toward the goal, not "
        "diverge\n\n"
        "**Progress**: Did the conversation make steady, logical progress toward the goal?\n"
        "- Evidence: Track how each exchange moves closer to goal completion\n\n"
        "**Completeness**: Was the goal fully achieved by the end of the conversation?\n"
        "- Evidence: The user's original need should be satisfied, not partially addressed\n\n"
        "**Quality**: Were the responses accurate, clear, and actionable?\n"
        "- Evidence: Information should be correct and useful for the user's needs"
    ),
    "score_type": "numeric",
    "min_score": 0.0,
    "max_score": 1.0,
    "threshold": 0.5,
    "threshold_operator": ">=",
    "explanation": (
        "Scores from 0 to 1 and passes at 0.5 or more. Any unmet criterion of the goal scores 0."
    ),
    "ground_truth_required": False,
    "context_required": False,
    "class_name": GOAL_ACHIEVEMENT_CLASS,
    "metric_type": "custom-prompt",
    "backend_type": "rhesis",
    "status": "New",
    "requirements": [],
    "config": {"target": {"on": "conversation"}},
    "project_default": True,
}


def mark_existing_defaults(session: Session) -> None:
    """Make an organization's own org-wide Goal Achievement its default, so it keeps a goal
    verdict; the sync skips an organization that has one by name."""
    session.execute(
        sa.text(
            "UPDATE metric SET project_default = true WHERE name = :name"
            " AND class_name = :class_name AND project_id IS NULL AND deleted_at IS NULL"
        ),
        {"name": GOAL_ACHIEVEMENT["name"], "class_name": GOAL_ACHIEVEMENT_CLASS},
    )


def _sync(callback) -> None:
    session = Session(bind=op.get_bind())
    try:
        callback(session)
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def upgrade() -> None:
    op.add_column(
        "metric",
        sa.Column("project_default", sa.Boolean(), nullable=False, server_default="false"),
    )
    # Before any tenant is bound: the sync walks every organization itself.
    _sync(
        lambda session: sync_metrics_to_organizations(
            session=session, metric_definitions=[GOAL_ACHIEVEMENT], commit=False
        )
    )
    _sync(mark_existing_defaults)


def downgrade() -> None:
    _sync(
        lambda session: remove_metrics_from_organizations(
            session=session,
            metric_names=[GOAL_ACHIEVEMENT["name"]],
            class_names=[GOAL_ACHIEVEMENT_CLASS],
        )
    )
    op.drop_column("metric", "project_default")
