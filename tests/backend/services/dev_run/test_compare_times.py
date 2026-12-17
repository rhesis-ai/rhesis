"""A compare reads each test's time from its turns, not from the probe reads stored beside them."""

import uuid
from datetime import datetime, timedelta, timezone

from rhesis.telemetry.schemas import AIOperationType
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.services.dev_run.compare import Side, _read_results


def _root(run, result, project, span_name, milliseconds):
    start = datetime.now(timezone.utc)
    return models.Trace(
        trace_id=uuid.uuid4().hex,
        span_id=uuid.uuid4().hex[:16],
        project_id=project.id,
        organization_id=run.organization_id,
        environment="development",
        test_run_id=run.id,
        test_result_id=result.id,
        span_name=span_name,
        span_kind="INTERNAL",
        start_time=start,
        end_time=start + timedelta(milliseconds=milliseconds),
        duration_ms=milliseconds,
        status_code="OK",
    )


def test_an_effect_root_is_not_endpoint_time(
    test_db: Session, test_organization, db_user, db_endpoint, db_status, db_project
):
    org_id, user_id = test_organization.id, db_user.id
    run = models.TestRun(
        user_id=user_id, organization_id=org_id, status_id=db_status.id, endpoint_id=db_endpoint.id
    )
    test = models.Test(user_id=user_id, organization_id=org_id)
    test_db.add_all([run, test])
    test_db.flush()
    result = models.TestResult(
        test_run_id=run.id, test_id=test.id, organization_id=org_id, user_id=user_id
    )
    test_db.add(result)
    test_db.flush()
    test_db.add_all(
        [
            _root(run, result, db_project, "function.handle", 2000),
            _root(run, result, db_project, AIOperationType.EFFECT.value, 500),
        ]
    )
    test_db.commit()

    side = Side(run=run, repeats=1)
    _read_results(test_db, side)

    assert side.seconds[str(test.id)] == [2.0]
