"""A play reads the run's probes before its conversation and again after it."""

from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.jobs.execution.conversation import Conversation
from rhesis.backend.jobs.execution.engine.play import Play, converse
from tests.backend.fixtures.outputs import reply

PLAY = "rhesis.backend.jobs.execution.engine.play"


def _ctx():
    ctx = MagicMock(organization_id="org-1", user_id="user-1", project_id="project-1")
    ctx.test_run.id = "run-1"
    ctx.input_files = {"t1": []}
    return ctx


@pytest.mark.asyncio
async def test_probes_are_read_around_the_conversation():
    calls = []
    effects = object()
    output = reply("done", trace_id="a" * 32)

    async def _start(target, context):
        calls.append(("start", context))
        return effects

    async def _converse(*args, **kwargs):
        calls.append(("converse",))
        return Conversation(output=output), []

    async def _finish(reads, trace_id):
        calls.append(("finish", reads, trace_id))

    with (
        patch(f"{PLAY}._effects_target", return_value=MagicMock()),
        patch(f"{PLAY}.start_effects", new=_start),
        patch(f"{PLAY}.converse_with_endpoint", new=_converse),
        patch(f"{PLAY}.finish_effects", new=_finish),
    ):
        await converse(_ctx(), Play("t1", 2), MagicMock())

    assert calls == [
        ("start", {"test_run_id": "run-1", "test_id": "t1", "repeat_index": 2}),
        ("converse",),
        ("finish", effects, "a" * 32),
    ]
