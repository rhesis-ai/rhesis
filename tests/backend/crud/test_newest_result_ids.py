"""newest_result_ids: the results a re-score judges again, one per test and repeat."""

from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.test_result import newest_result_ids


def test_newest_result_per_test_wins(
    test_db: Session, test_organization, db_user, db_endpoint, db_status
):
    org_id, user_id = test_organization.id, db_user.id
    test_db.flush()
    run = models.TestRun(
        name="Reference Run",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
        endpoint_id=db_endpoint.id,
    )
    test = models.Test(user_id=user_id, organization_id=org_id)
    test_db.add_all([run, test])
    test_db.flush()

    now = datetime.now(timezone.utc)
    results = {}
    for output, created_at in (
        ({"output": "old"}, now - timedelta(minutes=1)),
        ({"output": "new"}, now),
    ):
        results[output["output"]] = models.TestResult(
            test_run_id=run.id,
            test_id=test.id,
            organization_id=org_id,
            user_id=user_id,
            test_output=output,
            created_at=created_at,
        )
    test_db.add_all(results.values())
    test_db.commit()

    assert newest_result_ids(test_db, run.id) == [results["new"].id]


def test_each_repeat_keeps_its_newest_result(
    test_db: Session, test_organization, db_user, db_endpoint, db_status
):
    org_id, user_id = test_organization.id, db_user.id
    run = models.TestRun(
        name="Repeated Run",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
        endpoint_id=db_endpoint.id,
    )
    test = models.Test(user_id=user_id, organization_id=org_id)
    test_db.add_all([run, test])
    test_db.flush()

    now = datetime.now(timezone.utc)
    results = {
        (repeat, age): models.TestResult(
            test_run_id=run.id,
            test_id=test.id,
            repeat_index=repeat,
            organization_id=org_id,
            user_id=user_id,
            created_at=now - timedelta(minutes=age),
        )
        for repeat in (0, 1)
        for age in (0, 1)
    }
    test_db.add_all(results.values())
    test_db.commit()

    assert sorted(newest_result_ids(test_db, run.id)) == sorted(
        [results[(0, 0)].id, results[(1, 0)].id]
    )
