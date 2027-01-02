"""The judges a test set names directly, including the built-in "matches the expected answer".

A coding agent testing answers against known facts needs one judge: does the reply state what
the test's expected answer says. It is made the first time an organization names it, so a set
can use it without anyone writing one.
"""

from __future__ import annotations

import uuid
from typing import Collection, List

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import JUDGE_CLASS, MetricType
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.utils.crud_utils import (
    get_or_create_entity,
    get_or_create_status,
    get_or_create_type_lookup,
)
from rhesis.backend.app.utils.hidden_rows import is_shown_metric
from rhesis.backend.app.utils.query_utils import QueryBuilder

EXPECTED_ANSWER_JUDGE = "Matches the expected answer"

_EXPECTED_ANSWER = {
    "description": "Whether the reply states every fact the test's expected answer gives, "
    "and nothing that contradicts it.",
    "evaluation_prompt": (
        "You check an AI assistant's reply against the expected answer for the same question. "
        "The expected answer is the source of truth, and the only thing the reply is held to."
    ),
    "evaluation_steps": (
        "1. List what the expected answer asks for: every fact (numbers, prices, durations, "
        'names), every condition or limit on one ("once", "only", "from 60 EUR", "by booking"), '
        "and, when it describes what the assistant should do, such as saying it does not know, "
        "that behavior.\n"
        "2. For each item, find the words of the reply that state it or do it, in any wording. "
        "An item with another value is wrong; an item the reply leaves out is missing, also when "
        "the rest is right.\n"
        "3. Ignore whatever else the reply says, such as contact details, opening hours or an "
        "offer to help. It never lowers the score unless it contradicts an item.\n"
        "4. Score 1 when no item is wrong or missing, else 0."
    ),
    "reasoning": (
        "Name each item that is wrong or missing, with what the reply said. If there is none, "
        "say so."
    ),
    "score_type": "numeric",
    "min_score": 0,
    "max_score": 1,
    "threshold": 1,
    "threshold_operator": ">=",
    "ground_truth_required": True,
    "context_required": False,
    "class_name": JUDGE_CLASS,
    "config": {"target": {"on": "turn"}},
}


def _named(db: Session, name: str, organization_id: str, user_id: str, among: Collection[str] = ()):
    """The metric people see under this name, or one of *among*."""
    lowered = name.strip().lower()
    return (
        QueryBuilder(db, models.Metric)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_custom_filter(
            lambda q: q.filter(
                func.lower(models.Metric.name) == lowered,
                or_(is_shown_metric(), models.Metric.id.in_(among)),
            ).order_by(models.Metric.created_at)
        )
        .first()
    )


def expected_answer_judge(db: Session, organization_id: str, user_id: str) -> models.Metric:
    """The organization's "matches the expected answer" judge, made on first use."""
    found = _named(db, EXPECTED_ANSWER_JUDGE, organization_id, user_id)
    if found is not None:
        return found
    lookups = {
        f"{kind}_id": get_or_create_type_lookup(
            db=db,
            type_name=type_name,
            type_value=value,
            organization_id=organization_id,
            user_id=user_id,
        ).id
        for kind, type_name, value in (
            ("metric_type", "MetricType", MetricType.JUDGE),
            ("backend_type", "BackendType", "rhesis"),
        )
    }
    status = get_or_create_status(
        db=db, name="New", entity_type="Metric", organization_id=organization_id, user_id=user_id
    )
    data = {
        "name": EXPECTED_ANSWER_JUDGE,
        **_EXPECTED_ANSWER,
        **lookups,
        "status_id": status.id,
        "user_id": uuid.UUID(user_id),
        "owner_id": uuid.UUID(user_id),
    }
    return get_or_create_entity(
        db=db,
        model=models.Metric,
        entity_data=data,
        organization_id=organization_id,
        user_id=user_id,
        commit=False,
    )


def resolve_judges(
    db: Session, names_or_ids: List[str], organization_id: str, user_id: str
) -> List[models.Metric]:
    """Each named judge, by id or name (any case). Raises ValueError naming the unknown ones."""
    found, unknown = [], []
    for entry in names_or_ids:
        if entry.strip().lower() == EXPECTED_ANSWER_JUDGE.lower():
            found.append(expected_answer_judge(db, organization_id, user_id))
            continue
        metric = (
            _by_id(db, entry, organization_id)
            or _named(db, entry, organization_id, user_id)
            or _given_to_a_requirement(db, entry, organization_id, user_id)
        )
        if metric is None:
            unknown.append(entry)
        else:
            found.append(metric)
    if unknown:
        raise ValueError(
            f"No metric named {', '.join(repr(u) for u in unknown)}. Create it first, or use "
            f"{EXPECTED_ANSWER_JUDGE!r}."
        )
    return found


def _given_to_a_requirement(db: Session, name: str, organization_id: str, user_id: str):
    """One that a file defines for a requirement, which no test set links."""
    files = test_set_crud.get_files_with_requirements(db, organization_id)
    given = {i for file in files for ids in file["requirements"].values() for i in ids}
    return _named(db, name, organization_id, user_id, among=given)


def _by_id(db: Session, entry: str, organization_id: str):
    try:
        metric_id = uuid.UUID(entry)
    except ValueError:
        return None
    return metric_crud.get_metric(db, metric_id, organization_id)


def attach_judges(
    db: Session, test_set_id, metrics: List[models.Metric], organization_id: str, user_id: str
) -> None:
    for metric in metrics:
        metric_crud.add_metric_to_test_set(
            db, test_set_id, metric.id, uuid.UUID(user_id), uuid.UUID(organization_id)
        )
