"""A re-score judges a stored output with the same step a live play judges it with."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution import rescore
from rhesis.sdk.spec import ErrorKind, RunError, TestSpec
from tests.backend.fixtures.engine import judge_output
from tests.backend.fixtures.outputs import failed as failed_output
from tests.backend.fixtures.outputs import reply

_JUDGE_TRACE = "rhesis.backend.jobs.execution.evaluation.a_evaluate_trace"


def _one_message_test():
    spec = TestSpec(
        messages=[{"role": "user", "content": "What is 2+2?"}],
        expect={"replies": [{"response": "4"}]},
    )
    return SimpleNamespace(id="t1", test_metadata=None, test_parameters=None, **spec_columns(spec))


async def _live(test, output):
    ctx = MagicMock(organization_id="org-1", user_id="user-1")
    ctx.endpoint = SimpleNamespace(project_id=None, endpoint_metadata=None)
    ctx.per_test_metric_configs = {"t1": ["metric"]}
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
    source = rescore._Source("t1", 0, test, output, None, ["metric"])
    judging = rescore._Judging({}, set(), {})
    judged = AsyncMock(return_value={"m": {"is_successful": True}})
    with (
        patch.object(rescore, "MetricEvaluator"),
        patch.object(rescore, "run_on_thread_loop", asyncio.run),
        patch(_JUDGE_TRACE, judged),
    ):
        metrics = rescore._metrics_of(judging, run, source)
    return metrics, judged.call_args


@pytest.mark.parametrize(
    "output",
    [{"output": "4"}, {"output": "4", "context": ["arithmetic"]}],
    ids=["reply", "reply-with-context"],
)
def test_a_one_message_result_is_judged_alike_live_and_rescored(output):
    test = _one_message_test()

    live_metrics, live = asyncio.run(_live(test, reply(output, asked="What is 2+2?")))
    rescored_metrics, again = _rescored(test, reply(output, asked="What is 2+2?"))

    assert live_metrics == rescored_metrics
    live_trace, again_trace = live.args[2], again.args[2]
    assert (live_trace.input, live_trace.output) == ("What is 2+2?", "4")
    assert (again_trace.input, again_trace.output) == (live_trace.input, live_trace.output)
    assert again_trace.context == live_trace.context
    assert live.args[3] == again.args[3]  # the same expectations
    assert again.kwargs["rescore"] is True and live.kwargs["rescore"] is False


def test_a_result_whose_judging_failed_is_judged_again():
    stored = reply("4", asked="What is 2+2?")
    failed = stored.model_copy(
        update={"error": RunError(kind=ErrorKind.JUDGING, message="Judging it again failed")}
    )

    metrics, call = _rescored(_one_message_test(), rescore._judged_again(failed))

    assert metrics == {"m": {"is_successful": True}}
    assert call is not None


def test_any_other_error_stays():
    refused = failed_output("No execution model")
    assert rescore._judged_again(refused) == refused
