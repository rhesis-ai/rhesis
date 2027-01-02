"""Count a test a run played several times once

``v_test_stats`` counted every result, so a test played three times in one run had run three
times. It now counts once per run, and one failed trial fails it, as ``outcome_of_trials`` in
``app/outcomes.py`` decides. Tests played once count as before.

The partial index holds only tests played again, so finding them costs nothing when there
are none. It is built CONCURRENTLY, outside the migration transaction.

Revision ID: b6d3f9a1c7e2
Revises: e7b2c4d8f1a6
Create Date: 2027-01-02
"""

import importlib.util
from pathlib import Path
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b6d3f9a1c7e2"
down_revision: Union[str, None] = "e7b2c4d8f1a6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_INDEX = "ix_test_result_repeated"


def _load(filename: str):
    path = Path(__file__).parent / filename
    spec = importlib.util.spec_from_file_location(path.stem, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_previous = _load("f1a7c3e9d2b5_stats_views_impact_and_parent.py")
_TEST_STATS = _previous._test_stats(rich=True)
_EVERY_RESULT = f"""WITH results AS (
    SELECT trs.test_id,
        trs.organization_id,
        trs.created_at,
        {_previous._RESULT_CASE} AS result
    FROM test_result trs
    WHERE trs.deleted_at IS NULL
), agg AS ("""
assert _TEST_STATS.count(_EVERY_RESULT) == 1

_ONCE_PER_RUN = f"""WITH repeated AS (
    SELECT DISTINCT again.organization_id, again.test_run_id, again.test_id
    FROM test_result again
    WHERE again.repeat_index > 0 AND again.deleted_at IS NULL
), trials AS (
    -- The newest result of each trial.
    SELECT DISTINCT ON (trs.organization_id, trs.test_run_id, trs.test_id, trs.repeat_index)
        trs.organization_id,
        trs.test_run_id,
        trs.test_id,
        trs.created_at,
        {_previous._RESULT_CASE} AS result
    FROM test_result trs
    JOIN repeated ON repeated.organization_id = trs.organization_id
        AND repeated.test_run_id = trs.test_run_id
        AND repeated.test_id = trs.test_id
    WHERE trs.deleted_at IS NULL
    ORDER BY trs.organization_id, trs.test_run_id, trs.test_id, trs.repeat_index,
        trs.created_at DESC, trs.id DESC
), results AS (
    SELECT trs.test_id,
        trs.organization_id,
        trs.created_at,
        {_previous._RESULT_CASE} AS result
    FROM test_result trs
    WHERE trs.deleted_at IS NULL
      AND NOT EXISTS (
        SELECT 1 FROM repeated
        WHERE repeated.organization_id = trs.organization_id
          AND repeated.test_run_id = trs.test_run_id
          AND repeated.test_id = trs.test_id
      )
    UNION ALL
    SELECT trials.test_id,
        trials.organization_id,
        max(trials.created_at),
        CASE
            WHEN bool_or(trials.result = 'failed') THEN 'failed'
            WHEN bool_or(trials.result = 'passed') THEN 'passed'
            WHEN bool_or(trials.result = 'error') THEN 'error'
            WHEN bool_or(trials.result = 'pending') THEN 'pending'
            ELSE 'cancelled'
        END
    FROM trials
    GROUP BY trials.organization_id, trials.test_run_id, trials.test_id
), agg AS ("""


def upgrade() -> None:
    with op.get_context().autocommit_block():
        # A build that was interrupted leaves an invalid index behind.
        op.execute(f'DROP INDEX CONCURRENTLY IF EXISTS "{_INDEX}"')
        op.create_index(
            _INDEX,
            "test_result",
            ["organization_id", "test_run_id", "test_id"],
            postgresql_where=sa.text("repeat_index > 0"),
            postgresql_concurrently=True,
        )
    # Same columns, so the replace keeps the view's grants.
    op.execute(_TEST_STATS.replace(_EVERY_RESULT, _ONCE_PER_RUN))


def downgrade() -> None:
    op.execute(_TEST_STATS)
    with op.get_context().autocommit_block():
        op.drop_index(
            _INDEX, table_name="test_result", if_exists=True, postgresql_concurrently=True
        )
