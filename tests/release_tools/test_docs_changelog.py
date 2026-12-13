"""Tests for the docs changelog draft added to the release tool."""

from pathlib import Path

import pytest
from release_tools.changelog import (
    DOCS_DRAFT_MARKER,
    NO_UPGRADE_NOTES,
    UNRELEASED_MARKER,
    UPGRADE_NOTES_HEADING,
    _docs_style_reference,
    docs_placeholder_entry,
    extract_release_notes,
    generate_docs_changelog_with_llm,
    update_docs_changelog,
    upgrade_notes_for,
)
from release_tools.config import COMPONENTS

pytestmark = pytest.mark.unit


def _docs_repo(tmp_path: Path, body: str = "# Rhesis Changelog\n\nIntro.\n\n") -> Path:
    path = tmp_path / "docs" / "content"
    path.mkdir(parents=True, exist_ok=True)
    changelog = path / "changelog.mdx"
    changelog.write_text(body)
    return changelog


def test_extract_release_notes_keeps_long_unreleased_and_new_version():
    text = (
        f"# Backend Changelog\n\n{UNRELEASED_MARKER}\n\n"
        + "Long hand-written note. " * 300
        + "\n\n## [0.22.0] - 2026-11-19\n\n### Added\n\n- New thing\n\n"
        "## [0.21.2] - 2026-11-17\n\n### Added\n\n- Old thing\n"
    )

    notes = extract_release_notes(text, "0.22.0")

    assert "Long hand-written note." in notes
    assert "New thing" in notes
    assert "Old thing" not in notes
    # The old 4000-character cap cut before the new version entry.
    assert len(notes) > 4000


def test_extract_release_notes_does_not_fall_back_to_an_old_release():
    text = (
        f"# Backend Changelog\n\n{UNRELEASED_MARKER}\n\n"
        "## [0.21.2] - 2026-11-17\n\n### Added\n\n- Old thing\n"
    )

    assert extract_release_notes(text, "0.22.0") == ""


def test_docs_style_reference_ends_at_the_second_version_heading(tmp_path):
    text = (
        "# Rhesis Changelog\n\nIntro.\n\n"
        "## [0.22.0] - 2026-11-19\n\n### Summary\n\nFull first entry.\n\n"
        "### Backend Highlights\n- Complete highlight\n\n"
        "## [0.21.2] - 2026-11-17\n\n### Summary\n\nOlder entry.\n"
    )
    (tmp_path / "docs" / "content").mkdir(parents=True, exist_ok=True)
    (tmp_path / "docs" / "content" / "changelog.mdx").write_text(text)

    style = _docs_style_reference(tmp_path)

    assert "Full first entry." in style
    assert "Complete highlight" in style
    assert "Older entry." not in style


def test_docs_prompt_only_contains_released_components(monkeypatch, tmp_path):
    from release_tools import changelog as changelog_mod

    captured = {}

    def fake_call(api_key, prompt, max_tokens=None):
        captured["prompt"] = prompt
        return "### Summary\n\nA focused release.\n"

    monkeypatch.setattr(changelog_mod, "call_gemini_api", fake_call)
    _docs_repo(tmp_path)

    body = generate_docs_changelog_with_llm(
        "key",
        "0.23.0",
        {
            "backend": "Backend added rate limits",
            "sdk": "SDK added retries",
        },
        tmp_path,
        {"backend": "0.23.0", "sdk": "0.23.0"},
    )

    assert body.startswith("### Platform Release")
    assert "- **Backend 0.23.0**" in body
    assert "- **SDK 0.23.0**" in body
    prompt = captured["prompt"]
    assert "Backend added rate limits" in prompt
    assert "SDK added retries" in prompt
    assert "### Backend Highlights" in prompt
    assert "### SDK Highlights" in prompt
    assert "Frontend Highlights" not in prompt
    assert "Polyphemus Highlights" not in prompt
    assert "Commits since" not in prompt


def test_docs_placeholder_is_visible_and_has_the_manifest():
    entry = docs_placeholder_entry({"backend": "0.23.0", "frontend": "0.23.0"}, "0.23.0")

    assert "### Platform Release" in entry
    assert "- **Backend 0.23.0**" in entry
    assert "- **Frontend 0.23.0**" in entry
    assert "TODO: changelog generation failed for docs changelog" in entry


def test_docs_uses_a_jsx_comment_for_mdx(tmp_path):
    changelog = _docs_repo(
        tmp_path,
        "# Rhesis Changelog\n\n## [0.22.0] - 2026-11-19\n\n- Old release\n",
    )

    assert update_docs_changelog("0.23.0", "### Summary\n\nNew\n", tmp_path)

    result = changelog.read_text()
    assert DOCS_DRAFT_MARKER in result
    assert "{/* TODO: review and edit this draft */}" in result
    assert "<!-- TODO" not in result
    assert result.index("## [0.23.0]") < result.index("## [0.22.0]")


def test_processor_only_reads_components_in_this_release(tmp_path, monkeypatch):
    from release_tools import changelog as changelog_mod
    from release_tools import processor as processor_mod

    _docs_repo(
        tmp_path,
        "# Rhesis Changelog\n\n## [0.22.0] - 2026-11-19\n\n- Old release\n",
    )
    for component in ("backend", "frontend", "sdk", "polyphemus"):
        config = COMPONENTS[component]
        path = tmp_path / config.changelog_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f"# Changelog\n\n{UNRELEASED_MARKER}\n\n### Added\n\n- {component} note\n\n"
            f"## [0.23.0] - 2026-11-27\n\n### Added\n\n- {component} release\n"
        )

    captured = {}

    def fake_generate(
        api_key, version, changelogs, repo_root, component_versions=None, upgrade_notes=""
    ):
        captured["changelogs"] = changelogs
        captured["versions"] = component_versions
        return "### Summary\n\nA focused release.\n"

    monkeypatch.setattr(changelog_mod, "generate_docs_changelog_with_llm", fake_generate)
    processor = processor_mod.ReleaseProcessor(tmp_path)
    processor.component_versions = {
        "platform": "0.23.0",
        "backend": "0.23.0",
        "frontend": "0.23.0",
        "sdk": "0.23.0",
    }

    assert processor._update_docs_changelog("0.23.0")
    assert set(captured["changelogs"]) == {"backend", "frontend", "sdk"}
    assert set(captured["versions"]) == {"backend", "frontend", "sdk"}
    # Polyphemus was not released and must not have its August notes fed to the model.
    assert "polyphemus" not in captured["changelogs"]
    assert "polyphemus" not in captured["versions"]


def test_processor_dry_run_does_not_call_the_model(tmp_path, monkeypatch):
    from release_tools import changelog as changelog_mod
    from release_tools import processor as processor_mod

    def fail(*args, **kwargs):
        raise AssertionError("dry run must not call Gemini")

    monkeypatch.setattr(changelog_mod, "generate_docs_changelog_with_llm", fail)
    processor = processor_mod.ReleaseProcessor(tmp_path, dry_run=True, gemini_api_key="key")
    processor.component_versions = {"platform": "0.23.0", "backend": "0.23.0"}

    assert processor._update_docs_changelog("0.23.0")


UPGRADE_LINK = "Read the upgrade steps in the [0.23.0 release notes]"


def _platform_changelog(steps: str) -> str:
    return (
        f"# Changelog\n\n{UNRELEASED_MARKER}\n\n"
        f"## [0.23.0] - 2026-11-27\n\n### Platform Release\n\n- **Backend 0.23.0**\n\n"
        f"{UPGRADE_NOTES_HEADING}\n\n{steps}\n\n### Summary of Changes\n\nSummary.\n\n"
        f"## [0.22.0] - 2026-11-19\n\n{UPGRADE_NOTES_HEADING}\n\n1. Old step.\n"
    )


def test_upgrade_notes_for_reads_this_versions_steps_only():
    text = _platform_changelog("1. Set `EMBEDDINGS_ENABLED=true`.")

    assert upgrade_notes_for(text, "0.23.0") == "1. Set `EMBEDDINGS_ENABLED=true`."
    assert upgrade_notes_for(text, "v0.23.0") == "1. Set `EMBEDDINGS_ENABLED=true`."
    assert upgrade_notes_for(text, "0.24.0") == ""


def test_upgrade_notes_for_treats_none_as_no_steps():
    assert upgrade_notes_for(_platform_changelog(NO_UPGRADE_NOTES), "0.23.0") == ""


@pytest.mark.parametrize(
    "model_body",
    [
        "### Summary\n\nA release.\n\n### Self-Hosting\n- Set `EMBEDDINGS_ENABLED=true`\n",
        "### Summary\n\nA release.\n",
    ],
    ids=["model-wrote-the-section", "model-left-it-out"],
)
def test_docs_draft_ends_with_the_upgrade_link(monkeypatch, tmp_path, model_body):
    from release_tools import changelog as changelog_mod

    captured = {}

    def fake_call(api_key, prompt, max_tokens=None):
        captured["prompt"] = prompt
        return model_body

    monkeypatch.setattr(changelog_mod, "call_gemini_api", fake_call)
    _docs_repo(tmp_path)

    body = generate_docs_changelog_with_llm(
        "key",
        "0.23.0",
        {"backend": "Backend notes"},
        tmp_path,
        {"backend": "0.23.0"},
        upgrade_notes="1. Set `EMBEDDINGS_ENABLED=true`.",
    )

    assert "1. Set `EMBEDDINGS_ENABLED=true`." in captured["prompt"]
    assert "### Self-Hosting" in captured["prompt"]
    assert body.count("### Self-Hosting") == 1
    assert body.rstrip().endswith("See [Upgrading](/self-hosting/upgrading).")
    assert UPGRADE_LINK in body


def test_docs_upgrade_link_goes_in_a_self_hosting_section_that_is_not_last():
    from release_tools.changelog import _with_self_hosting

    body = _with_self_hosting(
        "### Summary\n\nA release.\n\n### Self-Hosting\n- Step\n\n### SDK Highlights\n- Retries\n",
        "0.23.0",
    )

    assert body.count("### Self-Hosting") == 1
    assert body.index(UPGRADE_LINK) < body.index("### SDK Highlights")
    assert body.rstrip().endswith("- Retries")


def test_docs_style_reference_skips_an_unreviewed_draft(tmp_path):
    _docs_repo(
        tmp_path,
        f"# Rhesis Changelog\n\n{DOCS_DRAFT_MARKER}\n## [0.23.0] - 2026-11-27\n\n- Draft\n\n"
        "## [0.22.0] - 2026-11-19\n\n- Reviewed\n\n## [0.21.0] - 2026-11-01\n\n- Older\n",
    )

    reference = _docs_style_reference(tmp_path)

    assert "TODO" not in reference
    assert "Draft" not in reference
    assert "- Reviewed" in reference
    assert "Older" not in reference


def test_a_second_release_leaves_the_old_drafts_marker_on_it(tmp_path):
    changelog = _docs_repo(tmp_path, "# Rhesis Changelog\n\n## [0.23.0] - 2026-11-27\n\n- Old\n")

    assert update_docs_changelog("0.24.0", "### Summary\n\nFirst\n", tmp_path)
    assert update_docs_changelog("0.25.0", "### Summary\n\nSecond\n", tmp_path)

    lines = changelog.read_text().splitlines()
    for version in ("0.25.0", "0.24.0"):
        heading = next(i for i, line in enumerate(lines) if line.startswith(f"## [{version}]"))
        assert lines[heading - 1] == DOCS_DRAFT_MARKER
    assert changelog.read_text().count(DOCS_DRAFT_MARKER) == 2


def test_mdx_safe_escapes_jsx_characters_outside_code_only():
    from release_tools.changelog import _mdx_safe

    text = (
        "- PUT /test_results/{id} answers in <2s, see `GET /items/{id}`\n"
        "- Already \\{escaped\\}\n"
        "```json\n"
        '{"key": "<value>"}\n'
        "```"
    )

    assert _mdx_safe(text).splitlines() == [
        "- PUT /test_results/\\{id\\} answers in \\<2s, see `GET /items/{id}`",
        "- Already \\{escaped\\}",
        "```json",
        '{"key": "<value>"}',
        "```",
    ]


def test_docs_draft_escapes_the_models_braces(monkeypatch, tmp_path):
    from release_tools import changelog as changelog_mod

    monkeypatch.setattr(
        changelog_mod,
        "call_gemini_api",
        lambda *args, **kwargs: "### Backend Highlights\n\n- `GET /x/{id}` and /y/{id}\n",
    )
    _docs_repo(tmp_path)

    body = generate_docs_changelog_with_llm(
        "key", "0.24.0", {"backend": "Backend notes"}, tmp_path, {"backend": "0.24.0"}
    )

    assert "- `GET /x/{id}` and /y/\\{id\\}" in body


def test_docs_prompt_keeps_upgrade_steps_as_written(monkeypatch, tmp_path):
    from release_tools import changelog as changelog_mod

    captured = {}

    def fake_call(api_key, prompt, max_tokens=None):
        captured["prompt"] = prompt
        return "### Summary\n\nA release.\n"

    monkeypatch.setattr(changelog_mod, "call_gemini_api", fake_call)
    _docs_repo(tmp_path)

    generate_docs_changelog_with_llm(
        "key", "0.24.0", {"sdk": "SDK notes"}, tmp_path, {"sdk": "0.24.0"}, upgrade_notes="1. Step."
    )

    assert "add no version numbers" in captured["prompt"]


def test_docs_draft_has_a_blank_line_after_each_heading(monkeypatch, tmp_path):
    from release_tools import changelog as changelog_mod

    monkeypatch.setattr(
        changelog_mod,
        "call_gemini_api",
        lambda *args, **kwargs: "### Summary\nA release.\n### SDK Highlights\n- Retries\n",
    )
    _docs_repo(tmp_path)

    body = generate_docs_changelog_with_llm(
        "key", "0.24.0", {"sdk": "SDK notes"}, tmp_path, {"sdk": "0.24.0"}
    )

    assert "### Summary\n\nA release." in body
    assert "### SDK Highlights\n\n- Retries" in body


def test_docs_draft_has_no_self_hosting_without_steps(monkeypatch, tmp_path):
    from release_tools import changelog as changelog_mod

    captured = {}

    def fake_call(api_key, prompt, max_tokens=None):
        captured["prompt"] = prompt
        return "### Summary\n\nA release.\n"

    monkeypatch.setattr(changelog_mod, "call_gemini_api", fake_call)
    _docs_repo(tmp_path)

    body = generate_docs_changelog_with_llm(
        "key", "0.23.0", {"backend": "Backend notes"}, tmp_path, {"backend": "0.23.0"}
    )

    assert "Self-Hosting" not in captured["prompt"]
    assert "Self-Hosting" not in body


def test_docs_placeholder_links_the_upgrade_steps():
    entry = docs_placeholder_entry({"backend": "0.23.0"}, "0.23.0", "1. A step.")

    assert "### Self-Hosting" in entry
    assert UPGRADE_LINK in entry


def test_processor_passes_the_platform_upgrade_steps(tmp_path, monkeypatch):
    from release_tools import changelog as changelog_mod
    from release_tools import processor as processor_mod

    _docs_repo(tmp_path, "# Rhesis Changelog\n\n## [0.22.0] - 2026-11-19\n\n- Old release\n")
    (tmp_path / "CHANGELOG.md").write_text(_platform_changelog("1. Add the `trace-ingest` queue."))
    backend = tmp_path / COMPONENTS["backend"].changelog_path
    backend.parent.mkdir(parents=True, exist_ok=True)
    backend.write_text(f"# Changelog\n\n{UNRELEASED_MARKER}\n\n## [0.23.0] - 2026-11-27\n\n- A\n")

    captured = {}

    def fake_generate(*args, upgrade_notes="", **kwargs):
        captured["upgrade_notes"] = upgrade_notes
        return None

    monkeypatch.setattr(changelog_mod, "generate_docs_changelog_with_llm", fake_generate)
    processor = processor_mod.ReleaseProcessor(tmp_path)
    processor.component_versions = {"platform": "0.23.0", "backend": "0.23.0"}

    assert processor._update_docs_changelog("0.23.0")
    assert captured["upgrade_notes"] == "1. Add the `trace-ingest` queue."
    # The model did not run, so the placeholder still links the steps.
    assert UPGRADE_LINK in (tmp_path / "docs" / "content" / "changelog.mdx").read_text()
