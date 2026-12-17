"""Shortcuts for tests of one play's steps (``jobs/execution/engine/play.py``)."""

from typing import Any, Dict, Optional, Sequence

from rhesis.backend.jobs.execution.conversation import ContractResolution, Conversation
from rhesis.backend.jobs.execution.engine.play import ConversationRun, judge


def ran(
    output: Dict[str, Any],
    *,
    scoreable: bool = True,
    contract: Optional[ContractResolution] = None,
    deferred_traces: Sequence[Any] = (),
) -> ConversationRun:
    """What ``converse`` returns for a conversation that produced ``output``."""
    return ConversationRun(
        Conversation(output=output, scoreable=scoreable, contract=contract),
        list(deferred_traces),
    )


async def judge_output(
    ctx: Any,
    evaluator: Any,
    test: Any,
    test_id: str,
    output: Dict[str, Any],
    **kwargs: Any,
) -> Dict[str, Any]:
    """``judge`` on a conversation that produced ``output``."""
    on_emit = kwargs.pop("on_emit", None)
    return await judge(ctx, evaluator, test, test_id, ran(output, **kwargs), on_emit)
