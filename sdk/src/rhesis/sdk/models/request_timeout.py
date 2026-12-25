from contextlib import contextmanager
from contextvars import ContextVar
from typing import Callable, Generator, Optional

_request_timeout: ContextVar[Optional[Callable[[], float]]] = ContextVar(
    "request_timeout",
    default=None,
)

_evaluation_budget: ContextVar[Optional[Callable[[], float]]] = ContextVar(
    "evaluation_budget",
    default=None,
)


@contextmanager
def scoped_request_timeout(
    callback: Callable[[], float],
    remaining_budget: Optional[Callable[[], float]] = None,
) -> Generator[None, None, None]:
    """Scope a request timeout, inheriting the evaluation budget unless overridden."""
    token = _request_timeout.set(callback)
    budget_token = None

    if remaining_budget is not None:
        budget_token = _evaluation_budget.set(remaining_budget)

    try:
        yield
    finally:
        if budget_token is not None:
            _evaluation_budget.reset(budget_token)

        _request_timeout.reset(token)


def resolve_request_timeout(default: Optional[float]) -> Optional[float]:
    callback = _request_timeout.get()

    if callback is not None:
        return callback()

    return default


def resolve_remaining_budget() -> Optional[float]:
    callback = _evaluation_budget.get()

    if callback is not None:
        return callback()

    return None
