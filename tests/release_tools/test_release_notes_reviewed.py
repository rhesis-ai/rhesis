"""The gate that keeps a generated release note from merging before someone has read it."""

import importlib.util
from pathlib import Path

import pytest
from release_tools.changelog import DOCS_DRAFT_MARKER, docs_placeholder_entry, placeholder_entry
from release_tools.config import COMPONENTS, DOCS_CHANGELOG, PLATFORM_CHANGELOG

pytestmark = pytest.mark.unit


def _check_module(repo_root: Path):
    path = repo_root / "scripts" / "check-release-notes-reviewed.py"
    spec = importlib.util.spec_from_file_location("check_release_notes_reviewed", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def check(repo_root: Path):
    return _check_module(repo_root)


def test_a_draft_marker_is_caught(check):
    found = check.markers_in(f"# Changelog\n\n{DOCS_DRAFT_MARKER}\n## [1.0.0] - 2026-01-01\n")
    assert [(lineno, what) for lineno, what, _ in found] == [(3, "an unreviewed draft marker")]


def test_a_failed_generation_placeholder_is_caught(check):
    found = check.markers_in(f"## [Unreleased]\n\n{placeholder_entry('backend')}")
    assert len(found) == 1
    assert found[0][1] == "a failed generation placeholder"


def test_the_docs_placeholder_is_caught_too(check):
    """`docs_placeholder_entry` wraps `placeholder_entry`, so the same substring must find it."""
    entry = docs_placeholder_entry({"backend": "1.0.0"}, "1.0.0")
    assert check.markers_in(entry), "the docs placeholder went unnoticed"


def test_reviewed_notes_pass(check):
    clean = "## [1.0.0] - 2026-01-01\n\n### Added\n\n- **A thing**: it works.\n"
    assert check.markers_in(clean) == []


def test_the_substring_it_matches_really_is_in_a_placeholder(check):
    """The script derives what it greps for; this fails if `placeholder_entry` is reworded."""
    assert check.GENERATION_FAILED in placeholder_entry("backend")
    assert check.GENERATION_FAILED in placeholder_entry("sdk")


def test_every_changelog_the_release_tool_writes_is_checked(check):
    """A new component must not quietly fall outside the gate."""
    checked = set(check.changelog_paths())
    assert PLATFORM_CHANGELOG in checked
    assert DOCS_CHANGELOG in checked
    for name, component in COMPONENTS.items():
        assert component.changelog_path in checked, f"{name} is not checked"
