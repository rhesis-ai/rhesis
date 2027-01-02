"""What a run records about the mode it executed in.

The worker falls back to Parallel when nothing is set, so a run with no mode on
it still ran in one. These pin that the request always writes down which.
"""

from uuid import uuid4

import pytest
from pydantic import ValidationError

from rhesis.backend.app.constants import ExecutionMode
from rhesis.backend.app.schemas.dev_run import RunAgentRequest
from rhesis.backend.app.schemas.test_configuration import (
    TestConfigurationCreate,
    TestConfigurationUpdate,
)
from rhesis.backend.app.schemas.test_run_batch import TestRunBatchCreate
from rhesis.backend.app.schemas.test_set import TestSetExecutionRequest


def test_omitted_execution_options_still_name_the_mode():
    # The regression: the validator used to run only when the key was sent, so a
    # request leaving it out recorded nothing and the Configuration tab read
    # "Default" for a run that had gone parallel.
    request = TestSetExecutionRequest()

    assert request.execution_options == {"execution_mode": ExecutionMode.PARALLEL.value}


def test_explicit_null_options_name_the_mode():
    request = TestSetExecutionRequest(execution_options=None)

    assert request.execution_options == {"execution_mode": ExecutionMode.PARALLEL.value}


def test_options_without_a_mode_gain_one():
    request = TestSetExecutionRequest(execution_options={"run_preflight_checks": False})

    assert request.execution_options["execution_mode"] == ExecutionMode.PARALLEL.value
    assert request.execution_options["run_preflight_checks"] is False


@pytest.mark.parametrize("mode", [mode.value for mode in ExecutionMode])
def test_a_named_mode_is_kept(mode):
    request = TestSetExecutionRequest(execution_options={"execution_mode": mode})

    assert request.execution_options["execution_mode"] == mode


def test_an_unknown_mode_is_refused():
    with pytest.raises(ValidationError, match="execution_mode must be one of"):
        TestSetExecutionRequest(execution_options={"execution_mode": "Whenever"})


@pytest.mark.parametrize("trials", [0, 11, "3", True, 2.5, None])
def test_trials_out_of_range_are_refused(trials):
    with pytest.raises(ValidationError, match="trials must be a whole number from 1 to 10"):
        TestSetExecutionRequest(execution_options={"trials": trials})


def test_trials_are_kept():
    request = TestSetExecutionRequest(execution_options={"trials": 3})

    assert request.execution_options["trials"] == 3


def test_stored_outputs_are_not_scored_more_than_once():
    with pytest.raises(ValidationError, match="can't be combined with reference_test_run_id"):
        TestSetExecutionRequest(execution_options={"trials": 3}, reference_test_run_id=uuid4())
    TestSetExecutionRequest(execution_options={"trials": 1}, reference_test_run_id=uuid4())


def test_a_batch_started_with_no_settings_records_the_mode():
    # A batch posted from the SDK or the API with nothing but its targets. The
    # default run_settings has to be filled in the same way the drawer's are.
    batch = TestRunBatchCreate(test_set_ids=[uuid4()], endpoint_id=uuid4())

    assert batch.run_settings.execution_options == {"execution_mode": ExecutionMode.PARALLEL.value}


@pytest.mark.parametrize(
    "request_with",
    [lambda o: TestSetExecutionRequest(execution_options=o), lambda o: RunAgentRequest(**o)],
)
def test_the_old_name_of_trials_is_refused_by_name(request_with):
    with pytest.raises(ValidationError, match="repeats is now trials"):
        request_with({"repeats": 3})


@pytest.mark.parametrize("schema", [TestConfigurationCreate, TestConfigurationUpdate])
def test_a_configuration_refuses_the_old_name_too(schema):
    with pytest.raises(ValidationError, match="repeats is now trials"):
        schema(endpoint_id=uuid4(), attributes={"repeats": 3})
    assert schema(endpoint_id=uuid4(), attributes={"trials": 3}).attributes == {"trials": 3}
