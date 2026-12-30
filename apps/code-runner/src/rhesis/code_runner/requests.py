"""Sends a request to its own process and checks what comes back.

A process that ran user code is not trusted, so its answer is JSON with every field checked,
never a pickle.
"""

import json
import logging
import math
import os
import socket
import subprocess
import sys
import threading

from rhesis.code_runner.limits import (
    MAX_DETAILS_CHARS,
    MAX_REASON_CHARS,
    MAX_RESULT_BYTES,
    MAX_STDOUT_CHARS,
    REQUEST_SECONDS,
)
from rhesis.code_runner.sandbox import failure

logger = logging.getLogger(__name__)

STATUSES = ("ok", "error", "timeout", "crashed")
_START_SECONDS = 60
_MAX_ERROR_CHARS = 4_000


class ZygoteError(RuntimeError):
    """The process that starts requests is gone, so no request can run."""


class Busy(RuntimeError):
    """No process could be started for this request."""


class Zygote:
    def __init__(self) -> None:
        self._control, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with theirs:
            self._process = subprocess.Popen(
                [sys.executable, "-m", "rhesis.code_runner.zygote", str(theirs.fileno())],
                pass_fds=[theirs.fileno()],
            )
        self._control.settimeout(_START_SECONDS)
        if self._control.recv(16) != b"ready":
            raise ZygoteError("The sandbox did not load")

    def alive(self) -> bool:
        return self._process.poll() is None

    def send(self, fds: list[int]) -> None:
        try:
            socket.send_fds(self._control, [b"run"], fds)
        except OSError as error:
            raise ZygoteError(str(error))

    def close(self) -> None:
        """Take no more requests. Those running finish first."""
        self._control.close()
        self._process.wait()


class Runner:
    def __init__(self) -> None:
        self._zygote = Zygote()
        self._lock = threading.Lock()

    def alive(self) -> bool:
        return self._zygote.alive()

    def renew(self) -> None:
        """Start a fresh process, so requests don't share one memory layout for long."""
        fresh = Zygote()
        with self._lock:
            old, self._zygote = self._zygote, fresh
        old.close()

    def run(self, body: bytes, units: int) -> list[dict]:
        """One result per unit, in order."""
        output, report = self._run_process(body, units)
        results = [_checked(line) for line in output.split(b"\n")[:-1][:units]]
        if len(results) < units:
            missing = _result(_unfinished(report))
            results += [missing] * (units - len(results))
        return results

    def _run_process(self, body: bytes, units: int) -> tuple[bytes, dict]:
        request = os.memfd_create("request")
        result_read, result_write = os.pipe()
        status_read, status_write = os.pipe()
        with open(result_read, "rb") as results, open(status_read, "rb") as status:
            try:
                with open(request, "wb", closefd=False) as file:
                    file.write(body)
                os.lseek(request, 0, os.SEEK_SET)
                with self._lock:
                    self._zygote.send([request, result_write, status_write])
            finally:
                for fd in (request, result_write, status_write):
                    os.close(fd)
            # Both reads end when the process does, and the zygote kills it at its deadline.
            output = results.read(units * (MAX_RESULT_BYTES + 1024))
            results.close()
            report = json.loads(status.read() or "{}")
        if not report:
            raise Busy
        if report["exit"] != 0:
            logger.warning("Request process ended early: %s", report)
        return output, report


def _unfinished(report: dict) -> dict:
    # Leaving normally with units to go means the budget ran out between two of them.
    if report["timed_out"] or report["exit"] == 0:
        return failure(
            "timeout", "TimeoutError", f"The {REQUEST_SECONDS:.0f} s for the request ran out."
        )
    return failure("crashed", "SandboxCrash", "The function crashed the sandbox.")


def _text(value: object, limit: int) -> str | None:
    return value[:limit] if isinstance(value, str) else None


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _details(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    try:
        return value if len(json.dumps(value, allow_nan=False)) <= MAX_DETAILS_CHARS else None
    except (ValueError, RecursionError):
        return None


def _error(value: object) -> dict | None:
    if not isinstance(value, dict):
        return None
    line = value.get("line")
    return {
        "type": _text(value.get("type"), 200) or "Error",
        "message": _text(value.get("message"), _MAX_ERROR_CHARS) or "",
        "line": line if type(line) is int and 0 < line < 1_000_000 else None,
        "traceback": _text(value.get("traceback"), _MAX_ERROR_CHARS),
    }


def _checked(line: bytes) -> dict:
    try:
        value = json.loads(line)
    except (ValueError, RecursionError):
        value = None
    if not isinstance(value, dict) or value.get("status") not in STATUSES:
        value = _BROKEN
    elif value["status"] == "ok" and _number(value.get("score")) is None:
        value = _BROKEN
    return _result(value)


_BROKEN = failure("crashed", "SandboxCrash", "The sandbox returned a broken answer.")


def _result(value: dict) -> dict:
    """The same fields for every result, whatever ``value`` holds."""
    return {
        "status": value["status"],
        "score": _number(value.get("score")) if value["status"] == "ok" else None,
        "reason": _text(value.get("reason"), MAX_REASON_CHARS),
        "details": _details(value.get("details")),
        "stdout": _text(value.get("stdout"), MAX_STDOUT_CHARS) or "",
        "error": None if value["status"] == "ok" else _error(value.get("error")),
        "duration_ms": _number(value.get("duration_ms")),
    }
