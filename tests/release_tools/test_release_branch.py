"""Tests for the guard that stops a release when its branch name is already taken.

An abandoned release leaves its branch on origin. The next release at that version built the
branch again from main, which is not a descendant, and only found out when the push was rejected
-- after the version bumps, changelogs and Prettier had already run.
"""

import subprocess

import pytest
from release_tools.git_ops import create_release_branch, find_existing_branch

pytestmark = pytest.mark.unit


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.fixture
def origin_and_clone(tmp_path):
    """A bare origin with one commit on main, plus a clone of it."""
    origin = tmp_path / "origin.git"
    seed = tmp_path / "seed"

    subprocess.run(
        ["git", "init", "--bare", "-b", "main", str(origin)], check=True, capture_output=True
    )
    subprocess.run(["git", "clone", str(origin), str(seed)], check=True, capture_output=True)
    _git(seed, "config", "user.email", "test@example.com")
    _git(seed, "config", "user.name", "Test")
    (seed / "README.md").write_text("seed\n")
    _git(seed, "add", "README.md")
    _git(seed, "commit", "-m", "seed")
    _git(seed, "push", "origin", "main")

    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", str(origin), str(clone)], check=True, capture_output=True)
    _git(clone, "config", "user.email", "test@example.com")
    _git(clone, "config", "user.name", "Test")
    return seed, clone


def test_unused_branch_name_is_free(origin_and_clone, monkeypatch):
    _seed, clone = origin_and_clone
    monkeypatch.chdir(clone)

    assert find_existing_branch("release/v9.99.9") is None


def test_local_branch_is_found(origin_and_clone, monkeypatch):
    _seed, clone = origin_and_clone
    _git(clone, "branch", "release/v0.24.0")
    monkeypatch.chdir(clone)

    assert find_existing_branch("release/v0.24.0") == "locally"


def test_branch_only_on_origin_is_found(origin_and_clone, monkeypatch):
    """The CI case. `actions/checkout` never makes a local head for it, so rev-parse misses it."""
    seed, clone = origin_and_clone
    _git(seed, "push", "origin", "main:refs/heads/release/v0.24.0")
    monkeypatch.chdir(clone)

    # The clone has no ref for it at all, local or remote-tracking.
    assert find_existing_branch("release/v0.24.0") == "on origin"


def test_release_stops_when_origin_already_has_the_branch(origin_and_clone, monkeypatch):
    seed, clone = origin_and_clone
    _git(seed, "push", "origin", "main:refs/heads/release/v0.24.0")
    monkeypatch.chdir(clone)

    created = create_release_branch({"platform": "minor"}, lambda _component: "0.23.1")

    assert created is False
    assert find_existing_branch("release/v0.24.0") == "on origin"  # nothing created locally


def test_release_proceeds_when_the_name_is_free(origin_and_clone, monkeypatch):
    _seed, clone = origin_and_clone
    monkeypatch.chdir(clone)

    created = create_release_branch({"platform": "minor"}, lambda _component: "0.23.1")

    assert created is True
    assert find_existing_branch("release/v0.24.0") == "locally"


def test_dry_run_reports_the_clash_instead_of_claiming_success(
    origin_and_clone, monkeypatch, capsys
):
    """A dry run that says "would create" for a branch that exists hides the failure."""
    seed, clone = origin_and_clone
    _git(seed, "push", "origin", "main:refs/heads/release/v0.24.0")
    monkeypatch.chdir(clone)

    create_release_branch({"platform": "minor"}, lambda _component: "0.23.1", dry_run=True)

    output = capsys.readouterr().out
    assert "already exists on origin" in output
    assert "Would create" not in output


def test_release_from_a_hotfix_branch_needs_no_answer(origin_and_clone, monkeypatch):
    """A hotfix is cut from the last release's tag, in CI, where nobody can answer a prompt."""
    _seed, clone = origin_and_clone
    _git(clone, "checkout", "-b", "hotfix/judge-timeout")
    monkeypatch.chdir(clone)
    monkeypatch.setattr("builtins.input", lambda _prompt: pytest.fail("asked for confirmation"))

    created = create_release_branch({"sdk": "patch"}, lambda _component: "0.24.0")

    assert created is True
    assert find_existing_branch("release/sdk-v0.24.1") == "locally"


@pytest.mark.parametrize(("is_terminal", "expected"), [(False, False), (True, True)])
def test_other_branches_are_confirmed_or_refused(
    origin_and_clone, monkeypatch, is_terminal, expected
):
    _seed, clone = origin_and_clone
    _git(clone, "checkout", "-b", "feature/x")
    monkeypatch.chdir(clone)
    monkeypatch.setattr("sys.stdin.isatty", lambda: is_terminal, raising=False)
    monkeypatch.setattr("builtins.input", lambda _prompt: "y")

    created = create_release_branch({"sdk": "patch"}, lambda _component: "0.24.0")

    assert created is expected
