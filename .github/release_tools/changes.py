"""
What each change in a release did: its commit message, pull request description and diff.
"""

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import List, Optional, Tuple

from release_tools.utils import warn

# The commits that write the notes. Their trailer names the last commit the notes cover.
NOTES_COMMITS = ("Prepare release", "Update release notes")
NOTES_TRAILER = "Release-notes-through"
# The release process's own commits. A squashed release holds work already in released notes.
RELEASE_COMMIT = re.compile(
    rf"^(Release: |Update release config|{'|'.join(NOTES_COMMITS)}|chore\(dev\): pin prd )"
)
PR_NUMBER = re.compile(r"\(#(\d+)\)$")

# Generated files, and changelogs: a change must be described from its code, not from old notes.
NOT_EVIDENCE = [
    ":(exclude,glob)**/CHANGELOG.md",
    ":(exclude,glob)**/changelog.mdx",
    ":(exclude,glob)**/uv.lock",
    ":(exclude,glob)**/package-lock.json",
    ":(exclude,glob)**/*.ipynb",
]
# What a self-hosted deployment is configured with, and the migrations it runs.
SELF_HOSTING_PATHS = [
    ":(glob)docker-compose*.yml",
    ".env.example",
    "charts/rhesis",
    "apps/backend/src/rhesis/backend/alembic/versions",
]
# Everything a deployment runs.
DEPLOYED_PATHS = [
    ".",
    *(f":(exclude){path}" for path in ("docs", "tests", "examples", "agents", "sdk", "penelope")),
    *(f":(exclude){path}" for path in (".github", ".claude", ".agents")),
]

MAX_MESSAGE_CHARS = 6_000
MAX_DESCRIPTION_CHARS = 12_000
MAX_FILES_CHARS = 4_000
# About 75k tokens. The largest change in 0.24.0 was half of this.
MAX_DIFF_CHARS = 300_000


@dataclass
class Change:
    sha: str
    subject: str
    message: str
    files: List[str] = field(default_factory=list)
    diff: str = ""
    pr: Optional[int] = None
    description: Optional[str] = None
    configures_deployment: bool = False

    @property
    def name(self) -> str:
        """How the notes refer to it: the pull request, or the commit when there is none."""
        return f"#{self.pr}" if self.pr else self.sha[:9]

    @property
    def too_large(self) -> bool:
        return len(self.diff) > MAX_DIFF_CHARS

    def evidence(self) -> str:
        """Everything known about the change, for a prompt."""
        shown = "\n".join(self.files)[:MAX_FILES_CHARS]
        diff = self.diff[:MAX_DIFF_CHARS]
        if self.too_large:
            diff += "\n[the rest of the diff is left out]"
        return (
            f"<commit_message>\n{self.message[:MAX_MESSAGE_CHARS]}\n</commit_message>\n"
            f"<description>\n{(self.description or 'none')[:MAX_DESCRIPTION_CHARS]}\n"
            f"</description>\n<files>\n{shown}\n</files>\n<diff>\n{diff}\n</diff>"
        )


def _git(repo_root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", *args], cwd=repo_root, capture_output=True, text=True, check=True, errors="replace"
    )
    return result.stdout


@lru_cache(maxsize=None)
def _pr_description(repo_root: Path, number: int) -> Optional[str]:
    """The description, or None when GitHub can't give it; the commit message then stands alone."""
    try:
        result = subprocess.run(
            ["gh", "pr", "view", str(number), "--json", "title,body"],
            cwd=repo_root,
            capture_output=True,
            text=True,
            check=True,
        )
        pr = json.loads(result.stdout)
    except (OSError, subprocess.CalledProcessError, ValueError):
        warn(f"No description for #{number}; using its commit message")
        return None
    return f"{pr['title']}\n\n{pr['body']}"


def list_commits(
    repo_root: Path, last_tag: Optional[str], paths: List[str], since: Optional[str] = None
) -> List[Tuple[str, str]]:
    """(sha, subject) of the commits to describe, oldest first.

    `since` leaves out what earlier notes of the same release already cover. A fix that was also
    cherry-picked into the last release is left out too: it has another sha here but the same
    pull request.
    """
    covered = [f"^{ref}" for ref in (last_tag, since) if ref]
    log = _git(
        repo_root,
        *("log", "--no-merges", "--reverse", "--format=%H %s", "HEAD", *covered),
        *("--", *paths, *NOT_EVIDENCE),
    )
    subjects = _git(repo_root, "log", "--format=%s", last_tag).splitlines() if last_tag else []
    released = {match.group(1) for subject in subjects if (match := PR_NUMBER.search(subject))}

    commits = []
    for line in log.splitlines():
        sha, _, subject = line.partition(" ")
        number = PR_NUMBER.search(subject)
        if RELEASE_COMMIT.match(subject) or (number and number.group(1) in released):
            continue
        commits.append((sha, subject))
    return commits


def collect_changes(
    repo_root: Path,
    last_tag: Optional[str],
    paths: List[str],
    since: Optional[str] = None,
) -> List[Change]:
    """The changes under `paths`, oldest first.

    A diff starts with SELF_HOSTING_PATHS, so a large change can't push them past MAX_DIFF_CHARS.
    """
    not_configuration = [
        path.replace(":(glob)", ":(exclude,glob)") if path[0] == ":" else f":(exclude){path}"
        for path in SELF_HOSTING_PATHS
    ]
    whole_repo = "." in paths

    def read(commit: Tuple[str, str]) -> Change:
        sha, subject = commit
        number = PR_NUMBER.search(subject)
        pr = int(number.group(1)) if number else None
        show = ("show", "--format=", sha, "--")
        configuration = _git(repo_root, *show, *SELF_HOSTING_PATHS) if whole_repo else ""
        rest = [*paths, *NOT_EVIDENCE, *(not_configuration if whole_repo else [])]
        return Change(
            sha=sha,
            subject=subject,
            message=_git(repo_root, "show", "-s", "--format=%B", sha).strip(),
            files=_git(repo_root, "show", "--format=", "--name-only", sha).splitlines(),
            diff=configuration + _git(repo_root, *show, *rest),
            pr=pr,
            description=_pr_description(repo_root, pr) if pr else None,
            configures_deployment=bool(configuration),
        )

    with ThreadPoolExecutor(8) as pool:
        return list(pool.map(read, list_commits(repo_root, last_tag, paths, since)))


def last_notes_commit(repo_root: Path, last_tag: Optional[str]) -> Optional[Tuple[str, str]]:
    """(the newest commit that wrote this release's notes, the last commit those notes cover)."""
    log = _git(
        repo_root,
        "log",
        f"--format=%H%x09%s%x09%(trailers:key={NOTES_TRAILER},valueonly,separator=%x20)",
        f"{last_tag}..HEAD" if last_tag else "HEAD",
    )
    for line in log.splitlines():
        sha, subject, through = line.split("\t")
        if subject in NOTES_COMMITS and through.strip():
            return sha, through.strip()
    return None


def file_at(repo_root: Path, commit: str, path: str) -> str:
    """A file's text at a commit, or "" when it isn't there."""
    try:
        return _git(repo_root, "show", f"{commit}:{path}")
    except subprocess.CalledProcessError:
        return ""
