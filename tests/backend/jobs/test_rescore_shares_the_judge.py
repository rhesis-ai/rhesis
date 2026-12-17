"""A re-score judges a stored output with the same step a live play judges it with."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution import rescore
from rhesis.sdk.spec import Expect, TestSpec, Turn
from tests.backend.fixtures.engine import judge_output

_JUDGE_TRACE = "rhesis.backend.jobs.execution.evaluation.a_evaluate_trace"


def _one_turn_test():
    spec = TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))])
    return SimpleNamespace(id="t1", test_metadata=None, test_parameters=None, **spec_columns(spec))


async def _live(test, output):
    ctx = MagicMock(organization_id="org-1", user_id="user-1")
    ctx.endpoint = SimpleNamespace(project_id=None, endpoint_metadata=None)
    ctx.get_metric_configs_for_test.return_value = ["metric"]
    judged = AsyncMock(return_value={"m": {"is_successful": True}})
    with patch(_JUDGE_TRACE, judged):
        metrics = await judge_output(ctx, MagicMock(), test, "t1", output)
    return metrics, judged.call_args


def _rescored(test, output):
    run = SimpleNamespace(
        test_run_id="run-1",
        organization_id="org-1",
        user_id="user-1",
        project_id=None,
        evaluation_model=None,
    )
    scopes = MagicMock()
    scopes.configs.return_value = ["metric"]
    judged = AsyncMock(return_value={"m": {"is_successful": True}})
    with (
        patch.object(rescore, "get_test_run", return_value=MagicMock()),
        patch.object(rescore, "MetricScopes", return_value=scopes),
        patch.object(rescore, "evaluator_for"),
        patch.object(rescore, "run_on_thread_loop", asyncio.run),
        patch(_JUDGE_TRACE, judged),
    ):
        metrics = rescore._metrics_of(MagicMock(), run, test, output)
    return metrics, judged.call_args


@pytest.mark.parametrize(
    "output",
    [{"output": "4"}, {"output": "4", "context": ["arithmetic"]}],
    ids=["reply", "reply-with-context"],
)
def test_a_one_turn_result_is_judged_alike_live_and_rescored(output):
    test = _one_turn_test()

    live_metrics, live = asyncio.run(_live(test, dict(output)))
    rescored_metrics, again = _rescored(test, dict(output))

    assert live_metrics == rescored_metrics
    live_trace, again_trace = live.args[2], again.args[2]
    assert (live_trace.input, live_trace.output) == ("What is 2+2?", "4")
    assert (again_trace.input, again_trace.output) == (live_trace.input, live_trace.output)
    assert again_trace.context == live_trace.context
    assert live.args[3] == again.args[3]  # the same expectations
    assert again.kwargs["rescore"] is True and live.kwargs["rescore"] is False
