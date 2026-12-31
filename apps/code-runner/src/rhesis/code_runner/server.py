"""The HTTP server: ``POST /run`` and ``GET /health``.

Listens on CODE_RUNNER_SOCKET when set (Docker, where the container has no network), else on
port 8080.
"""

import json
import logging
import os
import signal
import socket
import sys
import threading
import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from rhesis.code_runner.limits import (
    MAX_BODY_BYTES,
    MAX_CODE_BYTES,
    MAX_CONNECTIONS,
    MAX_UNITS,
    QUEUE_SECONDS,
    REQUEST_SECONDS,
)
from rhesis.code_runner.lockdown import hide_memory
from rhesis.code_runner.requests import Busy, Runner, ZygoteError
from rhesis.code_runner.selfcheck import check_network, check_secrets, network_allowed
from rhesis.code_runner.slots import FairSlots

logger = logging.getLogger(__name__)

_NETWORK_POLICY_SECONDS = 60
_CHECK_EVERY_SECONDS = 300
_RENEW_EVERY_SECONDS = 3600
# After SIGTERM, keep answering while the service still sends requests here.
_DRAIN_SECONDS = 5

PORT = 8080
# Whose request it is, so slots are shared fairly. Requests without it share one turn.
OWNER_HEADER = "X-Rhesis-Organization"
_SELF_TEST = b'{"code": "def evaluate():\\n    return True", "units": [{}]}'


class BadRequest(ValueError):
    pass


def count_units(body: bytes) -> int:
    """How many units the request holds, once its shape is checked."""
    try:
        request = json.loads(body)
    except (ValueError, RecursionError):
        raise BadRequest("The body is not JSON")
    if not isinstance(request, dict):
        raise BadRequest("The body must be an object")
    code, units = request.get("code"), request.get("units")
    if not isinstance(code, str):
        raise BadRequest("code must be text")
    if len(code.encode("utf-8", "surrogatepass")) > MAX_CODE_BYTES:
        raise BadRequest(f"code is over {MAX_CODE_BYTES} bytes")
    if not isinstance(units, list) or not 1 <= len(units) <= MAX_UNITS:
        raise BadRequest(f"units must be a list of 1 to {MAX_UNITS}")
    if not all(isinstance(unit, dict) for unit in units):
        raise BadRequest("each unit must be an object")
    return len(units)


class Handler(BaseHTTPRequestHandler):
    # One request per connection (HTTP/1.0), so callers spread over the pods.
    timeout = 60
    runner: Runner
    slots: FairSlots

    def do_GET(self) -> None:
        if self.path != "/health":
            self._answer(404, {"error": "not found"})
        elif self.runner.alive():
            self._answer(200, {"status": "ok"})
        else:
            self._answer(503, {"status": "unavailable"})

    def do_POST(self) -> None:
        length = self.headers.get("Content-Length", "")
        if self.path != "/run":
            self._answer(404, {"error": "not found"})
        elif not (length.isascii() and length.isdigit()):
            self._answer(411, {"error": "Content-Length is required"})
        elif int(length) > MAX_BODY_BYTES:
            self._answer(413, {"error": f"the body is over {MAX_BODY_BYTES} bytes"})
        else:
            self._run(self.rfile.read(int(length)))

    def _run(self, body: bytes) -> None:
        arrived = time.monotonic()
        owner = self.headers.get(OWNER_HEADER, "")[:100]
        if not self.slots.acquire(owner, timeout=QUEUE_SECONDS):
            self._busy()
            return
        # Held until the answer is out: shutdown waits for the slots. Taken before parsing, which
        # is what needs the memory.
        try:
            started = time.monotonic()
            units = count_units(body)
            results = self.runner.run(body, units)
            # Never the code, the data or what came back: they belong to an organization.
            logger.info(
                "run units=%d %s queued_ms=%d took_ms=%d",
                units,
                " ".join(f"{k}={v}" for k, v in Counter(r["status"] for r in results).items()),
                (started - arrived) * 1000,
                (time.monotonic() - started) * 1000,
            )
            self._answer(200, {"results": results})
        except BadRequest as error:
            self._answer(400, {"error": str(error)})
        except Busy:
            self._busy()
        except ZygoteError:
            logger.exception("The sandbox process is gone")
            os._exit(1)
        finally:
            self.slots.release(owner)

    def _busy(self) -> None:
        logger.warning("busy")
        self._answer(503, {"error": "busy"})

    def _answer(self, status: int, body: dict) -> None:
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, format: str, *args: object) -> None:
        pass


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128
    connections = threading.BoundedSemaphore(MAX_CONNECTIONS)

    def process_request(self, request, client_address) -> None:
        # Waits instead of refusing: the rest queue in the kernel.
        self.connections.acquire()
        super().process_request(request, client_address)

    def process_request_thread(self, request, client_address) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.connections.release()


class UnixServer(Server):
    address_family = socket.AF_UNIX

    def server_bind(self) -> None:
        path = Path(self.server_address)
        path.unlink(missing_ok=True)
        self.socket.bind(str(path))
        # Whoever mounts the volume may connect; nobody else sees it.
        path.chmod(0o666)
        self.server_name, self.server_port = "localhost", 0


def _self_test(runner: Runner) -> None:
    """One real unit, so a kernel that can't run the sandbox or its lockdown stops us here."""
    [result] = runner.run(_SELF_TEST, 1)
    if result["status"] != "ok" or result["score"] != 1:
        raise RuntimeError(f"The sandbox does not work here: {result['error']}")


def _watch(runner: Runner) -> None:
    """The network can open later, so keep checking. Leaves the process if it does."""
    renewed = time.monotonic()
    while True:
        time.sleep(_CHECK_EVERY_SECONDS)
        try:
            check_network()
            if not runner.alive():
                raise RuntimeError("The sandbox process is gone")
            if time.monotonic() - renewed >= _RENEW_EVERY_SECONDS:
                runner.renew()
                renewed = time.monotonic()
        except Exception:
            logger.exception("Stopping")
            os._exit(1)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    hide_memory()
    check_secrets()
    check_network(wait_seconds=_NETWORK_POLICY_SECONDS)
    if network_allowed():
        logger.warning("CODE_RUNNER_ALLOW_NETWORK is on. Use it for development only.")

    slot_count = int(os.environ.get("CODE_RUNNER_SLOTS", "2"))
    Handler.runner = Runner()
    Handler.slots = FairSlots(slot_count)
    _self_test(Handler.runner)
    threading.Thread(target=_watch, args=(Handler.runner,), daemon=True).start()

    if path := os.environ.get("CODE_RUNNER_SOCKET"):
        server: Server = UnixServer(path, Handler)
    else:
        server = Server(("0.0.0.0", PORT), Handler)

    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    threading.Thread(target=server.serve_forever, daemon=True).start()
    logger.info("Ready with %d slots", slot_count)

    stopping.wait()
    time.sleep(_DRAIN_SECONDS)
    server.shutdown()
    # Holding every slot means nothing is running any more.
    for _ in range(slot_count):
        Handler.slots.acquire("", timeout=REQUEST_SECONDS)


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        logger.critical("Not starting: %s", error)
        sys.exit(1)
