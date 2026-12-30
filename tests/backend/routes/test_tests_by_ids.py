"""POST /tests/by-ids lists the given tests like GET /tests, without the ids in the URL."""

import uuid
from datetime import datetime, timezone

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.crud import test as test_crud


@pytest.fixture
def add_tests(test_db, test_organization, db_user, db_status):
    """Add tests, each with its own topic name. Returns their ids."""

    def add(*topics, **fields):
        ids = []
        for name in topics:
            owner = {"organization_id": test_organization.id, "user_id": db_user.id}
            topic = models.Topic(name=name, **owner)
            test = models.Test(topic=topic, status_id=db_status.id, **owner, **fields)
            test_db.add(test)
            test_db.flush()
            ids.append(str(test.id))
        return ids

    return add


def _by_ids(client, ids, **params):
    response = client.post("/tests/by-ids", json={"ids": ids}, params=params)
    response.raise_for_status()
    return [row["id"] for row in response.json()], int(response.headers["X-Total-Count"])


def test_lists_only_these_tests(authenticated_client, add_tests):
    first, second, _other = add_tests("A", "B", "C")
    assert _by_ids(authenticated_client, []) == ([], 0)

    ids, total = _by_ids(authenticated_client, [first, second, str(uuid.uuid4())])

    assert (sorted(ids), total) == (sorted([first, second]), 2)


def test_more_ids_than_a_url_can_hold(authenticated_client, add_tests):
    ids = add_tests("A", "B", "C")
    many = [*(str(uuid.uuid4()) for _ in range(2000)), *ids]

    page, total = _by_ids(authenticated_client, many, limit=2)

    assert (len(page), total) == (2, 3)
    rest, _ = _by_ids(authenticated_client, many, limit=2, skip=2)
    assert sorted(page + rest) == sorted(ids)


def test_filters_like_the_list(authenticated_client, add_tests):
    first, second = add_tests("Refunds", "Shipping")

    found = _by_ids(
        authenticated_client, [first, second], **{"$filter": "topic/name eq 'Shipping'"}
    )

    assert found == ([second], 1)


def test_hides_what_the_list_hides(authenticated_client, add_tests, test_db, test_organization):
    metric = models.Metric(
        name="Tuned",
        evaluation_prompt="Judge it",
        score_type="numeric",
        organization_id=test_organization.id,
    )
    test_db.add(metric)
    test_db.flush()
    hidden = [
        *add_tests("Explorer", explorer_row=True),
        *add_tests("Tuning", metric_id=metric.id),
        *add_tests("Deleted", deleted_at=datetime.now(timezone.utc)),
    ]

    assert _by_ids(authenticated_client, hidden) == ([], 0)


def test_other_organizations_stay_out(admin_test_db, test_org_id):
    """As an admin, so only the query's own scope can leave the row out."""
    other = models.Organization(name=f"Other {uuid.uuid4().hex[:8]}")
    admin_test_db.add(other)
    admin_test_db.flush()
    theirs = models.Test(organization_id=other.id)
    admin_test_db.add(theirs)
    admin_test_db.flush()

    def found_by(organization_id):
        only_theirs = test_crud.with_ids([theirs.id])
        rows = test_crud.get_tests(
            admin_test_db, organization_id=str(organization_id), extra_filter=only_theirs
        )
        return [row.id for row in rows]

    assert found_by(other.id) == [theirs.id]
    assert found_by(test_org_id) == []
