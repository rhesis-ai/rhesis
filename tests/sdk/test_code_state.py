"""The git state the SDK reports for the code it runs."""

import hashlib
import shutil
import subprocess
from pathlib import Path

import pytest

from rhesis.sdk import code_state
from rhesis.sdk.code_state import MAX_DIRTY_FILES, read_code_state

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=repo, check=True, capture_output=True, text=True
    ).stdout.strip()


@pytest.fixture(autouse=True)
def _no_cache(monkeypatch):
    code_state.clear_cache()
    monkeypatch.delenv(code_state.REPO_ROOT_ENV, raising=False)
    yield
    code_state.clear_cache()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "support-agent"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "dev@example.com")
    _git(root, "config", "user.name", "Dev")
    (root / "app.py").write_text("print('hi')\n")
    (root / "old.txt").write_text("old\n")
    (root / "gone.txt").write_text("gone\n")
    _git(root, "add", ".")
    _git(root, "commit", "-q", "-m", "first")
    return root


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def test_clean_tree(repo):
    state = read_code_state(repo)
    assert state["repo_root_name"] == "support-agent"
    assert state["git_sha"] == _git(repo, "rev-parse", "HEAD")
    assert state["branch"] == "main"
    assert state["dirty"] is False
    assert state["dirty_files"] == []
    assert state["remote_key"] is None
    assert state["on_main"] is None
    assert state["error"] is None


def test_dirty_files_get_hashes_not_contents(repo):
    (repo / "app.py").write_text("print('bye')\n")
    (repo / "new.py").write_text("x = 1\n")
    (repo / "pkg").mkdir()
    (repo / "pkg" / "mod.py").write_text("y = 2\n")
    (repo / "gone.txt").unlink()
    _git(repo, "mv", "old.txt", "renamed.txt")

    state = read_code_state(repo)

    files = {f["path"]: f for f in state["dirty_files"]}
    assert state["dirty"] is True
    assert files["app.py"] == {
        "path": "app.py",
        "status": "modified",
        "sha256": _sha("print('bye')\n"),
    }
    assert files["new.py"]["status"] == "untracked"
    assert files["pkg/mod.py"]["sha256"] == _sha("y = 2\n")
    assert files["gone.txt"] == {"path": "gone.txt", "status": "deleted", "sha256": None}
    assert files["renamed.txt"]["status"] == "renamed"
    assert "old.txt" not in files
    assert "print('bye')" not in str(state)


def test_an_agents_own_log_is_not_a_code_change(repo):
    # The agent started as `nohup ... > agent.log` in the repo writes to it on every request.
    (repo / "agent.log").write_text("request 1\n")
    before = read_code_state(repo)
    code_state.clear_cache()
    (repo / "agent.log").write_text("request 1\nrequest 2\n")
    after = read_code_state(repo)

    assert before == after
    assert before["dirty"] is False


def test_the_agents_database_is_not_a_code_change(repo):
    (repo / "shop.db").write_text("one refund")
    _git(repo, "add", "shop.db")
    _git(repo, "commit", "-q", "-m", "data")
    before = read_code_state(repo)
    code_state.clear_cache()
    (repo / "shop.db").write_text("two refunds")
    (repo / "copy.sqlite3-wal").write_text("a test's copy")

    assert read_code_state(repo) == before
    assert before["dirty"] is False


def test_files_for_rhesis_are_not_a_code_change(repo):
    before = read_code_state(repo)
    (repo / "agent" / ".rhesis" / "test-sets").mkdir(parents=True)
    (repo / "agent" / ".rhesis" / "test-sets" / "refunds.yaml").write_text("name: Refunds\n")
    code_state.clear_cache()
    assert read_code_state(repo) == before


def test_a_tracked_log_and_a_new_prompt_still_count(repo):
    (repo / "run.log").write_text("first\n")
    _git(repo, "add", "run.log")
    _git(repo, "commit", "-q", "-m", "log")
    (repo / "run.log").write_text("second\n")
    (repo / "prompt.md").write_text("Answer from the docs.\n")

    files = {f["path"]: f["status"] for f in read_code_state(repo)["dirty_files"]}

    assert files == {"run.log": "modified", "prompt.md": "untracked"}


def test_subfolder_and_env_override(repo, monkeypatch, tmp_path):
    (repo / "sub").mkdir()
    assert read_code_state(repo / "sub")["repo_root_name"] == "support-agent"
    code_state.clear_cache()
    monkeypatch.setenv(code_state.REPO_ROOT_ENV, str(repo))
    monkeypatch.chdir(tmp_path)
    assert read_code_state()["repo_root_name"] == "support-agent"


def test_remote_without_credentials_and_on_main(repo, tmp_path):
    _git(repo, "remote", "add", "origin", "https://user:secret@GitHub.com/acme/support-agent.git")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")

    state = read_code_state(repo)

    assert state["remote_key"] == "github.com/acme/support-agent"
    assert "secret" not in str(state)
    assert state["on_main"] is True


def test_not_on_main_after_a_local_commit(repo):
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    _git(repo, "checkout", "-q", "-b", "feature")
    (repo / "app.py").write_text("changed\n")
    _git(repo, "commit", "-qam", "local")
    state = read_code_state(repo)
    assert state["branch"] == "feature"
    assert state["on_main"] is False


def test_not_a_git_repo(tmp_path):
    state = read_code_state(tmp_path)
    assert state["error"]
    assert state["git_sha"] is None and state["dirty"] is None and state["dirty_files"] == []


def test_truncates_dirty_files(repo):
    for i in range(MAX_DIRTY_FILES + 5):
        (repo / f"f{i:03}.txt").write_text(str(i))
    state = read_code_state(repo)
    assert len(state["dirty_files"]) == MAX_DIRTY_FILES
    assert state["dirty_files_truncated"] is True


def test_cached_for_two_seconds(repo, monkeypatch):
    first = read_code_state(repo)
    (repo / "app.py").write_text("changed\n")
    assert read_code_state(repo) == first
    clock = code_state.time.monotonic()
    monkeypatch.setattr(code_state.time, "monotonic", lambda: clock + code_state.CACHE_SECONDS + 1)
    assert read_code_state(repo)["dirty"] is True


def test_cache_hands_out_copies(repo):
    read_code_state(repo)["dirty_files"].append({"path": "x"})
    assert read_code_state(repo)["dirty_files"] == []
