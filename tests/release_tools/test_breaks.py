"""Finding what the last release had and this one doesn't, and telling readers about it."""

import subprocess
from pathlib import Path

import pytest
from release_tools import breaks, entries
from release_tools.breaks import (
    CHART_VALUES,
    ENV_FILE,
    MCP_TOOLS,
    ROUTERS,
    Break,
    component_breaks,
    deployment_breaks,
    python_breaks,
    untold,
)
from release_tools.changes import Change
from release_tools.reviewer import tell_breaks

pytestmark = pytest.mark.unit

ROUTER = """
from fastapi import APIRouter

router = APIRouter(prefix="/runs", tags=["runs"])


@router.get("/")
def every(): ...


@router.get("/{run_id}/log")
def log(): ...
"""


SCOPE = Break("scope", "removed", ["A.scope"])


def _git(path: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=path, check=True, capture_output=True)


def _two_releases(path: Path, before: dict[str, str], after: dict[str, str]) -> Path:
    """A repository with `before` tagged v1 and `after` committed on top."""
    _git(path, "init", "-q")
    for name, value in (("name", "T"), ("email", "t@example.com")):
        _git(path, "config", f"user.{name}", value)
    for files, message in ((before, "one"), (after, "two")):
        for name, text in files.items():
            (path / name).parent.mkdir(parents=True, exist_ok=True)
            (path / name).write_text(text)
        _git(path, "add", "-A")
        _git(path, "-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", message)
        if message == "one":
            _git(path, "tag", "v1")
    return path


def test_removed_routes_and_tools_are_found(tmp_path, monkeypatch):
    monkeypatch.setattr(breaks, "python_breaks", lambda *args: [])
    tools = "tools:\n  - name: get_run\n    path: /runs\n  - name: get_log\n"
    repo = _two_releases(
        tmp_path,
        {f"{ROUTERS}/runs.py": ROUTER, MCP_TOOLS: tools},
        {
            # The first route only renames its parameter; the second is gone
            f"{ROUTERS}/runs.py": ROUTER.replace("{run_id}/log", "{id}/log").replace(
                '@router.get("/")\n', ""
            ),
            MCP_TOOLS: tools.replace("  - name: get_log\n", ""),
        },
    )

    found = component_breaks(repo, "backend", "v1")

    assert [b.name for b in found] == ["GET /runs/", "get_log"]


def test_removed_settings_are_found_once_per_block(tmp_path):
    values = "backend:\n  url: x\n  probe:\n    path: /\n    port: 1\nworkers:\n  - name: a\n"
    repo = _two_releases(
        tmp_path,
        {ENV_FILE: "API_URL=x\n# OPTIONAL_KEY=\n", CHART_VALUES: values},
        {
            ENV_FILE: "# API_URL=x\n",
            CHART_VALUES: "backend:\n  url: y\nworkers:\n  - name: b\n",
        },
    )

    assert [b.name for b in deployment_breaks(repo, "v1")] == ["OPTIONAL_KEY", "backend.probe"]


def test_a_removed_parameter_is_one_break_for_all_classes(tmp_path):
    """With the real griffe, which CI has through uv."""
    code = "class {0}:\n    def __init__(self, scope=None, size=1): ...\n"
    code += "    def __repr__(self): ...\n\n\n"
    before = code.format("A") + code.format("B") + "def helper(): ...\n"
    after = (
        before.replace("    def __repr__(self): ...\n", "")
        .replace("scope=None, ", "")
        .replace("def helper(): ...\n", "")
    )
    repo = _two_releases(
        tmp_path, {"src/shop/__init__.py": before}, {"src/shop/__init__.py": after}
    )

    found = python_breaks(repo, "v1", "shop", "src")

    assert {b.name: b.places for b in found} == {
        "scope": ["A.__init__(scope)", "B.__init__(scope)"],
        "helper": ["helper"],
    }


@pytest.mark.parametrize(
    ("name", "notes", "told"),
    [
        ("scope", "`metric_scope` is gone", False),
        ("scope", "Removed `Metric.scope`.", True),
        ("GET /runs/{}/log", "`GET /runs/{run_id}/log` is gone", True),
        ("GET /runs/{}/log", "`GET /runs` is gone", False),
        ("config.apiUrl", "Remove `apiUrl` from your values", True),
    ],
)
def test_a_break_is_told_when_the_notes_name_it(name, notes, told):
    assert (untold([Break(name, "removed")], notes) == []) == told


class Classes:
    """Knows that change a, and only that, took `scope` out of `A`."""

    def members(self, owner: str, ref: str) -> set[str]:
        return set() if ref == "a" * 40 else {"scope", "KIND"}


def _tell(monkeypatch, answer, missing=None):
    monkeypatch.setattr(entries, "call_gemini_api", lambda *args, **kwargs: answer)
    cause = Change("a" * 40, "Drop scope (#7)", "Drop scope", [], "-    scope: str\n", pr=7)
    mentions = "-    # the scope of a run\n-    size: int\n"
    other = Change("b" * 40, "Edit (#8)", "Edit", [], mentions, pr=8)
    return tell_breaks("key", "rules", missing or [SCOPE], [cause, other], Classes())


def test_an_untold_break_gets_an_entry_from_the_change_that_caused_it(monkeypatch):
    text = "`scope` is removed. Use `target`."
    told = _tell(monkeypatch, {"reason": "", "affects_readers": True, "text": text})
    assert [e.line() for e in told.entries] == [f"- {text} (#7)"]


@pytest.mark.parametrize("answer", [None, {"reason": "", "affects_readers": True, "text": "Hm."}])
def test_a_break_nothing_explains_is_flagged(monkeypatch, answer):
    line = _tell(monkeypatch, answer).entries[0].line()
    assert line.startswith("- `scope`: removed. (#7) <!-- CHECK:")


def test_a_change_that_only_mentions_the_name_gets_no_credit(monkeypatch):
    answer = {"reason": "", "affects_readers": True, "text": "`scope` is gone."}
    assert _tell(monkeypatch, answer).entries[0].changes == ["#7"]

    # A file name in a diff's header is not a removed line
    moved = Change("c" * 40, "Edit (#9)", "Edit", [], "--- a/apps/get_log.py\n-x\n", pr=9)
    monkeypatch.setattr(entries, "call_gemini_api", lambda *args, **kwargs: None)
    tool = Break("get_log", "MCP tool removed", ["get_log"])
    assert tell_breaks("key", "rules", [tool], [moved], Classes()).entries[0].changes == []


def test_breaks_with_one_cause_share_an_entry(monkeypatch):
    fields = [Break(name, "removed", [f"Org.{name}"]) for name in ("slug", "domain")]
    text = "`slug` and `domain` are gone."
    answer = {"reason": "", "affects_readers": True, "text": text}

    assert [e.line() for e in _tell(monkeypatch, answer, fields).entries] == [f"- {text}"]

    # An answer that leaves one out, or strays, tells readers too little or too much
    for bad in ("`slug` is gone.", f"### Breaking\n{text} ### Fixes\nMore."):
        told = _tell(monkeypatch, {**answer, "text": bad}, fields)
        assert [bool(e.doubts) for e in told.entries] == [True, True]


def test_a_break_nobody_can_notice_is_only_listed(monkeypatch):
    told = _tell(monkeypatch, {"reason": "Only used inside.", "affects_readers": False, "text": ""})
    assert told.entries == [] and "Only used inside." in told.log[0]
