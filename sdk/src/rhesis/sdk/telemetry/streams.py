"""Wrapping a stream without changing it."""

from collections.abc import AsyncGenerator, Callable
from contextlib import AbstractContextManager
from typing import Any


async def relay(
    stream: AsyncGenerator,
    whole: AbstractContextManager,
    step: Callable[[], AbstractContextManager],
    on_item: Callable[[], None] = lambda: None,
) -> AsyncGenerator:
    """*stream* as its reader sees it, sent values and thrown exceptions included, which an
    ``async for`` would lose. *whole* surrounds all of it, *step* only the stream's own code."""
    with whole:
        try:
            turn: Any = stream.asend(None)
            while True:
                with step():
                    try:
                        item = await turn
                    except StopAsyncIteration:
                        return
                on_item()
                try:
                    sent = yield item
                except GeneratorExit:
                    raise
                except BaseException as exc:
                    turn = stream.athrow(exc)
                else:
                    turn = stream.asend(sent)
        finally:
            with step():
                await stream.aclose()
