#!/usr/bin/env python3
"""Keep new Alembic migrations off live application code.

A migration is pinned to one point in the schema's history; the app it sits next to is
not. When a migration calls into ``rhesis.backend.app``, it runs whatever that code means
*today* against the tables as they stood *then*. Revision 77c1daaba46d did exactly that:
its backfill called a CRUD helper that selects a column added seven revisions later, so
every trace it touched failed and the upgrade wrote nothing.

Replaying the chain does not catch this. The backend suite already runs every revision on
an empty database, where a backfill that loops over organizations finds none and the bad
query never executes.

So this is a ratchet, not a cure. It compares the migrations on this branch against the
same directory on the base branch and fails only on one that newly reaches into the app.
Comparing rather than holding a list means fixing a migration needs no bookkeeping here:
it simply drops out, in the same commit that fixes it.

Used by the `migrations` job in .github/workflows/lint.yml.
Locally: BASE_REF=origin/main scripts/check-migration-imports.py
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from pathlib import Path

BANNED_ROOT = "rhesis.backend.app"

# Alembic's own autogenerate writes this import into every migration that creates a GUID
# column. It is a column type used in DDL, not behaviour applied to rows, so banning it
# would fail new tables rather than catch anything.
ALLOWED = frozenset({"rhesis.backend.app.models.guid"})

VERSIONS_DIR = "apps/backend/src/rhesis/backend/alembic/versions"


def _is_app(module: str) -> bool:
    if module in ALLOWED:
        return False
    return module == BANNED_ROOT or module.startswith(f"{BANNED_ROOT}.")


def app_imports(source: str, name: str) -> set[str]:
    """Modules under ``rhesis.backend.app`` that *source* imports, at any indent.

    Parsed rather than grepped: a deferred import inside the upgrade function is the usual
    shape and carries the same risk, and two forms a line-based search misses are common
    here, ``import rhesis.backend.app.models.guid`` and ``from rhesis.backend.app import
    models``.
    """
    try:
        tree = ast.parse(source, filename=name)
    except SyntaxError:
        # A migration that will not parse is someone else's failure to report.
        return set()

    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            # `from . import x` has no module; a relative import cannot reach the app.
            if node.level == 0 and node.module and _is_app(node.module):
                found.add(node.module)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if _is_app(alias.name):
                    found.add(alias.name)
    return found


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def offenders_at(ref: str | None, repo_root: Path) -> dict[str, set[str]]:
    """Migrations importing app code, on *ref*, or in the working tree when None."""
    found: dict[str, set[str]] = {}

    if ref is None:
        for path in sorted((repo_root / VERSIONS_DIR).glob("*.py")):
            imports = app_imports(path.read_text(), path.name)
            if imports:
                found[path.name] = imports
        return found

    listing = _git("ls-tree", "-r", "--name-only", ref, "--", VERSIONS_DIR)
    for rel in sorted(line for line in listing.splitlines() if line.endswith(".py")):
        name = Path(rel).name
        imports = app_imports(_git("show", f"{ref}:{rel}"), name)
        if imports:
            found[name] = imports
    return found


def main() -> int:
    repo_root = Path(_git("rev-parse", "--show-toplevel").strip())
    base_ref = os.environ.get("BASE_REF", "origin/main")

    head = offenders_at(None, repo_root)

    try:
        base = offenders_at(base_ref, repo_root)
    except subprocess.CalledProcessError:
        print(
            f"Could not read {VERSIONS_DIR} at {base_ref}. Fetch the base branch, or set "
            "BASE_REF to one this clone has.",
            file=sys.stderr,
        )
        return 1

    added = {name: mods for name, mods in head.items() if name not in base}

    if added:
        for name, modules in sorted(added.items()):
            print(f"{name} imports live application code:", file=sys.stderr)
            for module in sorted(modules):
                print(f"  {module}", file=sys.stderr)
        print(
            "\nA migration runs against old tables with today's code. Inline what it needs "
            "as SQL, or copy the few lines it uses into the migration.",
            file=sys.stderr,
        )
        return 1

    fixed = sorted(set(base) - set(head))
    for name in fixed:
        print(f"No longer reaches into the app: {name}")

    print(f"OK: no migration newly imports application code ({len(head)} pre-existing).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
