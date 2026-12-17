"""Store every test as turns, an optional simulation and what it expects

A single-turn test becomes one turn from its prompt (its files listed on it); a multi-turn
test becomes a simulation with its goal and restrictions as expectations and no turns; a
metric tuning case becomes one given turn (its input and the answer being judged). The
evaluation contract moves from ``test_metadata`` to ``expect``. Sets lose their type.

The old columns (``prompt_id``, ``test_configuration``, ``test_type_id``) stay until every
reader has moved.

Revision ID: a7c3e9d1f2b4
Revises: b77fefdf5475
Create Date: 2026-12-03
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "a7c3e9d1f2b4"
down_revision: Union[str, None] = "b77fefdf5475"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_IN_SCOPE = """
    t.organization_id = CAST(:org_id AS uuid)
    AND t.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""

_MULTI_TURN = """
    EXISTS (
        SELECT 1 FROM type_lookup tl
        WHERE tl.id = t.test_type_id AND tl.type_value = 'Multi-Turn'
    )
"""

# Values the old config validator accepted only; anything else is left unset.
_TURN_LIMIT = """
    CASE WHEN jsonb_typeof(c.cfg -> '{key}') = 'number'
              AND CAST(c.cfg ->> '{key}' AS numeric) BETWEEN 1 AND 50
         THEN CAST(CAST(c.cfg ->> '{key}' AS numeric) AS integer) END
"""

# A conversation's own expected calls, else its per-turn lists joined in order: a simulated
# turn has nowhere to hold calls of its own.
_SIMULATION_TOOL_CALLS = """
    CASE WHEN jsonb_typeof(c.cfg -> 'expected_tool_calls') = 'array'
         THEN c.cfg -> 'expected_tool_calls'
         WHEN jsonb_typeof(c.cfg -> 'expected_tool_calls_per_turn') = 'array'
         THEN (
             SELECT jsonb_agg(call ORDER BY turn_ord, call_ord)
             FROM jsonb_array_elements(c.cfg -> 'expected_tool_calls_per_turn')
                  WITH ORDINALITY AS pt(turn_calls, turn_ord),
                  jsonb_array_elements(
                      CASE WHEN jsonb_typeof(pt.turn_calls) = 'array'
                           THEN pt.turn_calls ELSE CAST('[]' AS jsonb) END
                  ) WITH ORDINALITY AS tc(call, call_ord)
         )
    END
"""

_SIMULATED = (
    """
    UPDATE test t SET
        simulate = true,
        turns = CAST('[]' AS jsonb),
        goal = NULLIF(btrim(c.cfg ->> 'goal', E' \\t\\r\\n'), ''),
        restrictions = NULLIF(btrim(c.cfg ->> 'restrictions', E' \\t\\r\\n'), ''),
        instructions = NULLIF(btrim(c.cfg ->> 'instructions', E' \\t\\r\\n'), ''),
        scenario = NULLIF(btrim(c.cfg ->> 'scenario', E' \\t\\r\\n'), ''),
        max_turns = """
    + _TURN_LIMIT.format(key="max_turns")
    + """,
        min_turns = """
    + _TURN_LIMIT.format(key="min_turns")
    + """,
        expect = t.expect || jsonb_strip_nulls(jsonb_build_object('tool_calls', """
    + _SIMULATION_TOOL_CALLS
    + """))
    FROM (SELECT id,
                 CASE WHEN jsonb_typeof(test_configuration) = 'object'
                      THEN test_configuration ELSE CAST('{}' AS jsonb) END AS cfg
          FROM test) c
    WHERE c.id = t.id AND """
    + _MULTI_TURN
    + " AND "
    + _IN_SCOPE
)

# A min above the max was refused by the old validator too; drop it rather than the max.
_MIN_WITHIN_MAX = (
    """
    UPDATE test t SET min_turns = NULL
    WHERE t.min_turns > COALESCE(t.max_turns, 10) AND """
    + _IN_SCOPE
)

_SCRIPTED = (
    """
    UPDATE test t SET
        turns = jsonb_build_array(jsonb_build_object(
            'input', btrim(p.content, E' \\t\\r\\n'),
            'files', COALESCE((
                SELECT jsonb_agg(CAST(f.id AS text) ORDER BY f.position, f.created_at)
                FROM file f
                WHERE f.entity_id = t.id AND f.entity_type = 'Test' AND f.deleted_at IS NULL
            ), CAST('[]' AS jsonb)),
            'expect', jsonb_strip_nulls(jsonb_build_object(
                'response', NULLIF(btrim(p.expected_response, E' \\t\\r\\n'), ''),
                'tool_calls', CASE WHEN jsonb_typeof(t.test_configuration -> 'expected_tool_calls')
                                        = 'array'
                                   THEN t.test_configuration -> 'expected_tool_calls' END
            ))
        )),
        language_code = p.language_code
    FROM prompt p
    WHERE p.id = t.prompt_id
      AND btrim(p.content, E' \\t\\r\\n') <> ''
      AND t.metric_id IS NULL
      AND NOT """
    + _MULTI_TURN
    + " AND "
    + _IN_SCOPE
)

# A tuning case's prompt holds its payload as JSON: what was asked and the answer judged.
_TUNING_CASES = (
    """
    UPDATE test t SET
        turns = jsonb_build_array(jsonb_build_object(
            'input', btrim(c.payload ->> 'input', E' \\t\\r\\n'),
            'reply', COALESCE(btrim(c.payload ->> 'output', E' \\t\\r\\n'), '')
        ))
    FROM (SELECT p.id,
                 CASE WHEN p.content IS JSON OBJECT THEN CAST(p.content AS jsonb) END AS payload
          FROM prompt p) c
    WHERE c.id = t.prompt_id
      AND t.metric_id IS NOT NULL
      AND COALESCE(btrim(c.payload ->> 'input', E' \\t\\r\\n'), '') <> ''
      AND """
    + _IN_SCOPE
)

_CONTRACT_TO_EXPECT = (
    """
    UPDATE test t SET
        expect = t.expect || jsonb_build_object('contract', t.test_metadata -> 'evaluation_contract'),
        test_metadata = t.test_metadata - 'evaluation_contract'
    WHERE jsonb_typeof(t.test_metadata -> 'evaluation_contract') = 'object' AND """
    + _IN_SCOPE
)

_CONTRACT_TO_METADATA = (
    """
    UPDATE test t SET
        test_metadata = CASE WHEN jsonb_typeof(t.test_metadata) = 'object'
                             THEN t.test_metadata ELSE CAST('{}' AS jsonb) END
            || jsonb_build_object('evaluation_contract', t.expect -> 'contract')
    WHERE jsonb_typeof(t.expect -> 'contract') = 'object' AND """
    + _IN_SCOPE
)

# Downgrade only: a set simulating anywhere was a multi-turn set.
_SET_TYPE_BACK = """
    UPDATE test_set s SET test_set_type_id = (
        SELECT tl.id FROM type_lookup tl
        WHERE tl.organization_id = s.organization_id
          AND tl.type_name = 'TestSetType'
          AND tl.type_value = CASE WHEN EXISTS (
                  SELECT 1 FROM test_test_set tts JOIN test t ON t.id = tts.test_id
                  WHERE tts.test_set_id = s.id AND t.simulate
              ) THEN 'Multi-Turn' ELSE 'Single-Turn' END
        ORDER BY tl.created_at
        LIMIT 1
    )
    WHERE s.organization_id = CAST(:org_id AS uuid)
      AND s.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
"""


def _each_scope(*statements: str) -> None:
    conn = op.get_bind()
    for org_id, project_id in iter_tenant_scopes(conn):
        for statement in statements:
            conn.execute(sa.text(statement), {"org_id": org_id, "project_id": project_id})


def upgrade() -> None:
    jsonb = postgresql.JSONB(astext_type=sa.Text())
    op.add_column(
        "test",
        sa.Column("turns", jsonb, nullable=False, server_default=sa.text("CAST('[]' AS jsonb)")),
    )
    op.add_column(
        "test", sa.Column("simulate", sa.Boolean(), nullable=False, server_default="false")
    )
    for name in ("goal", "restrictions", "instructions", "scenario"):
        op.add_column("test", sa.Column(name, sa.Text(), nullable=True))
    op.add_column("test", sa.Column("min_turns", sa.Integer(), nullable=True))
    op.add_column("test", sa.Column("max_turns", sa.Integer(), nullable=True))
    op.add_column(
        "test",
        sa.Column("expect", jsonb, nullable=False, server_default=sa.text("CAST('{}' AS jsonb)")),
    )
    op.add_column(
        "test",
        sa.Column("metrics", jsonb, nullable=False, server_default=sa.text("CAST('[]' AS jsonb)")),
    )
    op.add_column("test", sa.Column("language_code", sa.String(), nullable=True))
    op.create_check_constraint("ck_test_turns_array", "test", "jsonb_typeof(turns) = 'array'")
    op.create_check_constraint("ck_test_metrics_array", "test", "jsonb_typeof(metrics) = 'array'")

    _each_scope(_SIMULATED, _MIN_WITHIN_MAX, _SCRIPTED, _TUNING_CASES, _CONTRACT_TO_EXPECT)

    for fk in sa.inspect(op.get_bind()).get_foreign_keys("test_set"):
        if fk["constrained_columns"] == ["test_set_type_id"]:
            op.drop_constraint(fk["name"], "test_set", type_="foreignkey")
    op.drop_column("test_set", "test_set_type_id")


def downgrade() -> None:
    op.add_column("test_set", sa.Column("test_set_type_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_test_set_test_set_type_id", "test_set", "type_lookup", ["test_set_type_id"], ["id"]
    )
    _each_scope(_CONTRACT_TO_METADATA, _SET_TYPE_BACK)

    op.drop_constraint("ck_test_metrics_array", "test", type_="check")
    op.drop_constraint("ck_test_turns_array", "test", type_="check")
    for name in (
        "language_code",
        "metrics",
        "expect",
        "max_turns",
        "min_turns",
        "scenario",
        "instructions",
        "restrictions",
        "goal",
        "simulate",
        "turns",
    ):
        op.drop_column("test", name)
