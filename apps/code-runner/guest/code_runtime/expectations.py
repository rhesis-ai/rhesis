"""What a test expects. Reads like ``rhesis.sdk.metrics.expectations`` (a test compares them)."""

from collections import namedtuple


class ExpectedToolCall(namedtuple("ExpectedToolCall", "name arguments", defaults=[None])):
    __slots__ = ()

    @classmethod
    def from_call(cls, call, arguments=True):
        """A call from ``Trace.tool_calls`` as an expectation."""
        found = call.get("arguments")
        return cls(call["name"], found if arguments and isinstance(found, dict) else None)

    def without_arguments(self):
        """The same call, expecting any arguments."""
        return self._replace(arguments=None)


_FIELDS = "response goal instructions restrictions contract tool_calls tool_calls_per_turn".split()


def _calls(value):
    if value is None:
        return None
    return [ExpectedToolCall(call["name"], call.get("arguments")) for call in value]


class Expectations(namedtuple("Expectations", _FIELDS, defaults=[None] * len(_FIELDS))):
    __slots__ = ()

    @classmethod
    def load(cls, data):
        if data is None:
            return None
        values = {name: data.get(name) for name in _FIELDS}
        values["tool_calls"] = _calls(values["tool_calls"])
        turns = values["tool_calls_per_turn"]
        values["tool_calls_per_turn"] = turns and [_calls(turn) for turn in turns]
        return cls(**values)

    def turn_tool_calls(self, turn):
        """The calls expected in turn ``turn`` (0 for the first), or None when the test
        doesn't say."""
        turns = self.tool_calls_per_turn or []
        return turns[turn] if 0 <= turn < len(turns) else None
