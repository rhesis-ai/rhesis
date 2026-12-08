"""`set` releases a component at its repo version; `--publish --only` releases one component."""

import json

import pytest
from release_tools import cli, processor, publish
from release_tools.cli import parse_component_arguments
from release_tools.git_ops import generate_branch_name
from release_tools.processor import ReleaseProcessor
from release_tools.version import bump_version

pytestmark = pytest.mark.unit


def test_set_keeps_the_version():
    assert bump_version("0.24.0", "set") == "0.24.0"


def test_cli_parses_set_next_to_other_bumps():
    assert parse_component_arguments(["platform", "--minor", "sdk", "--set"]) == {
        "platform": "minor",
        "sdk": "set",
    }


def test_cli_rejects_an_unknown_bump(capsys):
    assert parse_component_arguments(["sdk", "--keep"]) == {}
    assert "--set" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("bumps", "branch"),
    [({"sdk": "set"}, "release/sdk-v0.24.0"), ({"platform": "set"}, "release/v0.24.0")],
)
def test_a_set_release_branch_is_named_after_the_repo_version(bumps, branch):
    assert generate_branch_name(bumps, lambda component: "0.24.0") == branch


def _set_processor(repo_root, monkeypatch, remote_tags):
    monkeypatch.setattr(processor, "get_current_version", lambda component, root: "0.24.0")
    monkeypatch.setattr(processor, "get_remote_tags", lambda: remote_tags)
    release = ReleaseProcessor(repo_root, dry_run=True, gemini_api_key="", no_branch=True)
    release.component_bumps = {"platform": "minor", "sdk": "set"}
    return release


def test_a_set_release_refuses_a_version_that_is_already_tagged(repo_root, monkeypatch, capsys):
    release = _set_processor(repo_root, monkeypatch, ["sdk-v0.23.1", "sdk-v0.24.0"])

    assert not release.set_versions_unreleased()
    assert "sdk-v0.24.0" in capsys.readouterr().out


def test_a_set_platform_release_refuses_its_existing_tag(repo_root, monkeypatch):
    release = _set_processor(repo_root, monkeypatch, ["v0.24.0"])
    release.component_bumps = {"platform": "set"}

    assert not release.set_versions_unreleased()


def test_a_set_platform_release_gives_its_followers_the_repo_version(repo_root, monkeypatch):
    platform_version = (repo_root / "VERSION").read_text().strip()
    release = ReleaseProcessor(repo_root, dry_run=True, gemini_api_key="", no_branch=True)
    release.component_bumps = {"platform": "set"}
    assert release.process_releases()

    assert release.component_versions == dict.fromkeys(
        ["platform", "backend", "frontend"], platform_version
    )


def test_a_set_release_goes_ahead_when_the_version_is_untagged(repo_root, monkeypatch):
    assert _set_processor(repo_root, monkeypatch, ["sdk-v0.23.1"]).set_versions_unreleased()


def test_a_set_release_refuses_when_the_remote_tags_cannot_be_read(repo_root, monkeypatch):
    assert not _set_processor(repo_root, monkeypatch, []).set_versions_unreleased()


def test_bumps_alone_never_read_the_remote_tags(repo_root, monkeypatch):
    def no_remote():
        raise AssertionError("only a set release checks the remote tags")

    monkeypatch.setattr(processor, "get_remote_tags", no_remote)
    release = ReleaseProcessor(repo_root, dry_run=True, gemini_api_key="", no_branch=True)
    release.component_bumps = {"sdk": "minor"}

    assert release.set_versions_unreleased()


def test_a_set_release_writes_the_repo_version_and_its_changelog(tmp_path, monkeypatch):
    (tmp_path / "sdk").mkdir()
    changelog = tmp_path / "sdk" / "CHANGELOG.md"
    changelog.write_text(
        "# Changelog\n\n## [Unreleased]\n\n- Hand-written\n\n## [0.23.1] - 2026-11-28\n\n- Old\n"
    )
    written = {}
    monkeypatch.setattr(processor, "get_current_version", lambda component, root: "0.24.0")
    monkeypatch.setattr(
        processor,
        "update_version_file",
        lambda component, version, root, dry_run: written.setdefault(component, version),
    )
    monkeypatch.setattr(processor, "get_last_tag", lambda component: "sdk-v0.23.1")
    monkeypatch.setattr(processor, "get_commits_since_tag", lambda component, tag: [])

    release = ReleaseProcessor(tmp_path, dry_run=False, gemini_api_key="", no_branch=True)
    release.component_bumps = {"sdk": "set"}
    assert release.process_releases()

    assert written == {"sdk": "0.24.0"}
    unreleased, released = changelog.read_text().split("## [0.24.0]")
    assert "Hand-written" not in unreleased and "Hand-written" in released
    with open("/tmp/version_changes.json") as f:
        assert json.load(f) == {"sdk": "v0.24.0 (set)"}


def test_publish_only_tags_just_that_component(repo_root, monkeypatch, capsys):
    monkeypatch.setattr(publish, "_on_release_branch", lambda: True)
    monkeypatch.setattr(
        publish, "get_components_version", lambda root: {"platform": "0.24.0", "sdk": "0.24.0"}
    )
    monkeypatch.setattr(publish, "get_remote_tags", lambda: ["v0.23.0"])

    assert publish.publish_releases(repo_root, dry_run=True, only="sdk")

    out = capsys.readouterr().out
    assert "sdk-v0.24.0" in out
    assert "  v0.24.0" not in out


def test_only_without_publish_is_refused(repo_root, monkeypatch):
    monkeypatch.setattr(cli, "find_repository_root", lambda: repo_root)
    monkeypatch.setattr("sys.argv", ["release", "--only", "sdk", "sdk", "--minor"])

    with pytest.raises(SystemExit) as exit_info:
        cli.main()
    assert exit_info.value.code == 1
