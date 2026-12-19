"""Give the stats views each test's shape: simulated or scripted, and its sent turns

``v_test_result_stats``, ``v_metric_stats`` and ``v_test_stats`` gain ``simulate`` and
``sent_turns``, the written turns the test sends (those without a given reply), so Insights
can group and filter by them. A result reads them from the test as it ran (``test_spec``),
so editing a test later doesn't move its old results. Both are NULL on a metric result with
no test.

Revision ID: b37df114a85a
Revises: 19cc6211b55c
Create Date: 2026-12-19
"""

import re
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b37df114a85a"
down_revision: Union[str, None] = "19cc6211b55c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SENT = """(
        SELECT count(*)::integer FROM jsonb_array_elements({turns}) AS turn
        WHERE turn ->> 'reply' IS NULL
    )"""
# A test's shape now.
_LIVE = f""",
    t.simulate,
    CASE WHEN t.id IS NOT NULL THEN {_SENT.format(turns="t.turns")} END AS sent_turns
"""
# A result's shape as it ran; the test's now only when the result kept no snapshot.
_RAN = f""",
    CASE WHEN trs.test_spec IS NOT NULL
        THEN COALESCE(jsonb_typeof(trs.test_spec -> 'simulation') = 'object', false)
        ELSE t.simulate END AS simulate,
    CASE WHEN trs.test_spec IS NOT NULL
            THEN {_SENT.format(turns="COALESCE(trs.test_spec -> 'turns', '[]'::jsonb)")}
        WHEN t.id IS NOT NULL THEN {_SENT.format(turns="t.turns")} END AS sent_turns
"""
# The main query's FROM in each view, which the new columns go just before.
_FROM = {
    "v_test_result_stats": (r"\n\s*FROM test_result trs\n", _RAN),
    "v_metric_stats": (r"\n\s*FROM metric_result mr\n", _RAN),
    "v_test_stats": (r"\n\s*FROM test t\n", _LIVE),
}
_ADDED = r",\s*(?:t\.simulate|CASE\s+WHEN\s+trs\.test_spec\b.*?END AS simulate),.*?AS sent_turns"


def _rewrite_view(view: str, pattern: str, replacement) -> None:
    """Recreate the view from its live definition with one change applied, keeping its
    grants."""
    conn = op.get_bind()
    definition = conn.execute(sa.text(f"SELECT pg_get_viewdef('{view}'::regclass, true)")).scalar()
    definition, changed = re.subn(pattern, replacement, definition, count=1, flags=re.S)
    if changed != 1:
        raise RuntimeError(f"{view}: no match for {pattern!r}")
    grantees = conn.execute(
        sa.text(
            "SELECT DISTINCT grantee FROM information_schema.role_table_grants"
            " WHERE table_schema = 'public' AND table_name = :view"
            " AND privilege_type = 'SELECT' AND grantee <> CURRENT_USER"
        ),
        {"view": view},
    ).scalars()
    targets = ["PUBLIC" if g == "PUBLIC" else f'"{g}"' for g in grantees]
    op.execute(f"DROP VIEW {view}")
    op.execute(f"CREATE VIEW {view} WITH (security_invoker = true) AS {definition}")
    for target in targets:
        op.execute(f"GRANT SELECT ON {view} TO {target}")


def upgrade() -> None:
    for view, (main_from, shape) in _FROM.items():
        _rewrite_view(view, main_from, lambda m, shape=shape: shape.rstrip("\n") + m.group(0))


def downgrade() -> None:
    for view in _FROM:
        _rewrite_view(view, _ADDED, "")
