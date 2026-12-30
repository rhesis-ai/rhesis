"""The runner refuses to start where it could reach something."""

import pytest
from conftest import NO_NETWORK, RESTRICTIONS, docker

TOKEN = "/var/run/secrets/kubernetes.io/serviceaccount/token"


@pytest.mark.parametrize(
    "options, reason",
    [
        ([], "can reach a network"),
        ([NO_NETWORK, "-e", "DB_PASS=hunter2"], "DB_PASS"),
        ([NO_NETWORK, "-v", f"/dev/null:{TOKEN}:ro"], "service account token"),
    ],
    ids=["network", "environment", "token"],
)
def test_refuses_to_start(image, options, reason):
    # The wait for a NetworkPolicy would make the network case take a minute.
    command = "import rhesis.code_runner.server as s; s._NETWORK_POLICY_SECONDS = 1; s.main()"
    done = docker(
        "run", "--rm", *RESTRICTIONS, *options, image, "python", "-c", command, timeout=60
    )

    assert done.returncode != 0
    assert reason in done.stderr
    assert "hunter2" not in done.stderr


def test_kubernetes_api_decides_whether_the_policy_is_enforced(image):
    script = """
import os, socket
from rhesis.code_runner.selfcheck import network_open
server = socket.create_server(("127.0.0.1", 0))
os.environ["KUBERNETES_SERVICE_HOST"] = "127.0.0.1"
os.environ["KUBERNETES_SERVICE_PORT"] = str(server.getsockname()[1])
print(network_open())
server.close()
print(network_open())
"""
    done = docker("run", "--rm", NO_NETWORK, image, "python", "-c", script)

    assert done.stdout.splitlines() == ["the Kubernetes API", "None"], done.stderr
