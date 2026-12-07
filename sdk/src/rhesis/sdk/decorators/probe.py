"""The probe decorator: a function Rhesis calls before and after each test to read state."""

import inspect
from collections.abc import Callable

from rhesis.sdk.decorators._state import get_default_client, is_client_disabled


def _check_signature(func: Callable) -> None:
    params = list(inspect.signature(func).parameters.values())
    if len(params) > 1 or any(p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD) for p in params):
        raise TypeError(
            f"@probe function '{func.__name__}' must take one parameter, the ProbeContext, or none."
        )


def probe(
    name: str | None = None,
    partitioned: bool = False,
    description: str | None = None,
) -> Callable:
    """Register a function that reads the state a test may change.

    Rhesis calls it before and after each test of a run and stores the difference as effect
    spans in the test's trace, so metrics can check what the agent did, not only what it
    said. The function takes a ``ProbeContext`` (or nothing) and returns a JSON object;
    nested objects are compared key by key (``orders/A17.refunds``), lists as a whole.

    Args:
        name: The probe's name (defaults to the function's name).
        partitioned: True when the probe reads only this test's state, found by
            ``ctx.tag``; tests then run in parallel. False runs a run's tests one at a time,
            so one test's writes never show up in another's difference.
        description: What the probe reads, in a few words.

    Example:
        @probe(partitioned=True, description="Refunds per order for this test")
        def refunds(ctx: ProbeContext) -> dict:
            rows = db.execute("select order_id, count(*) from refunds where tag = ?", [ctx.tag])
            return {f"orders/{order}": {"refunds": n} for order, n in rows}
    """

    def decorator(func: Callable) -> Callable:
        if is_client_disabled():
            return func
        client = get_default_client()
        if client is None:
            raise RuntimeError(
                "RhesisClient not initialized. Create a RhesisClient instance before using "
                "the @probe decorator."
            )
        _check_signature(func)
        metadata = {
            "description": description or "",
            "partitioned": bool(partitioned),
            "takes_context": bool(inspect.signature(func).parameters),
        }
        client.register_probe(name or func.__name__, func, metadata)
        return func

    return decorator
