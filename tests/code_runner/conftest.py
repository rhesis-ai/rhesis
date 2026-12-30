"""Starts the real image with the restrictions production uses, so a test can't pass because its
container is more open than the real pod. Needs Docker. CODE_RUNNER_IMAGE skips the build."""

import json
import os
import subprocess
import time
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SOCKET = "/run/code-runner/runner.sock"
# Same as in docker-compose.yml and charts/rhesis/templates/code-runner/deployment.yaml.
RESTRICTIONS = [
    "--read-only",
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--pids-limit=256",
    "--memory=1g",
    "--cpus=2",
    "--tmpfs=/dev/shm:ro",
]
NO_NETWORK = "--network=none"
TMPFS = "/run/code-runner:uid=10001,size=1m"

# The container has no network, so requests go in through docker exec.
_CLIENT = f"""
import http.client, json, socket, sys
connection = http.client.HTTPConnection("runner", timeout=60)
connection.sock = socket.socket(socket.AF_UNIX)
connection.sock.connect({SOCKET!r})
connection.request("POST", "/run", sys.stdin.buffer.read())
response = connection.getresponse()
print(json.dumps([response.status, json.loads(response.read())]))
"""


def docker(*args: str, **kwargs) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, **kwargs)


@pytest.fixture(scope="session")
def image() -> str:
    if name := os.environ.get("CODE_RUNNER_IMAGE"):
        return name
    name = "rhesis-code-runner:test"
    docker("build", "-t", name, str(ROOT / "apps" / "code-runner"), check=True)
    return name


class Runner:
    def __init__(self, name: str):
        self.name = name

    def post(self, body: object) -> tuple[int, dict]:
        text = body if isinstance(body, str) else json.dumps(body)
        done = docker("exec", "-i", self.name, "python", "-c", _CLIENT, input=text, check=True)
        status, answer = json.loads(done.stdout)
        return status, answer

    def run(self, code: str, *units: dict) -> list[dict]:
        status, answer = self.post({"code": code, "units": list(units) or [{"output": "hi"}]})
        assert status == 200, answer
        return answer["results"]

    def run_one(self, code: str, **unit: object) -> dict:
        [result] = self.run(code, unit or {"output": "hi"})
        return result

    def logs(self) -> str:
        done = docker("logs", self.name)
        return done.stdout + done.stderr


@pytest.fixture(scope="session")
def runner(image):
    name = f"code-runner-test-{uuid.uuid4().hex[:8]}"
    docker(
        *("run", "-d", "--name", name, NO_NETWORK, *RESTRICTIONS, "--tmpfs", TMPFS),
        *("-e", f"CODE_RUNNER_SOCKET={SOCKET}", image),
        check=True,
    )
    runner = Runner(name)
    try:
        for _ in range(60):
            if "Ready" in runner.logs():
                break
            time.sleep(0.5)
        else:
            pytest.fail(f"The runner did not start:\n{runner.logs()}")
        yield runner
    finally:
        docker("rm", "-f", name)
