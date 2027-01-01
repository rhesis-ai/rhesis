"""Where a test set's file is: what a sync tells the platform about the checkout."""

import subprocess

import pytest

from rhesis.sdk import work_context
from rhesis.sdk.work_context import file_source, work_branch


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
    monkeypatch.delenv("GITHUB_HEAD_REF", raising=False)
    monkeypatch.setattr(work_context, "REMOTE_CACHE_SECONDS", 0)


@pytest.fixture
def pushed(repo, tmp_path):
    """The repository with a remote that has its main branch."""
    folder, path = repo
    git(tmp_path, "clone", "--bare", str(folder), "origin.git")
    git(folder, "remote", "add", "origin", str(tmp_path / "origin.git"))
    git(folder, "fetch", "origin")
    return folder, path


def on_default(path):
    return file_source(path)["on_default_branch"]


def commit(folder, path, text):
    path.write_text(text)
    git(folder, "commit", "-am", text)


def test_names_the_file_and_the_commit(repo):
    folder, path = repo
    git(folder, "remote", "add", "origin", "https://me:secret@github.com/acme/shop.git")
    source = file_source(path)
    assert source["remote_url"] == "https://github.com/acme/shop.git"
    assert source["path"] == ".rhesis/test-sets/plans.yaml"
    assert source["branch"] == "main" and len(source["commit"]) == 40


def test_only_what_is_pushed_speaks_for_the_default_branch(pushed):
    folder, path = pushed
    assert on_default(path)
    path.write_text("name: An edit")
    assert not on_default(path)
    git(folder, "commit", "-am", "edit")
    assert not on_default(path)
    git(folder, "push", "origin", "main")
    assert on_default(path)
    # Work on something else doesn't hold the file back.
    (folder / "agent.py").write_text("x = 1")
    git(folder, "add", "agent.py")
    git(folder, "commit", "-m", "agent")
    assert on_default(path)
    assert not on_default(path.with_name("new.yaml"))


def test_an_old_copy_does_not_speak_for_the_default_branch(pushed, tmp_path):
    """Also one that hasn't fetched, so its own origin/main says it is up to date."""
    folder, path = pushed
    git(tmp_path, "clone", str(tmp_path / "origin.git"), "teammate")
    teammate = tmp_path / "teammate"
    commit(teammate, teammate / path.relative_to(folder), "name: Newer")
    git(teammate, "push", "origin", "main")
    assert not on_default(path)
    git(folder, "fetch", "origin")
    assert not on_default(path)
    git(folder, "merge", "origin/main")
    assert on_default(path)


def test_a_remote_that_does_not_answer_leaves_what_was_fetched(pushed):
    folder, path = pushed
    git(folder, "remote", "set-url", "origin", str(folder / "gone.git"))
    assert on_default(path)
    commit(folder, path, "name: Not pushed")
    assert not on_default(path)


def test_without_a_remote_the_commit_counts(repo):
    folder, path = repo
    path.write_text("name: An edit")
    assert not on_default(path)
    git(folder, "commit", "-am", "edit")
    assert on_default(path)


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


@pytest.mark.parametrize("knows_the_default", [True, False])
def test_in_ci_a_detached_commit_may_be_the_default_branch(ci_clone, knows_the_default):
    folder, path = ci_clone
    if knows_the_default:  # a full clone has origin/HEAD
        git(folder, "fetch", "origin")
        git(folder, "remote", "set-head", "origin", "develop")
    git(folder, "checkout", "--detach")
    source = file_source(path)
    assert (source["branch"], source["on_default_branch"]) == ("develop", True)
    assert work_branch(folder) == "develop"
    git(folder, "commit", "--allow-empty", "-m", "a pull request")
    source = file_source(path)
    assert source["branch"] != "develop" and source["on_default_branch"] is False


def test_a_pull_request_is_named_after_its_branch(ci_clone, monkeypatch):
    """GitHub checks out the merge of it, a commit of its own for every push."""
    folder, path = ci_clone
    git(folder, "switch", "develop")
    git(folder, "checkout", "--detach")
    git(folder, "commit", "--allow-empty", "-m", "the merge")
    monkeypatch.setenv("GITHUB_HEAD_REF", "fix/refunds")
    assert work_branch(folder) == "fix/refunds"
    source = file_source(path)
    assert (source["branch"], source["on_default_branch"]) == ("fix/refunds", False)


@pytest.mark.parametrize("source", ["develop", "main", "master"])
def test_a_pull_request_never_gets_a_default_branchs_name(ci_clone, monkeypatch, source):
    """From a fork's own develop, or a release from main into it."""
    folder, _ = ci_clone
    git(folder, "checkout", "--detach")
    git(folder, "commit", "--allow-empty", "-m", "the merge")
    monkeypatch.setenv("GITHUB_HEAD_REF", source)
    assert work_branch(folder) != source


def test_a_pull_request_keeps_its_commit_when_the_default_branch_is_unknown(ci_clone, monkeypatch):
    """The branch could be the default one."""
    folder, _ = ci_clone
    git(folder, "remote", "set-url", "origin", str(folder / "gone.git"))
    git(folder, "checkout", "--detach")
    monkeypatch.setenv("GITHUB_HEAD_REF", "develop")
    assert work_branch(folder) != "develop"


def test_outside_a_checkout_only_the_name_is_known(tmp_path):
    assert file_source(tmp_path / "plans.yaml") == {"path": "plans.yaml"}


def test_a_test_set_made_in_code_has_no_path(repo, monkeypatch):
    monkeypatch.chdir(repo[0])
    source = file_source(None)
    assert "path" not in source and source["branch"] == "main"
    assert source["on_default_branch"]
    repo[1].write_text("name: An edit")
    assert not on_default(None)
