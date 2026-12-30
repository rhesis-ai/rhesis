"""Refuses to run where a broken sandbox would find something worth taking.

A cluster can accept a NetworkPolicy and not enforce it, and a later edit can add secrets to the
pod. Both look fine from outside, so the runner looks for itself.
"""

import os
import socket
import time
from pathlib import Path

_TOKEN = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
_METADATA_SERVER = ("169.254.169.254", 80)
_CONNECT_SECONDS = 2

# Set by the base image, Kubernetes and this app. Anything else may be a secret.
_KNOWN_ENV = {"PATH", "HOME", "HOSTNAME", "LANG", "PWD", "SHLVL", "TERM", "GPG_KEY", "_"}
_KNOWN_ENV_PREFIXES = ("CODE_RUNNER_", "KUBERNETES_", "PYTHON", "LC_")


class UnsafeEnvironment(RuntimeError):
    pass


def network_allowed() -> bool:
    """Set only where the network can't be closed, such as a developer's laptop."""
    return os.environ.get("CODE_RUNNER_ALLOW_NETWORK", "").lower() == "true"


def check_secrets() -> None:
    if _TOKEN.exists():
        raise UnsafeEnvironment(
            "A service account token is mounted. Set automountServiceAccountToken: false."
        )
    unknown = sorted(
        name
        for name in os.environ
        if name not in _KNOWN_ENV and not name.startswith(_KNOWN_ENV_PREFIXES)
    )
    if unknown:
        raise UnsafeEnvironment(
            f"Unexpected environment variables: {', '.join(unknown)}. "
            "The runner must not share another service's environment."
        )


def _connects(address: tuple[str, int]) -> bool:
    try:
        socket.create_connection(address, timeout=_CONNECT_SECONDS).close()
        return True
    except OSError:
        # Refused counts as closed too: that is how some clusters enforce a policy.
        return False


def _has_route() -> bool:
    """Whether this network namespace leads anywhere besides itself."""
    routes = Path("/proc/net/route").read_text().splitlines()[1:]
    v6 = Path("/proc/net/ipv6_route")
    if v6.exists():
        routes += [line for line in v6.read_text().splitlines() if line.split()[-1] != "lo"]
    return bool(routes)


def network_open() -> str | None:
    """What the runner can reach, or None when the network is closed."""
    if api := os.environ.get("KUBERNETES_SERVICE_HOST"):
        # A pod always has a route, so only trying tells whether the policy is enforced.
        port = int(os.environ.get("KUBERNETES_SERVICE_PORT", "443"))
        if _connects((api, port)):
            return "the Kubernetes API"
        return "the cloud metadata server" if _connects(_METADATA_SERVER) else None
    return "a network" if _has_route() else None


def check_network(wait_seconds: float = 0) -> None:
    """``wait_seconds`` gives a new pod's NetworkPolicy time to take effect."""
    if network_allowed():
        return
    deadline = time.monotonic() + wait_seconds
    while reached := network_open():
        if time.monotonic() >= deadline:
            raise UnsafeEnvironment(
                f"The runner can reach {reached}. Close its network: a NetworkPolicy that the "
                "cluster enforces, or network_mode: none in Docker."
            )
        time.sleep(1)
