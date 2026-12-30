"""If Wasmtime itself is broken, the attacker runs native code in one request's process. That must
not reach another request, the server or the network."""

import json
from pathlib import Path

import pytest
from conftest import NO_NETWORK, RESTRICTIONS, TMPFS, docker

SCRIPT = Path(__file__).with_name("breach.py")


@pytest.fixture(scope="module")
def report(image):
    done = docker(
        *("run", "--rm", NO_NETWORK, *RESTRICTIONS, "--tmpfs", TMPFS),
        *("-v", f"{SCRIPT}:/breach.py:ro"),
        *(image, "python", "/breach.py"),
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_every_attack_is_blocked(report):
    allowed = {k: v for k, v in report["attacks"].items() if not v.startswith("blocked")}

    assert not allowed


def test_the_attacks_work_without_the_lockdown(report):
    assert set(report["without_lockdown"].values()) == {"ALLOWED"}


def test_what_wasmtime_needs_still_works(report):
    assert (report["threads"], report["own_limits"]) == ("ALLOWED", "ALLOWED")


def test_answers_are_checked_field_by_field(image):
    """A breached process can send any bytes as its answer."""
    script = """
import json
from rhesis.code_runner.requests import _checked
answers = {
    "pickle": b"\\x80\\x04\\x95",
    "nested": b"[" * 100000,
    "no score": b'{"status": "ok"}',
    "text score": b'{"status": "ok", "score": "1"}',
    "infinite": b'{"status": "ok", "score": Infinity}',
    "huge": b'{"status": "ok", "score": 1' + b"0" * 4000 + b"}",
    "unknown status": b'{"status": "x", "score": 1}',
}
fine = _checked(json.dumps({
    "status": "ok", "score": 1, "reason": "r" * 9999, "details": {"a": "b" * 99999},
    "stdout": 5, "extra": "dropped", "error": {"message": "x"},
}).encode())
print(json.dumps([{k: _checked(v)["status"] for k, v in answers.items()}, fine]))
"""
    done = docker("run", "--rm", NO_NETWORK, image, "python", "-c", script)
    assert done.returncode == 0, done.stderr
    statuses, fine = json.loads(done.stdout)

    assert set(statuses.values()) == {"crashed"}
    assert (fine["score"], len(fine["reason"]), fine["details"]) == (1, 4000, None)
    assert (fine["stdout"], fine["error"], "extra" in fine) == ("", None, False)
