"""What a metric's ``evaluate()`` receives.

A metric declares any of four parameters: ``input`` and ``output`` of what it judges, the
``trace`` of what happened, and the ``expectations`` of what should have. Callers may pass the
trace's parts instead of a trace (``context=``, ``tool_calls=``, ``metadata=``,
``conversation=``); ``evaluation_arguments`` builds the trace from them, so a local check
needs no tracing set up.
"""

import inspect
import json
from contextvars import ContextVar
from functools import wraps
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple, TypeVar

from rhesis.sdk.entities.trace import Trace, TraceTurn
from rhesis.sdk.metrics.expectations import Expectations

F = TypeVar("F", bound=Callable[..., Any])

EVALUATION_PARAMETERS = ("input", "output", "trace", "expectations")
TRACE_SHORTCUTS = ("context", "tool_calls", "metadata", "conversation")

#: Where each parameter metrics used to declare is read now.
REPLACED_PARAMETERS = {
    "expected_output": "expectations.response",
    "context": "trace.context",
    "tool_calls": "trace.tool_calls",
    "metadata": "trace.metadata",
    "conversation_history": "trace.messages()",
    "goal": "expectations.goal",
    "instructions": "expectations.instructions",
    "contract": "expectations.contract",
}


def judged_turns(trace: Trace, input: Any = None, output: Any = None) -> List[TraceTurn]:
    """The turns a judge reads. A unit a target picked (a turn, a span) is one turn of its own
    input and output, which a target's ``read`` may have changed; a whole trace is every turn."""
    turns = trace.turns()
    if not trace._is_unit:
        return turns
    own = turns[0] if turns else TraceTurn(place=0)
    return [own.model_copy(update={"input": _text(input), "reply": _text(output) or None})]


def expected_responses(
    turns: Sequence[TraceTurn], expectations: Optional[Expectations]
) -> List[Optional[str]]:
    """Each turn's expected response: by its place when the test says per turn, else the
    test's own response on the last turn."""
    if expectations is None:
        return [None] * len(turns)
    if expectations.replies is not None:
        return [expectations.reply(turn.place).response for turn in turns]
    expected: List[Optional[str]] = [None] * len(turns)
    if turns and expectations.response is not None:
        expected[-1] = expectations.response
    return expected


def _json(value: Any) -> str:
    return json.dumps(value, indent=2, default=str)


def render_turns(
    turns: Sequence[TraceTurn], expected: Sequence[Optional[str]], details: bool = True
) -> str:
    """The turns as a judge reads them; see ``turn_blocks``."""
    return "\n\n".join(turn_blocks(turns, expected, details))


def turn_blocks(
    turns: Sequence[TraceTurn], expected: Sequence[Optional[str]], details: bool = True
) -> List[str]:
    """Each turn as a judge reads it: "Turn i of N" with its input, reply and expected
    response, and with ``details`` its context, metadata and tool calls."""
    blocks = []
    for number, (turn, response) in enumerate(zip(turns, expected, strict=True), start=1):
        given = " (given history, not sent)" if turn.given else ""
        lines = [f"Turn {number} of {len(turns)}{given}:"]
        if turn.input:
            lines.append(f"  User: {turn.input}")
        lines.append(f"  Assistant: {turn.reply if turn.reply is not None else '(no reply)'}")
        if response and response.strip():
            lines.append(f"  Expected Response: {response}")
        if details and turn.context:
            lines.append(f"  Context: {_json(turn.context)}")
        if details and turn.metadata:
            lines.append(f"  Metadata: {_json(turn.metadata)}")
        if details and turn.tool_calls:
            lines.append(f"  Tool Calls: {_json(turn.tool_calls)}")
        blocks.append("\n".join(lines))
    return blocks


def judged_input_output(
    trace: Trace, expectations: Optional[Expectations] = None
) -> Tuple[str, str]:
    """The input and output of what a metric judges on this trace: the goal, if any, and
    every turn as "Turn i of N" with its tool calls, context and metadata. One turn is a
    conversation of one turn. Expected responses stay in the expectations, so a metric
    comparing with them never finds them in what it judges."""
    turns = trace.turns()
    goal = expectations.goal if expectations else None
    return goal or "", render_turns(turns, [None] * len(turns))


def _text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, default=str)


def build_trace(
    input: Any = None,
    output: Any = None,
    *,
    context: Any = None,
    tool_calls: Any = None,
    metadata: Any = None,
    conversation: Any = None,
) -> Trace:
    """A trace from a response's parts, or from a conversation."""
    if conversation is not None:
        if any(value is not None for value in (context, tool_calls, metadata)):
            raise ValueError(
                "Pass context, tool_calls and metadata on the conversation's assistant "
                "messages, not beside conversation."
            )
        return Trace.from_conversation(conversation)
    return Trace.from_response(
        input, output, context=context, tool_calls=tool_calls, metadata=metadata
    )


def _prepare(
    signature: inspect.Signature, args: tuple, kwargs: Dict[str, Any]
) -> inspect.BoundArguments:
    shortcuts = {name: kwargs.pop(name) for name in TRACE_SHORTCUTS if name in kwargs}
    bound = signature.bind_partial(*args, **kwargs)
    values = bound.arguments
    declared = signature.parameters

    if "expectations" in declared:
        values["expectations"] = Expectations.coerce(values.get("expectations"))

    if "trace" not in declared:
        passed = [name for name, value in shortcuts.items() if value is not None]
        if passed:
            raise TypeError(
                f"This metric does not read the trace, so it takes no {', '.join(passed)}."
            )
        return bound

    trace = values.get("trace")
    if isinstance(trace, dict):
        trace = Trace.model_validate(trace)
    if trace is not None and not isinstance(trace, Trace):
        raise TypeError(
            f"trace must be a Trace, not {type(trace).__name__}. Pass a conversation as "
            "conversation=, and a response's parts as context=, tool_calls= or metadata=."
        )
    if trace is None:
        trace = build_trace(values.get("input"), values.get("output"), **shortcuts)
    elif any(value is not None for value in shortcuts.values()):
        raise ValueError(
            f"Pass either trace or {', '.join(shortcuts)}: the trace already holds them."
        )
    values["trace"] = trace

    missing = [n for n in ("input", "output") if n in declared and values.get(n) is None]
    if missing:
        input, output = judged_input_output(trace, values.get("expectations"))
        judged = {"input": input, "output": output}
        for name in missing:
            values[name] = judged[name]
    return bound


def _targeted(args: tuple, kwargs: Dict[str, Any]) -> Tuple[Any, Trace, Any, Any]:
    """The metric, trace, target and expectations of a call passing ``target=``."""
    if len(args) != 1:
        raise TypeError("Pass the trace, target and expectations by name.")
    target = kwargs.pop("target")
    expectations = kwargs.pop("expectations", None)
    trace = kwargs.pop("trace", None)
    if trace is None:
        trace = build_trace(kwargs.pop("input", None), kwargs.pop("output", None), **kwargs)
    elif kwargs:
        raise ValueError(f"Pass either trace or {', '.join(kwargs)}: the trace already holds them.")
    if isinstance(trace, dict):
        trace = Trace.model_validate(trace)
    return args[0], trace, target, expectations


#: Set while the targets module judges one unit, so that call isn't fanned out again.
judging_unit: ContextVar[bool] = ContextVar("judging_unit", default=False)


def _own_target(args: tuple, kwargs: Dict[str, Any]) -> None:
    """Judge the metric's own target when the call names none, as the platform does. Only
    for a call passing everything by name; ``target=None`` asks for no target."""
    if "target" in kwargs or len(args) != 1 or judging_unit.get():
        return
    target = getattr(args[0], "target", None)
    saved = getattr(args[0], "saved_target", None)
    if target is None and saved is not None:
        # Judging the default target instead would quietly judge something else.
        raise ValueError(
            f"This metric follows the saved target {getattr(saved, 'name', saved)!r}, whose "
            "definition isn't loaded: push or pull the metric first, or pass target="
        )
    if target is not None:
        kwargs["target"] = target


def evaluation_arguments(func: F) -> F:
    """Prepare what a metric's ``evaluate``/``a_evaluate`` receives.

    Strings become ``Expectations``. When the method declares ``trace`` and none is passed,
    one is built from ``input``, ``output`` and the shortcuts; ``input`` and ``output`` not
    passed are read from the trace. Passing ``target=``, or a metric holding a target of its
    own, judges what it names in the trace instead (see ``rhesis.sdk.metrics.targets``).
    """
    signature = inspect.signature(func)

    if inspect.iscoroutinefunction(func):

        @wraps(func)
        async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
            _own_target(args, kwargs)
            if kwargs.get("target") is not None:
                from rhesis.sdk.metrics.targets import a_evaluate_target

                return await a_evaluate_target(*_targeted(args, kwargs))
            kwargs.pop("target", None)
            bound = _prepare(signature, args, kwargs)
            return await func(*bound.args, **bound.kwargs)

        return async_wrapper  # type: ignore[return-value]

    @wraps(func)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        _own_target(args, kwargs)
        if kwargs.get("target") is not None:
            from rhesis.sdk.metrics.targets import evaluate_target

            return evaluate_target(*_targeted(args, kwargs))
        kwargs.pop("target", None)
        bound = _prepare(signature, args, kwargs)
        return func(*bound.args, **bound.kwargs)

    return wrapper  # type: ignore[return-value]
