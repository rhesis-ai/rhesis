"""Shortcuts for tests of one play's steps (``jobs/execution/engine/play.py``)."""

from typing import Any, Dict, Optional, Sequence

from rhesis.backend.jobs.execution.conversation import ContractResolution, Conversation
from rhesis.backend.jobs.execution.engine.play import ConversationRun, Play, judge
from tests.backend.fixtures.outputs import as_output


def ran(
    output: Any,
    *,
    contract: Optional[ContractResolution] = None,
    deferred_traces: Sequence[Any] = (),
) -> ConversationRun:
    """What ``converse`` returns for a conversation that produced ``output`` (see
    ``as_output``)."""
    return ConversationRun(
        Conversation(output=as_output(output), contract=contract),
        list(deferred_traces),
    )


async def judge_output(
    ctx: Any,
    evaluator: Any,
    test: Any,
    test_id: str,
    output: Any,
    **kwargs: Any,
) -> Dict[str, Any]:
    """``judge`` on a conversation that produced ``output``, with ``evaluator`` on ``ctx``."""
    ctx.evaluator = evaluator
    ctx.on_emit = kwargs.pop("on_emit", None)
    return await judge(ctx, Play(test_id), test, ran(output, **kwargs))


class SavedPlays:
    """A run's result writer that keeps what it is asked to save."""

    def __init__(self) -> None:
        self.saved: list = []

    async def save(self, *args: Any) -> None:
        self.saved.append(args)
