"""Writing, updating and checking release notes, on a real git repository with a fake model."""

import json
import re
import subprocess
from pathlib import Path

import pytest
from release_tools import changelog, changes, entries, git_ops, processor, publish
from release_tools.breaks import Break
from release_tools.changelog import UPGRADE_NOTES_HEADING
from release_tools.changes import (
    DEPLOYED_PATHS,
    NOTES_TRAILER,
    Change,
    collect_changes,
    list_commits,
)
from release_tools.claims import ClaimChecker
from release_tools.config import COMPONENTS, get_component_paths
from release_tools.entries import (
    CONFIRM_SCHEMA,
    ENTRIES_SCHEMA,
    MERGE_SCHEMA,
    UPGRADE_QUESTIONS,
    write_entries,
    write_upgrade_steps,
)
from release_tools.git_ops import get_last_tag
from release_tools.processor import ReleaseProcessor
from release_tools.reviewer import (
    BREAK_SCHEMA,
    CHOICE_SCHEMA,
    LIST_SCHEMA,
    REVIEW_SCHEMA,
    leave_out_repeated_steps,
    review,
)

pytestmark = pytest.mark.unit

BACKEND = "apps/backend"
COMPOSE = "docker-compose.yml"
# `git commit -s` puts it right below the notes trailer
SIGN_OFF = "Signed-off-by: rheo-app[bot] <bot@example.com>"


class Repo:
    def __init__(self, path: Path):
        self.path = path
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Test")
        self.git("config", "user.email", "test@example.com")
        self.git("config", "commit.gpgsign", "false")

    def git(self, *args: str) -> str:
        return subprocess.run(
            ["git", *args], cwd=self.path, capture_output=True, text=True, check=True
        ).stdout.strip()

    def commit(self, message: str, **files: str) -> str:
        for name, text in files.items():
            self.write(name, text)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def write(self, name: str, text: str) -> None:
        path = self.path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def read(self, name: str) -> str:
        return (self.path / name).read_text()


def _versions(repo: Repo, version: str) -> None:
    repo.write("VERSION", version)
    repo.write(f"{BACKEND}/pyproject.toml", f'[project]\nname = "b"\nversion = "{version}"\n')
    repo.write("apps/frontend/package.json", json.dumps({"name": "f", "version": version}))


@pytest.fixture
def repo(tmp_path, monkeypatch) -> Repo:
    """0.1.0 is out, and one backend change has landed since."""
    repo = Repo(tmp_path)
    monkeypatch.chdir(tmp_path)
    _versions(repo, "0.1.0")
    for component in COMPONENTS.values():
        repo.write(component.changelog_path, "# Changelog\n\n## [Unreleased]\n")
        if not (tmp_path / component.config_file).exists():
            repo.write(component.config_file, '[project]\nname = "x"\nversion = "0.0.1"\n')
    repo.write("CHANGELOG.md", "# Changelog\n\n## [Unreleased]\n")
    repo.write("docs/content/changelog.mdx", "# Changelog\n")
    repo.commit("Start (#1)")
    repo.git("tag", "v0.1.0")
    repo.commit("Add batches (#2)", **{f"{BACKEND}/batches.py": "new"})
    monkeypatch.setattr(changes, "_pr_description", lambda root, number: f"About #{number}")
    monkeypatch.setattr(entries, "call_gemini_api", _model)
    monkeypatch.setattr(changelog, "call_gemini_api", _docs_model)
    monkeypatch.setattr(processor, "component_breaks", lambda *args: [])
    return repo


def _model(api_key, prompt, max_tokens=None, schema=None, model=None):
    """Says one thing per change, taken from its commit subject."""
    if schema is MERGE_SCHEMA:
        return {"merged": [], "dropped": []}
    if schema is REVIEW_SCHEMA:
        return {"problem": "none", "explanation": "", "quote": "", "section": "Added", "text": ""}
    if schema is LIST_SCHEMA:
        return {"repeats": [], "contradictions": []}
    if schema is BREAK_SCHEMA:
        return None
    if schema is ENTRIES_SCHEMA:
        if "Look only for changes to behavior" in prompt:
            return {"entries": []}
        subject = re.search(r"<commit_message>\n(.+)", prompt).group(1)
        section = "Breaking Changes" if subject.startswith("Remove") else "Added"
        return {"entries": [{"section": section, "text": re.sub(r" \(#\d+\)", "", subject) + "."}]}
    if "Put these upgrade steps" in prompt:
        return {"steps": json.loads(prompt[prompt.rindex("\n[") :])}
    subject = re.search(r"<commit_message>\n(.+)", prompt).group(1)
    steps = [f"Do what {subject} asks."] if f"b/{COMPOSE}" in prompt else []
    answers = dict.fromkeys(UPGRADE_QUESTIONS, "no")
    return {**answers, "steps": steps, "reason": "It changes a setting."}


def _docs_model(api_key, prompt, max_tokens=None, schema=None, model=None):
    """Repeats the component changelogs' bullets, leaving out the breaking ones."""
    if "Component changelogs:" not in prompt:
        return "- A summary."
    source = prompt[prompt.index("\nComponent changelogs:") :]
    bullets = re.findall(r"^- (?!Remove).+\(#.+\)$", source.split("\nThis is the current")[0], re.M)
    return "### Summary\n\nA release.\n\n### Backend Highlights\n\n" + "\n".join(bullets)


def _release(repo: Repo) -> ReleaseProcessor:
    """What create-release.yml does, for a platform release of 0.2.0."""
    repo.git("checkout", "-q", "-b", "release/v0.2.0")
    through = repo.git("rev-parse", "HEAD")
    _versions(repo, "0.2.0")
    processor = ReleaseProcessor(repo.path, gemini_api_key="key", no_branch=True)
    processor.component_versions = {"platform": "0.2.0", "backend": "0.2.0", "frontend": "0.2.0"}
    assert processor._write_notes()
    repo.commit(f"Prepare release\n\n{NOTES_TRAILER}: {through}\n{SIGN_OFF}")
    return processor


def _update(repo: Repo) -> ReleaseProcessor:
    """What update-release-notes.yml does."""
    through = repo.git("rev-parse", "HEAD")
    processor = ReleaseProcessor(repo.path, gemini_api_key="key")
    assert processor.update_notes()
    repo.commit(f"Update release notes\n\n{NOTES_TRAILER}: {through}\n{SIGN_OFF}")
    return processor


def _update_after(repo: Repo, message: str) -> None:
    repo.commit(message)
    _update(repo)


def _check(repo: Repo) -> bool:
    return ReleaseProcessor(repo.path).check_notes()


class NoDoubts:
    def doubts(self, text: str) -> list[str]:
        return []

    def not_released(self, new: str, old: str) -> list[str]:
        return []

    def never_shipped(self, text: str) -> list[str]:
        return []

    def shipped_line(self, line: str) -> bool:
        return True

    def history(self, text: str) -> str:
        return ""


def _entry(text: str, version: str = "0.2.0") -> str:
    return text.split(f"## [{version}]")[1].split("\n## [")[0]


def _replace(repo: Repo, name: str, old: str, new: str) -> None:
    text = repo.read(name)
    assert old in text
    repo.write(name, text.replace(old, new))


def test_a_release_writes_every_changelog_as_a_draft(repo):
    _release(repo)

    backend = _entry(repo.read(f"{BACKEND}/CHANGELOG.md"))
    assert "### Added\n\n- Add batches. (#2)" in backend
    assert changelog.NO_CHANGES in _entry(repo.read("apps/frontend/CHANGELOG.md"))
    docs = repo.read("docs/content/changelog.mdx")
    assert "- Add batches." in docs and "#2" not in docs
    assert "\n## [0.2.0]" in docs


def test_an_update_adds_later_changes_and_keeps_corrections(repo):
    _release(repo)
    path = f"{BACKEND}/CHANGELOG.md"
    _replace(repo, path, "- Add batches. (#2)", "- Batches run several test sets. (#2)")
    repo.commit("Correct the notes")
    repo.commit("Add schedules (#3)", **{f"{BACKEND}/schedules.py": "new"})
    assert not _check(repo)

    _update(repo)

    text = repo.read(path)
    assert text.count("## [0.2.0]") == 1
    entry = _entry(text)
    assert "- Batches run several test sets. (#2)\n- Add schedules. (#3)" in entry
    assert entry.count("### Added") == 1 and "Add batches" not in entry
    docs = repo.read("docs/content/changelog.mdx")
    assert "Batches run several test sets." in docs and "Add batches" not in docs
    assert docs.count("## [0.2.0]") == 1
    platform = _entry(repo.read("CHANGELOG.md"))
    assert platform.count(changelog.SUMMARY_HEADING) == 1
    assert platform.count(UPGRADE_NOTES_HEADING) == 1
    assert _check(repo)


def test_an_update_with_nothing_new_changes_nothing(repo, monkeypatch, tmp_path):
    _release(repo)
    output = tmp_path / ".git" / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))

    assert ReleaseProcessor(repo.path, gemini_api_key="key").update_notes()

    assert repo.git("status", "--porcelain") == ""
    assert not output.exists()


def test_a_lost_entry_stops_the_update_and_the_check(repo):
    path = f"{BACKEND}/CHANGELOG.md"
    before = repo.read(path)
    _release(repo)
    repo.commit("Resolve a conflict the wrong way", **{path: before})

    assert not _check(repo)
    assert not ReleaseProcessor(repo.path, gemini_api_key="key").update_notes()


def test_an_update_the_model_fails_on_is_not_kept(repo, monkeypatch, tmp_path):
    _release(repo)
    repo.commit("Add schedules (#3)", **{f"{BACKEND}/schedules.py": "new"})
    output = tmp_path / ".git" / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setattr(entries, "call_gemini_api", lambda *args, **kwargs: None)

    assert not ReleaseProcessor(repo.path, gemini_api_key="key").update_notes()
    assert not output.exists()


def test_the_docs_follow_a_corrected_changelog(repo):
    _release(repo)
    _replace(repo, f"{BACKEND}/CHANGELOG.md", "Add batches.", "Batches run several test sets.")
    repo.commit("Correct the notes")
    assert not _check(repo)

    _update(repo)

    assert "Batches run several test sets." in repo.read("docs/content/changelog.mdx")
    assert _check(repo)


def test_a_breaking_change_waits_for_an_approval_of_these_notes(repo, monkeypatch):
    approved = []
    monkeypatch.setattr(processor, "team_approvals", lambda root: approved)
    repo.commit("Remove groups (#3)", **{f"{BACKEND}/groups.py": "gone"})
    release = _release(repo)
    assert "Remove groups." in release._to_read()
    assert not _check(repo)

    approved.append(repo.git("rev-parse", "HEAD"))
    assert _check(repo)

    # Something new that nobody has to read keeps the approval
    repo.commit("Add schedules (#4)", **{f"{BACKEND}/schedules.py": "new"})
    _update(repo)
    assert _check(repo)

    # So does having less to read
    path = f"{BACKEND}/CHANGELOG.md"
    _replace(repo, path, "- Remove groups. (#3)\n", "")
    _update_after(repo, "Correct the notes")
    assert _check(repo)

    repo.commit("Remove tags (#5)", **{f"{BACKEND}/tags.py": "gone"})
    _update(repo)
    assert not _check(repo)
    approved.append(repo.git("rev-parse", "HEAD"))
    assert _check(repo)


def test_a_break_only_the_code_shows_reaches_the_notes(repo, monkeypatch):
    found = [Break("GET /runs", "API route removed")]
    monkeypatch.setattr(processor, "component_breaks", lambda root, name, tag: found[:])

    def model(api_key, prompt, max_tokens=None, schema=None, model=None):
        if schema is BREAK_SCHEMA:
            return {"reason": "", "affects_readers": True, "text": "`GET /runs` is gone."}
        return _model(api_key, prompt, schema=schema)

    monkeypatch.setattr(entries, "call_gemini_api", model)
    release = _release(repo)

    path = f"{BACKEND}/CHANGELOG.md"
    assert "### Breaking Changes\n\n- `GET /runs` is gone.\n" in _entry(repo.read(path))
    assert "`GET /runs` is gone." in release._to_read()

    repo.commit("Add schedules (#3)", **{f"{BACKEND}/schedules.py": "new"})
    _update(repo)
    assert _entry(repo.read(path)).count("`GET /runs` is gone.") == 1


def test_a_comparison_that_fails_is_flagged(repo, monkeypatch):
    def fails(*args):
        raise RuntimeError("griffe is missing")

    monkeypatch.setattr(processor, "component_breaks", fails)
    _release(repo)
    assert "CHECK: comparing it failed" in repo.read(f"{BACKEND}/CHANGELOG.md")


def test_a_removed_setting_gets_an_upgrade_step(repo):
    repo.commit("Add a key (#3)", **{".env.example": "OLD_KEY=1\n"})
    repo.git("tag", "-f", "v0.1.0")
    repo.commit("Drop a key (#4)", **{".env.example": "\n"})
    _release(repo)
    steps = changelog.upgrade_notes_for(repo.read("CHANGELOG.md"), "0.2.0")
    assert "OLD_KEY" in steps


def test_only_team_members_can_approve(monkeypatch, tmp_path):
    def review(login, role, state, commit):
        return {
            "author": {"login": login},
            "authorAssociation": role,
            "state": state,
            "commit": {"oid": commit},
        }

    reviews = [
        review("bot", "NONE", "APPROVED", "a"),
        review("ann", "MEMBER", "APPROVED", "b"),
        review("ann", "MEMBER", "COMMENTED", "c"),
        review("bo", "MEMBER", "APPROVED", "d"),
        review("bo", "MEMBER", "CHANGES_REQUESTED", "e"),
    ]
    answer = subprocess.CompletedProcess([], 0, json.dumps({"reviews": reviews}), "")
    monkeypatch.setattr(git_ops.subprocess, "run", lambda *args, **kwargs: answer)

    assert git_ops.team_approvals(tmp_path) == ["b"]


def test_the_check_passes_when_a_failed_publish_is_run_again(repo):
    _release(repo)
    repo.commit("Add schedules (#3)", **{f"{BACKEND}/schedules.py": "new"})
    repo.git("tag", "v0.2.0")
    assert _check(repo)


def test_an_entry_the_code_contradicts_is_corrected_or_flagged(repo, monkeypatch):
    """`old_groups` never shipped, so no reader can be told it was removed."""
    monkeypatch.setattr(processor, "team_approvals", lambda root: [])
    repo.commit("Removed `old_groups` (#3)", **{f"{BACKEND}/groups.py": "def new_groups(): ..."})
    corrections = iter(["Added `new_groups`."])

    def model(api_key, prompt, max_tokens=None, schema=None, model=None):
        if "can't be found in the code" in prompt:
            text = next(corrections, "Removed `old_groups`.")
            return {"section": "Added", "text": text}
        return _model(api_key, prompt, schema=schema)

    monkeypatch.setattr(entries, "call_gemini_api", model)
    changes_now = collect_changes(repo.path, "v0.1.0", [BACKEND])
    checker = ClaimChecker(repo.path, "v0.1.0", [BACKEND])
    write = lambda: write_entries("key", "backend", changes_now, "", "- TODO", checker).text  # noqa: E731

    assert "- Added `new_groups`. (#3)" in write()
    assert "- Removed `old_groups`. (#3) <!-- CHECK: old_groups is not in v0.1.0" in write()


def test_names_are_looked_up_in_the_last_release(repo):
    """A method counts for its own class: `Sets.rescore` says nothing about `Traces.rescore`."""
    code = "class Sets:\n    limit: int = 1\n    KIND = 'a'\n\n    def rescore(self): ...\n"
    repo.commit("Add sets (#3)", **{f"{BACKEND}/sets.py": code})
    repo.git("tag", "v0.1.1")
    code += "\n\nclass Traces:\n    def rescore(self): ...\n\n\nclass NewThing: ...\n"
    repo.commit("Add traces (#4)", **{f"{BACKEND}/sets.py": code})
    checker = ClaimChecker(repo.path, "v0.1.1", [BACKEND])

    said = checker.history(
        "Sets.rescore(), `Sets.limit`, Sets.KIND, `Traces.rescore()`, `NewThing`"
    )

    assert said == (
        "In the last release: Sets.KIND, Sets.limit, Sets.rescore. "
        "Not in the last release: NewThing, Traces.rescore."
    )
    assert checker.shipped_line("-    def rescore(self): ...")
    assert not checker.shipped_line("+class NewThing: ...")


def test_a_flagged_entry_is_shown_and_its_note_is_not_published(repo):
    release = _release(repo)
    path = f"{BACKEND}/CHANGELOG.md"
    _replace(repo, path, "- Add batches. (#2)", "- Add batches. (#2) <!-- CHECK: x is not in y -->")

    assert "**Check:** x is not in y" in release._to_read()
    assert "CHECK" not in publish.get_changelog_content(repo.path / path)
    assert "CHECK" not in changelog.extract_release_notes(repo.read(path), "0.2.0")


def test_a_corrected_entry_updates_its_github_release(repo, monkeypatch):
    path = "sdk/CHANGELOG.md"
    text = "# Log\n\n## [Unreleased]\n\n## [0.2.0] - 2026-01-02\n\n- Wrong\n\n"
    text += "## [0.1.0] - 2026-01-01\n\n- Old\n"
    base = repo.commit("Release notes", **{path: text})
    repo.write(
        path,
        text.replace("Wrong", "Right").replace(
            "## [0.2.0]", "## [0.3.0] - 2026-01-03\n\n- New\n\n## [0.2.0]"
        ),
    )
    calls = []
    real = subprocess.run

    def run(command, **kwargs):
        if command[0] != "gh":
            return real(command, **kwargs)
        calls.append((command[3], kwargs["input"]))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(publish.subprocess, "run", run)

    assert publish.sync_releases(repo.path, base)
    assert calls == [("sdk-v0.2.0", "- Right")]


def test_an_update_keeps_upgrade_steps_and_numbers_new_ones_after_them(repo):
    repo.commit("Add a queue (#3)", **{COMPOSE: "queue"})
    _release(repo)
    assert "1. Do what Add a queue (#3) asks." in _entry(repo.read("CHANGELOG.md"))
    repo.commit("Add a port (#4)", **{COMPOSE: "port"})
    assert not _check(repo)

    _update(repo)

    steps = changelog.upgrade_notes_for(repo.read("CHANGELOG.md"), "0.2.0")
    assert steps == "1. Do what Add a queue (#3) asks.\n2. Do what Add a port (#4) asks."


def test_a_breaking_change_the_docs_draft_leaves_out_is_added(repo):
    repo.commit("Remove groups (#3)", **{f"{BACKEND}/groups.py": "gone"})
    processor = _release(repo)

    docs = repo.read("docs/content/changelog.mdx")
    assert "### Breaking Changes\n\n- Remove groups.\n" in docs
    assert any("breaking changes were added" in line for line in processor.review["docs"])


def test_a_change_in_no_changelog_is_shown_to_the_reviewer(repo):
    repo.commit("Change the proxy (#3)", **{"apps/proxy/a.py": "new"})
    repo.commit("Change a test (#4)", **{"tests/test_a.py": "new"})
    processor = _release(repo)
    assert processor.review["in no changelog of this release"] == ["#3 Change the proxy (#3)"]


def test_a_cherry_picked_fix_is_not_released_twice(repo):
    fix = repo.commit("Fix a crash (#3)", **{f"{BACKEND}/fix.py": "fixed"})
    repo.git("checkout", "-q", "-b", "hotfix/crash", "v0.1.0")
    repo.git("cherry-pick", fix)
    repo.git("tag", "v0.1.1")
    repo.git("checkout", "-q", "main")
    # How a squashed release lands on main: one commit with work that is already out
    repo.commit("Release: platform: v0.1.0 -> v0.1.1 (#4)", **{f"{BACKEND}/fix.py": "fixed more"})

    subjects = [s for _, s in list_commits(repo.path, get_last_tag("backend"), [BACKEND])]

    assert subjects == ["Add batches (#2)"]


def test_a_hotfix_starts_from_the_version_before_it(repo):
    repo.git("tag", "v0.2.0")
    repo.git("tag", "v0.10.0")
    assert get_last_tag("platform") == "v0.10.0"
    assert get_last_tag("platform", before="0.2.1") == "v0.2.0"
    assert get_last_tag("backend", before="0.2.0") == "v0.1.0"
    assert get_last_tag("sdk") is None


def test_code_shipped_with_a_component_belongs_in_its_changelog(repo):
    repo.commit("Count tokens (#3)", **{"packages/rhesis/src/tokens.py": "new"})
    found = collect_changes(repo.path, "v0.1.0", get_component_paths("sdk"))
    assert [c.name for c in found] == ["#3"]
    assert "packages/rhesis/src/tokens.py" in found[0].diff


def test_deployment_files_come_first_in_a_diff(repo):
    repo.commit("Change much (#3)", **{COMPOSE: "queue", "apps/a.py": "new"})
    change = collect_changes(repo.path, "v0.1.0", DEPLOYED_PATHS)[-1]
    assert change.configures_deployment
    assert 0 < change.diff.index(f"b/{COMPOSE}") < change.diff.index("b/apps/a.py")
    assert change.diff.count(f"diff --git a/{COMPOSE}") == 1


def test_changelogs_are_not_evidence(repo):
    path = f"{BACKEND}/CHANGELOG.md"
    repo.commit("Document batches (#3)", **{path: "- old claim"})
    repo.commit("Add tags (#4)", **{path: "- old claim 2", f"{BACKEND}/tags.py": "new"})

    found = collect_changes(repo.path, "v0.1.0", [BACKEND])

    assert [c.name for c in found] == ["#2", "#4"]
    assert all("old claim" not in c.diff for c in found)


def _change(number: int, diff: str = "diff") -> Change:
    return Change(f"{number:040}", f"Change {number}", f"Change {number}", [], diff, pr=number)


def _merging(answer, leave_out=True):
    def model(api_key, prompt, max_tokens=None, schema=None, model=None):
        if schema is CONFIRM_SCHEMA:
            return {"only_in_this_entry": "nothing", "leave_out": leave_out}
        return answer if schema is MERGE_SCHEMA else _model(api_key, prompt, schema=schema)

    return model


def test_merged_entries_keep_every_pull_request_and_forgotten_ones_stay(monkeypatch):
    answer = {
        "merged": [
            {"section": "Fixed", "text": "Both fixed.", "from": [0, 2]},
            {"section": "Added", "text": "Invented.", "from": [9]},
        ],
        "dropped": [{"entry": 3, "reason": "Never released."}],
    }
    monkeypatch.setattr(entries, "call_gemini_api", _merging(answer))

    written = write_entries(
        "key", "backend", [_change(n) for n in range(1, 5)], "", "- TODO", NoDoubts()
    )

    assert written.text == "### Added\n\n- Change 2. (#2)\n\n### Fixed\n\n- Both fixed. (#1, #3)"
    assert written.review == ["Left out (#4): Never released. Change 4."]


def test_an_entry_is_dropped_only_when_a_second_look_agrees(monkeypatch):
    answer = {"merged": [], "dropped": [{"entry": 0, "reason": "Repeats another one."}]}
    monkeypatch.setattr(entries, "call_gemini_api", _merging(answer, leave_out=False))

    written = write_entries(
        "key", "backend", [_change(1)], "### Added\n\n- Tags", "- TODO", NoDoubts()
    )

    assert "- Change 1. (#1)" in written.text
    assert written.review == []


def test_a_change_the_model_fails_on_is_named_in_a_placeholder(monkeypatch):
    def model(api_key, prompt, max_tokens=None, schema=None, model=None):
        return None if "Change 2" in prompt else _model(api_key, prompt, schema=schema)

    monkeypatch.setattr(entries, "call_gemini_api", model)

    written = write_entries(
        "key",
        "backend",
        [_change(1), _change(2)],
        "",
        changelog.placeholder_entry("backend"),
        NoDoubts(),
    )

    assert "by hand. (#2)" in written.text and "- Change 1. (#1)" in written.text


def test_without_a_model_upgrade_steps_are_a_placeholder_not_none(monkeypatch):
    monkeypatch.setattr(entries, "call_gemini_api", lambda *args, **kwargs: None)
    failed = changelog.placeholder_entry("the upgrade steps")

    assert write_upgrade_steps("", [], "", failed).text == ""
    assert write_upgrade_steps("", [_change(1)], "", failed).text.startswith("- TODO")


def test_both_parts_of_a_repeated_heading_survive_a_merge():
    merged = changelog.merge_entries("### Added\n\n- One\n\n### Added\n\n- Two", "### Fixed\n\n- X")
    assert merged == "### Added\n\n- One\n- Two\n\n### Fixed\n\n- X"


QUOTE = "+    timeout: float = 30"


def _review(
    monkeypatch, texts, found=None, better="new", repeats=(), checker=None, clashes=(), covered=True
):
    """Review entries about changes 1, 2, ... whose diffs all hold QUOTE."""
    answers = found or {}

    def model(api_key, prompt, max_tokens=None, schema=None, model=None):
        if schema is REVIEW_SCHEMA:
            text = re.search(r"^\[\w+\] (.+)$", prompt, re.M).group(1)
            fine = {"problem": "none", "explanation": "", "quote": "", "section": "Fixed"}
            return {**fine, "text": text, **answers.get(text, {})}
        if schema is CHOICE_SCHEMA:
            first = re.search(r"^A: \[\w+\] (.+)$", prompt, re.M).group(1)
            is_new = first not in texts
            return {"reason": "", "better": "A" if is_new == (better == "new") else "B"}
        if schema is LIST_SCHEMA:
            return {"repeats": list(repeats), "contradictions": list(clashes)}
        return {"only_in_this_entry": "nothing", "leave_out": covered}

    monkeypatch.setattr(entries, "call_gemini_api", model)
    written = [entries.Entry("Fixed", text, [f"#{n}"]) for n, text in enumerate(texts, 1)]
    made = [_change(n, diff=f"{QUOTE}\n") for n in range(1, len(texts) + 1)]
    return review("key", "rules", written, made, "", checker or NoDoubts())


def _finding(text, quote=QUOTE, problem="wrong_fact"):
    return {"problem": problem, "explanation": "The default is 30.", "quote": quote, "text": text}


def test_the_reviewer_corrects_what_it_can_prove(monkeypatch):
    found = {"It waits 60 s.": _finding("It waits 30 s.")}

    result = _review(monkeypatch, ["It waits 60 s.", "Right."], found)

    assert [e.text for e in result.entries] == ["It waits 30 s.", "Right."]
    assert result.entries[0].changes == ["#1"] and not result.entries[0].doubts
    assert "Before: It waits 60 s." in result.log[0]


@pytest.mark.parametrize(
    "answer",
    [None, "text", {"problem": "none"}, {**_finding("x"), "section": "Fixed", "problem": "?"}],
)
def test_an_incomplete_answer_leaves_the_entry_alone(monkeypatch, answer):
    monkeypatch.setattr(entries, "call_gemini_api", lambda *args, **kwargs: answer)
    entry = entries.Entry("Fixed", "It waits 30 s.", ["#1"])

    result = review("key", "rules", [entry], [_change(1)], "", NoDoubts())

    assert result.entries == [entry] and not entry.doubts and not result.log


def test_a_correction_without_proof_is_flagged_not_made(monkeypatch):
    found = {"It waits 60 s.": _finding("It waits 30 s.", quote="+ something not in the diff")}

    entry = _review(monkeypatch, ["It waits 60 s."], found).entries[0]

    assert entry.text == "It waits 60 s."
    assert "CHECK: the reviewer says wrong fact" in entry.line()


def test_the_writer_can_disagree_with_the_reviewer(monkeypatch):
    found = {"It waits 30 s.": _finding("It waits 60 s.")}

    result = _review(monkeypatch, ["It waits 30 s."], found, better="old")

    assert result.entries[0].text == "It waits 30 s." and not result.entries[0].doubts
    assert "the writer disagreed" in result.log[0]


class Knows(NoDoubts):
    """A checker for a release that has `new_name` and never shipped `draft_name`."""

    def not_released(self, new, old):
        return ["draft_name"] if "draft_name" in new else []

    def never_shipped(self, text):
        return ["draft_name"] if "draft_name" in text else []


def test_a_name_that_never_shipped_cannot_come_back(monkeypatch):
    renamed = "Added `new_name`."
    back = {renamed: _finding("Added `draft_name`.")}
    breaks = {renamed: _finding("Renamed.", problem="hidden_break")}
    breaks[renamed]["explanation"] = "`draft_name` was renamed."

    for found in (back, breaks):
        entry = _review(monkeypatch, [renamed], found, checker=Knows()).entries[0]
        assert entry.text == renamed and not entry.doubts


def test_a_made_up_entry_goes_only_when_another_tells_the_same(monkeypatch):
    """Another entry about the same pull request is not enough: it can tell something else."""
    found = {"Added streaming.": _finding("Added a timeout.", problem="invented")}
    texts = ["Added streaming.", "Unrelated."]

    told = _review(monkeypatch, texts, found, covered=True)
    assert [e.text for e in told.entries] == ["Unrelated."]

    new = _review(monkeypatch, texts, found, covered=False)
    assert [e.text for e in new.entries] == ["Added a timeout.", "Unrelated."]


class NothingShipped(NoDoubts):
    def shipped_line(self, line: str) -> bool:
        return False


def test_only_what_shipped_can_break(monkeypatch):
    text = "Added a list of conditions."
    found = {
        text: {
            **_finding("Takes a list now.", problem="hidden_break"),
            "section": "Breaking Changes",
        }
    }

    kept = _review(monkeypatch, [text], found, checker=NothingShipped())
    assert kept.entries[0].text == text and not kept.entries[0].doubts

    moved = _review(monkeypatch, [text], found)
    assert moved.entries[0].section == "Breaking Changes"


def test_repeats_go_and_contradictions_are_flagged(monkeypatch):
    # Each names the other: only one of them may go
    repeats = [{"entry": 0, "same_as": 1}, {"entry": 1, "same_as": 0}]
    clashes = [{"entry": 2, "with": "D"}]

    result = _review(monkeypatch, ["A", "B", "C", "D"], repeats=repeats, clashes=clashes)

    kept = [e.text for e in result.entries]
    assert len([t for t in kept if t in "AB"]) == 1
    assert "contradicts: D" in next(e for e in result.entries if e.text == "C").line()


def test_an_upgrade_step_already_written_is_left_out(monkeypatch):
    _review(monkeypatch, ["x"], repeats=[{"entry": 1, "same_as": -1}])

    steps, log = leave_out_repeated_steps(
        "key", ["New step", "Raise memory"], "1. Raise the memory."
    )

    assert steps == ["New step"] and len(log) == 1
