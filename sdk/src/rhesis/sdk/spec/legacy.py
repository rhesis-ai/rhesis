"""Read tests and results saved before tests were written as messages.

Older export files and stored rows wrote a test as ``turns``: each a user input with an
optional written ``reply`` (history) and its own ``expect``. These functions turn that
shape into today's, and leave today's shape untouched.
"""

from typing import Any, Dict, List

_MOVED_TO_SIMULATION = ("goal", "restrictions", "contract")
_RENAMED_LIMITS = {"min_turns": "min_messages", "max_turns": "max_messages"}
_RENAMED_KINDS = {"turn": "reply", "conversation": "test"}
_RENAMED_READERS = {"conversation.input": "reply.input", "conversation.output": "reply.output"}


def upgrade_target(target: Any) -> Any:
    """A saved target with its kind and readers in today's names."""
    if isinstance(target, str):
        return _RENAMED_KINDS.get(target, target)
    if not isinstance(target, dict):
        return target
    target = dict(target)
    if target.get("on") in _RENAMED_KINDS:
        target["on"] = _RENAMED_KINDS[target["on"]]
    read = target.get("read")
    if isinstance(read, dict):
        target["read"] = {k: _RENAMED_READERS.get(v, v) for k, v in read.items()}
    return target


def _upgrade_simulation(simulation: Dict[str, Any], expect: Dict[str, Any]) -> Dict[str, Any]:
    simulation = {_RENAMED_LIMITS.get(k, k): v for k, v in simulation.items()}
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
    if spec.get("metrics"):
        spec["metrics"] = [
            {**m, "target": upgrade_target(m["target"])} if m.get("target") else m
            for m in spec["metrics"]
        ]
    return spec


def upgrade_output(output: Dict[str, Any]) -> Dict[str, Any]:
    """A stored result output in today's shape: each turn becomes a user message and its
    reply."""
    if "turns" not in output:
        return output
    output = dict(output)
    messages: List[Dict[str, Any]] = []
    for turn in output.pop("turns") or []:
        place, source = turn["index"], turn["source"]
        user = {"role": "user", "place": place, "source": source, "content": turn.get("input")}
        for key in ("files", "span_id", "reasoning"):
            if turn.get(key) is not None:
                user[key] = turn[key]
        reply = {"role": "assistant", "place": place, "source": source}
        for key in ("span_id", "context", "metadata", "tool_calls", "fields", "error"):
            if turn.get(key) is not None:
                reply[key] = turn[key]
        if turn.get("reply") is not None:
            reply["content"] = turn["reply"]
        messages.append(user)
        messages.append(reply)
    output["messages"] = messages
    error = output.get("error")
    if isinstance(error, dict) and "turn_index" in error:
        error = dict(error)
        place = error.pop("turn_index")
        if place is not None:
            error["place"] = place
        output["error"] = error
    if output.get("stop_reason") == "max_turns":
        output["stop_reason"] = "max_messages"
    return output
