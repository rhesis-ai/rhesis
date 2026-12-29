"""A test set downloads as CSV in the columns the SDK writes and imports."""

import csv
import io

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.models.test import test_test_set_association
from rhesis.backend.app.services.test_set_export import export_test_set_csv


def _set_with(test_db, org_id, user_id, *tests):
    test_set = models.TestSet(name="Export", organization_id=org_id, user_id=user_id)
    test_db.add_all([test_set, *tests])
    test_db.flush()
    for test in tests:
        test_db.execute(
            test_test_set_association.insert().values(
                test_id=test.id, test_set_id=test_set.id, organization_id=org_id, user_id=user_id
            )
        )
    test_db.flush()
    return test_set


@pytest.mark.integration
def test_written_and_simulated_tests_export_their_shape(
    test_db, test_org_id, authenticated_user_id
):
    topic = models.Topic(
        name="Billing › Refunds",
        levels=["Billing", "Refunds"],
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(topic)
    test_db.flush()
    written = models.Test(
        messages=[{"role": "user", "content": "Refund window?"}],
        expect_data={"replies": [{"response": "30 days"}]},
        topic_id=topic.id,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    simulated = models.Test(
        simulate=True,
        goal="Get a refund",
        max_messages=4,
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_set = _set_with(test_db, test_org_id, authenticated_user_id, written, simulated)

    rows = list(csv.DictReader(io.StringIO(export_test_set_csv(test_db, test_set.id, test_org_id))))

    [question] = [row for row in rows if row["input"]]
    [conversation] = [row for row in rows if row["goal"]]
    assert question["topic"] == "Billing › Refunds"
    assert (question["input"], question["expected_response"]) == ("Refund window?", "30 days")
    assert conversation["goal"] == "Get a refund"
    assert (conversation["simulate"], conversation["max_messages"]) == ("true", "4")


@pytest.mark.integration
def test_an_empty_set_has_nothing_to_export(test_db, test_org_id, authenticated_user_id):
    test_set = _set_with(test_db, test_org_id, authenticated_user_id)

    assert export_test_set_csv(test_db, test_set.id, test_org_id) is None
