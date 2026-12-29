"""Where a test set's file is: what a sync tells the platform about the checkout."""

import subprocess

import pytest

from rhesis.sdk.work_context import file_source


def git(folder, *args):
    identity = ("-c", "user.name=t", "-c", "user.email=t@example.com")
    subprocess.run(["git", *identity, *args], cwd=folder, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path):
    folder = tmp_path / "shop"
    path = folder / ".rhesis" / "test-sets" / "plans.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("name: Plans")
    git(folder, "init", "-b", "main")
    git(folder, "add", ".")
    git(folder, "commit", "-m", "first")
    return folder, path


@pytest.fixture
def ci_clone(not_ci, repo, tmp_path, monkeypatch):
    """A CI checkout: it has a remote, whose default branch is develop, and no origin/HEAD."""
    folder, path = repo
    git(folder, "branch", "develop")
    git(tmp_path, "clone", "--bare", str(folder), "origin.git")
    git(tmp_path / "origin.git", "symbolic-ref", "HEAD", "refs/heads/develop")
    git(folder, "remote", "add", "origin", str(tmp_path / "origin.git"))
    monkeypatch.setenv("CI", "true")
    return folder, path


@pytest.fixture(autouse=True)
def not_ci(monkeypatch):
    monkeypatch.delenv("CI", raising=False)


def test_names_the_file_and_the_commit(repo):
    folder, path = repo
    git(folder, "remote", "add", "origin", "https://me:secret@github.com/acme/shop.git")
    source = file_source(path)
    assert source["remote_url"] == "https://github.com/acme/shop.git"
    assert source["path"] == ".rhesis/test-sets/plans.yaml"
    assert (source["branch"], source["on_default_branch"]) == ("main", True)
    assert len(source["commit"]) == 40


def test_another_branch_is_not_the_default_one(repo):
    folder, path = repo
    git(folder, "switch", "-c", "feature")
    assert file_source(path)["on_default_branch"] is False


def test_the_remote_says_which_branch_is_the_default(repo):
    folder, path = repo
    git(folder, "update-ref", "refs/remotes/origin/develop", "HEAD")
    git(folder, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
    assert file_source(path)["on_default_branch"] is False
    git(folder, "switch", "-c", "develop")
    assert file_source(path)["on_default_branch"] is True


def test_in_ci_the_remote_is_asked_for_its_default_branch(ci_clone):
    folder, path = ci_clone
    assert file_source(path)["on_default_branch"] is False
    git(folder, "switch", "develop")
    assert file_source(path)["on_default_branch"] is True


def test_in_ci_a_detached_commit_may_be_the_default_branch(ci_clone):
    folder, path = ci_clone
    git(folder, "checkout", "--detach")
    source = file_source(path)
    assert (source["branch"], source["on_default_branch"]) == ("develop", True)
    git(folder, "commit", "--allow-empty", "-m", "a pull request")
    source = file_source(path)
    assert source["branch"] != "develop" and source["on_default_branch"] is False


def test_outside_a_checkout_only_the_name_is_known(tmp_path):
    assert file_source(tmp_path / "plans.yaml") == {"path": "plans.yaml"}


def test_a_test_set_made_in_code_has_no_path(repo, monkeypatch):
    monkeypatch.chdir(repo[0])
    source = file_source(None)
    assert "path" not in source and source["branch"] == "main"
