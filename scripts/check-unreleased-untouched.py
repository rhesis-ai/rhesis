#!/usr/bin/env python3
"""Fail when a change adds text under [Unreleased] in a changelog the release tool writes.

Usage: check-unreleased-untouched.py <base commit>

Correcting released versions is fine, and so is a release moving entries out of [Unreleased].
"""

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / ".github"))

from release_tools.changelog import unreleased_in  # noqa: E402
from release_tools.changes import file_at  # noqa: E402
from release_tools.config import COMPONENTS, PLATFORM_CHANGELOG  # noqa: E402

HELP = """
Changelogs are written from pull requests when a release is cut, so two pull requests never
conflict over them. Please delete these lines, and make sure the pull request description says
what changes for users. Steps for self-hosters go in the description too, under
"### Upgrading a self-hosted deployment"."""


def added_lines(before: str, after: str) -> list[str]:
    """Lines under [Unreleased] in `after` that `before` doesn't have there."""
    known = set(unreleased_in(before).splitlines())
    return [line for line in unreleased_in(after).splitlines() if line and line not in known]


def main(base: str) -> int:
    failed = False
    for path in [PLATFORM_CHANGELOG, *(c.changelog_path for c in COMPONENTS.values())]:
        try:
            now = (REPO_ROOT / path).read_text(encoding="utf-8")
        except FileNotFoundError:
            continue
        for line in added_lines(file_at(REPO_ROOT, base, path), now):
            failed = True
            print(f"{path}: {line}")
    if failed:
        print(HELP)
        return 1
    print("OK: nothing was added under [Unreleased].")
    return 0


if __name__ == "__main__":
    # file_at reads a missing commit as an empty file, which would refuse every old entry.
    subprocess.run(["git", "cat-file", "-e", sys.argv[1]], cwd=REPO_ROOT, check=True)
    raise SystemExit(main(sys.argv[1]))
