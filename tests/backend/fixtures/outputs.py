"""``TestOutput`` shortcuts: what a run records, built the way the run builds it."""

from typing import Any, Dict, Iterable, Optional, Tuple, Union

from rhesis.backend.app.services.test_output import endpoint_error, error_output, turn_of
from rhesis.sdk.spec import ErrorKind, StopReason, TestOutput, TurnSource


def reply(response: Union[str, Dict[str, Any]], asked: str = "Hi", **fields: Any) -> TestOutput:
    """A one-turn test that sent ``asked`` and got ``response``: the endpoint's processed
    response, or just its text. A failed call makes it an Error, as a run does."""
    result = {"output": response} if isinstance(response, str) else response
    turn, _ = turn_of(0, TurnSource.SCRIPT, asked, result)
    if turn.error is not None:
        return TestOutput(
            turns=[turn],
            stop_reason=StopReason.ERROR,
            error=endpoint_error(turn, result),
            **fields,
        )
    return TestOutput(turns=[turn], stop_reason=StopReason.SCRIPT_ENDED, **fields)


def conversation(
    exchanges: Iterable[Union[Tuple[str, str], Dict[str, Any]]],
    stop_reason: StopReason = StopReason.SCRIPT_ENDED,
    source: TurnSource = TurnSource.SCRIPT,
    **fields: Any,
) -> TestOutput:
    """Turns sent in order: each ``(input, reply)``, or a dict with ``input`` and the
    processed response's fields."""
    turns = []
    for index, exchange in enumerate(exchanges):
        if isinstance(exchange, dict):
            exchange = dict(exchange)
            asked = exchange.pop("input")
            result = exchange
        else:
            asked, result = exchange[0], {"output": exchange[1]}
        turns.append(turn_of(index, source, asked, result)[0])
    return TestOutput(turns=turns, stop_reason=stop_reason, **fields)


def failed(message: str = "Endpoint failed", kind: ErrorKind = ErrorKind.NOT_RUN) -> TestOutput:
    """A run stopped on an error with no turn to show."""
    return error_output(kind, message)


def as_output(value: Optional[Union[TestOutput, str, Dict[str, Any]]]) -> TestOutput:
    """``value`` as a ``TestOutput``: kept, validated when stored-shaped, else one reply."""
    if isinstance(value, TestOutput):
        return value
    if isinstance(value, dict) and "stop_reason" in value:
        return TestOutput.model_validate(value)
    return reply(value or "")
