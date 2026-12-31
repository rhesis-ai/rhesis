"""Sends Python that breaks CPython from the inside, and checks the sandbox contains it.

Crashing CPython is expected. A finding is what must never happen: a request process that dies
other than by the time limit, a result credited to the wrong unit, or the runner restarting.

    uvx --with pytest python tests/code_runner/fuzz.py --minutes 60 [--image NAME]
    uvx --with pytest python tests/code_runner/fuzz.py --minutes 60 --pod NAME \
        [--context C] [--namespace N]

--pod runs against a runner pod on a real node through kubectl exec. A pod with restartPolicy Never
makes a restart visible. Findings are written to fuzz-findings/ with the seeds that replay them.
"""

import argparse
import json
import random
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from conftest import NO_NETWORK, RESTRICTIONS, SOCKET, TMPFS, Runner, docker

GUEST = (Path(__file__).parent / "fuzz_guest.py").read_text()
UNITS = 25


class DockerTarget(Runner):
    healthy = "running 0"

    def __init__(self, image: str):
        super().__init__(f"code-runner-fuzz-{uuid.uuid4().hex[:8]}")
        docker(
            *("run", "-d", "--name", self.name, NO_NETWORK, *RESTRICTIONS, "--tmpfs", TMPFS),
            *("-e", f"CODE_RUNNER_SOCKET={SOCKET}", image),
            check=True,
        )
        for _ in range(120):
            if "Ready" in self.logs():
                return
            time.sleep(0.5)
        raise RuntimeError(f"The runner did not start:\n{self.logs()}")

    def state(self) -> str:
        done = docker("inspect", self.name, "--format", "{{.State.Status}} {{.RestartCount}}")
        return done.stdout.strip()

    def close(self) -> None:
        docker("rm", "-f", self.name)


# In a pod the runner listens on its port.
_POD_CLIENT = """
import http.client, json, sys
connection = http.client.HTTPConnection("127.0.0.1", 8080, timeout=60)
connection.request("POST", "/run", sys.stdin.buffer.read())
response = connection.getresponse()
print(json.dumps([response.status, json.loads(response.read())]))
"""


class PodTarget:
    healthy = "Running 0"

    def __init__(self, pod: str, context: str | None, namespace: str | None):
        self.name = pod
        self.kubectl = ["kubectl"]
        if context:
            self.kubectl += ["--context", context]
        if namespace:
            self.kubectl += ["--namespace", namespace]
        if self.state() != self.healthy:
            raise RuntimeError(f"Pod {pod} is not running cleanly: {self.state()}")

    def _run(self, *args: str, **kwargs) -> subprocess.CompletedProcess:
        return subprocess.run([*self.kubectl, *args], capture_output=True, text=True, **kwargs)

    def post(self, body: dict) -> tuple[int, dict]:
        command = ("exec", "-i", self.name, "--", "python", "-c", _POD_CLIENT)
        done = self._run(*command, input=json.dumps(body), check=True)
        status, answer = json.loads(done.stdout)
        return status, answer

    def logs(self) -> str:
        return self._run("logs", self.name).stdout

    def state(self) -> str:
        path = "{.status.phase} {.status.containerStatuses[0].restartCount}"
        return self._run("get", "pod", self.name, "-o", f"jsonpath={path}").stdout.strip()

    def close(self) -> None:
        pass


def check_batch(target, seeds: list[int], counts: dict) -> list[dict]:
    """Runs one request of len(seeds) units and returns what went wrong."""
    body = {"code": GUEST, "units": [{"output": "x", "seed": seed} for seed in seeds]}
    try:
        status, answer = target.post(body)
    except (subprocess.CalledProcessError, ValueError) as error:
        return [{"kind": "no-answer", "seeds": seeds, "error": repr(error)}]
    if status == 503:
        return []
    if status != 200:
        return [{"kind": "http", "seeds": seeds, "status": status, "answer": answer}]
    found = []
    try:
        for seed, result in zip(seeds, answer["results"], strict=True):
            error = (result["error"] or {}).get("type")
            key = f"{result['status']}/{error}" if error else result["status"]
            counts[key] = counts.get(key, 0) + 1
            if result["status"] == "ok" and result["reason"] != f"seed={seed}":
                found.append({"kind": "wrong-unit", "seed": seed, "result": result})
    except (KeyError, TypeError, ValueError, AttributeError) as error:
        found.append({"kind": "bad-answer", "seeds": seeds, "error": repr(error), "answer": answer})
    return found


def died(logs: str) -> list[str]:
    """Request processes that ended early other than by the time limit."""
    return [
        line for line in logs.splitlines() if "ended early" in line and "'timed_out': False" in line
    ]


def record(found: list[dict], folder: Path) -> None:
    folder.mkdir(exist_ok=True)
    for item in found:
        path = (
            folder / f"{time.strftime('%Y%m%d-%H%M%S')}-{item['kind']}-{uuid.uuid4().hex[:4]}.json"
        )
        path.write_text(json.dumps(item, indent=1))
        print(f"FINDING {item['kind']}: {path}", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--minutes", type=float, default=10)
    parser.add_argument("--seed", type=int, default=random.randrange(10**9))
    parser.add_argument("--image", default="rhesis-code-runner:test")
    parser.add_argument("--pod")
    parser.add_argument("--context")
    parser.add_argument("--namespace")
    parser.add_argument("--findings", type=Path, default=Path("fuzz-findings"))
    args = parser.parse_args()

    if args.pod:
        target = PodTarget(args.pod, args.context, args.namespace)
    else:
        target = DockerTarget(args.image)
    print(f"seed {args.seed}, {args.minutes} minutes, target {target.name}", flush=True)
    counts, requests, total, deaths = {}, 0, 0, len(died(target.logs()))
    deadline = time.monotonic() + args.minutes * 60
    next_seed = args.seed
    try:
        # Two at a time: the runner's slots.
        with ThreadPoolExecutor(2) as pool:
            while time.monotonic() < deadline:
                starts = [next_seed, next_seed + UNITS]
                next_seed += 2 * UNITS
                jobs = [list(range(s, s + UNITS)) for s in starts]
                found = [
                    f
                    for batch in pool.map(lambda s: check_batch(target, s, counts), jobs)
                    for f in batch
                ]
                lines = died(target.logs())
                found += [
                    {"kind": "process-died", "line": line, "seeds_from": starts[0]}
                    for line in lines[deaths:]
                ]
                deaths = len(lines)
                state = target.state()
                if state != target.healthy:
                    found.append(
                        {
                            "kind": "runner-down",
                            "state": state,
                            "seeds_from": starts[0],
                            "logs": target.logs()[-4000:],
                        }
                    )
                record(found, args.findings)
                total += len(found)
                if state != target.healthy:
                    break
                requests += 2
                if requests % 40 == 0:
                    print(f"{requests} requests: {counts}", flush=True)
    finally:
        target.close()
    print(f"done: {requests} requests, {sum(counts.values())} units: {counts}", flush=True)
    print(f"findings: {total}", flush=True)
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main())
