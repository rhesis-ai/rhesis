from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Generator, Optional

_request_timeout: ContextVar[Optional[Callable[[], float]]] = ContextVar(
    "request_timeout",
    default=None,
)


@contextmanager
def scoped_request_timeout(
    callback: Callable[[], float],
) -> Generator[None, None, None]:
    token = _request_timeout.set(callback)

    try:
        yield
    finally:
        _request_timeout.reset(token)


def resolve_request_timeout(default: Optional[float]) -> Optional[float]:
    callback = _request_timeout.get()

    if callback is not None:
        return callback()

    return default
