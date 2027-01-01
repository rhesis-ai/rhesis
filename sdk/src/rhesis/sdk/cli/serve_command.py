"""`rhesis serve <module:function>`: start the agent so Rhesis can run it, and keep it current.

It connects the checkout first when its env file has no key, then starts a small supervisor in
the background. The supervisor runs the agent with the project's own Python and the env file
loaded, restarts it when a source file changes, and writes both their output to
`.rhesis/serve.log`. The command returns once the function is registered. Web apps that start
the connector from their own startup (`client.start_connector()`) don't need it.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, Iterator

from dotenv import dotenv_values

from rhesis.environments import checkout_environment, is_checkout_environment
from rhesis.sdk.cli.common import Api, CliError, output
from rhesis.sdk.cli.connect_commands import FALLBACK_ENV_FILE, cmd_connect
from rhesis.sdk.repo_settings import (
    ENV_API_KEY,
    ENV_BASE_URL,
    ENV_PROJECT_ID,
    SETTINGS_DIR,
    ensure_checkout_id,
    ensure_git_excluded,
    resolve,
)

CHECKED = (ENV_API_KEY, ENV_BASE_URL, ENV_PROJECT_ID)
LOG_FILE = "serve.log"
PID_FILE = "serve.pid"
TARGET_FILE = "serve.target"  # the module:function being served
RUN_FILE = "serve.run"  # the pid of the `rhesis run` that started the agent and stops it
EXIT_FILE = "serve.exit"  # the agent's exit code, while it is down
SEEN_FILE = "serve.seen"  # the source files the agent was last started on
EXITED = "The agent exited with"
LOG_TAIL_LINES = 15
WATCHED = (".py", ".md", ".txt", ".yaml", ".yml", ".json", ".toml", ".j2", ".jinja")
SKIPPED_DIRS = {".git", ".venv", "venv", "node_modules", SETTINGS_DIR, "__pycache__", ".mypy_cache"}
POLL_SECONDS = 1.0
STOP_SECONDS = 5.0
READY_SECONDS = 90
RECONNECT_SECONDS = 15  # how long a running agent gets to come back after a lost connection
# Runs inside the agent's own environment: imports the module (its @endpoint functions
# register with a client, made from the environment unless the module made one), then holds
# the connection open.
RUNNER = """
import importlib, sys
module, _, function = sys.argv[1].partition(":")
importlib.import_module(module)
from rhesis.sdk.decorators import get_default_client
client = get_default_client()
if client is None:
    sys.exit("The module registered nothing: put @endpoint from rhesis.sdk on the function.")
# An older SDK in the agent's environment can't tell, and a disabled client says None.
registered = getattr(client, "endpoint_names", lambda: None)()
if function and registered is not None and function not in registered:
    names = ", ".join(registered) or "none"
    sys.exit(f"{module} has no @endpoint function named {function}. Registered: {names}.")
unknown = getattr(client, "unknown_arguments", lambda name: None)(function)
if unknown:
    names = ", ".join(unknown)
    sys.exit(
        f"The request_mapping of {function} names arguments it doesn't take: {names}. The keys are "
        "the function's own arguments; the values are {{ input }} and {{ session_id }}."
    )
client.connect()
"""
# Not `-m`: this module is imported by the package already, and Python warns about that.
SUPERVISOR = """
import sys
from pathlib import Path
from rhesis.sdk.cli.serve_command import supervise
supervise(Path.cwd(), sys.argv[1], Path(sys.argv[2]))
"""


def launcher(root: Path) -> list[str]:
    """How to start Python with the agent's own dependencies."""
    if (root / "uv.lock").exists() or (root / "pyproject.toml").exists():
        return ["uv", "run", "--quiet", "python"]
    venv = root / ".venv" / "bin" / "python"
    return [str(venv)] if venv.exists() else [sys.executable]


def source_files(root: Path) -> Iterator[Path]:
    for folder, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in files:
            if name.endswith(WATCHED):
                yield Path(folder) / name


def snapshot(root: Path) -> dict[str, float]:
    """Each source file's change time by its path in *root*, so an edit, a new file or a
    removed one shows."""
    seen = {}
    for path in source_files(root):
        try:
            seen[str(path.relative_to(root))] = path.stat().st_mtime
        except OSError:
            continue
    return seen


def _digest(files: dict[str, float]) -> str:
    return hashlib.sha256(json.dumps(files, sort_keys=True).encode()).hexdigest()


def env_file_for(root: Path, requested: str) -> Path | None:
    """The env file holding the agent's key: the one asked for, else `.env.rhesis`."""
    for path in (root / requested, root / FALLBACK_ENV_FILE):
        if path.is_file() and dotenv_values(path).get(ENV_API_KEY):
            return path
    return None


def agent_environment(root: Path, env_file: Path) -> dict[str, str]:
    values = {k: v for k, v in dotenv_values(env_file).items() if v is not None}
    if not values.get(ENV_API_KEY):
        # The key is the environment's, checked with this address and project: a file can't
        # send it elsewhere.
        values = {k: v for k, v in values.items() if k not in CHECKED}
    own = checkout_environment(ensure_checkout_id(root))
    named = values.setdefault("RHESIS_ENVIRONMENT", own)
    if named != own and is_checkout_environment(named):
        # An env file copied from another checkout: the agent would answer that one's runs.
        values = {k: v.replace(named, own) for k, v in values.items()}
    return {**os.environ, **values, "PYTHONUNBUFFERED": "1"}


class Supervisor:
    """Keeps one agent process running on the current code."""

    def __init__(
        self,
        spawn: Callable[[dict[str, float]], subprocess.Popen],
        changes: Callable[[], dict[str, float]],
        say: Callable[[str], None],
        exited: Callable[[int], None] = lambda code: None,
    ):
        self.spawn, self.changes, self.say, self.exited = spawn, changes, say, exited
        self.seen = changes()
        self.child = spawn(self.seen)
        self.exit_told = False

    def tick(self) -> None:
        now = self.changes()
        if now != self.seen:
            self.seen = now
            self.say("Code changed: restarting the agent.")
            self.stop_child()
            self.child = self.spawn(now)
            self.exit_told = False
        elif self.child.poll() is not None and not self.exit_told:
            self.say(f"{EXITED} {self.child.returncode}; waiting for a change.")
            self.exited(self.child.returncode)
            self.exit_told = True

    def stop_child(self) -> None:
        if self.child.poll() is not None:
            return
        self.child.terminate()
        try:
            self.child.wait(timeout=STOP_SECONDS)
        except subprocess.TimeoutExpired:
            self.child.kill()


def supervise(root: Path, target: str, env_file: Path) -> None:
    """The background process: run the agent, restart it on a change, until stopped."""

    exit_file = root / SETTINGS_DIR / EXIT_FILE

    def spawn(files: dict[str, float]) -> subprocess.Popen:
        exit_file.unlink(missing_ok=True)
        command = [*launcher(root), "-c", RUNNER, target]
        child = subprocess.Popen(command, cwd=root, env=agent_environment(root, env_file))
        (root / SETTINGS_DIR / SEEN_FILE).write_text(_digest(files))
        return child

    def exited(code: int) -> None:
        exit_file.write_text(str(code))

    supervisor = Supervisor(spawn, lambda: snapshot(root), lambda m: print(m, flush=True), exited)
    stopping = []
    signal.signal(signal.SIGTERM, lambda *_: stopping.append(True))
    while not stopping:
        time.sleep(POLL_SECONDS)
        # `--stop` ends the agent too, which is no crash to report.
        if not stopping:
            supervisor.tick()
    supervisor.stop_child()


def _state_dir(root: Path) -> Path:
    folder = root / SETTINGS_DIR
    folder.mkdir(exist_ok=True)
    for name in (LOG_FILE, PID_FILE, TARGET_FILE, RUN_FILE, EXIT_FILE, SEEN_FILE):
        ensure_git_excluded(root, folder / name)
    return folder


def _pid_in(root: Path, name: str) -> int | None:
    try:
        return int((root / SETTINGS_DIR / name).read_text().strip())
    except (OSError, ValueError):
        return None


def stop(root: Path) -> bool:
    """Stop this checkout's supervisor and its agent. False when none was running."""
    pid = _pid_in(root, PID_FILE)
    if pid is None:
        return False
    for name in (PID_FILE, RUN_FILE):
        (root / SETTINGS_DIR / name).unlink(missing_ok=True)
    try:
        os.killpg(pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        return False
    if not _gone_within(pid, STOP_SECONDS + 2 * POLL_SECONDS):
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(pid, signal.SIGKILL)
        _gone_within(pid, STOP_SECONDS)
    return True


def _gone_within(pid: int, seconds: float) -> bool:
    """Wait until the supervisor and its agent have ended, so the next one never meets the old
    agent, still connected."""
    deadline = time.monotonic() + seconds
    while True:
        with contextlib.suppress(ChildProcessError):
            os.waitpid(pid, os.WNOHANG)  # `rhesis run` started it itself
        try:
            os.killpg(pid, 0)
        except (ProcessLookupError, PermissionError):
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


def _connect_if_needed(root: Path, requested: str) -> tuple[Path, dict[str, str]]:
    """The agent's env file, and what the agent needs besides it."""
    found = env_file_for(root, requested)
    if found is not None:
        return found, {}
    if os.environ.get(ENV_API_KEY):
        api = Api()
        if _key_is_the_projects(api):
            # As in a CI job: no new key for every run, and none left in a file.
            checked = (os.environ[ENV_API_KEY], api.settings.api_url, api.settings.project_id)
            return root / requested, dict(zip(CHECKED, checked, strict=True))
    with contextlib.redirect_stdout(sys.stderr):  # so `--json` stays JSON
        cmd_connect(
            argparse.Namespace(env_file=str(root / requested), code=None, otlp=False, json=False)
        )
    found = env_file_for(root, requested)
    if found is None:
        raise CliError("rhesis connect wrote no key.", "Run `rhesis connect` and read its error.")
    return found, {}


def _key_is_the_projects(api: Api) -> bool:
    """Whether an agent can connect with the key in the environment. An older key belongs to no
    project, and one of another project would serve that one."""
    try:
        project = api.request("GET", "/tokens/current").get("project_id")
    except CliError:
        return False
    return project is not None and project == api.settings.project_id


def _registered(api: Api, function: str | None) -> bool:
    query = f"?function={function}" if function else ""
    result = api.request("GET", f"/connector/check{query}")
    served = {f["name"] for f in result.get("functions", []) if f.get("connected")}
    return function in served if function else result.get("state") == "connected"


def _log_tail(log: Path, start: int) -> str:
    """The last lines this run wrote to the log: the agent's traceback when it crashed."""
    try:
        with open(log, "rb") as f:
            f.seek(start)
            lines = f.read().decode(errors="replace").splitlines()
    except OSError:
        return ""
    # The supervisor's own line would say it waits for a change; the fix says rerun.
    lines = [line for line in lines if not line.startswith(EXITED)]
    return "\n".join(lines[-LOG_TAIL_LINES:])


def _agent_crashed(
    exit_file: Path,
    log: Path,
    log_start: int = 0,
    then: str = "then run the command again",
) -> CliError | None:
    try:
        code = exit_file.read_text().strip()
    except OSError:
        return None
    tail, shown = _log_tail(log, log_start), os.path.relpath(log)
    return CliError(
        f"The agent exited with {code}." + (f" Last lines of {shown}:\n{tail}" if tail else ""),
        f"Fix the error (full log: {shown}), {then}.",
    )


def _wait_until_registered(
    api: Api, function: str | None, process: subprocess.Popen, log: Path, log_start: int = 0
) -> None:
    exit_file = log.parent / EXIT_FILE
    deadline = time.monotonic() + READY_SECONDS
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise CliError("The agent stopped while starting.", f"Read {log} for its error.")
        crashed = _agent_crashed(exit_file, log, log_start)
        if crashed:
            raise crashed
        if _registered(api, function):
            return
        time.sleep(POLL_SECONDS)
    raise CliError(
        f"The agent did not register within {READY_SECONDS} s.",
        f"Read {log}; the function named in module:function needs @endpoint from rhesis.sdk.",
    )


def _is_running(root: Path) -> bool:
    pid = _pid_in(root, PID_FILE)
    if pid is None:
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _on_current_code(root: Path) -> bool:
    """Whether the agent was started on the files as they are now. True without a record: a
    supervisor of an older SDK keeps none."""
    try:
        seen = (root / SETTINGS_DIR / SEEN_FILE).read_text()
    except OSError:
        return True
    return seen == _digest(snapshot(root))


def crashed_during_a_run(root: Path) -> CliError | None:
    """Why the agent `rhesis run` started is gone. Nothing restarts it, so the run can't finish."""
    folder = root / SETTINGS_DIR
    return _agent_crashed(folder / EXIT_FILE, folder / LOG_FILE)


RECONNECTING = "Waiting for the agent to connect."


def wait_until_connected(
    api: Api, root: Path, function: str | None, say: Callable[[str], None]
) -> CliError | None:
    """For `rhesis check`: when `rhesis serve` runs here but isn't connected, such as after
    Rhesis restarted, wait a little. Returns what is wrong when it doesn't come back."""
    if not _is_running(root) or _answers(api, function):
        return None
    folder = root / SETTINGS_DIR
    say(RECONNECTING)
    deadline = time.monotonic() + RECONNECT_SECONDS
    while time.monotonic() < deadline:
        crashed = _agent_crashed(
            folder / EXIT_FILE, folder / LOG_FILE, then="and `rhesis serve` restarts the agent"
        )
        if crashed:
            return crashed
        if _answers(api, function):
            return None
        time.sleep(POLL_SECONDS)
    return CliError(
        "`rhesis serve` is running, but its agent is not connected yet.",
        f"Run `rhesis check` again in a moment. If it stays like this, read "
        f"{os.path.relpath(folder / LOG_FILE)}.",
    )


def wait_for_restart(
    api: Api, root: Path, function: str | None, say: Callable[[str], None]
) -> None:
    """After an edit, `rhesis serve` takes a moment to restart the agent, and a run started
    before that finds nobody to answer. Does nothing for an agent started another way."""
    if not _is_running(root):
        return
    folder = root / SETTINGS_DIR
    seen_file = folder / SEEN_FILE
    deadline = time.monotonic() + READY_SECONDS
    told = False
    while time.monotonic() < deadline:
        current = _on_current_code(root)
        if current:
            again = "then run again: `rhesis serve` restarts the agent"
            if crashed := _agent_crashed(folder / EXIT_FILE, folder / LOG_FILE, then=again):
                raise crashed
            if _answers(api, function):
                return
            started = seen_file.stat().st_mtime if seen_file.exists() else 0.0
            waited = time.monotonic() - (deadline - READY_SECONDS)
            if time.time() - started > READY_SECONDS and waited > RECONNECT_SECONDS:
                return
        if not told:
            say(
                RECONNECTING if current else "Waiting for the agent to restart on the current code."
            )
            told = True
        time.sleep(POLL_SECONDS)


def _answers(api: Api, function: str | None) -> bool:
    """Whether the function is connected; without one, whether any is, since a function that
    was renamed never connects again."""
    if function:
        return _registered(api, function)
    result = api.request("GET", "/connector/check")
    return any(f.get("connected") for f in result.get("functions", []))


def start_supervisor(
    root: Path, target: str, env_file: Path, log: Path, checked: dict[str, str]
) -> subprocess.Popen:
    """The supervisor in its own process group, so `--stop` ends it and its agent together."""
    # -P: a module of the agent, such as its own secrets.py, never replaces a standard one.
    command = [sys.executable, "-P", "-c", SUPERVISOR, target, str(env_file)]
    with open(log, "a") as sink:
        return subprocess.Popen(
            command,
            cwd=root,
            env={**os.environ, **checked},
            stdout=sink,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )


def as_module(target: str) -> str:
    """``agents/bot.py:ask`` means ``agents.bot:ask``."""
    path, colon, function = target.partition(":")
    if path.endswith(".py"):
        path = path.removesuffix(".py").removeprefix("./").replace("/", ".")
    return f"{path}{colon}{function}"


def cmd_serve(args: argparse.Namespace) -> None:
    root = Path(resolve().repo_root)
    if args.stop:
        stopped = stop(root)
        output(args, {"stopped": stopped}, "Stopped." if stopped else "Nothing was running.")
        return
    if not args.target:
        raise CliError("Name the agent's module.", "Run `rhesis serve package.module:function`.")
    args.target = as_module(args.target)
    process, log, function = start_agent(root, args.target, args.env_file)
    shown = os.path.relpath(log)
    output(
        args,
        {"pid": process.pid, "log": shown, "function": function},
        f"Serving {function or args.target}; it restarts when the code changes. Log: {shown}",
        "Stop it with `rhesis serve --stop`.",
    )


def start_agent(
    root: Path, target: str, requested_env_file: str, run_pid: int | None = None
) -> tuple[subprocess.Popen, Path, str | None]:
    """Start the agent in the background and return once its function is registered. *run_pid*
    is the `rhesis run` it belongs to."""
    env_file, checked = _connect_if_needed(root, requested_env_file)
    stop(root)
    folder = _state_dir(root)
    log = folder / LOG_FILE
    for name in (EXIT_FILE, SEEN_FILE, RUN_FILE):
        (folder / name).unlink(missing_ok=True)
    (folder / TARGET_FILE).write_text(target)
    if run_pid is not None:
        (folder / RUN_FILE).write_text(str(run_pid))
    log_start = log.stat().st_size if log.exists() else 0
    process = start_supervisor(root, target, env_file, log, checked)
    (folder / PID_FILE).write_text(str(process.pid))
    function = target.partition(":")[2] or None
    _wait_until_registered(Api(), function, process, log, log_start)
    return process, log, function


def _served_already(root: Path, target: str | None, say: Callable[[str], None]) -> bool:
    """Whether a run uses the agent that `rhesis serve` runs here, or none is running."""
    if not _is_running(root):
        return False
    owner = _pid_in(root, RUN_FILE)
    if owner is not None:
        if _alive(owner):
            raise CliError(
                "Another `rhesis run` is using the agent of this checkout.",
                "Wait until it has ended, then run again.",
            )
        return target is None  # a run that was killed left it behind
    try:
        served = (root / SETTINGS_DIR / TARGET_FILE).read_text()
    except OSError:
        served = None
    if target is not None and served != target:
        raise CliError(
            f"`rhesis serve` is running {served or 'an agent'} here, not {target}.",
            "Stop it with `rhesis serve --stop`, then run again.",
        )
    say("Using the agent that `rhesis serve` runs.")
    return True


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


@contextlib.contextmanager
def agent_for_a_run(
    target: str | None, env_file: str, say: Callable[[str], None]
) -> Iterator[bool]:
    """The agent while a run needs it. Starts and stops *target*, unless `rhesis serve` already
    runs it here. Yields whether it started one."""
    root = Path(resolve().repo_root)
    if _served_already(root, target, say) or target is None:
        yield False
        return
    # Ending this command, or closing its terminal, must not leave the agent running.
    # `nohup` ignores the closing on purpose.
    before = {end: signal.getsignal(end) for end in (signal.SIGTERM, signal.SIGHUP)}
    for end, handler in before.items():
        if handler != signal.SIG_IGN:
            signal.signal(end, lambda number, _: sys.exit(128 + number))
    try:
        say(f"Starting {target}. Log: {os.path.relpath(root / SETTINGS_DIR / LOG_FILE)}")
        start_agent(root, target, env_file, run_pid=os.getpid())
        yield True
    finally:
        # Not when `rhesis serve` has started its own in the meantime.
        if _pid_in(root, RUN_FILE) == os.getpid():
            stop(root)
        for end, handler in before.items():
            signal.signal(end, handler)


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("serve", help="start your agent for Rhesis and restart it on changes")
    p.add_argument("target", nargs="?", help="the agent's module, as package.module:function")
    p.add_argument("--env-file", default=".env", help="env file with the key (default .env)")
    p.add_argument("--stop", action="store_true", help="stop the agent this checkout serves")
    p.add_argument("--json", action="store_true", help="print the answer as JSON")
    p.set_defaults(func=cmd_serve)
