"""Filters that keep rows the user doesn't manage out of the user-facing lists.

A metric's tuning test set and its test cases live in the normal ``test_set`` /
``test`` tables but belong to a metric rather than to the user's own library.
Both the list query and the ``X-Total-Count`` header beside it have to exclude
them, or a grid shows a total that does not match the rows it can page through.

The same goes for a test or metric kept in a file: each edited version is its own row, and
only the versions a test set links are listed.

Used by ``crud/`` list functions and by the ``with_count_header`` decorator, so
it lives here rather than in either one.
"""

from typing import Callable, Type

from sqlalchemy import ColumnElement, and_, func, or_, select
from sqlalchemy.orm import Query

from rhesis.backend.app import models
from rhesis.backend.app.schemas.explorer_metadata import TOPIC_MARKER_LABEL


def exclude_metric_owned(model: Type) -> Callable[[Query], Query]:
    """Filter out rows owned by a metric (``metric_id IS NOT NULL``).

    ``model`` must have a ``metric_id`` column -- ``models.Test`` or
    ``models.TestSet``.
    """

    def _filter(query: Query) -> Query:
        return query.filter(model.metric_id.is_(None))

    return _filter


def is_current_test() -> ColumnElement[bool]:
    """Not a version of a file's test that no test set uses now."""
    # Aliased: a caller may join the association table itself.
    links = models.test_test_set_association.alias()
    linked = select(links.c.test_id).where(links.c.test_id == models.Test.id).exists()
    return or_(models.Test.key.is_(None), linked)


def is_current_metric() -> ColumnElement[bool]:
    """Not a version of a file's metric that is out of use. A requirement may still judge with
    an older one."""
    links = models.requirement_metric_association.alias()
    linked = select(links.c.metric_id).where(links.c.metric_id == models.Metric.id).exists()
    return or_(is_shown_metric(), linked)


def is_shown_metric() -> ColumnElement[bool]:
    """Not a version of a file's metric that no test set uses now."""
    links = models.test_set_metric_association.alias()
    linked = select(links.c.metric_id).where(links.c.metric_id == models.Metric.id).exists()
    return or_(models.Metric.content_hash.is_(None), linked)


def is_kept_in_file() -> ColumnElement[bool]:
    """A live test set whose file the default branch has: ``TestSet.kept_in_file`` in SQL."""
    return and_(
        models.TestSet.file_source["path"].astext.is_not(None),
        models.TestSet.file_source["on_default_branch"].astext == "true",
        models.TestSet.deleted_at.is_(None),
    )


def only_listed_tests(query: Query) -> Query:
    """The tests ``GET /tests`` shows, apart from the Explorer's."""
    return exclude_metric_owned(models.Test)(query).filter(is_current_test())


def is_runnable_test() -> ColumnElement[bool]:
    """Tests a run executes: not the Explorer's topic markers, which hold its tree and ask
    nothing."""
    label = models.Test.test_metadata["label"].astext
    return func.coalesce(label, "") != TOPIC_MARKER_LABEL
