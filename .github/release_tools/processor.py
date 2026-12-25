"""
Main release processing logic for the Rhesis release tool.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from release_tools.changelog import (
    DOCS_COMPONENT_ORDER,
    docs_entry,
    docs_placeholder_entry,
    extract_release_notes,
    generate_docs_changelog_with_llm,
    placeholder_entry,
    read_unreleased,
    reopen_entry,
    update_component_changelog,
    update_docs_changelog,
    update_platform_changelog,
    upgrade_notes_for,
)
from release_tools.changes import (
    DEPLOYED_PATHS,
    SELF_HOSTING_PATHS,
    collect_changes,
    file_at,
    last_notes_commit,
    list_commits,
)
from release_tools.config import (
    COMPONENTS,
    PLATFORM_CHANGELOG,
    SET_VERSION,
    get_component_paths,
    platform_followers,
)
from release_tools.entries import write_entries, write_upgrade_steps
from release_tools.git_ops import create_release_branch, get_last_tag
from release_tools.publish import generate_tag_name, get_remote_tags
from release_tools.utils import check_prerequisites, error, info, log, success, warn
from release_tools.version import bump_version, get_current_version, update_version_file


class ReleaseProcessor:
    """Main release processing class"""

    def __init__(
        self,
        repo_root: Path,
        dry_run: bool = False,
        gemini_api_key: str = "",
        no_branch: bool = False,
    ):
        self.repo_root = repo_root
        self.dry_run = dry_run
        self.gemini_api_key = gemini_api_key
        self.no_branch = no_branch

        # Component versions and bumps
        self.component_versions: Dict[str, str] = {}
        self.component_bumps: Dict[str, str] = {}

        # What the model decided for each component, for the person reviewing the release
        self.review: Dict[str, List[str]] = {}

    def check_prerequisites(self) -> bool:
        """Check if all prerequisites are met"""
        success, api_key = check_prerequisites(self.repo_root, self.gemini_api_key)
        if success:
            self.gemini_api_key = api_key
        return success

    def set_versions_unreleased(self) -> bool:
        """Refuse a set release whose version is already tagged, so it is never published twice"""
        set_components = [c for c, bump in self.component_bumps.items() if bump == SET_VERSION]
        if not set_components:
            return True

        remote_tags = get_remote_tags()
        if not remote_tags:
            error("Could not read the remote tags to check the set versions are unreleased")
            return False

        tags = [
            generate_tag_name(c, get_current_version(c, self.repo_root)) for c in set_components
        ]
        tagged = [tag for tag in tags if tag in remote_tags]
        if tagged:
            error(f"Already released, so they cannot be set again: {', '.join(tagged)}")
            error("Bump them instead, or set a new version in the repo first.")
        return not tagged

    def create_release_branch(self) -> bool:
        """Create appropriate release branch based on components and versions"""
        return create_release_branch(
            self.component_bumps,
            lambda component: get_current_version(component, self.repo_root),
            self.dry_run,
        )

    @staticmethod
    def _in_canonical_order(versions: Dict[str, str]) -> Dict[str, str]:
        """Reorder versions to COMPONENTS order, platform first"""
        order = ["platform"] + list(COMPONENTS)
        return {name: versions[name] for name in order if name in versions}

    def _update_docs_changelog(self, platform_version: str) -> bool:
        """Draft the aggregated docs changelog from the components in this release."""
        if self.dry_run:
            info(f"Would generate docs changelog draft for platform v{platform_version}")
            return True

        component_versions = {
            component: self.component_versions[component]
            for component in DOCS_COMPONENT_ORDER
            if component in self.component_versions
        }
        component_changelogs = {}
        for component, version in component_versions.items():
            config = COMPONENTS.get(component)
            if config is None:
                continue
            path = self.repo_root / config.changelog_path
            if not path.exists():
                warn(f"No changelog for {component}; leaving it out of the docs draft")
                continue
            notes = extract_release_notes(path.read_text(), version)
            if notes:
                component_changelogs[component] = notes
            else:
                warn(f"No Unreleased or {version} notes for {component} in the docs draft")

        # update_platform_changelog has just moved the upgrade steps into this version's entry.
        platform_changelog = self.repo_root / PLATFORM_CHANGELOG
        upgrade_notes = (
            upgrade_notes_for(platform_changelog.read_text(), platform_version)
            if platform_changelog.exists()
            else ""
        )

        entry = generate_docs_changelog_with_llm(
            self.gemini_api_key,
            platform_version,
            component_changelogs,
            self.repo_root,
            component_versions,
            upgrade_notes=upgrade_notes,
            current=docs_entry(self.repo_root, platform_version),
            review=self.review.setdefault("docs", []),
        )
        if not entry:
            warn("Writing a visible TODO placeholder for the docs changelog")
            entry = docs_placeholder_entry(component_versions, platform_version, upgrade_notes)

        return update_docs_changelog(
            platform_version,
            entry,
            self.repo_root,
            self.dry_run,
        )

    def process_releases(self) -> bool:
        """Process all releases"""
        log("Starting release process...")
        version_changes = {}
        # First pass: collect current versions and calculate new versions
        for component, bump_type in self.component_bumps.items():
            current_version = get_current_version(component, self.repo_root)
            new_version = bump_version(current_version, bump_type)

            self.component_versions[component] = new_version

            info(f"Component: {component}")
            info(f"  Current version: {current_version}")
            info(f"  Bump type: {bump_type}")
            info(f"  New version: {new_version}")
            print()
            version_changes[component] = (
                f"v{new_version} (set)"
                if bump_type == SET_VERSION
                else f"v{current_version} -> v{new_version}"
            )

        # Save version changes to a JSON file. This will be used to create the PR title and body in
        # the create-release.yml workflow. Platform followers are deliberately absent: they carry
        # the platform's number, so listing them would repeat it once per component.
        with open("/tmp/version_changes.json", "w") as f:
            json.dump(version_changes, f)

        # Platform followers take the platform's version rather than a bump of their own. Added
        # after version_changes above, and before the second pass below, so they still get their
        # version file and changelog written like any other component.
        platform_version = self.component_versions.get("platform")
        if platform_version:
            for component in platform_followers():
                self.component_versions[component] = platform_version
                info(f"Component: {component} (follows platform)")
                info(f"  Version: {platform_version}")
                print()
            # Canonical order, so the platform changelog's sections don't reshuffle from release to
            # release depending on which components were bumped
            self.component_versions = self._in_canonical_order(self.component_versions)

        if self.dry_run:
            warn("DRY RUN MODE - No changes will be made")
            print()

        # Second pass: update versions and changelogs
        for component, new_version in self.component_versions.items():
            log(f"Processing release for {component} v{new_version}...")

            # Update version files
            if not update_version_file(
                component,
                new_version,
                self.repo_root,
                self.dry_run,
            ):
                return False

            success(f"Updated the version of {component} to v{new_version}")
            print()

        return self._write_notes()

    def _write_notes(self, since: Optional[str] = None) -> bool:
        """Write every changelog of this release, from the changes after `since` if it is given."""
        for component in self.component_versions:
            if component != "platform" and not self._write_component_changelog(component, since):
                return False

        # The platform and docs entries sum up the component changelogs, so they come last.
        platform_version = self.component_versions.get("platform")
        if platform_version:
            update_platform_changelog(
                self.component_versions,
                platform_version,
                self.gemini_api_key,
                self.repo_root,
                self.dry_run,
                upgrade_notes=self._upgrade_steps(since),
            )
            if not self._update_docs_changelog(platform_version):
                warn("Docs changelog draft was not written; continuing with the release")

        self._write_review()
        return True

    def _base_tag(self, component: str) -> Optional[str]:
        return get_last_tag(component, before=self.component_versions[component])

    def _upgrade_steps(self, since: Optional[str]) -> str:
        """What self-hosters have to do, across the whole repository."""
        if self.dry_run:
            return ""
        path = self.repo_root / PLATFORM_CHANGELOG
        handwritten = upgrade_notes_for(path.read_text(), "Unreleased")
        changes = collect_changes(self.repo_root, self._base_tag("platform"), DEPLOYED_PATHS, since)
        written = write_upgrade_steps(
            self.gemini_api_key, changes, handwritten, placeholder_entry("the upgrade steps")
        )
        self.review["self-hosting"] = written.review

        noted = [f"{path}/" for c in self.component_versions for path in get_component_paths(c)]
        self.review["in no changelog of this release"] = [
            f"{c.name} {c.subject}"
            for c in changes
            if not any(file.startswith(tuple(noted)) for file in c.files)
        ]
        return written.text

    def _write_review(self) -> None:
        """Save the model's decisions, for the workflow to put in the pull request."""
        lines = []
        for name, decisions in self.review.items():
            if decisions:
                lines += [f"{name}:", *(f"- {' '.join(d.split())}" for d in decisions), ""]
        Path("/tmp/release_review.txt").write_text("\n".join(lines))

    def _write_component_changelog(self, component: str, since: Optional[str]) -> bool:
        changes = collect_changes(
            self.repo_root, self._base_tag(component), get_component_paths(component), since
        )
        info(f"{component}: {len(changes)} changes to describe")
        path = self.repo_root / COMPONENTS[component].changelog_path
        if self.dry_run:
            for change in changes:
                info(f"  {change.name} {change.subject}")
            return True

        version = self.component_versions[component]
        was_draft = reopen_entry(path, version) if since else True
        written = write_entries(
            self.gemini_api_key,
            component,
            changes,
            read_unreleased(path),
            placeholder_entry(component),
        )
        self.review[component] = written.review
        return update_component_changelog(
            component,
            version,
            written.text,
            self.repo_root,
            draft=bool(was_draft or written.text),
        )

    def _load_open_release(self) -> bool:
        """Set the versions this branch is about to release: the ones with notes and no tag yet."""
        for component in ["platform", *COMPONENTS]:
            version = get_current_version(component, self.repo_root)
            path = COMPONENTS[component].changelog_path if component != "platform" else None
            text = (self.repo_root / (path or PLATFORM_CHANGELOG)).read_text()
            # The newest tag up to and including this version
            newest = get_last_tag(component, before=f"{version}.0") or ""
            if f"## [{version}]" in text and not newest.endswith(f"v{version}"):
                self.component_versions[component] = version
        return bool(self.component_versions)

    def _last_notes(self) -> Optional[Tuple[str, str]]:
        written = last_notes_commit(
            self.repo_root, self._base_tag(next(iter(self.component_versions)))
        )
        if written is None:
            error("No commit on this branch says what its release notes cover")
        return written

    def update_notes(self) -> bool:
        """Add what landed since the notes were written, and redraft what sums them up."""
        if not self.check_prerequisites():
            return False
        if not self._load_open_release():
            error("No version here is waiting to be released. Run this on a release branch.")
            return False
        written = self._last_notes()
        if written is None:
            return False
        if "platform" in self.component_versions and not self.dry_run:
            reopen_entry(self.repo_root / PLATFORM_CHANGELOG, self.component_versions["platform"])
        return self._write_notes(since=written[1])

    def check_notes(self) -> bool:
        """Whether the notes cover every change, and the docs were drafted from their final text."""
        if not self._load_open_release():
            info("Every version here is already tagged, so its notes are out")
            return True
        written = self._last_notes()
        if written is None:
            return False
        notes_commit, through = written

        problems = []
        for component, version in self.component_versions.items():
            platform = component == "platform"
            paths = SELF_HOSTING_PATHS if platform else get_component_paths(component)
            late = list_commits(self.repo_root, self._base_tag(component), paths, since=through)
            problems += [f"{component}: not in the notes yet: {subject}" for _, subject in late]
            if platform or "platform" not in self.component_versions:
                continue
            path = COMPONENTS[component].changelog_path
            drafted_from = file_at(self.repo_root, notes_commit, path)
            now = (self.repo_root / path).read_text()
            if extract_release_notes(drafted_from, version) != extract_release_notes(now, version):
                problems.append(f"{path} was edited after the docs changelog was drafted from it")

        for problem in problems:
            error(problem)
        if problems:
            info(
                "Run '[Release] Update release notes' on this branch, then review what it changed."
            )
            return False
        success("The release notes cover every change on this branch")
        return True

    def run(self, component_bumps: Dict[str, str]) -> bool:
        """Main entry point"""
        self.component_bumps = component_bumps

        if not self.check_prerequisites():
            return False

        if not self.set_versions_unreleased():
            return False

        # Create release branch if needed (unless --no-branch specified)
        if not self.no_branch:
            if not self.create_release_branch():
                return False

        log("Rhesis Platform Release Tool")
        log(f"Repository: {self.repo_root}")

        if self.dry_run:
            warn("Running in DRY RUN mode")

        print()

        if not self.process_releases():
            return False

        print()
        success("Release process completed! 🎉")

        return True
