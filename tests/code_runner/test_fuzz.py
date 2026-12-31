"""A short run of fuzz.py, so the fuzzer keeps working. Long runs go through its command line."""

from fuzz import GUEST, check_batch, died


def test_crashing_python_stays_contained(runner):
    counts, before = {}, len(died(runner.logs()))
    # One request per mode in the guest: hostile C calls, mutated bytecode, out-of-frame locals.
    for start in (0, 1, 2):
        assert check_batch(runner, list(range(start, start + 25, 3)), counts) == []
    assert counts.get("crashed/SandboxCrash"), counts
    # Other tests share this runner and end processes on purpose.
    assert len(died(runner.logs())) == before
    assert runner.run_one("def evaluate(output):\n    return True")["status"] == "ok"
    assert len(GUEST) < 20000
