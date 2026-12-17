"""The plugin hook that keeps .env and key files out of the chat."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOK = REPO / "scripts" / "skill" / "hooks" / "block_secret_reads.py"
BUILD = REPO / "scripts" / "skill" / "build_mirror.py"

spec = importlib.util.spec_from_file_location("block_secret_reads", HOOK)
hook = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hook)


def run_hook(payload) -> str:
    stdin = payload if isinstance(payload, str) else json.dumps(payload)
    done = subprocess.run(
        [sys.executable, str(HOOK)], input=stdin, capture_output=True, text=True, check=True
    )
    return done.stdout


@pytest.mark.parametrize(
    "path",
    [
        "/repo/.env",
        ".env.local",
        "apps/backend/.env.production",
        "prod.env",
        ".envrc",
        "/home/me/.ssh/id_ed25519",
        "certs/server.pem",
        "/home/me/.config/rhesis/credentials.json",
    ],
)
def test_secret_files(path):
    assert hook.is_secret_file(path)


@pytest.mark.parametrize(
    "path",
    [".env.example", ".env.sample", "env.py", "environment.md", ".venv/bin/python", "keys.py"],
)
def test_other_files(path):
    assert not hook.is_secret_file(path)


@pytest.mark.parametrize(
    "command",
    [
        "cat .env",
        "head -n 5 apps/backend/.env",
        "grep API_KEY .env",
        "source .env && python app.py",
        ". ./.env",
        "python app.py < .env",
        "echo $(cat '.env.local')",
        "ls && /bin/cat .env | wc -l",
        "sudo cat ~/.ssh/id_rsa",
        "env",
        "printenv GOOGLE_API_KEY",
        "export -p",
        "env FOO=1",
        "declare -x",
        "declare -xp",
        "declare -p GOOGLE_API_KEY",
        "typeset -x",
        "set",
    ],
)
def test_bash_commands_that_print_secrets(command):
    assert hook.bash_reason(command)


@pytest.mark.parametrize(
    "command",
    [
        "cp .env.example .env",
        'echo "RHESIS_BASE_URL=http://localhost:8380" >> .env',
        "ls -la .env",
        "cat .env.example",
        "rhesis check",
        "env FOO=1 python app.py",
        "export PATH=$PATH:/opt/bin",
        "set -e",
        "set -o pipefail",
        "declare -x FOO=1",
        "declare -a names",
        "export FOO",
        "source .venv/bin/activate",
        "git status",
    ],
)
def test_bash_commands_left_alone(command):
    assert hook.bash_reason(command) is None


def test_read_of_env_is_denied():
    out = json.loads(run_hook({"tool_name": "Read", "tool_input": {"file_path": "/r/.env"}}))
    decision = out["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "deny"
    assert "`.env`" in decision["permissionDecisionReason"]
    assert "rhesis check" in decision["permissionDecisionReason"]


@pytest.mark.parametrize(
    "tool_input",
    [{"pattern": "KEY", "path": "/r/.env"}, {"pattern": "KEY", "glob": ".env*"}],
)
def test_grep_aimed_at_env_is_denied(tool_input):
    assert run_hook({"tool_name": "Grep", "tool_input": tool_input})


@pytest.mark.parametrize(
    "payload",
    [
        {"tool_name": "Read", "tool_input": {"file_path": "/r/app.py"}},
        {"tool_name": "Grep", "tool_input": {"pattern": "KEY", "glob": "*"}},
        {"tool_name": "Grep", "tool_input": {"pattern": "KEY", "glob": "*.py"}},
        {"tool_name": "Write", "tool_input": {"file_path": "/r/.env", "content": "A=1"}},
        "not json",
    ],
)
def test_everything_else_passes_silently(payload):
    assert run_hook(payload) == ""


def test_the_mirror_ships_the_hook(tmp_path):
    out = tmp_path / "mirror"
    subprocess.run(
        [sys.executable, str(BUILD), "--skills-dir", str(REPO / "skills"), "--out", str(out)],
        check=True,
        capture_output=True,
    )
    plugin = json.loads((out / ".claude-plugin" / "plugin.json").read_text())
    hooks_file = out / plugin["hooks"]
    command = json.loads(hooks_file.read_text())["hooks"]["PreToolUse"][0]["hooks"][0]
    assert (out / "hooks" / "block_secret_reads.py").is_file()
    assert "${CLAUDE_PLUGIN_ROOT}/hooks/block_secret_reads.py" in command["command"]
    assert not (out / "hooks" / "hooks.json").exists()
