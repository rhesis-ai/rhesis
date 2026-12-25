#!/usr/bin/env python3
"""Fail while generated release notes still carry a marker meant for a person to clear.

The release tool writes changelogs with a model and leaves two kinds of marker behind: a draft
marker on each entry, asking someone to read what the model wrote, and a placeholder where
generation failed outright. Both are meant to be cleared before the release PR merges, and
nothing checked that they were. `placeholder_entry` says two releases shipped a placeholder
before anyone noticed, and 0.24.0 reached review with the draft marker still in place.

The markers are imported from the release tool, not copied, so they cannot drift apart.
"""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / ".github"))

from release_tools.changelog import (  # noqa: E402
    DOCS_DRAFT_MARKER,
    DRAFT_MARKER,
    placeholder_entry,
)
from release_tools.config import (  # noqa: E402
    COMPONENTS,
    DOCS_CHANGELOG,
    PLATFORM_CHANGELOG,
)

# "- TODO: changelog generation failed for X; ..." -- the part that does not vary.
GENERATION_FAILED = placeholder_entry("x").split(" for ")[0].removeprefix("- ").strip()


def markers_in(text: str) -> list[tuple[int, str, str]]:
    """Every marker in one changelog, as (line number, what it is, the line)."""
    found = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if DOCS_DRAFT_MARKER in line or DRAFT_MARKER in line:
            found.append((lineno, "an unreviewed draft marker", line.strip()))
        elif GENERATION_FAILED in line:
            found.append((lineno, "a failed generation placeholder", line.strip()))
        elif line.startswith(("<<<<<<< ", ">>>>>>> ")):
            found.append((lineno, "an unresolved merge conflict", line.strip()))
    return found


def changelog_paths() -> list[str]:
    paths = [PLATFORM_CHANGELOG, DOCS_CHANGELOG]
    paths += [c.changelog_path for c in COMPONENTS.values()]
    return sorted(set(paths))


def main() -> int:
    failed = []
    for rel in changelog_paths():
        path = REPO_ROOT / rel
        if not path.exists():
            continue
        for lineno, what, line in markers_in(path.read_text(encoding="utf-8")):
            failed.append((rel, lineno, what, line))

    if failed:
        print("Release notes still carry a marker meant to be cleared before merging:\n")
        for rel, lineno, what, text in failed:
            print(f"  {rel}:{lineno}  {what}")
            print(f"      {text}")
        print(
            "\nRead what the release tool generated, edit it, and delete the marker. "
            "A placeholder means generation failed and the section must be written by hand."
        )
        return 1

    print(f"OK: no unreviewed release-note markers ({len(changelog_paths())} changelogs checked).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
