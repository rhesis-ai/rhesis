"""`rhesis sync`: save the test sets kept in `.rhesis/test-sets/` on Rhesis. `rhesis run` does
the same first, so a run plays what the files say."""

from __future__ import annotations

import argparse
import sys
from http import HTTPStatus
from pathlib import Path
from typing import Any, Iterable

from rhesis.sdk.cli.common import Api, CliError, api_parent, counted, output
from rhesis.sdk.config import TEST_SET_SYNC_TIMEOUT
from rhesis.sdk.entities.test_set import TOO_OLD_FOR_FILES, TestSet, synced_versions
from rhesis.sdk.entities.test_set_yaml import TestSetFileError, requirement_definitions
from rhesis.sdk.repo_settings import SETTINGS_DIR, RepoSettings, resolve, run_git

TEST_SETS_DIR = f"{SETTINGS_DIR}/test-sets"


def test_set_files(settings: RepoSettings) -> dict[str, Path]:
    """The repository's test set files by key, which is the file's name."""
    folder = Path(settings.repo_root) / TEST_SETS_DIR
    files: dict[str, Path] = {}
    for path in sorted([*folder.glob("*.yaml"), *folder.glob("*.yml")]):
        if path.stem in files:
            raise CliError(
                f"{files[path.stem].name} and {path.name} in {TEST_SETS_DIR}/ are the same "
                "test set.",
                "Keep one of them.",
            )
        files[path.stem] = path
    return files


def sync_files(api: Api, files: dict[str, Path]) -> dict[str, dict[str, Any]]:
    """Rhesis's answer for each file. Every file is read before the first one is saved."""
    return {key: sync_test_set(api, key, test_set) for key, test_set in _read(files).items()}


def _read(files: dict[str, Path]) -> dict[str, TestSet]:
    """Every file's test set, or everything that is wrong with them. Asks Rhesis nothing."""
    test_sets, problems = {}, []
    for key, path in files.items():
        try:
            test_sets[key] = TestSet.from_yaml(path)
        except TestSetFileError as error:
            problems += error.problems
        except OSError as error:
            problems.append(f"{path}: {error.strerror}")
    if problems:
        raise CliError("\n".join(problems), "Fix the files. Nothing was saved on Rhesis.")
    _refuse_two_definitions(files, test_sets)
    return test_sets


def _refuse_two_definitions(files: dict[str, Path], test_sets: dict[str, TestSet]) -> None:
    """A requirement is one on Rhesis, so files that define the same one must agree."""
    said: dict[str, tuple[str, Any]] = {}
    problems = []
    for key, test_set in test_sets.items():
        for name, says in requirement_definitions(test_set).items():
            other, others = said.setdefault(name.casefold(), (key, says))
            if others != says:
                problems.append(
                    f"{files[other].name} and {files[key].name} define the requirement {name!r} "
                    "differently."
                )
    if problems:
        raise CliError(
            "\n".join(problems),
            "Give it the same description and metrics in both, or define it in one of them. "
            "Nothing was saved on Rhesis.",
        )


def sync_test_set(
    api: Api, key: str, test_set: TestSet, pulled_from: dict[str, Any] | None = None
) -> dict[str, Any]:
    body = test_set._sync_body()
    if pulled_from:
        body["pulled_from"] = pulled_from
    try:
        saved = api.request("POST", "/test_sets/sync", body, timeout=TEST_SET_SYNC_TIMEOUT)
    except CliError as error:
        if error.status == HTTPStatus.METHOD_NOT_ALLOWED:
            raise CliError(TOO_OLD_FOR_FILES) from error
        raise CliError(f"{key}: {error.message}", error.fix, error.code, error.status) from error
    for warning in saved.get("warnings") or []:
        print(f"Warning: {key}: {warning}", file=sys.stderr)
    return saved


def synced_line(saved: dict[str, Any], branch: str | None) -> str:
    counts = [_count(saved["tests"], "test")]
    of_requirements = [m for r in saved.get("requirements") or [] for m in r["metrics"]]
    if metrics := {m["id"]: m for m in [*saved["metrics"], *of_requirements]}:
        counts.append(_count(list(metrics.values()), "metric"))
    line = f"Synced {saved['key']}: {'; '.join(counts)}."
    return " ".join(filter(None, [line, not_shown_line(saved, branch)]))


def _count(versions: list[dict[str, Any]], what: str) -> str:
    new = sum(version["created"] for version in versions)
    return f"{counted(len(versions), what)}, {new} new or changed"


def not_shown_line(saved: dict[str, Any], branch: str | None) -> str | None:
    """Why the test set on Rhesis doesn't show what ``branch``, the one checked out, says."""
    if saved["shown"]:
        return None
    shown = saved.get("shown_branch")
    if shown and shown == branch:
        return (
            f"On Rhesis the test set stays as it was: it follows what is pushed to {shown}, and "
            "this checkout has changes that aren't, or is behind."
        )
    if shown:
        return (
            f"On Rhesis the test set still shows {shown}'s tests, until the default branch is "
            "synced. Runs here play this branch's."
        )
    return "On Rhesis the test set stays as it was until the default branch has the file."


def left_over_lines(api: Api, synced: Iterable[dict[str, Any]]) -> list[str]:
    """The repository's other test sets on Rhesis whose file is gone. Rhesis names the others
    only to a checkout that is up to date with the default branch."""
    others = {
        other["path"]: other["name"] for saved in synced for other in saved.get("other_files") or []
    }
    if not others:
        return []
    top = run_git(Path(api.settings.repo_root), "rev-parse", "--show-toplevel")
    if top is None or top.returncode != 0:
        return []
    return [
        f"{name!r} is still on Rhesis, but its file {path} is gone. If you renamed it, the new "
        "file is a test set of its own, without the earlier runs. Delete the old one on Rhesis "
        "if you no longer need it."
        for path, name in sorted(others.items())
        if not (Path(top.stdout.strip()) / path).exists()
    ]


def run_versions(saved: dict[str, Any]) -> dict[str, Any]:
    """The test set and versions for a run of what a sync saved."""
    return {"test_set_id": saved["id"], "versions": synced_versions(saved)}


def file_to_run(files: dict[str, Path], test_set: str | None) -> str | None:
    """The key of the file to run, given by its file name or the name in it; None when the run
    is of a test set made on Rhesis."""
    if test_set is not None:
        return test_set if test_set in files else _file_named(files, test_set)
    if len(files) > 1:
        raise CliError(
            f"{TEST_SETS_DIR}/ has {len(files)} test sets: {', '.join(files)}.",
            "Run again with --test-set <name>.",
        )
    return next(iter(files), None)


def _file_named(files: dict[str, Path], wanted: str) -> str | None:
    by_path = [key for key, path in files.items() if path.name == Path(wanted).name]
    if by_path:
        return by_path[0]
    named = []
    for key, path in files.items():
        try:
            if str(TestSet.from_yaml(path).name).casefold() == wanted.strip().casefold():
                named.append(key)
        except (TestSetFileError, OSError):
            continue  # told when the files are synced
    if len(named) > 1:
        raise CliError(
            f"{len(named)} files are named {wanted!r}: {', '.join(named)}.",
            "Run again with --test-set <file name>.",
        )
    return next(iter(named), None)


def cmd_sync(args: argparse.Namespace) -> None:
    settings = resolve()
    files = test_set_files(settings)
    if not files:
        raise CliError(
            f"No test sets in {TEST_SETS_DIR}/.", "Add one as a YAML file, such as refunds.yaml."
        )
    if args.check:
        checked = _read(files)
        output(
            args,
            [{"key": key, "tests": len(t.tests or [])} for key, t in checked.items()],
            *(
                f"{key}: {counted(len(t.tests or []), 'test')}, no problem"
                for key, t in checked.items()
            ),
        )
        return
    api = Api(settings)
    synced = list(sync_files(api, files).values())
    lines = [synced_line(saved, api.branch) for saved in synced]
    output(args, synced, *lines, *left_over_lines(api, synced))


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "sync",
        parents=[api_parent()],
        help=f"save the test sets in {TEST_SETS_DIR}/ on Rhesis (`run` does it for you)",
    )
    p.add_argument(
        "--check",
        action="store_true",
        help="only read the files and report mistakes; saves nothing and needs no sign-in",
    )
    p.set_defaults(func=cmd_sync)
