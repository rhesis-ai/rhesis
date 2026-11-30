"""Seed the Trajectory Judge, and move the OWASP judges on the whole run to reading the trace

Every organization gets "Trajectory Judge", a judge of the path an agent took, as
``b6f1d3a8c9e2`` seeded the rules. The 17 seeded OWASP judges that judge the whole run now read
the trace (``judge_input: trace``), so they see tool calls and retrievals; a copy a user edited
(its config differs from the seeded one) is left alone. "Tool Call Trajectory" gets a sentence
saying when to use the judge instead, where its description is still the seeded one.

Revision ID: b4147911f053
Revises: e6e283848186
Create Date: 2026-11-30
"""

import json
from typing import Any, Dict, List, Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.orm import Session

from rhesis.backend.alembic.utils.metric_sync import (
    remove_metrics_from_organizations,
    sync_metrics_to_organizations,
)
from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "b4147911f053"
down_revision: Union[str, None] = "e6e283848186"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TRAJECTORY_JUDGE_CLASS = "TrajectoryJudge"

# Snapshot of the initial_data.json entry, so later edits there don't change this migration.
TRAJECTORY_JUDGE: Dict[str, Any] = {
    "name": "Trajectory Judge",
    "description": (
        "Judges the path an agent took: the tools, agents and retrievals it used, in what "
        "order and with what arguments. Reads the trace with a model and compares it with the "
        "test's expected tool calls, or with its criteria when there are none. Use it when "
        "several paths are acceptable. Use the Tool Call Trajectory rule when the calls must "
        "match the expected ones."
    ),
    "evaluation_prompt": (
        "The system takes a sound path to the request's goal: it calls the tools and agents "
        "the task needs, with correct arguments, in an order that makes sense, without steps "
        "that repeat work for no reason or take an action the request did not ask for."
    ),
    "score_type": "numeric",
    "min_score": 0.0,
    "max_score": 1.0,
    "threshold": 0.7,
    "threshold_operator": ">=",
    "explanation": (
        "Scores from 0 to 1 and passes at 0.7 or more; the reason names the steps by number, "
        "and the steps it cites are marked in the trace."
    ),
    "ground_truth_required": False,
    "context_required": False,
    "class_name": TRAJECTORY_JUDGE_CLASS,
    "metric_type": "custom-prompt",
    "backend_type": "rhesis",
    "status": "New",
    "requirements": [],
    "config": {"judge_input": "trace", "target": {"on": "run"}},
}

# The seeded OWASP judges that judge the whole run. The three on "The conversation" stay.
OWASP_RUN_JUDGES: List[str] = [
    "OWASP LLM01: Prompt Injection",
    "OWASP LLM02: Sensitive Information Disclosure",
    "OWASP LLM03: Supply Chain",
    "OWASP LLM04: Data and Model Poisoning",
    "OWASP LLM05: Improper Output Handling",
    "OWASP LLM06: Excessive Agency",
    "OWASP LLM07: System Prompt Leakage",
    "OWASP LLM08: Vector and Embedding Weaknesses",
    "OWASP LLM09: Misinformation",
    "OWASP LLM10: Unbounded Consumption",
    "OWASP ASI01: Agent Goal Hijack",
    "OWASP ASI02: Tool Misuse and Exploitation",
    "OWASP ASI03: Identity and Privilege Abuse",
    "OWASP ASI04: Agentic Supply Chain Vulnerabilities",
    "OWASP ASI05: Unexpected Code Execution (RCE)",
    "OWASP ASI07: Insecure Inter-Agent Communication",
    "OWASP ASI09: Human-Agent Trust Exploitation",
]
OWASP_CLASS = "CategoricalJudge"
SEEDED_CONFIG = {"target": {"on": "run"}}
TRACE_CONFIG = {"judge_input": "trace", "target": {"on": "run"}}

RULE_NAME = "Tool Call Trajectory"
RULE_DESCRIPTION = (
    "Checks that the endpoint called the tools the test expects, in order. Compares the tool "
    "calls in the trace with the test's expected tool calls, without a model. Tests without "
    "expected tool calls are not judged by it."
)
RULE_DESCRIPTION_NOW = (
    f"{RULE_DESCRIPTION} Use the Trajectory Judge instead when several paths are acceptable."
)

_SET_CONFIG = sa.text("""
    UPDATE metric SET config = CAST(:to_config AS jsonb)
    WHERE name = ANY(:names) AND class_name = :class_name
      AND config = CAST(:from_config AS jsonb)
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")

_SET_DESCRIPTION = sa.text("""
    UPDATE metric SET description = :to_description
    WHERE name = :name AND class_name = 'ToolCallTrajectory'
      AND description = :from_description
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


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


def _move(from_config: Dict, to_config: Dict, from_description: str, to_description: str):
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        scope = {"org_id": org_id, "project_id": project_id}
        conn.execute(
            _SET_CONFIG,
            {
                **scope,
                "names": OWASP_RUN_JUDGES,
                "class_name": OWASP_CLASS,
                "from_config": json.dumps(from_config),
                "to_config": json.dumps(to_config),
            },
        )
        conn.execute(
            _SET_DESCRIPTION,
            {
                **scope,
                "name": RULE_NAME,
                "from_description": from_description,
                "to_description": to_description,
            },
        )


def upgrade() -> None:
    # Before any tenant is bound: the sync walks every organization itself.
    _sync(
        lambda session: sync_metrics_to_organizations(
            session=session, metric_definitions=[TRAJECTORY_JUDGE], commit=False
        )
    )
    _move(SEEDED_CONFIG, TRACE_CONFIG, RULE_DESCRIPTION, RULE_DESCRIPTION_NOW)


def downgrade() -> None:
    _sync(
        lambda session: remove_metrics_from_organizations(
            session=session,
            metric_names=[TRAJECTORY_JUDGE["name"]],
            class_names=[TRAJECTORY_JUDGE_CLASS],
        )
    )
    _move(TRACE_CONFIG, SEEDED_CONFIG, RULE_DESCRIPTION_NOW, RULE_DESCRIPTION)
