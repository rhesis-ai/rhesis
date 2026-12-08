"""The code version as tools show it: a few dirty paths and how many there are."""

from types import SimpleNamespace

from rhesis.backend.app.services.dev_run.code_version import (
    MAX_DIRTY_SHOWN,
    code_summary,
    state_summary,
)


def _version(paths):
    return SimpleNamespace(
        git_sha="80e54f2aa", dirty_files=[{"path": p} for p in paths], on_main=False
    )


def test_a_few_dirty_files_are_all_listed():
    assert code_summary(_version(["agent.py"])) == {
        "sha": "80e54f2",
        "dirty": ["agent.py"],
        "on_main": False,
    }


def test_many_dirty_files_are_cut_and_counted():
    # An installed skill folder made 38 dirty files and a summary over its token limit.
    paths = [f".gemini/skills/rhesis/{i}.md" for i in range(38)]
    view = code_summary(_version(paths))
    assert view["dirty"] == paths[:MAX_DIRTY_SHOWN] and view["dirty_count"] == 38


def test_a_reported_state_is_cut_the_same_way():
    code = {"git_sha": "80e54f2aa", "dirty_files": [{"path": f"f{i}.py"} for i in range(7)]}
    view = state_summary(code)
    assert len(view["dirty"]) == MAX_DIRTY_SHOWN and view["dirty_count"] == 7
