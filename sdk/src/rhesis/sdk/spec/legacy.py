"""Read tests and results saved before tests were written as messages.

Older export files and stored rows wrote a test as ``turns``: each a user input with an
optional written ``reply`` (history) and its own ``expect``. These functions turn that
shape into today's, and leave today's shape untouched.
"""

from typing import Any, Dict, List

from rhesis.sdk.spec.released import RENAMED_LIMITS

_MOVED_TO_SIMULATION = ("goal", "restrictions", "contract")


def _upgrade_simulation(simulation: Dict[str, Any], expect: Dict[str, Any]) -> Dict[str, Any]:
    simulation = {RENAMED_LIMITS.get(k, k): v for k, v in simulation.items()}
    for field in _MOVED_TO_SIMULATION:
        if expect.get(field) is not None and simulation.get(field) is None:
            simulation[field] = expect[field]
    return simulation


def _reply_expect(expect: Any) -> Dict[str, Any]:
    expect = expect or {}
    return {k: expect[k] for k in ("response", "tool_calls") if expect.get(k) is not None}


def upgrade_spec(spec: Dict[str, Any]) -> Dict[str, Any]:
    """A test spec in today's shape. A written test's goal and restrictions are dropped: only
    a simulation has them now."""
    if "turns" not in spec and "messages" in spec:
        return spec
    spec = dict(spec)
    turns: List[Dict[str, Any]] = spec.pop("turns", None) or []
    expect = dict(spec.get("expect") or {})
    messages: List[Dict[str, Any]] = []
    replies: List[Dict[str, Any]] = []
    for turn in turns:
        user: Dict[str, Any] = {"role": "user", "content": turn.get("input", "")}
        if turn.get("files"):
            user["files"] = turn["files"]
        messages.append(user)
        if turn.get("reply") is not None:
            messages.append({"role": "assistant", "content": turn["reply"]})
            replies.append({})
        else:
            replies.append(_reply_expect(turn.get("expect")))
    while replies and not replies[-1]:
        replies.pop()
    if spec.get("simulation") is not None:
        spec["simulation"] = _upgrade_simulation(spec["simulation"], expect)
    new_expect: Dict[str, Any] = {}
    if expect.get("tool_calls") is not None:
        new_expect["tool_calls"] = expect["tool_calls"]
    if replies:
        new_expect["replies"] = replies
    spec["messages"] = messages
    spec["expect"] = new_expect
    return spec
