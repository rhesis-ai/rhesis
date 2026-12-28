"""Record which metric results errored

A metric that could not judge has no verdict, and neither has one that judged without giving a
pass or fail. ``metric_result.errored`` tells them apart, and ``v_metric_stats`` gets it as a
new last column, so Insights can count errors.

Stored results get the flag from the ``error`` in their JSONB entry. Older ones were stored as a
fail with a score of 0.0; they lose both, as an errored result is stored today. So do results
whose judge caught its model's error: their entry has no ``error``, only the judge's reason. A
reviewer's verdict stays, also one that agreed with the fail and so was not kept as an override.

Every step commits on its own (``autocommit_block()``). In one transaction, adding the column
and replacing the view deadlocks with anyone reading the view, and the table stays locked until
the whole upgrade ends. A rerun after a failure starts over and changes nothing twice.

Revision ID: c3f7a9e15d82
Revises: b1f7a3c9e204
Create Date: 2026-12-28
"""

import importlib.util
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.idempotency import column_exists
from rhesis.backend.alembic.utils.metric_result_backfill import errored_sql
from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "c3f7a9e15d82"
down_revision: Union[str, None] = "b1f7a3c9e204"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CANDIDATES = """r.organization_id = CAST(:org_id AS uuid)
  AND r.project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
  AND r.level = 'metric'"""

_TESTS = f"""
SELECT r.id FROM metric_result r, test_result trs
WHERE {_CANDIDATES}
  AND r.source = 'test' AND trs.id = r.test_result_id
  AND {errored_sql("(trs.test_metrics -> 'metrics' -> r.metric_name)")}
"""

# A turn's row hangs off the span that holds its results.
_TURNS = f"""
SELECT r.id FROM metric_result r, trace s
WHERE {_CANDIDATES}
  AND r.source = 'trace' AND r.subject_span_id IS NOT NULL AND s.id = r.span_row_id
  AND {errored_sql("(s.trace_metrics #> '{turn_metrics,metrics}' -> r.metric_name)")}
"""

# A conversation's results sit on the earliest root span holding them, as the backfill reads.
_CONVERSATIONS = f"""
SELECT r.id FROM metric_result r
WHERE {_CANDIDATES}
  AND r.source = 'trace' AND r.subject_span_id IS NULL
  AND (
    SELECT {errored_sql("(s.trace_metrics #> '{conversation_metrics,metrics}' -> r.metric_name)")}
    FROM trace s
    WHERE s.organization_id = r.organization_id AND s.project_id = r.project_id
      AND s.trace_id = r.trace_id AND s.parent_span_id IS NULL
      AND jsonb_typeof(s.trace_metrics #> '{{conversation_metrics,metrics}}') = 'object'
    ORDER BY s.start_time, s.id
    LIMIT 1
  )
"""

# How a built-in judge opened the reason of a result that reports its own failure.
_CAUGHT_BY_JUDGE = f"""
SELECT r.id FROM metric_result r
WHERE {_CANDIDATES}
  AND r.automated_success IS FALSE AND r.reason LIKE 'Error evaluating with %'
"""

_BATCH_SIZE = 1000
_LOCK_TIMEOUT = "120s"


def _comparable(name: str) -> str:
    """As ``normalize_metric_name``: an annotation can spell the metric's name differently."""
    return f"trim(BOTH '-' FROM regexp_replace(lower({name}), '[^a-z0-9]+', '-', 'g'))"


_FLAG = sa.text(f"""
UPDATE metric_result r
SET errored = true, automated_success = NULL, score = NULL, score_label = NULL,
    is_successful = CASE WHEN r.has_override OR EXISTS (
        SELECT 1 FROM annotation a
        WHERE a.organization_id = r.organization_id
          AND ((a.entity_type = 'TestResult' AND a.entity_id = r.test_result_id)
               OR (a.entity_type = 'Trace' AND a.entity_id = r.span_row_id))
          AND a.target_type = 'metric' AND a.deleted_at IS NULL
          AND {_comparable("a.target_reference")} = {_comparable("r.metric_name")}
    ) THEN r.is_successful END
WHERE r.id = ANY(:ids)
""")

_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def _load(filename: str):
    path = Path(__file__).parent / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_previous = _load("80adc3d3a157_metric_stats_from_metric_result.py")
_LAST_COLUMN = "    mr.metric_id\nFROM metric_result mr"
assert _previous._METRIC_STATS.count(_LAST_COLUMN) == 1
_METRIC_STATS = _previous._METRIC_STATS.replace(
    _LAST_COLUMN, "    mr.metric_id,\n    mr.errored\nFROM metric_result mr"
)


def _flag_errored(conn) -> None:
    """Flag the stored results of every tenant, on a connection that commits each statement:
    the scope is bound for the session, and blanked again at the end."""
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            scope = {"org_id": org_id, "project_id": project_id}
            ids = {
                row[0]
                for statement in (_TESTS, _TURNS, _CONVERSATIONS, _CAUGHT_BY_JUDGE)
                for row in conn.execute(sa.text(statement), scope)
            }
            pending = sorted(ids)
            for start in range(0, len(pending), _BATCH_SIZE):
                conn.execute(_FLAG, {"ids": pending[start : start + _BATCH_SIZE]})
    finally:
        conn.execute(_UNBIND)


@contextmanager
def _autocommit_with_lock_timeout() -> Iterator[sa.engine.Connection]:
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        conn.execute(sa.text(f"SET lock_timeout = '{_LOCK_TIMEOUT}'"))
        try:
            yield conn
        finally:
            conn.execute(sa.text("RESET lock_timeout"))


def upgrade() -> None:
    with _autocommit_with_lock_timeout() as conn:
        if not column_exists(conn, "metric_result", "errored"):
            op.add_column(
                "metric_result",
                sa.Column("errored", sa.Boolean(), nullable=False, server_default="false"),
            )
        # Appending a column is allowed in a replace, which keeps the view's grants.
        op.execute(_METRIC_STATS)
        _flag_errored(conn)


def downgrade() -> None:
    # The corrected verdicts and scores stay: the results did error.
    # Dropping the appended column needs a drop and create; give the SELECTs back.
    grantees = _load("f1a7c3e9d2b5_stats_views_impact_and_parent.py")._select_grantees(
        "v_metric_stats"
    )
    op.execute("DROP VIEW v_metric_stats")
    op.execute(_previous._METRIC_STATS)
    for grantee in grantees:
        target = "PUBLIC" if grantee == "PUBLIC" else f'"{grantee}"'
        op.execute(f"GRANT SELECT ON v_metric_stats TO {target}")
    op.drop_column("metric_result", "errored")
