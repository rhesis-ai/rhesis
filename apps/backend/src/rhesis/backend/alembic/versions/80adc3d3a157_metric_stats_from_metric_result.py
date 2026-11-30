"""Read v_metric_stats from metric_result, and add v_metric_unit_stats

v_metric_stats stops unnesting ``test_result.test_metrics`` and reads the ``metric`` rows of
``metric_result``: test results and production traces alike. Every column it had keeps its
name, type and place, so the view is replaced in place and keeps its grants; the new columns
(the row id, project, source, target, not applicable, environment and metric id) are appended.
Test rows still join their test, requirement, topic, category, run, test set and endpoint with
the organization match of c47fd570587b, and a test row whose test is gone is left out as
before. Production rows have none of those.

v_metric_unit_stats is new: the ``unit`` rows, one per judged span or turn, with the run, test
set and endpoint of test rows. Like v_metric_stats, a test row counts only while its test
result and its test are live.

Both run as the caller (security_invoker), so metric_result's RLS applies.

Revision ID: 80adc3d3a157
Revises: 8cce560cced1
Create Date: 2026-11-30
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

from alembic import op

revision: str = "80adc3d3a157"
down_revision: Union[str, None] = "8cce560cced1"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_WITH = " WITH (security_invoker = true)"


def _org(alias: str) -> str:
    return f" AND {alias}.organization_id = mr.organization_id"


# The run, its configuration, test set and endpoint, for test rows.
_RUN_JOINS = f"""
LEFT JOIN test_run tr ON mr.test_run_id = tr.id{_org("tr")}
LEFT JOIN test_configuration tc ON tr.test_configuration_id = tc.id{_org("tc")}
LEFT JOIN test_set ts ON tc.test_set_id = ts.id{_org("ts")} AND ts.deleted_at IS NULL
LEFT JOIN endpoint e ON tc.endpoint_id = e.id{_org("e")}"""

_METRIC_STATS = f"""
CREATE OR REPLACE VIEW v_metric_stats{_WITH} AS
SELECT mr.test_result_id,
    mr.organization_id,
    mr.test_run_id,
    trs.test_id,
    t.requirement_id,
    mr.occurred_at AS created_at,
    mr.metric_name,
    mr.has_override,
    mr.automated_success,
    mr.is_successful AS effective_success,
    t.topic_id,
    t.category_id,
    r.name AS requirement_name,
    tp.name AS topic_name,
    c.name AS category_name,
    tr.name AS test_run_name,
    tc.test_set_id,
    ts.name AS test_set_name,
    tc.endpoint_id,
    e.name AS endpoint_name,
    mr.score,
    r.impact_id,
    imp.type_value AS impact_name,
    r.parent_id AS requirement_parent_id,
    rp.name AS requirement_parent_name,
    mr.id AS metric_result_id,
    mr.project_id,
    mr.source,
    mr.target,
    mr.not_applicable,
    mr.environment,
    mr.metric_id
FROM metric_result mr
LEFT JOIN test_result trs
    ON mr.test_result_id = trs.id{_org("trs")} AND trs.deleted_at IS NULL
LEFT JOIN test t ON trs.test_id = t.id{_org("t")} AND t.deleted_at IS NULL
LEFT JOIN requirement r ON t.requirement_id = r.id{_org("r")}
LEFT JOIN type_lookup imp ON r.impact_id = imp.id{_org("imp")}
LEFT JOIN requirement rp ON r.parent_id = rp.id{_org("rp")}
LEFT JOIN topic tp ON t.topic_id = tp.id{_org("tp")}
LEFT JOIN category c ON t.category_id = c.id{_org("c")}{_RUN_JOINS}
WHERE mr.deleted_at IS NULL
  AND mr.level = 'metric'
  AND (mr.source = 'trace' OR t.id IS NOT NULL)
"""

_METRIC_UNIT_STATS = f"""
CREATE VIEW v_metric_unit_stats{_WITH} AS
SELECT mr.id AS metric_result_id,
    mr.organization_id,
    mr.project_id,
    mr.source,
    mr.metric_id,
    mr.metric_name,
    mr.target,
    mr.span_kind,
    mr.span_name,
    mr.agent_name,
    mr.is_successful,
    mr.not_applicable,
    mr.score,
    mr.test_result_id,
    trs.test_id,
    mr.test_run_id,
    tr.name AS test_run_name,
    tc.test_set_id,
    ts.name AS test_set_name,
    tc.endpoint_id,
    e.name AS endpoint_name,
    mr.environment,
    mr.trace_id,
    mr.unit_span_id,
    mr.occurred_at
FROM metric_result mr
LEFT JOIN test_result trs
    ON mr.test_result_id = trs.id{_org("trs")} AND trs.deleted_at IS NULL
LEFT JOIN test t ON trs.test_id = t.id{_org("t")} AND t.deleted_at IS NULL{_RUN_JOINS}
WHERE mr.deleted_at IS NULL
  AND mr.level = 'unit'
  AND (mr.source = 'trace' OR t.id IS NOT NULL)
"""


def upgrade() -> None:
    op.execute(_METRIC_STATS)
    op.execute(_METRIC_UNIT_STATS)


def downgrade() -> None:
    spec = importlib.util.spec_from_file_location(
        "previous_metric_stats",
        Path(__file__).parent / "f1a7c3e9d2b5_stats_views_impact_and_parent.py",
    )
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    op.execute("DROP VIEW IF EXISTS v_metric_unit_stats")
    # Dropping the appended columns needs a drop and create; give the SELECTs back.
    grantees = previous._select_grantees("v_metric_stats")
    op.execute("DROP VIEW v_metric_stats")
    op.execute(previous._metric_stats(rich=True, create="CREATE VIEW"))
    for grantee in grantees:
        target = "PUBLIC" if grantee == "PUBLIC" else f'"{grantee}"'
        op.execute(f"GRANT SELECT ON v_metric_stats TO {target}")
