"""
Checks what a changelog entry says about names in the code, without a model.
"""

import ast
import re
import subprocess
from pathlib import Path
from typing import Iterator, List, Optional, Set

from release_tools.changes import NOT_EVIDENCE

# Ways an entry says that something from before is gone or has another name now.
OLD_NAME = re.compile(
    r"`([^`]+)`(?:,? and `([^`]+)`)? (?:is|are|was|were|has been|have been) "
    r"(?:now `|(?:now )?(?:removed|renamed|gone))"
    r"|\b[Rr]e(?:moved|named) (?:the )?`([^`]+)`"
    r"|no longer reads `([^`]+)`"
)


def _inline_names(text: str) -> Set[str]:
    """The names in a text, in backticks or not."""
    return {name for word in re.findall(r"[\w.]+", text) for name in _names(word)}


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

    def never_shipped(self, text: str) -> List[str]:
        """Names in the text that are in neither release, such as one a later change replaced."""
        if not self.last_tag:
            return []
        names = sorted(_inline_names(text))
        refs = (self.last_tag, "HEAD")
        return [n for n in names if not any(self._exists(n, ref, self.paths) for ref in refs)]

    def not_released(self, new: str, old: str) -> List[str]:
        """Names a correction brings in that are not in the component as it is released now."""
        names = sorted(_inline_names(new) - _inline_names(old))
        return [name for name in names if not self._exists(name, "HEAD", self.paths)]

    def shipped_line(self, line: str) -> bool:
        """Whether a line of a diff was in the component's code in the release before."""
        code = re.sub(r"^[+\- ]", "", line.strip("\n")).strip()
        if not self.last_tag or len(code) < 10:
            return False
        found = subprocess.run(
            [
                "git",
                "grep",
                "-q",
                "-F",
                "-e",
                code,
                self.last_tag,
                "--",
                *self.paths,
                *NOT_EVIDENCE,
            ],
            cwd=self.repo_root,
        )
        return found.returncode == 0

    def _members(self, owner: str, ref: str) -> Set[str]:
        """The methods and attributes a class defines itself at `ref`."""
        listed = subprocess.run(
            ["git", "grep", "-l", "-E", rf"^class {owner}[(:]", ref, "--", *self.paths],
            cwd=self.repo_root,
            capture_output=True,
            text=True,
        )
        names: Set[str] = set()
        for file in listed.stdout.splitlines():
            if not file.endswith(".py"):
                continue
            source = subprocess.run(
                ["git", "show", file], cwd=self.repo_root, capture_output=True, text=True
            ).stdout
            for node in ast.parse(source).body:
                if not (isinstance(node, ast.ClassDef) and node.name == owner):
                    continue
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        names.add(item.name)
                    elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
                        names.add(item.target.id)
                    elif isinstance(item, ast.Assign):
                        names.update(t.id for t in item.targets if isinstance(t, ast.Name))
        return names

    def history(self, text: str) -> str:
        """Which names in the text readers already had and which are new, for a prompt."""
        if not self.last_tag:
            return "Nothing was released before."
        members = set(re.findall(r"\b([A-Z]\w+)\.([A-Za-z_]\w+)", text))
        had = {
            f"{owner}.{member}": member in self._members(owner, self.last_tag)
            for owner, member in members
        }
        for name in _inline_names(text) - {part for pair in members for part in pair}:
            had[name] = self._exists(name, self.last_tag, self.paths)
        old = ", ".join(sorted(name for name, was in had.items() if was)) or "none"
        new = ", ".join(sorted(name for name, was in had.items() if not was)) or "none"
        return f"In the last release: {old}. Not in the last release: {new}."
