"""index the test run attributes a group of runs is read by

A group is only discoverable through ``test_run.attributes``: its ``batch_id``,
the ``schedule_id`` of the schedule that started it, and the ``batch_set_tag``
it was expanded from. Nothing else stores them, so every read of a group
filters or groups on a JSON expression, and no index covered one.

The read that hurt most is ``has_in_flight_run``, which ORs the indexed
``test_configuration_id`` with ``attributes->>'schedule_id'``. An unindexed
side of an OR takes the whole scan with it, and the dispatcher runs it for
every due schedule.

The ``WHERE`` clause is the one the queries can actually use. A partial index
only applies when its predicate follows from the query's, so the obvious
``WHERE attributes ? 'batch_id'`` is never matched by a query that says
``attributes->>'batch_id' = ...``, and the index sits unused. Predicating on
the same expression being NOT NULL does follow -- an equality implies it -- so
these work without any caller spelling out an extra condition, and they still
hold only the runs started in a group rather than a row per test run.

Measured on 50k runs with one in twenty in a group: the in-flight OR goes from
a sequential scan to a BitmapOr of two index scans, and a lookup by set tag to
an index scan. The three indexes together came to about 350 kB.

Revision ID: b7e4c1a9d320
Revises: 77c1daaba46d
Create Date: 2026-12-01

"""

from typing import Sequence, Union

from alembic import op

revision: str = "b7e4c1a9d320"
down_revision: Union[str, None] = "77c1daaba46d"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


#: ``attributes`` key -> index name. Each is read as text and compared to text.
INDEXED_KEYS = {
    "batch_id": "ix_test_run_attr_batch_id",
    "schedule_id": "ix_test_run_attr_schedule_id",
    "batch_set_tag": "ix_test_run_attr_batch_set_tag",
}


def upgrade() -> None:
    for key, name in INDEXED_KEYS.items():
        op.execute(
            f"CREATE INDEX IF NOT EXISTS {name} ON public.test_run "
            f"((attributes->>'{key}')) WHERE attributes->>'{key}' IS NOT NULL"
        )


def downgrade() -> None:
    for name in INDEXED_KEYS.values():
        op.execute(f"DROP INDEX IF EXISTS public.{name}")
