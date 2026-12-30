"""Calls the user's ``evaluate`` with one unit and prints the result as JSON."""

import json
import math
import sys

from code_runtime.expectations import Expectations
from code_runtime.trace import Trace

PARAMETERS = ("input", "output", "trace", "expectations")
FILENAME = "metric.py"
MAX_REASON_CHARS = 4_000
MAX_STDOUT_CHARS = 10_000
MAX_DETAILS_CHARS = 16_000
MAX_ERROR_CHARS = 4_000
_MAX_FRAMES = 20


class _Printed:
    """What the code prints, up to a limit. The rest is dropped, not an error."""

    encoding = "utf-8"

    def __init__(self):
        self.text = ""

    def write(self, text):
        self.text += text[: MAX_STDOUT_CHARS - len(self.text)]
        return len(text)

    def flush(self):
        pass


def _arguments(evaluate, unit):
    code = evaluate.__code__
    declared = code.co_varnames[: code.co_argcount + code.co_kwonlyargcount]
    unknown = [name for name in declared if name not in PARAMETERS]
    if unknown or not declared:
        found = f"has {', '.join(unknown)}" if unknown else "has none"
        raise TypeError(f"evaluate can take {', '.join(PARAMETERS)}, but it {found}")
    values = {
        "input": unit.get("input"),
        "output": unit.get("output"),
        "trace": Trace.load(unit.get("trace")),
        "expectations": Expectations.load(unit.get("expectations")),
    }
    return {name: values[name] for name in declared}


def _score(value):
    if isinstance(value, (bool, int, float)) and math.isfinite(value):
        return float(value)
    raise TypeError(f"The score must be a number or True/False, not {value!r:.100}")


def _result(returned):
    if not isinstance(returned, dict):
        returned = {"score": returned}
    if "score" not in returned:
        raise TypeError("The dict evaluate returns needs a 'score'")
    reason, details = returned.get("reason"), returned.get("details")
    if details is not None:
        if not isinstance(details, dict):
            raise TypeError(f"details must be a dict, not {type(details).__name__}")
        # Through JSON once here, so what isn't JSON becomes text and too much is an error.
        text = json.dumps(details, default=str, allow_nan=False)
        if len(text) > MAX_DETAILS_CHARS:
            raise ValueError(f"details is over {MAX_DETAILS_CHARS} characters of JSON")
        details = json.loads(text)
    return {
        "status": "ok",
        "score": _score(returned["score"]),
        "reason": None if reason is None else str(reason)[:MAX_REASON_CHARS],
        "details": details,
    }


def _error(error, code):
    """The error with the user's own lines, leaving this file's out."""
    lines = code.splitlines()
    frames = []
    line = getattr(error, "lineno", None) if isinstance(error, SyntaxError) else None
    step = error.__traceback__
    while step is not None:
        if step.tb_frame.f_code.co_filename == FILENAME:
            line = step.tb_lineno
            frames.append(f'  File "{FILENAME}", line {line}, in {step.tb_frame.f_code.co_name}')
            if line and line <= len(lines):
                frames.append(f"    {lines[line - 1].strip()}")
        step = step.tb_next
    kind, message = type(error).__name__, str(error)[:MAX_ERROR_CHARS]
    text = [*frames[:_MAX_FRAMES], f"{kind}: {message}"]
    return {
        "status": "error",
        "error": {
            "type": kind,
            "message": message,
            "line": line,
            "traceback": "\n".join(text)[:MAX_ERROR_CHARS],
        },
    }


def _run(code, unit):
    # A real module, because dataclasses and pickle look their classes up by module name.
    module = type(sys)("metric")
    sys.modules["metric"] = module
    try:
        exec(compile(code, FILENAME, "exec"), module.__dict__)
        evaluate = getattr(module, "evaluate", None)
        if not hasattr(evaluate, "__code__"):
            raise NameError("The code must define a function called evaluate")
        return _result(evaluate(**_arguments(evaluate, unit)))
    except BaseException as error:
        return _error(error, code)


def main():
    request = json.loads(sys.stdin.read())
    answer = sys.stdout
    printed = sys.stdout = sys.stderr = _Printed()
    result = _run(request["code"], request["unit"])
    result["stdout"] = printed.text
    # On a line of its own, after anything the code wrote to the real stdout.
    answer.write("\n" + json.dumps(result))
    answer.flush()
