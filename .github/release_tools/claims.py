"""
Checks what a changelog entry says about names in the code, without a model.
"""

import re
import subprocess
from pathlib import Path
from typing import Iterator, List, Optional

from release_tools.changes import NOT_EVIDENCE

# Ways an entry says that something from before is gone or has another name now.
OLD_NAME = re.compile(
    r"`([^`]+)`(?:,? and `([^`]+)`)? (?:is|are|was|were|has been|have been) "
    r"(?:now `|(?:now )?(?:removed|renamed|gone))"
    r"|\b[Rr]e(?:moved|named) (?:the )?`([^`]+)`"
    r"|no longer reads `([^`]+)`"
)


def _names(code: str) -> Iterator[str]:
    """Names in inline code that are specific enough to look up: snake_case and CamelCase."""
    called = re.split(r"[( =]", code)[0]
    for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]{3,}", called):
        if "_" in name.strip("_") or re.search(r"[a-z][A-Z]", name):
            yield name


class ClaimChecker:
    """Looks names up in the release before and in the code being released."""

    def __init__(self, repo_root: Path, last_tag: Optional[str], paths: List[str]):
        self.repo_root = repo_root
        self.last_tag = last_tag
        self.paths = paths

    def _exists(self, name: str, ref: str, paths: List[str]) -> bool:
        found = subprocess.run(
            ["git", "grep", "-q", "-F", "-w", "-e", name, ref, "--", *paths, *NOT_EVIDENCE],
            cwd=self.repo_root,
        )
        return found.returncode == 0

    def doubts(self, text: str) -> List[str]:
        """What the entry gets wrong about names, or nothing."""
        if not self.last_tag:
            return []
        old = {
            name
            for match in OLD_NAME.finditer(text)
            for code in match.groups()
            if code
            for name in _names(code)
        }
        found = [
            f"{name} is not in {self.last_tag}, so readers never had it"
            for name in sorted(old)
            if not self._exists(name, self.last_tag, self.paths)
        ]
        named = {name for code in re.findall(r"`([^`]+)`", text) for name in _names(code)}
        found += [
            f"{name} is not in the code"
            for name in sorted(named - old)
            if not any(self._exists(name, ref, ["."]) for ref in ("HEAD", self.last_tag))
        ]
        return found
