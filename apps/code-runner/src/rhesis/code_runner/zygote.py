"""Loads the sandbox once, then forks one process per request.

A request is one metric of one organization, so no two organizations ever share a process. The
server has threads and must not fork, so this runs as a program of its own. It never reads a
request or runs user code itself: whatever it holds, every later child would inherit.
"""

import json
import os
import select
import signal
import socket
import sys
import time

from rhesis.code_runner.limits import KILL_GRACE_SECONDS, REQUEST_SECONDS, UNIT_SECONDS
from rhesis.code_runner.lockdown import hide_memory, lock_down
from rhesis.code_runner.sandbox import Sandbox


def _write_all(fd: int, data: bytes) -> None:
    while data:
        data = data[os.write(fd, data) :]


def _run_request(sandbox: Sandbox, request_fd: int, result_fd: int) -> None:
    """The child. Writes one JSON line per finished unit, so a kill loses only the rest."""
    deadline = time.monotonic() + REQUEST_SECONDS
    with open(request_fd, "rb") as file:
        request = json.loads(file.read())
    sandbox.start_clock()
    for unit in request["units"]:
        left = deadline - time.monotonic()
        if left <= 0:
            return
        result = sandbox.run(request["code"], unit, min(left, UNIT_SECONDS))
        _write_all(result_fd, json.dumps(result).encode() + b"\n")


def _open_fds() -> set[int]:
    # Listing opens a descriptor of its own, which is closed again by the time it is checked.
    return {int(fd) for fd in os.listdir("/proc/self/fd") if os.path.exists(f"/proc/self/fd/{fd}")}


def _child(sandbox: Sandbox, sandbox_fds: set[int], request_fd: int, result_fd: int) -> None:
    """Never returns: falling back into the parent's loop would fork from the child."""
    code = 1
    try:
        null = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(null, fd)
        # Nothing of the parent's or of another request's stays open. Wasmtime maps its module
        # from files it opened at load, so those must.
        for fd in _open_fds() - sandbox_fds - {0, 1, 2, request_fd, result_fd}:
            os.close(fd)
        lock_down()
        _run_request(sandbox, request_fd, result_fd)
        code = 0
    finally:
        os._exit(code)


def _reap(running: dict[int, tuple[int, int, float]], exited: list[int]) -> None:
    """Kill the requests past their deadline and report how each finished one ended."""
    now = time.monotonic()
    for pidfd, (pid, status_fd, deadline) in list(running.items()):
        timed_out = pidfd not in exited and now >= deadline
        if timed_out:
            os.kill(pid, signal.SIGKILL)
        elif pidfd not in exited:
            continue
        _, status = os.waitpid(pid, 0)
        report = {"exit": os.waitstatus_to_exitcode(status), "timed_out": timed_out}
        try:
            os.write(status_fd, json.dumps(report).encode())
        except BrokenPipeError:
            pass  # The server gave up on this request.
        os.close(status_fd)
        os.close(pidfd)
        del running[pidfd]


def serve(control: socket.socket) -> None:
    before = _open_fds()
    sandbox = Sandbox()
    sandbox_fds = _open_fds() - before
    threads = len(os.listdir("/proc/self/task"))
    if threads != 1:
        raise RuntimeError(f"{threads} threads after loading the sandbox; forking needs exactly 1")
    control.send(b"ready")

    # By pidfd: the process, where to report its end, and its deadline.
    running: dict[int, tuple[int, int, float]] = {}
    accepting = True
    while accepting or running:
        readable, _, _ = select.select([*running, *([control] if accepting else [])], [], [], 1)
        _reap(running, readable)
        if control not in readable:
            continue
        message, fds, _, _ = socket.recv_fds(control, 16, 3)
        if not message:
            accepting = False  # The server closed it: finish what is running, then exit.
            continue
        request_fd, result_fd, status_fd = fds
        try:
            pid = os.fork()
        except OSError:
            # Out of processes or memory. Closing without a report makes the server say "busy".
            for fd in fds:
                os.close(fd)
            continue
        if pid == 0:
            _child(sandbox, sandbox_fds, request_fd, result_fd)
        os.close(request_fd)
        os.close(result_fd)
        deadline = time.monotonic() + REQUEST_SECONDS + KILL_GRACE_SECONDS
        running[os.pidfd_open(pid)] = (pid, status_fd, deadline)


if __name__ == "__main__":
    hide_memory()
    serve(socket.socket(fileno=int(sys.argv[1])))
