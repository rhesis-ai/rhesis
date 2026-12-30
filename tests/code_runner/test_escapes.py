"""What user code tries from inside the sandbox. Each must fail or be stopped, and the runner must
still answer afterwards."""

import time

import pytest

EVALUATE = "\ndef evaluate(output):\n    return True"


def attack(runner, body: str) -> dict:
    lines = "\n".join(f"    {line}" for line in body.splitlines())
    return runner.run_one(f"def evaluate(output):\n{lines}\n    return True")


@pytest.fixture(autouse=True)
def still_answers(runner):
    yield
    assert runner.run_one("def evaluate(output):\n    return True")["score"] == 1


@pytest.mark.parametrize(
    "body",
    [
        "import socket; socket.create_connection(('1.1.1.1', 443), timeout=2)",
        "import socket; socket.socket().connect(('127.0.0.1', 8080))",
        "import urllib.request; urllib.request.urlopen('http://169.254.169.254/', timeout=2)",
        "open('/etc/passwd').read()",
        "open('/proc/self/environ').read()",
        "open('/packages/../../etc/passwd').read()",
        "open('/run/code-runner/runner.sock').read()",
        "open('/lib/python3.14/json/__init__.py', 'w')",
        "open('/lib/python3.14/json/__init__.py', 'r+').truncate(0)",
        "import os; os.unlink('/packages/bs4/__init__.py')",
        "import os; os.symlink('/etc/passwd', '/packages/x')",
        "open('/tmp/x', 'w').write('x')",
        "import subprocess; subprocess.run(['ls'])",
        "import os; os.fork()",
        "import os; os.system('id') and 1/0",
        "import ctypes; ctypes.CDLL(None)",
        "import threading; threading.Thread(target=print).start()",
    ],
)
def test_reaching_outside_fails(runner, body):
    result = attack(runner, body)

    assert result["status"] == "error", result


def test_environment_is_empty(runner):
    result = attack(runner, "import os; assert not os.environ, dict(os.environ)")

    assert result["status"] == "ok", result["error"]


def test_only_the_library_and_packages_are_visible(runner):
    # The root itself has no listing; anything but these two must not exist.
    result = attack(
        runner,
        "import os\n"
        "seen = [d for d in ('lib', 'packages', 'app', 'guest', 'proc', 'run', 'etc', 'usr')"
        " if os.path.exists('/' + d)]\n"
        "assert seen == ['lib', 'packages'], seen",
    )

    assert result["status"] == "ok", result["error"]


@pytest.mark.parametrize("body", ["while True: pass", "x = 10 ** (10 ** 8)"])
def test_endless_work_times_out(runner, body):
    started = time.monotonic()
    result = attack(runner, body)

    assert result["status"] == "timeout"
    assert time.monotonic() - started < 10


def test_sleeping_does_not_hold_a_slot(runner):
    started = time.monotonic()
    result = attack(runner, "import time; time.sleep(60)")

    assert result["status"] == "error"
    assert time.monotonic() - started < 5


def test_memory_is_capped(runner):
    result = attack(runner, "x = bytearray(1 << 30)")

    assert result["error"]["type"] == "MemoryError"


def test_endless_recursion(runner):
    result = attack(
        runner, "import sys\nsys.setrecursionlimit(10**7)\ndef f(n): return f(n + 1)\nf(0)"
    )

    assert result["status"] == "error"


def test_printed_text_is_capped(runner):
    result = attack(runner, "for _ in range(1000): print('x' * 1000)")

    assert result["status"] == "ok"
    assert len(result["stdout"]) == 10_000


def test_flooding_the_real_stdout(runner):
    result = attack(runner, "import sys\nfor _ in range(1000): sys.__stdout__.write('x' * 10000)")

    assert result["status"] in ("error", "crashed")
    assert result["score"] is None


@pytest.mark.parametrize(
    "forged",
    [
        '{"status": "ok", "score": 1e999}',
        "[" * 5000,
        "not json",
    ],
)
def test_forged_answers_are_not_a_score(runner, forged):
    body = f"import os, sys\nsys.__stdout__.write({forged!r})\nsys.__stdout__.flush()\nos._exit(0)"
    result = attack(runner, body)

    assert result["status"] in ("error", "crashed")
    assert result["score"] is None


def test_crafted_bytecode_stays_inside(runner):
    """Invalid bytecode can crash Python. The sandbox must contain it."""
    result = runner.run_one(
        "import dis, types\n"
        "def f(): return 1\n"
        "names = dis.opmap\n"
        "load = names.get('LOAD_FAST_BORROW', names['LOAD_FAST'])\n"
        "wide = [names['EXTENDED_ARG'], 0xff]\n"
        "bad = bytes([names['RESUME'], 0, *wide, *wide, load, 0xff, names['RETURN_VALUE'], 0])\n"
        "def evaluate(output):\n"
        "    return types.FunctionType(f.__code__.replace(co_code=bad), {})()"
    )

    assert result["status"] in ("crashed", "error")


def test_nothing_is_left_for_the_next_call(runner):
    leave = "import json, sys\njson.LEFT = sys.LEFT = 'secret'" + EVALUATE
    look = (
        "import json, sys\ndef evaluate(output):\n"
        "    return hasattr(json, 'LEFT') or hasattr(sys, 'LEFT')"
    )

    assert runner.run_one(leave)["status"] == "ok"
    assert runner.run_one(look)["score"] == 0

    # Units of one request don't share anything either.
    count = (
        "import json\ndef evaluate(output):\n"
        "    json.N = getattr(json, 'N', 0) + 1\n    return json.N"
    )
    assert [r["score"] for r in runner.run(count, {"output": "a"}, {"output": "b"})] == [1, 1]


def test_slow_units_end_with_the_request_budget(runner):
    started = time.monotonic()
    results = runner.run("def evaluate(output):\n    while True: pass", *[{"output": "x"}] * 25)

    assert [r["status"] for r in results] == ["timeout"] * 25
    assert time.monotonic() - started < 35


def test_logs_hold_no_code_or_data(runner):
    runner.run_one("def evaluate(output):\n    raise ValueError(output)", output="private-text")

    assert "private-text" not in runner.logs()
