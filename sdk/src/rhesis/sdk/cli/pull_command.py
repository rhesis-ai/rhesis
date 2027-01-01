"""`rhesis pull`: turn a test set made on Rhesis into a file in `.rhesis/test-sets/`. It stays
the same test set there, with its runs, and changes through the file from then on."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

from rhesis.sdk.cli.common import Api, CliError, api_parent, counted, output
from rhesis.sdk.cli.sync_command import (
    TEST_SETS_DIR,
    not_shown_line,
    sync_test_set,
    test_set_files,
)
from rhesis.sdk.entities.requirement import Requirement
from rhesis.sdk.entities.test import KEY_HINT, Test, is_key
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.entities.test_set_yaml import key_from

PAGE = 100
LIST_THEM = "Run `rhesis tool list_test_sets` for their names."


def _is_id(text: str) -> bool:
    try:
        UUID(text)
    except ValueError:
        return False
    return True


def test_set_named(api: Api, name: str) -> dict[str, Any] | None:
    """The test set on Rhesis with this name, in any case. None when there is none."""
    quoted = name.strip().lower().replace("'", "''")
    query = urlencode({"$filter": f"tolower(name) eq '{quoted}'", "limit": PAGE})
    found = api.request("GET", f"/test_sets/?{query}")
    if len(found) > 1:
        ids = ", ".join(test_set["id"] for test_set in found)
        raise CliError(
            f"{len(found)} test sets are named {name!r}: {ids}.",
            "Run again with the id of one.",
        )
    return found[0] if found else None


def _find(api: Api, name_or_id: str) -> dict[str, Any]:
    if _is_id(name_or_id):
        return api.request("GET", f"/test_sets/{name_or_id}")
    if found := test_set_named(api, name_or_id):
        return found
    raise CliError(f"No test set is named {name_or_id!r} in this project.", LIST_THEM)


def _requirement(api: Api, requirement_id: str) -> dict[str, Any] | None:
    try:
        return api.request("GET", f"/requirements/{requirement_id}")
    except CliError as error:
        if error.status in (404, 410):  # deleted, and its tests still name it
            return None
        raise


def _requirements(api: Api, rows: list[dict[str, Any]], with_metrics: bool) -> list[Requirement]:
    """The requirements of the tests, without those another file defines. Their metrics only
    judge the tests of a test set that has none of its own, so for any other they stay out."""
    ids = dict.fromkeys(row["requirement_id"] for row in rows if row.get("requirement_id"))
    found = [row for requirement_id in ids if (row := _requirement(api, requirement_id))]
    return [
        Requirement(
            name=row["name"],
            description=row.get("description"),
            metrics=[metric["name"] for metric in row["metrics"]] if with_metrics else [],
        )
        for row in found
        if not row.get("kept_in_file") and (row.get("description") or with_metrics)
    ]


def _tests(api: Api, test_set_id: str) -> list[dict[str, Any]]:
    """Every test of the set, oldest first."""
    rows: list[dict[str, Any]] = []
    while True:
        query = urlencode(
            {"skip": len(rows), "limit": PAGE, "sort_by": "created_at", "sort_order": "asc"}
        )
        page = api.request("GET", f"/test_sets/{test_set_id}/tests?{query}")
        rows += page
        if len(page) < PAGE:
            return rows


def _new_file(api: Api, name: str, wanted: str | None) -> Path:
    key = wanted or key_from(name)
    if not is_key(key):
        raise CliError(
            f"{key!r} can't be the file's name." if key else f"{name!r} gives no file name.",
            f"Pass --as <name>: {KEY_HINT}.",
        )
    if key in (files := test_set_files(api.settings)):
        raise CliError(f"{TEST_SETS_DIR}/{files[key].name} is there already.", "Pass --as <name>.")
    return Path(api.settings.repo_root) / TEST_SETS_DIR / f"{key}.yaml"


def pull(api: Api, name_or_id: str, wanted: str | None = None) -> tuple[Path, dict[str, Any]]:
    """The new file, and Rhesis's answer to its first sync."""
    row = _find(api, name_or_id)
    path = _new_file(api, row["name"], wanted)
    test_rows = _tests(api, row["id"])
    tests = [Test.model_validate(test) for test in test_rows]
    metrics = api.request("GET", f"/test_sets/{row['id']}/metrics")
    stored = TestSet(
        name=row["name"],
        description=row.get("description"),
        metrics=[metric["name"] for metric in metrics],
        requirements=_requirements(api, test_rows, with_metrics=not metrics),
        tests=tests,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        try:
            stored.to_yaml(path)
            # Read back, so what is saved is what the file says.
            from_file = TestSet.from_yaml(path)
        except ValueError as error:
            raise CliError(f"This test set can't be kept as a file. {error}") from error
        ids = {new.key: old.id for new, old in zip(from_file.tests, tests, strict=True)}
        pulled_from = {"test_set_id": row["id"], "tests": ids}
        return path, sync_test_set(api, path.stem, from_file, pulled_from)
    except BaseException:
        # Without its rows on Rhesis, the next run would make a second test set of the file.
        path.unlink(missing_ok=True)
        raise


def cmd_pull(args: argparse.Namespace) -> None:
    api = Api()
    path, saved = pull(api, args.test_set, args.name)
    copied = sum(test["created"] for test in saved["tests"])
    output(
        args,
        saved,
        f"Wrote {TEST_SETS_DIR}/{path.name}: {counted(len(saved['tests']), 'test')}. "
        "Commit it, and change the test set there from now on.",
        f"{copied} of them also belong to another file's test set, so they start without past "
        "results here."
        if copied
        else None,
        not_shown_line(saved, api.branch),
    )


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser(
        "pull",
        parents=[api_parent()],
        help=f"keep a test set made on Rhesis as a file in {TEST_SETS_DIR}/",
        description="Write a test set made on Rhesis to a file, and change it there from then "
        "on. It keeps its runs and results.",
    )
    p.add_argument("test_set", metavar="<test set>", help="its name or id")
    p.add_argument(
        "--as", dest="name", metavar="<name>", help="the file's name (default: from its own name)"
    )
    p.set_defaults(func=cmd_pull)
