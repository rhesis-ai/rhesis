"""
Main release processing logic for the Rhesis release tool.
"""

import json
from pathlib import Path
from typing import Dict

from release_tools.changelog import (
    generate_changelog_with_llm,
    placeholder_entry,
    read_unreleased,
    update_component_changelog,
    update_platform_changelog,
)
from release_tools.config import COMPONENTS, SET_VERSION, platform_followers
from release_tools.git_ops import create_release_branch, get_commits_since_tag, get_last_tag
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

            # Get commit history
            last_tag = get_last_tag(component)
            commits = get_commits_since_tag(component, last_tag)

            info(f"Last tag for {component}: {last_tag or '(none)'}")

            if commits:
                info(f"Found {len(commits)} commits since last release")
            else:
                info("No commits found since last release")

            # The platform changelog is written once, after every component
            if component != "platform":
                if not self._write_component_changelog(component, new_version, commits, last_tag):
                    return False

            info(f"Version and changelog updated for {component} v{new_version}")

            success(f"Completed release for {component} v{new_version}")
            print()

        # Handle platform changelog if platform was included
        if "platform" in self.component_bumps:
            platform_version = self.component_versions.get("platform")
            if platform_version:
                update_platform_changelog(
                    self.component_versions,
                    platform_version,
                    self.gemini_api_key,
                    self.repo_root,
                    self.dry_run,
                )

        return True

    def _write_component_changelog(
        self, component: str, new_version: str, commits: list, last_tag: str | None
    ) -> bool:
        handwritten = ""
        if component in COMPONENTS:
            handwritten = read_unreleased(self.repo_root / COMPONENTS[component].changelog_path)

        body = None
        if self.gemini_api_key:
            llm_content = generate_changelog_with_llm(
                self.gemini_api_key, component, new_version, commits, last_tag, handwritten
            )
            if llm_content:
                body = llm_content.strip()

        if body is None:
            body = placeholder_entry(component).rstrip()

        return update_component_changelog(
            component, new_version, body, self.repo_root, self.dry_run
        )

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
