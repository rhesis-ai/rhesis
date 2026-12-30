"""Runs inside the image in place of the real one, with children that misbehave."""

import os
import socket
import sys
import time

from rhesis.code_runner import zygote


def misbehave(sandbox, request_fd, result_fd):
    how = os.read(request_fd, 100)
    if how == b"flood":
        while True:
            os.write(result_fd, b"x" * 65536)
    if how == b"junk":
        os.write(result_fd, b"\x80\x04\x95.\n{}\n")
    if how == b"hang":
        time.sleep(60)


def no_processes():
    raise BlockingIOError


zygote._run_request = misbehave
zygote.REQUEST_SECONDS, zygote.KILL_GRACE_SECONDS = 1, 0
if len(sys.argv) > 2:
    os.fork = no_processes
zygote.serve(socket.socket(fileno=int(sys.argv[1])))
