"""Several requests at once, renewal, and request processes that don't behave."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from conftest import NO_NETWORK, RESTRICTIONS, docker

FAKE = Path(__file__).with_name("fake_zygote.py")


def python(image, script, *options):
    done = docker("run", "--rm", NO_NETWORK, *RESTRICTIONS, *options, image, "python", "-c", script)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def test_more_requests_than_slots(runner):
    loop = {"code": "def evaluate(output):\n    while True: pass", "units": [{}]}
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(runner.post, [loop] * 5))

    assert sorted(status for status, _ in answers) == [200, 200, 503, 503, 503]
    assert runner.run_one("def evaluate(output):\n    return True")["score"] == 1


def test_renewing_during_requests(image):
    results = python(
        image,
        """
import json, threading
from rhesis.code_runner.requests import Runner
runner, results = Runner(), []
def ask():
    for _ in range(5):
        code = "def evaluate(output): return 1"
        body = json.dumps({"code": code, "units": [{}] * 3}).encode()
        results.extend(r["status"] for r in runner.run(body, 3))
threads = [threading.Thread(target=ask) for _ in range(2)]
[t.start() for t in threads]
for _ in range(4):
    runner.renew()
[t.join() for t in threads]
print(json.dumps(results))
""",
    )

    assert results == ["ok"] * 30


MISBEHAVE = """
import json, subprocess, sys
from rhesis.code_runner import requests
real = subprocess.Popen
def fake(args, **options):
    return real([sys.executable, "/fake.py", args[-1], *sys.argv[1:]], **options)
subprocess.Popen = fake
runner = requests.Runner()
"""
MOUNT = ("-v", f"{FAKE}:/fake.py:ro")


def test_misbehaving_processes_are_contained(image):
    script = """
print(json.dumps({how: [r["status"] for r in runner.run(how.encode(), 2)]
                  for how in ("flood", "junk", "hang")}))
"""
    results = python(image, MISBEHAVE + script, *MOUNT)

    assert results == {
        "flood": ["crashed", "crashed"],
        "junk": ["crashed", "crashed"],
        "hang": ["timeout", "timeout"],
    }


def test_no_process_to_start_is_busy(image):
    script = """
sys.argv.append("no-fork")
runner = requests.Runner()
answers = []
for _ in range(2):
    try:
        runner.run(b"junk", 1)
    except requests.Busy:
        answers.append("busy")
print(json.dumps([answers, runner.alive()]))
"""

    assert python(image, MISBEHAVE + script, *MOUNT) == [["busy", "busy"], True]


def test_large_json_fits_in_memory(runner):
    """Small as text, over 20 times as large as objects."""
    body = '{"code": "def evaluate(output): return 1", "units": [{"input": [%s]}]}'
    body %= ",".join(["[]"] * 1_300_000)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(runner.post, [body] * 4))

    assert all(status in (200, 503) for status, _ in answers)
    assert "ended early" not in runner.logs()
