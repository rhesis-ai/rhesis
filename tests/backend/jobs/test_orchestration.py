"""How a run picks its tests and its mode, and hands both to the runner."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.jobs.enums import ExecutionMode
from rhesis.backend.jobs.execution import batch, orchestration
from rhesis.backend.jobs.execution.run import TestExecutionError
from rhesis.backend.jobs.test_configuration import execute_test_configuration
from tests.backend.jobs.execution_doubles import make_context, single_turn_test

# The fixture is used by name.
from tests.backend.jobs.test_run_status_signals import queued_run  # noqa: F401


def _config(**attributes):
    return SimpleNamespace(
        id="config-1", test_set_id="set-1", organization_id="org-1", attributes=attributes
    )


def _run_cases(tests, config, **kwargs):
    """The arguments the run's tests are executed with."""
    test_set = SimpleNamespace(id="set-1", name="Set", tests=tests)
    with (
        patch.object(orchestration, "get_test_set", return_value=test_set),
        patch.object(orchestration, "count_test_set_tests", return_value=len(tests)),
        patch.object(orchestration, "execute_tests_as_batch", return_value={}) as execute,
    ):
        orchestration.execute_test_cases(MagicMock(), config, MagicMock(), **kwargs)
    return execute.call_args


@pytest.mark.unit
class TestExecuteTestCases:
    @pytest.mark.parametrize("mode", list(ExecutionMode))
    def test_the_runner_gets_the_mode_and_the_run_to_rescore(self, mode):
        call = _run_cases(
            [single_turn_test()],
            _config(execution_mode=mode.value),
            reference_test_run_id="run-0",
        )

        assert call.kwargs["execution_mode"] == mode
        assert call.kwargs["reference_test_run_id"] == "run-0"

    def test_explorer_topic_markers_are_not_run(self):
        """They hold the Explorer's tree and ask nothing."""
        marker = single_turn_test(test_metadata={"label": "topic_marker"})
        real = single_turn_test(test_metadata={"label": "pass"})

        assert _run_cases([marker, real], _config()).args[3] == [real]

    def test_an_empty_test_set_is_refused(self):
        with pytest.raises(TestExecutionError, match="Cannot execute test set with 0 tests"):
            _run_cases([], _config())


@pytest.mark.unit
@pytest.mark.parametrize(
    "mode, calls_at_once", [(ExecutionMode.SEQUENTIAL, 1), (ExecutionMode.PARALLEL, 7)]
)
def test_a_sequential_run_calls_the_endpoint_for_one_test_at_a_time(mode, calls_at_once):
    ctx = make_context(batch_concurrency=7)
    with (
        patch.object(batch, "prefetch_execution_context", return_value=ctx) as prefetch,
        patch.object(batch, "run_batch", new=AsyncMock(return_value=[])),
        patch("rhesis.backend.jobs.execution.shared.update_test_run_start"),
        patch("rhesis.backend.jobs.execution.shared.trigger_results_collection"),
    ):
        batch.execute_tests_as_batch(
            MagicMock(),
            _config(),
            SimpleNamespace(id="run-1", attributes={}),
            [],
            reference_test_run_id="run-0",
            execution_mode=mode,
        )

    assert ctx.batch_concurrency == calls_at_once
    assert prefetch.call_args.kwargs["reference_test_run_id"] == "run-0"


@pytest.mark.integration
@pytest.mark.parametrize(
    "attributes, reference", [({"reference_test_run_id": "run-0"}, "run-0"), (None, None)]
)
def test_the_configuration_names_the_run_to_rescore(
    queued_run,  # noqa: F811
    real_commit_test_db,
    attributes,
    reference,
):
    from rhesis.backend.app.models.test_configuration import TestConfiguration

    config = real_commit_test_db.get(TestConfiguration, queued_run.config_id)
    config.attributes = attributes
    real_commit_test_db.commit()

    with patch(
        "rhesis.backend.jobs.test_configuration.execute_test_cases",
        return_value={"total_tests": 0},
    ) as execute:
        execute_test_configuration.apply(
            args=[queued_run.config_id],
            kwargs={"test_run_id": str(queued_run.id)},
            task_id=queued_run.task_id,
            headers=dict(queued_run.headers),
        )

    assert execute.call_args.kwargs["reference_test_run_id"] == reference
