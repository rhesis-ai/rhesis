"""Both worker paths build only the models the run uses (issue #2853).

Batch and sequential used to carry their own copy of the same block, which built
the execution and the evaluation model for every run. They now share
``app/services/run_models.py``.
"""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest

from rhesis.backend.jobs.execution.batch.context import (
    prefetch_execution_context,
)
from rhesis.backend.jobs.execution.sequential import execute_tests_sequentially


def _prefetched(session, tests, organization_id):
    """Stands in for the bulk test load: every test runnable, none with input files."""
    return (
        {
            str(t.id): {"test": t, "prompt_content": "prompt", "expected_response": "expected"}
            for t in tests
        },
        set(),
    )


_RESOLVE = "rhesis.backend.app.utils.user_model_utils.resolve_model"
_GET_USER = "rhesis.backend.app.services.run_models.get_user_by_id"
_RECORD = "rhesis.backend.app.services.run_models.record_resolved_evaluation_model"

SDK_ONLY = {"metric_backends": ["sdk"], "has_conversation": False, "has_simulated": False}
LLM_METRIC = {
    "metric_backends": ["rhesis", "sdk"],
    "has_conversation": False,
    "has_simulated": False,
}
SIMULATED = {"metric_backends": ["sdk"], "has_conversation": True, "has_simulated": True}
SCRIPTED = {"metric_backends": ["sdk"], "has_conversation": True, "has_simulated": False}
# Saved before has_simulated and has_conversation existed: every conversation simulated.
OLD_MULTI_TURN = {"metric_backends": ["sdk"], "has_multi_turn": True}

# plan, purposes built
CASES = [
    pytest.param(SDK_ONLY, [], id="sdk-only"),
    pytest.param(LLM_METRIC, ["evaluation"], id="llm-metric"),
    pytest.param(SIMULATED, ["evaluation", "execution"], id="simulated"),
    pytest.param(SCRIPTED, ["evaluation"], id="scripted-conversation"),
    pytest.param(OLD_MULTI_TURN, ["evaluation", "execution"], id="old-plan"),
]


def _test(simulate=False, **attrs) -> MagicMock:
    """A test as the workers read it: one sent turn unless it simulates."""
    return MagicMock(simulate=simulate, turns=[{"input": "hi"}], **attrs)


def _resolve_by_purpose(_session, _user, purpose, override=None):
    return f"{purpose}-model"


def _expected(purposes):
    return {
        "evaluation": "evaluation-model" if "evaluation" in purposes else None,
        "execution": "execution-model" if "execution" in purposes else None,
    }


def _run(plan):
    run = MagicMock()
    run.id = uuid4()
    run.run_config = {}
    run.organization_id = uuid4()
    run.user_id = uuid4()
    run.project_id = None
    run.test_set_id = uuid4()
    run.endpoint_id = uuid4()
    run.attributes = {"metric_plan": plan, "task_id": "task-1"}
    return run


_SCOPES = "rhesis.backend.app.services.metric_scope.MetricScopes"


def _scopes(configs):
    """Metric scopes that give every test ``configs``."""
    scopes = MagicMock()
    scopes.configs.return_value = configs
    scopes.applying.return_value = [
        SimpleNamespace(ref=str(i), subject=config) for i, config in enumerate(configs)
    ]
    return scopes


@pytest.mark.unit
class TestBatchPrefetchBuildsOnlyNeededModels:
    @pytest.mark.parametrize("plan, purposes", CASES)
    def test_prefetch(self, plan, purposes):
        test = _test(id=uuid4(), requirement_id=None)
        endpoint = MagicMock()
        endpoint.project_id = None

        with (
            patch("rhesis.backend.app.database.bind_scope_to_session"),
            patch("rhesis.backend.app.services.test_set.get_test_set", return_value=MagicMock()),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
            patch("rhesis.backend.app.services.invokers.auth.manager.AuthenticationManager"),
            patch(
                "rhesis.backend.jobs.execution.batch.context._prefetch_tests",
                side_effect=_prefetched,
            ),
            patch(_SCOPES, return_value=_scopes([])),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            ctx = prefetch_execution_context(MagicMock(), _run(plan), [test])

        assert sorted(c.args[2] for c in resolve.call_args_list) == purposes
        expected = _expected(purposes)
        assert ctx.evaluation_model == expected["evaluation"]
        assert ctx.execution_model == expected["execution"]


@pytest.mark.unit
class TestSequentialBuildsOnlyNeededModels:
    @pytest.mark.parametrize("plan, purposes", CASES)
    def test_sequential(self, plan, purposes):
        passed = {}

        async def _fake_execute(**kwargs):
            passed.update(kwargs)
            return {"test_id": kwargs["test_id"], "status": "succeeded"}

        with (
            patch(
                "rhesis.backend.jobs.execution.sequential.execute_test",
                side_effect=_fake_execute,
            ),
            patch("rhesis.backend.jobs.execution.sequential.update_test_run_start"),
            patch(
                "rhesis.backend.jobs.execution.sequential.trigger_results_collection",
                return_value=MagicMock(id="collect-1"),
            ),
            patch("rhesis.backend.jobs.execution.sequential.is_task_revoked", return_value=False),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            execute_tests_sequentially(MagicMock(), _run(plan), [_test(id="t1")])

        assert sorted(c.args[2] for c in resolve.call_args_list) == purposes
        expected = _expected(purposes)
        assert passed["evaluation_model"] == expected["evaluation"]
        assert passed["execution_model"] == expected["execution"]


@pytest.mark.unit
class TestMetricEditedAfterDispatch:
    """The plan is frozen at dispatch. A metric that became LLM-backed before the
    worker picked the run up must still get the evaluation model, not an SDK default."""

    def test_batch(self):
        test = _test(id=uuid4(), requirement_id=None)
        endpoint = MagicMock()
        endpoint.project_id = None
        judge_metric = MagicMock(backend="rhesis", parameters={})

        with (
            patch("rhesis.backend.app.database.bind_scope_to_session"),
            patch("rhesis.backend.app.services.test_set.get_test_set", return_value=MagicMock()),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
            patch("rhesis.backend.app.services.invokers.auth.manager.AuthenticationManager"),
            patch(
                "rhesis.backend.jobs.execution.batch.context._prefetch_tests",
                side_effect=_prefetched,
            ),
            patch(_SCOPES, return_value=_scopes([judge_metric])),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            ctx = prefetch_execution_context(MagicMock(), _run(SDK_ONLY), [test])

        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation"]
        assert ctx.evaluation_model == "evaluation-model"
        assert ctx.execution_model is None

    def test_sequential(self):
        passed = {}

        async def _fake_execute(**kwargs):
            passed.update(kwargs)
            return {"test_id": kwargs["test_id"], "status": "succeeded"}

        with (
            patch(
                "rhesis.backend.jobs.execution.sequential.execute_test",
                side_effect=_fake_execute,
            ),
            patch("rhesis.backend.jobs.execution.sequential.update_test_run_start"),
            patch(
                "rhesis.backend.jobs.execution.sequential.trigger_results_collection",
                return_value=MagicMock(id="collect-1"),
            ),
            patch("rhesis.backend.jobs.execution.sequential.is_task_revoked", return_value=False),
            patch(
                "rhesis.backend.jobs.execution.sequential.get_live_metric_backends",
                return_value=["rhesis"],
            ),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            execute_tests_sequentially(MagicMock(), _run(SDK_ONLY), [_test(id="t1")])

        assert [c.args[2] for c in resolve.call_args_list] == ["evaluation"]
        assert passed["evaluation_model"] == "evaluation-model"
        assert passed["execution_model"] is None

    def test_batch_test_that_came_to_simulate(self):
        test = _test(simulate=True, id=uuid4(), requirement_id=None)
        endpoint = MagicMock()
        endpoint.project_id = None

        with (
            patch("rhesis.backend.app.database.bind_scope_to_session"),
            patch("rhesis.backend.app.services.test_set.get_test_set", return_value=MagicMock()),
            patch("rhesis.backend.app.crud.endpoint.get_endpoint", return_value=endpoint),
            patch("rhesis.backend.app.services.invokers.auth.manager.AuthenticationManager"),
            patch(
                "rhesis.backend.jobs.execution.batch.context._prefetch_tests",
                side_effect=_prefetched,
            ),
            patch(_SCOPES, return_value=_scopes([])),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            ctx = prefetch_execution_context(MagicMock(), _run(SDK_ONLY), [test])

        assert sorted(c.args[2] for c in resolve.call_args_list) == ["evaluation", "execution"]
        assert ctx.evaluation_model == "evaluation-model"
        assert ctx.execution_model == "execution-model"

    def test_sequential_test_that_came_to_simulate(self):
        passed = {}

        async def _fake_execute(**kwargs):
            passed.update(kwargs)
            return {"test_id": kwargs["test_id"], "status": "succeeded"}

        with (
            patch(
                "rhesis.backend.jobs.execution.sequential.execute_test",
                side_effect=_fake_execute,
            ),
            patch("rhesis.backend.jobs.execution.sequential.update_test_run_start"),
            patch(
                "rhesis.backend.jobs.execution.sequential.trigger_results_collection",
                return_value=MagicMock(id="collect-1"),
            ),
            patch("rhesis.backend.jobs.execution.sequential.is_task_revoked", return_value=False),
            patch(_RESOLVE, side_effect=_resolve_by_purpose) as resolve,
            patch(_GET_USER, return_value=MagicMock()),
            patch(_RECORD),
        ):
            execute_tests_sequentially(MagicMock(), _run(SDK_ONLY), [_test(simulate=True, id="t1")])

        assert sorted(c.args[2] for c in resolve.call_args_list) == ["evaluation", "execution"]
        assert passed["evaluation_model"] == "evaluation-model"
        assert passed["execution_model"] == "execution-model"

    def test_live_backends_read_every_tests_metrics(self):
        from rhesis.backend.jobs.execution.executors.data import get_live_metric_backends

        scopes = MagicMock()
        scopes.for_test.side_effect = lambda test: [SimpleNamespace(subject=test.metric)]
        tests = [MagicMock(metric="metric-a"), MagicMock(metric="metric-b")]
        with (
            patch(_SCOPES, return_value=scopes),
            patch(
                "rhesis.backend.app.services.run_models.metric_backends",
                return_value=["rhesis", "sdk"],
            ) as backends,
        ):
            result = get_live_metric_backends(MagicMock(), tests, MagicMock(), "org-1", "user-1")

        assert list(backends.call_args.args[1]) == ["metric-a", "metric-b"]
        assert result == ["rhesis", "sdk"]
