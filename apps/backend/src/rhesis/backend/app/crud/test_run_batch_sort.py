"""Sorting the runs list when each batch is one row.

A batch row shows figures summed over its runs, so it has to sort by those sums too,
not by the run standing in for it. Each sort value is a ``CASE``: a run outside a batch
keeps its own figure, and a batch row takes its batch's. The batch figure is looked up
through the partial index on ``attributes->>'batch_id'``, so its cost grows with the
batch rows being sorted, not with the organization's runs.
"""

from __future__ import annotations

from typing import Callable
from uuid import UUID

from sqlalchemy import Integer, String, asc, case, cast, column, desc, distinct, func, select, true
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Query, aliased

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_run import _batch_key
from rhesis.backend.app.utils.count_sort import (
    ANNOTATED_TESTS_SORT_FIELD,
    VIRTUAL_COUNT_SORT_FIELDS,
    count_sort_expression,
)
from rhesis.backend.app.utils.usage_sort import (
    _SUM_COLUMNS,
    MODEL_SORT_FIELD,
    VIRTUAL_USAGE_SORT_FIELDS,
    _usage_subquery,
)

TOTAL_TESTS_SORT_FIELD = "total_tests"
NAME_SORT_FIELD = "name"

#: The sorts whose value a batch row shows for the whole batch.
BATCH_SORT_FIELDS = frozenset(
    VIRTUAL_USAGE_SORT_FIELDS
    | VIRTUAL_COUNT_SORT_FIELDS
    | {TOTAL_TESTS_SORT_FIELD, NAME_SORT_FIELD}
)

_RUN_ENTITY = "TestRun"


def _total_tests(run) -> object:
    return func.coalesce(cast(run.attributes["total_tests"].astext, Integer), 0)


def _members(organization_id: str | None, name: str):
    """A TestRun alias for live batch runs, its batch id, and the scope on both.

    ``batch IS NOT NULL`` is spelled out: it is what lets Postgres read the batch runs
    through the partial index on ``attributes->>'batch_id'``.
    """
    member = aliased(models.TestRun, name=name)
    batch = _batch_key(run=member)
    scope = [batch.isnot(None), member.deleted_at.is_(None)]
    if organization_id:
        # Explicit, because the ORM tenant filter does not reach a nested subquery.
        scope.append(member.organization_id == UUID(str(organization_id)))
    return member, batch, scope


def _activity(related_model, distinct_column=None):
    def build(member, batch):
        counted = distinct(distinct_column) if distinct_column is not None else related_model.id
        return (
            select(batch.label("batch_id"), func.count(counted).label("value"))
            .select_from(member)
            .join(
                related_model,
                (related_model.entity_id == member.id)
                & (related_model.entity_type == _RUN_ENTITY)
                & related_model.deleted_at.is_(None),
            )
        )

    return build


def _annotated(member, batch):
    from rhesis.backend.app.crud.annotation import annotated_tests_per_batch

    return annotated_tests_per_batch(member, batch)


def _total(member, batch):
    return select(
        batch.label("batch_id"), func.sum(_total_tests(member)).label("value")
    ).select_from(member)


def _usage(sort_by: str):
    def build(member, batch):
        usage = models.TraceUsage
        if sort_by == MODEL_SORT_FIELD:
            pair = func.jsonb_array_elements(usage.models).table_valued(
                column("value", JSONB), name="pair"
            )
            value = func.min(pair.c.value[0].as_string())
            joined = select(batch.label("batch_id"), value.label("value")).select_from(member)
            joined = joined.join(usage, usage.test_run_id == member.id).join(pair, true())
        else:
            summed = getattr(usage, _SUM_COLUMNS[sort_by])
            value = func.coalesce(func.sum(func.coalesce(summed, 0)), 0)
            joined = select(batch.label("batch_id"), value.label("value")).select_from(member)
            joined = joined.join(usage, usage.test_run_id == member.id)
        return joined

    return build


# Each builds, for the batch runs it is handed, a select of (batch_id, value) to group.
_BATCH_FIGURES: dict[str, Callable] = {
    "comments_count": _activity(models.Comment),
    "tasks_count": _activity(models.Task),
    # Distinct, because a batch's labels go on every one of its runs.
    "tags_count": _activity(models.TaggedItem, models.TaggedItem.tag_id),
    ANNOTATED_TESTS_SORT_FIELD: _annotated,
    TOTAL_TESTS_SORT_FIELD: _total,
}


def _batch_figure(sort_by: str, organization_id: str | None):
    """One row per batch with the figure its row shows, read in one pass over its runs."""
    member, batch, scope = _members(organization_id, "batch_member")
    build = _BATCH_FIGURES.get(sort_by) or _usage(sort_by)
    figure = build(member, batch).where(*scope)
    if sort_by in VIRTUAL_USAGE_SORT_FIELDS and organization_id:
        figure = figure.where(models.TraceUsage.organization_id == UUID(str(organization_id)))
    return figure.group_by(batch).subquery()


def _ordered(value, sort_order: str):
    return desc(value) if sort_order == "desc" else asc(value)


def apply_batch_sort(
    query: Query, sort_by: str, sort_order: str, organization_id: str | None
) -> Query:
    """Order the runs list so each batch row sorts by its batch's figure."""
    run = models.TestRun
    in_batch = _batch_key().isnot(None)

    if sort_by == NAME_SORT_FIELD:
        # What the row is called: the batch's name, else its set tag, else the run's name.
        value = func.coalesce(
            func.nullif(run.attributes["batch_name"].astext, ""),
            func.nullif(cast(run.attributes["batch_set_tag"].astext, String), ""),
            run.name,
        )
        return query.order_by(_ordered(value, sort_order), run.id)

    batch = _batch_figure(sort_by, organization_id)
    query = query.outerjoin(batch, batch.c.batch_id == _batch_key())
    if sort_by in VIRTUAL_USAGE_SORT_FIELDS:
        own = _usage_subquery(sort_by, organization_id)
        value = case((in_batch, batch.c.value), else_=own.c.value)
        # A row with no traces has no figure, so it sinks to the bottom either way.
        return query.outerjoin(own, own.c.test_run_id == run.id).order_by(
            _ordered(value, sort_order).nullslast(), run.id
        )
    if sort_by == TOTAL_TESTS_SORT_FIELD:
        own_value = _total_tests(run)
    else:
        own_value = count_sort_expression(run, sort_by)
    # A batch with none of what is counted has no row in ``batch``.
    value = case((in_batch, func.coalesce(batch.c.value, 0)), else_=own_value)
    return query.order_by(_ordered(value, sort_order), run.id)
