"""Runs inside the image as native code: what an attacker could do with Wasmtime already broken.

Prints JSON, {attack: "blocked ..." or "ALLOWED"}, for test_breach.py.
"""

import ctypes
import fcntl
import json
import os
import platform
import resource
import signal
import socket
import subprocess
import sys
import threading
import time

from rhesis.code_runner.lockdown import hide_memory, lock_down

libc = ctypes.CDLL(None, use_errno=True)
X86 = platform.machine() == "x86_64"


def call(number, *args):
    if libc.syscall(number, *args) == -1:
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))


def in_child(attack, *, locked=True):
    read, write = os.pipe()
    pid = os.fork()
    if pid == 0:
        try:
            if locked:
                lock_down()
            attack()
            answer = "ALLOWED"
        except BaseException as error:
            answer = f"blocked {error!r}"
        os.write(write, answer.encode())
        os._exit(0)
    os.close(write)
    answer = os.read(read, 1000).decode() or "ended without an answer"
    os.close(read)
    os.waitpid(pid, 0)
    return answer


def another_request():
    pid = os.fork()
    if pid == 0:
        time.sleep(300)
        os._exit(0)
    return pid


def own_limits():
    assert resource.getrlimit(resource.RLIMIT_CPU) == (32, 32)
    assert resource.getrlimit(resource.RLIMIT_NPROC) == (1024, 1024)


def thread():
    started = threading.Thread(target=lambda: None)
    started.start()
    started.join()


def starting_python():
    """A Python that has only just started, as when the runner renews its sandbox process."""
    return subprocess.Popen([sys.executable, "-S", "-c", "import time; time.sleep(300)"])


hide_memory()
starting = starting_python()
SOCKET_FILE = "/run/code-runner/runner.sock"
open(SOCKET_FILE, "w").close()
pipe = os.pipe()[0]
other, server = another_request(), os.getpid()

ATTACKS = {
    "read another request's memory": lambda: open(f"/proc/{other}/mem", "rb"),
    "read the server's memory": lambda: open(f"/proc/{server}/mem", "rb"),
    "list another request's files": lambda: os.listdir(f"/proc/{other}/fd"),
    "copy another request's memory": lambda: call(
        310 if X86 else 270, other, ctypes.byref(ctypes.c_char()), 1, None, 0, 0
    ),
    "trace another request": lambda: call(101 if X86 else 117, 16, other, 0, 0),
    "kill another request": lambda: os.kill(other, signal.SIGKILL),
    "kill the server": lambda: os.kill(server, signal.SIGTERM),
    "take over a starting process": lambda: open(f"/proc/{starting.pid}/mem", "r+b"),
    "have the kernel signal another request": lambda: fcntl.fcntl(pipe, fcntl.F_SETOWN, other),
    "choose the kernel's signal": lambda: fcntl.fcntl(pipe, fcntl.F_SETSIG, signal.SIGKILL),
    "own signals through F_SETOWN_EX": lambda: fcntl.fcntl(pipe, 15, bytes(8)),
    "delete the server's socket": lambda: os.unlink(SOCKET_FILE),
    "lock the backend out of the server's socket": lambda: os.chmod(SOCKET_FILE, 0),
    "replace the server's socket": lambda: os.rename(SOCKET_FILE, SOCKET_FILE + "2"),
    "kill through a pidfd": lambda: os.pidfd_open(other),
    "starve another request": lambda: os.setpriority(os.PRIO_PROCESS, other, 19),
    "pin another request to one CPU": lambda: os.sched_setaffinity(other, {0}),
    "limit another request": lambda: resource.prlimit(other, resource.RLIMIT_CPU, (0, 0)),
    "fork": os.fork,
    "vfork": lambda: call(58) if X86 else os.fork(),
    "clone3": lambda: call(435, None, 0),
    "run a program": lambda: os.execv("/usr/bin/env", ["env"]),
    "leave the process group": os.setsid,
    "open a socket": lambda: socket.socket(socket.AF_INET),
    "open a Unix socket": lambda: socket.socket(socket.AF_UNIX),
    "leave shared memory behind": lambda: call(29 if X86 else 194, 0, 4096, 0o1600),
    "new user namespace": lambda: os.unshare(os.CLONE_NEWUSER),
    "io_uring": lambda: call(425, 1, None),
    "bpf": lambda: call(321 if X86 else 280, 0, None, 0),
    "write to the app": lambda: open("/app/src/x", "w"),
    "leave a file in shared memory": lambda: open("/dev/shm/x", "w"),
    "write to the library": lambda: open("/guest/lib/x", "w"),
}
if X86:
    # The same calls under the x32 ABI's numbers.
    ATTACKS["fork through x32"] = lambda: call(0x40000000 | 57)

print(
    json.dumps(
        {
            "attacks": {name: in_child(attack) for name, attack in ATTACKS.items()},
            # Proves the attacks work, so "blocked" means something.
            "without_lockdown": {
                name: in_child(ATTACKS[name], locked=False)
                for name in (
                    "starve another request",
                    "open a socket",
                    "limit another request",
                    "have the kernel signal another request",
                    "lock the backend out of the server's socket",
                    "replace the server's socket",
                )
            },
            "own_limits": in_child(own_limits),
            "threads": in_child(thread),
        }
    )
)
os.kill(other, signal.SIGKILL)
starting.kill()
