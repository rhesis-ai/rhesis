"""Running chosen tests of a test set: ``test_ids`` on the execute request."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.schemas.explorer_metadata import TOPIC_MARKER_LABEL
from rhesis.backend.app.schemas.test_run_batch import TestRunBatchCreate
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest
from rhesis.backend.app.services.test_run_schedule.errors import ScheduleValidationError
from rhesis.backend.app.services.test_run_schedule.service import _run_config
from rhesis.backend.app.services.test_set import NothingToRun, execute_test_set_on_endpoint

_START = "rhesis.backend.app.services.test_run_launch.start_run"
_QUOTA = "rhesis.backend.app.services.test_set.enforce_test_execution_quota"


@pytest.fixture
def chosen_set(test_db, test_organization, db_user, db_status):
    """Three tests and a topic marker in a set, and one test outside it."""
    org_id, user_id = test_organization.id, db_user.id
    test_set = TestSet(
        name="chosen-tests-set", user_id=user_id, organization_id=org_id, status_id=db_status.id
    )
    test_db.add(test_set)
    test_db.flush()

    def _test(in_set: bool, **columns) -> Test:
        test = Test(user_id=user_id, organization_id=org_id, **columns)
        test_db.add(test)
        test_db.flush()
        if in_set:
            test_db.execute(
                test_test_set_association.insert().values(
                    test_id=test.id,
                    test_set_id=test_set.id,
                    organization_id=org_id,
                    user_id=user_id,
                )
            )
        return test

    tests = {key: _test(True, turns=[{"input": f"Hi {key}"}]) for key in ("a", "b", "c")}
    tests["marker"] = _test(True, test_metadata={"label": TOPIC_MARKER_LABEL})
    tests["outside"] = _test(False, turns=[{"input": "Elsewhere"}])
    test_db.commit()
    return test_set, tests


def _user(test_set):
    user = MagicMock()
    user.id = test_set.user_id
    user.organization_id = test_set.organization_id
    return user


def _execute(test_db, test_set, endpoint, test_ids):
    return execute_test_set_on_endpoint(
        test_db, str(test_set.id), endpoint.id, _user(test_set), test_ids=test_ids
    )


@patch(_QUOTA)
@patch(_START)
def test_run_holds_only_the_chosen_tests(mock_start, quota, test_db, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    mock_start.return_value = (MagicMock(id="task-1"), MagicMock(id=uuid.uuid4()))

    _execute(test_db, test_set, db_endpoint, [tests["a"].id, tests["c"].id])

    run_config = mock_start.call_args.kwargs["run_config"]
    assert run_config["only_test_ids"] == sorted([str(tests["a"].id), str(tests["c"].id)])
    assert quota.call_args.args[-1] == 2


@patch(_QUOTA)
@patch(_START)
def test_quota_skips_a_chosen_topic_marker(mock_start, quota, test_db, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    mock_start.return_value = (MagicMock(id="task-1"), MagicMock(id=uuid.uuid4()))

    _execute(test_db, test_set, db_endpoint, [tests["a"].id, tests["marker"].id])

    assert quota.call_args.args[-1] == 1


@patch(_QUOTA)
@patch(_START)
def test_no_test_ids_runs_every_test(mock_start, quota, test_db, chosen_set, db_endpoint):
    test_set, _ = chosen_set
    mock_start.return_value = (MagicMock(id="task-1"), MagicMock(id=uuid.uuid4()))

    _execute(test_db, test_set, db_endpoint, ())

    assert "only_test_ids" not in mock_start.call_args.kwargs["run_config"]
    assert quota.call_args.args[-1] == 3


def test_refuses_a_test_outside_the_set(test_db, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    with pytest.raises(ValueError, match="1 of the chosen tests aren't in chosen-tests-set"):
        _execute(test_db, test_set, db_endpoint, [tests["a"].id, tests["outside"].id])


def test_refuses_a_choice_with_nothing_to_run(test_db, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    with pytest.raises(NothingToRun, match="None of the chosen tests"):
        _execute(test_db, test_set, db_endpoint, [tests["marker"].id])


def test_route_refuses_a_test_outside_the_set(authenticated_client, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    response = authenticated_client.post(
        f"/test_sets/{test_set.id}/execute/{db_endpoint.id}",
        json={"test_ids": [str(tests["outside"].id)]},
    )
    assert response.status_code == 400, response.text


def test_route_passes_test_ids(authenticated_client, chosen_set, db_endpoint):
    test_set, tests = chosen_set
    with patch(
        "rhesis.backend.app.routers.test_set.execute_test_set_on_endpoint",
        return_value={"status": "submitted"},
    ) as execute:
        response = authenticated_client.post(
            f"/test_sets/{test_set.id}/execute/{db_endpoint.id}",
            json={"test_ids": [str(tests["b"].id)]},
        )
    assert response.status_code == 200, response.text
    assert execute.call_args.kwargs["test_ids"] == [tests["b"].id]


def test_a_batch_refuses_test_ids():
    with pytest.raises(ValueError, match="test_ids is for a single run"):
        TestRunBatchCreate(
            test_set_ids=[uuid.uuid4()],
            endpoint_id=uuid.uuid4(),
            run_settings=TestSetExecutionRequest(test_ids=[uuid.uuid4()]),
        )


def test_a_schedule_refuses_test_ids(test_db, chosen_set):
    test_set, tests = chosen_set
    with pytest.raises(ScheduleValidationError, match="test_ids is for one run"):
        _run_config(
            test_db,
            test_set.organization_id,
            test_set.id,
            TestSetExecutionRequest(test_ids=[tests["a"].id]),
        )
