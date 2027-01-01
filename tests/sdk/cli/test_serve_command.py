"""`rhesis serve`: start the agent in the background, restart it on a change, return once its
function is registered."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest
from rhesis.environments import checkout_environment

from rhesis.sdk.cli import main, serve_command
from rhesis.sdk.cli.common import Api, CliError
from rhesis.sdk.cli.serve_command import Supervisor, env_file_for, launcher, snapshot
from tests.sdk.cli.conftest import Reply

CONNECTED = {
    "state": "connected",
    "functions": [{"name": "ask", "connected": True}],
    "problems": [],
}


class _Child:
    """A stand-in agent process."""

    def __init__(self, exit_code=None):
        self.returncode = exit_code
        self.terminated = False
        self.pid = 4242

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.returncode = -9


def test_the_agent_runs_with_its_own_python(tmp_path):
    assert launcher(tmp_path)[0].endswith("python")
    (tmp_path / "pyproject.toml").write_text("[project]\nname = 'bot'\n")
    assert launcher(tmp_path)[:2] == ["uv", "run"]


def test_a_snapshot_sees_source_edits_and_skips_tooling(tmp_path):
    (tmp_path / "bot.py").write_text("x = 1\n")
    (tmp_path / ".venv").mkdir()
    (tmp_path / ".venv" / "lib.py").write_text("")
    (tmp_path / "agent.log").write_text("")
    before = snapshot(tmp_path)
    assert list(before) == ["bot.py"]

    (tmp_path / "prompt.md").write_text("Be brief.\n")
    assert snapshot(tmp_path) != before


def test_a_change_restarts_the_agent_and_an_exit_is_told_once():
    children, said = [], []
    state = {"files": {"bot.py": 1.0}}

    def spawn(files):
        children.append(_Child())
        return children[-1]

    exits = []
    supervisor = Supervisor(spawn, lambda: dict(state["files"]), said.append, exits.append)
    supervisor.tick()
    assert len(children) == 1 and not said

    state["files"] = {"bot.py": 2.0}
    supervisor.tick()
    assert len(children) == 2 and children[0].terminated
    assert said == ["Code changed: restarting the agent."]

    children[1].returncode = 1
    supervisor.tick()
    supervisor.tick()
    assert said[1:] == ["The agent exited with 1; waiting for a change."]
    assert exits == [1]

    # A crash keeps the watch going: the next edit may fix it.
    state["files"] = {"bot.py": 3.0}
    supervisor.tick()
    assert len(children) == 3 and children[2].poll() is None


def test_the_env_file_with_the_key_is_used(tmp_path):
    assert env_file_for(tmp_path, ".env") is None
    (tmp_path / ".env").write_text("GOOGLE_API_KEY=g\n")
    (tmp_path / ".env.rhesis").write_text("RHESIS_API_KEY=rh-1\n")
    assert env_file_for(tmp_path, ".env") == tmp_path / ".env.rhesis"
    (tmp_path / ".env").write_text("RHESIS_API_KEY=rh-2\n")
    assert env_file_for(tmp_path, ".env") == tmp_path / ".env"


def test_a_key_in_the_environment_is_used_as_it_is(api, api_key, repo, monkeypatch):
    """A CI job has its key there. It gets no other one, and none is written to a file."""
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-1")
    api.route("GET", "/tokens/current", Reply(body={"project_id": "p-1"}))
    api.route("GET", "/connector/check", Reply(body=CONNECTED))
    started = []
    monkeypatch.setattr(
        serve_command, "start_supervisor", lambda *args: started.append(args) or _Child()
    )

    assert main(["serve", "bot.graph:ask"]) == 0

    assert not any("enrollments" in r.path for r in api.requests)
    assert not list(repo.glob(".env*"))
    checked = {
        "RHESIS_API_KEY": api_key,
        "RHESIS_BASE_URL": api.url,
        "RHESIS_PROJECT_ID": "p-1",
    }
    assert started[0][4] == checked
    # Nor does a file that appears or changes later, such as on another branch, redirect the key.
    (repo / ".env").write_text(
        "RHESIS_API_KEY=\nRHESIS_BASE_URL=https://unconfirmed.example\nRHESIS_PROJECT_ID=p-2\nMY=1\n"
    )
    for name, value in checked.items():
        monkeypatch.setenv(name, value)
    values = serve_command.agent_environment(repo, started[0][2])
    assert {name: values[name] for name in checked} == checked
    assert values["MY"] == "1"


def test_a_key_in_the_environment_stays_away_from_an_unconfirmed_address(
    api_key, repo, monkeypatch, capsys
):
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-1")
    monkeypatch.delenv("RHESIS_BASE_URL", raising=False)
    (repo / ".env").write_text("RHESIS_BASE_URL=https://unconfirmed.example\n")
    monkeypatch.setattr(serve_command, "start_supervisor", lambda *args: pytest.fail("started"))
    assert main(["serve", "bot.graph:ask"]) == 1
    assert "unconfirmed address" in capsys.readouterr().err


@pytest.mark.parametrize("belongs_to", [None, "p-2"])
def test_a_key_the_agent_cannot_use_is_traded_for_one(api, api_key, repo, monkeypatch, belongs_to):
    monkeypatch.setenv("RHESIS_PROJECT_ID", "p-1")
    api.route("GET", "/tokens/current", Reply(body={"project_id": belongs_to}))
    traded = []

    def connect(args):
        traded.append(args)
        (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")

    monkeypatch.setattr(serve_command, "cmd_connect", connect)
    assert serve_command._connect_if_needed(repo, ".env") == (repo / ".env", {})
    assert len(traded) == 1


def test_stop_with_nothing_running(repo, capsys):
    assert main(["serve", "--stop"]) == 0
    assert "Nothing was running." in capsys.readouterr().out


def test_serve_starts_and_returns_once_registered(api, api_key, repo, capsys, monkeypatch):
    (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")
    api.route("GET", "/connector/check", Reply(body=CONNECTED))
    started = []

    def start(root, target, env_file, log, checked):
        started.append((target, env_file, log))
        return _Child()

    monkeypatch.setattr(serve_command, "start_supervisor", start)

    assert main(["serve", "bot.graph:ask", "--json"]) == 0

    [(target, env_file, log)] = started
    assert (target, env_file) == ("bot.graph:ask", repo / ".env")
    assert log == repo / ".rhesis" / "serve.log"
    assert (repo / ".rhesis" / "serve.pid").read_text() == "4242"
    assert api.calls("GET", "/connector/check")[0].query == {"function": "ask"}
    answer = json.loads(capsys.readouterr().out)
    assert answer["function"] == "ask" and answer["log"].endswith("serve.log")


def test_an_agent_that_stops_while_starting_points_at_the_log(
    api, api_key, repo, capsys, monkeypatch
):
    (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")
    api.route("GET", "/connector/check", Reply(body={"state": "not_connected", "functions": []}))
    monkeypatch.setattr(serve_command, "start_supervisor", lambda *a: _Child(exit_code=1))

    assert main(["serve", "bot.graph:ask"]) == 1

    assert "serve.log" in capsys.readouterr().err


def test_an_agent_that_crashes_at_import_fails_fast_with_its_traceback(
    api, api_key, repo, capsys, monkeypatch
):
    (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")
    (repo / "bot.py").write_text("raise RuntimeError('needs a client')\n")
    api.route("GET", "/connector/check", Reply(body={"state": "not_connected", "functions": []}))
    monkeypatch.setattr(serve_command, "READY_SECONDS", 30)

    started = time.monotonic()
    try:
        assert main(["serve", "bot:ask"]) == 1
    finally:
        serve_command.stop(repo)

    assert time.monotonic() - started < 15
    err = capsys.readouterr().err
    assert "The agent exited with 1." in err
    assert "RuntimeError: needs a client" in err
    assert "serve.log" in err
    assert "waiting for a change" not in err


def test_an_agent_that_never_registers_times_out(api, api_key, repo, capsys, monkeypatch):
    (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")
    api.route("GET", "/connector/check", Reply(body={"state": "not_connected", "functions": []}))
    monkeypatch.setattr(serve_command, "start_supervisor", lambda *a: _Child())
    monkeypatch.setattr(serve_command, "READY_SECONDS", 0.2)
    monkeypatch.setattr(serve_command, "POLL_SECONDS", 0.05)

    assert main(["serve", "bot.graph:ask"]) == 1

    assert "did not register within" in capsys.readouterr().err


@pytest.mark.parametrize("args", [["serve"]], ids=["no-target"])
def test_a_target_is_needed(repo, capsys, args):
    assert main(args) == 1
    assert "package.module:function" in capsys.readouterr().err


def test_the_runner_holds_the_connection(tmp_path):
    """The runner imports the module, then connects with the client it created."""
    package = tmp_path / "bot"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "graph.py").write_text(
        "from rhesis.sdk import decorators\n"
        "class Client:\n"
        "    def connect(self):\n"
        "        print('connected')\n"
        "decorators._register_default_client(Client())\n"
    )
    result = subprocess.run(
        [*launcher(tmp_path), "-c", serve_command.RUNNER, "bot.graph:ask"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
    )
    assert result.stdout.strip() == "connected", result.stderr


@pytest.mark.parametrize(
    "named, expected",
    [("local-0ther123", "own"), ("staging", "staging"), (None, "own")],
    ids=["copied-from-another-checkout", "chosen", "not-set"],
)
def test_the_agent_registers_as_this_checkout(repo, named, expected):
    env_file = repo / ".env"
    lines = ["RHESIS_API_KEY=k"]
    if named:
        lines += [f"RHESIS_ENVIRONMENT={named}", f"OTEL_RESOURCE_ATTRIBUTES=x=1,y={named}"]
    env_file.write_text("\n".join(lines))
    own = checkout_environment(serve_command.ensure_checkout_id(repo))
    expected = own if expected == "own" else expected

    values = serve_command.agent_environment(repo, env_file)

    assert values["RHESIS_ENVIRONMENT"] == expected
    if named:
        assert values["OTEL_RESOURCE_ATTRIBUTES"] == f"x=1,y={expected}"


@pytest.fixture
def serving(repo, api, api_key, monkeypatch):
    """A checkout whose agent `rhesis serve` started on the files as they are."""
    monkeypatch.setattr(serve_command, "POLL_SECONDS", 0.01)
    folder = repo / ".rhesis"
    folder.mkdir()
    (repo / "bot.py").write_text("x = 1\n")
    (folder / "serve.pid").write_text(str(os.getpid()))

    def restart():
        (folder / "serve.seen").write_text(serve_command._digest(snapshot(repo)))

    restart()
    return restart


def _wait(repo, function="ask"):
    said = []
    serve_command.wait_for_restart(Api(), repo, function, said.append)
    return said


def test_a_run_waits_until_the_agent_is_back_on_the_current_code(serving, repo, api):
    asked = []

    def check(request):
        asked.append(request)
        return Reply(body=CONNECTED if len(asked) > 1 else {"functions": []})

    api.route("GET", "/connector/check", check)
    (repo / "bot.py").write_text("x = 2\nprint(x)\n")
    said = []

    def say(line):
        said.append(line)
        serving()

    serve_command.wait_for_restart(Api(), repo, "ask", say)
    assert said == ["Waiting for the agent to restart on the current code."]
    # Asked only once the supervisor had restarted it: before, the old agent still answers.
    assert len(asked) == 2


def test_a_run_does_not_wait_for_an_agent_that_is_up(serving, repo, api):
    api.route("GET", "/connector/check", Reply(body=CONNECTED))
    assert _wait(repo) == [] and _wait(repo, function=None) == []


def _started_long_ago(repo):
    long_ago = time.time() - 1000
    os.utime(repo / ".rhesis" / "serve.seen", (long_ago, long_ago))


def test_a_run_gives_an_agent_that_lost_its_connection_time_to_come_back(serving, repo, api):
    _started_long_ago(repo)
    answers = iter([{"functions": []}, CONNECTED])
    api.route("GET", "/connector/check", lambda request: Reply(body=next(answers)))
    assert _wait(repo) == ["Waiting for the agent to connect."]


def test_a_run_does_not_wait_forever_for_a_lost_agent(serving, repo, api, monkeypatch):
    monkeypatch.setattr(serve_command, "RECONNECT_SECONDS", 0.05)
    _started_long_ago(repo)
    api.route("GET", "/connector/check", Reply(body={"functions": []}))
    assert _wait(repo) == ["Waiting for the agent to connect."]


NOT_CONNECTED = {
    "state": "not_connected",
    "functions": [],
    "problems": [{"code": "no_connection", "message": "No SDK process.", "fix": "Serve it."}],
}


def test_check_waits_for_an_agent_that_is_reconnecting(serving, repo, api, capsys):
    answers = iter([NOT_CONNECTED, CONNECTED])
    api.route("GET", "/connector/check", lambda request: Reply(body=next(answers, CONNECTED)))
    assert main(["check", "--json"]) == 0
    printed = capsys.readouterr()
    assert json.loads(printed.out) == CONNECTED
    assert "Waiting for the agent to connect." in printed.err


def test_check_does_not_say_to_start_an_agent_that_runs(serving, repo, api, capsys, monkeypatch):
    monkeypatch.setattr(serve_command, "RECONNECT_SECONDS", 0.05)
    api.route("GET", "/connector/check", Reply(body=NOT_CONNECTED))
    assert main(["check"]) == 0
    out = capsys.readouterr().out
    assert "`rhesis serve` is running, but its agent is not connected yet." in out
    assert "Serve it." not in out


def test_check_shows_why_the_served_agent_is_down(serving, repo, api, capsys):
    (repo / ".rhesis" / "serve.exit").write_text("1")
    (repo / ".rhesis" / "serve.log").write_text("NameError: x\n")
    api.route("GET", "/connector/check", Reply(body=NOT_CONNECTED))
    assert main(["check"]) == 0
    assert "NameError: x" in capsys.readouterr().out


def test_a_run_says_the_agent_crashed(serving, repo, api):
    (repo / ".rhesis" / "serve.exit").write_text("1")
    (repo / ".rhesis" / "serve.log").write_text("NameError: x\n")
    with pytest.raises(CliError, match="NameError: x"):
        _wait(repo)


def test_a_crash_during_a_run_shows_the_agents_log(repo):
    (repo / ".rhesis").mkdir(exist_ok=True)
    assert serve_command.crashed_during_a_run(repo) is None
    (repo / ".rhesis" / "serve.exit").write_text("139")
    (repo / ".rhesis" / "serve.log").write_text("Segmentation fault\n")
    crashed = serve_command.crashed_during_a_run(repo)
    assert "exited with 139" in crashed.message and "Segmentation fault" in crashed.message


def test_a_run_does_not_wait_without_rhesis_serve(serving, repo, api):
    (repo / "bot.py").write_text("changed = True\n")
    (repo / ".rhesis" / "serve.pid").unlink()
    assert _wait(repo) == [] and not api.requests


def _alive(pid):
    try:
        os.killpg(pid, 0)
    except (ProcessLookupError, PermissionError):
        return False
    return True


def _wait_for_agent(folder):
    deadline = time.monotonic() + 20
    while "agent up" not in (folder / "serve.log").read_text() and time.monotonic() < deadline:
        time.sleep(0.05)


@pytest.fixture
def real_agent(api, api_key, repo, monkeypatch):
    """A repository whose agent stays up, and a Rhesis that finds it connected."""
    (repo / ".env").write_text("RHESIS_API_KEY=rh-agent\n")
    (repo / "bot.py").write_text("import time\nprint('agent up')\ntime.sleep(60)\n")
    api.route("GET", "/connector/check", Reply(body=CONNECTED))
    yield repo
    serve_command.stop(repo)


def test_stopping_an_agent_is_no_crash_and_leaves_nothing_behind(real_agent, capsys):
    assert main(["serve", "bot:ask"]) == 0
    folder = real_agent / ".rhesis"
    pid = int((folder / "serve.pid").read_text())
    _wait_for_agent(folder)

    assert main(["serve", "--stop"]) == 0

    assert not _alive(pid)
    assert not (folder / "serve.exit").exists()
    log = (folder / "serve.log").read_text()
    assert "agent up" in log
    assert "exited with" not in log and "RuntimeWarning" not in log


def test_a_run_starts_the_agent_and_stops_it(real_agent):
    said = []
    with serve_command.agent_for_a_run("bot:ask", ".env", said.append) as started:
        pid = int((real_agent / ".rhesis" / "serve.pid").read_text())
        assert started and _alive(pid)
    assert not _alive(pid)
    assert said == ["Starting bot:ask. Log: .rhesis/serve.log"]


@pytest.mark.parametrize("end, code", [(signal.SIGTERM, 143), (signal.SIGHUP, 129)])
def test_a_run_that_is_ended_stops_its_agent(real_agent, end, code):
    with pytest.raises(SystemExit) as ended:
        with serve_command.agent_for_a_run("bot:ask", ".env", lambda line: None):
            pid = int((real_agent / ".rhesis" / "serve.pid").read_text())
            os.kill(os.getpid(), end)
            time.sleep(5)
    assert ended.value.code == code and not _alive(pid)


def _run_agent(target="bot:ask", said=None):
    say = (said if said is not None else []).append
    return serve_command.agent_for_a_run(target, ".env", say)


def test_a_run_leaves_an_agent_that_is_already_served(real_agent):
    assert main(["serve", "bot:ask"]) == 0
    pid = int((real_agent / ".rhesis" / "serve.pid").read_text())
    said = []
    with _run_agent(said=said) as started:
        assert not started
    assert _alive(pid) and said == ["Using the agent that `rhesis serve` runs."]


def test_a_run_never_uses_another_target_that_is_served(real_agent):
    assert main(["serve", "bot:ask"]) == 0
    with pytest.raises(CliError, match="running bot:ask here, not other:ask"):
        with _run_agent("other:ask"):
            pass


def test_a_run_leaves_an_agent_served_in_the_meantime(real_agent):
    with _run_agent():
        assert main(["serve", "bot:ask"]) == 0
        pid = int((real_agent / ".rhesis" / "serve.pid").read_text())
    assert _alive(pid)


@pytest.mark.parametrize("target", ["bot:ask", None])
def test_a_second_run_does_not_borrow_the_first_ones_agent(real_agent, target):
    with _run_agent():
        with pytest.raises(CliError, match="Another `rhesis run`"):
            with _run_agent(target):
                pass


def test_a_run_replaces_an_agent_that_a_killed_run_left(real_agent):
    gone = subprocess.Popen(["true"])
    gone.wait()
    serve_command.start_agent(real_agent, "bot:ask", ".env", run_pid=gone.pid)
    old = int((real_agent / ".rhesis" / "serve.pid").read_text())
    with _run_agent() as started:
        assert started and not _alive(old)


def test_an_agent_that_ignores_the_stop_is_killed(real_agent, monkeypatch):
    (real_agent / "bot.py").write_text(
        "import signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('agent up')\ntime.sleep(60)\n"
    )
    monkeypatch.setattr(serve_command, "STOP_SECONDS", 1)
    monkeypatch.setattr(serve_command, "POLL_SECONDS", 0.1)
    assert main(["serve", "bot:ask"]) == 0
    folder = real_agent / ".rhesis"
    pid = int((folder / "serve.pid").read_text())
    _wait_for_agent(folder)
    serve_command.stop(real_agent)
    assert not _alive(pid)


def test_connecting_first_keeps_json_output_json(real_agent, capsys, monkeypatch):
    (real_agent / ".env").unlink()

    def connect(args):
        print("Wrote RHESIS_API_KEY")
        (real_agent / ".env").write_text("RHESIS_API_KEY=rh-agent\n")

    monkeypatch.setattr(serve_command, "cmd_connect", connect)
    assert main(["serve", "bot:ask", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["function"] == "ask"


def test_a_run_cut_off_while_starting_does_not_claim_a_later_served_agent(real_agent):
    gone = subprocess.Popen(["true"])
    gone.wait()
    folder = real_agent / ".rhesis"
    folder.mkdir(exist_ok=True)
    (folder / "serve.run").write_text(str(gone.pid))
    assert main(["serve", "bot:ask"]) == 0
    pid = int((folder / "serve.pid").read_text())
    with _run_agent() as started:
        assert not started
    assert _alive(pid)


@pytest.mark.parametrize("code, said", [("", "Registered: none."), ("ask", "Registered: ask.")])
def test_a_function_that_is_not_registered_fails_at_once(tmp_path, code, said):
    """Not after waiting for it to appear."""
    functions = "@endpoint\ndef ask(input): return input\n" if code else ""
    (tmp_path / "bot.py").write_text(
        "from rhesis.sdk import RhesisClient, endpoint\n"
        f"client = RhesisClient(api_key='rh-1', base_url='http://127.0.0.1:9')\n{functions}"
    )
    done = subprocess.run(
        [sys.executable, "-c", serve_command.RUNNER, "bot:other"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1
    assert f"bot has no @endpoint function named other. {said}" in done.stderr


@pytest.mark.parametrize(
    "target, module",
    [("bot.py:ask", "bot:ask"), ("./agents/bot.py:ask", "agents.bot:ask"), ("a.b:ask", "a.b:ask")],
)
def test_a_file_name_is_a_module_too(target, module):
    assert serve_command.as_module(target) == module


def test_a_mapping_to_arguments_the_function_does_not_take_fails_at_once(tmp_path):
    """Not on every conversation of a run."""
    (tmp_path / "bot.py").write_text(
        "from rhesis.sdk import RhesisClient, endpoint\n"
        "client = RhesisClient(api_key='rh-1', base_url='http://127.0.0.1:9')\n"
        "@endpoint(request_mapping={'question': '{{ message }}', 'thread': '{{ session_id }}'})\n"
        "def ask(message, thread): return message\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", serve_command.RUNNER, "bot:ask"],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 1
    assert "arguments it doesn't take: question." in done.stderr
