"""The plugin hook that keeps .env and key files out of the chat."""

import importlib.util
import json
import os
import shutil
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
        "cat $(echo notes) .env",
        "cat 2>/dev/null .env",
        "cat .env > /tmp/copy",
        "grep '>' .env",
        'echo "$(cat .env)"',
        "echo `cat .env`",
        "diff <(cat .env) other",
        "for f in a b; do cat .env; done",
        'bash -c "cd app && cat .env"',
        "eval 'cat .env'",
        "bash <<'EOF'\ncat .env\nEOF",
        "cat <<EOF\n$(cat .env)\nEOF",
        "echo $((1 << 2))\ncat .env",
        "cd app && \\\n  cat .env",
        "true | \\\n grep KEY .env",
        "grep -A 3 KEY .env",
        "grep -e KEY .env",
        "jq -r .key credentials.json",
        "docker compose exec app bash -lc 'cd /app; cat .env'",
        "timeout 5 bash -c 'cd a; cat .env'",
        "ssh host 'cd app && cat .env'",
        "ssh host <<'EOF'\ncat .env\nEOF",
        "echo $'it\\'s'; cat .env",
        "[[ -f .env ]] || cat .env",
        "cat .env*",
        "cat {.env,.env.local}",
        "grep -rn KEY .env*",
        "docker compose exec app env",
        "docker compose exec -T app cat .env",
        "kubectl exec -n prod pod-1 -- printenv",
        "timeout 5 cat .env",
        "sudo -u app cat .env",
        "env FOO=1 cat .env",
        "ls .env | xargs cat",
        "find . -name .env -exec cat {} \\;",
        "if cat .env; then echo yes; fi",
        "bash -l -c 'cat .env'",
        "bash -o pipefail -c 'cat .env'",
        "ssh -i key host cat .env",
        "rg KEY -g '.env*'",
        "jq --slurpfile a credentials.json '.a' other.json",
        "dotenv list",
        "dotenv --file .env list",
        "dotenv run -- cat .env",
        "dotenv -f .env run --no-override -- printenv",
        "dotenv run -- docker run --rm image env",
        "dotenv -f .env.local get KEY",
        "find . -name '.env*' | xargs grep KEY",
        "find . -name .env -exec grep KEY {} \\;",
        "jq --tab . credentials.json",
        "yq -C .foo .env",
        "bash -euo pipefail -c 'cat .env'",
        "docker compose run --rm app env",
        "docker run --rm --env-file .env image printenv",
        "kubectl exec -it pod --container main -- env",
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
        "python -c 'd = defaultdict(set)'",
        "python - <<'PY'\nd = defaultdict(set)\nprint(env)\nPY",
        "node -e 'const s = new Set(); (env) => env'",
        "git commit -m 'docs: explain (env); cat .env is refused'",
        "cat > .env <<'EOF'\nRHESIS_BASE_URL=http://localhost\nEOF",
        "cat >> .env <<-EOF\n\tA=1\n\tEOF",
        "grep -q RHESIS_API_KEY .env",
        "grep -rn refund . --exclude=.env",
        "grep -rn refund . --exclude .env",
        "grep -rn process.env src",
        "grep -rn -e process.env src",
        "ls -la | grep .env",
        "rg refund -g '!.env'",
        "jq -r '.[] | .key' data.json",
        "yq '.services.web.env' compose.yml",
        "grep -qxF .env .gitignore || echo .env >> .gitignore",
        "grep -qi key .env",
        "sed -Ei 's/a/b/' .env",
        "case $1 in\n  env) echo 1 ;;\n  set) echo 2 ;;\nesac",
        "names=(env set)",
        "[[ $x =~ ^(env|set)$ ]] && echo yes",
        "openssl genrsa -out server.key 2048",
        "sed -i '' 's/a/b/' .env",
        "pytest tests 2>&1 | tail -5  # env",
        "rg -t ts process.env",
        "rg -g '*.ts' process.env src",
        "grep -rn -A 3 process.env src",
        "grep --include '*.ts' -rn process.env src",
        "jq --arg k v .key data.json",
        "yq eval '.services.app.env' compose.yml",
        "grep -l KEY .env",
        "dotenv -e .env -- npm start",
        "openssl x509 -in cert.pem -noout -dates",
        "ssh host docker logs env",
        "env() { echo mine; }",
        "docker logs env",
        "find . -name '*.py' -not -name .env -exec cat {} +",
        "cat .env*.example",
        "cat app*",
        "sudo -u app ls",
        "find . -name '*.ts' | xargs grep process.env",
        "find src -type f | xargs grep process.env",
        "find . -name '*.ts' -exec grep -n process.env {} +",
        "find . -name .env -prune -o -name '*.py' -exec cat {} +",
        "grep -rn x --exclude-dir={node_modules,.env} .",
        "grep -rn x --exclude-dir .env .",
        "dotenv run -- pip list",
        "dotenv run python app.py",
        "dotenv -e .env -- npm run list",
        "echo env | xargs",
        "yq -o json .services.app.env compose.yml",
        "docker run --rm --env-file .env image python app.py",
        "docker compose run --rm app pytest tests",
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


def test_a_missing_hook_file_blocks_nothing(tmp_path):
    """Python exits with 2 for a missing file, and Claude Code takes a 2 as "block this"."""
    spec = importlib.util.spec_from_file_location("build_mirror", BUILD)
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    command = build.build_claude_hooks()["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    env = {"PATH": os.environ["PATH"], "CLAUDE_PLUGIN_ROOT": str(tmp_path)}

    done = subprocess.run(command, shell=True, env=env, input="{}", capture_output=True, text=True)
    assert (done.returncode, done.stdout) == (0, "")

    (tmp_path / "hooks").mkdir()
    shutil.copy(HOOK, tmp_path / "hooks")
    event = json.dumps({"tool_name": "Bash", "tool_input": {"command": "cat .env"}})
    done = subprocess.run(command, shell=True, env=env, input=event, capture_output=True, text=True)
    assert done.returncode == 0 and "deny" in done.stdout
