#!/usr/bin/env python3
"""Keep new Alembic migrations off live application code.

A migration is pinned to one point in the schema's history; the app it sits next to
is not. When a migration calls into ``rhesis.backend.app``, it runs whatever that
code means *today* against the tables as they stood *then*. Revision 77c1daaba46d
did exactly that: its backfill called a CRUD helper that selects a column added
seven revisions later, so every row it touched raised and the upgrade stalled.

Replaying the chain does not catch this. The backend suite already runs every
revision on an empty database, where a backfill that loops over organizations
finds none and the bad query never executes.

So this is a ratchet, not a cure. The migrations below already import app code and
are left alone; no new one may join them, and a file that stops importing has to
be removed from the list. Fixing one is the only way the list changes.

Used by the `migrations` job in .github/workflows/lint.yml.
Locally: scripts/check-migration-imports.py
"""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

BANNED_ROOT = "rhesis.backend.app"

# Alembic's own autogenerate writes this import into every migration that creates a
# GUID column. It is a column type used in DDL, not behaviour applied to rows, so
# banning it would fail new tables rather than catch anything.
ALLOWED = frozenset({"rhesis.backend.app.models.guid"})

VERSIONS_DIR = Path("apps/backend/src/rhesis/backend/alembic/versions")

# Migrations that already reach into the app. This list may only shrink.
KNOWN: frozenset[str] = frozenset(
    {
        "3f5954f6c374_calibrate_owasp_metric_rubrics.py",
        "41a9355b3991_add_polyphemus_model_to_existing_orgs.py",
        "554e3e207a3f_add_default_rhesis_embedding_model.py",
        "6a7b8c9d0e1f_fix_garak_metric_missing_fields.py",
        "77c1daaba46d_add_trace_usage_table.py",
        "a496337971e6_conversation_results_on_first_root.py",
        "b4e8d2f6a9c1_store_trace_enrichment_once.py",
        "b857edcac3c0_tag_owasp_metrics_and_behaviors.py",
        "d77f90f52389_set_nano_id_as_unique.py",
        "e4f5a6b7c8d9_resync_owasp_to_existing_orgs.py",
        "e8dd05d20cd0_add_default_rhesis_model_to_existing_.py",
    }
)


def app_imports(path: Path) -> set[str]:
    """Modules under ``rhesis.backend.app`` that *path* imports, at any indent.

    Parsed rather than grepped: a deferred import inside the upgrade function is
    the usual shape, and it carries exactly the same risk as a top-level one.
    """
    tree = ast.parse(path.read_text(), filename=str(path))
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


def _is_app(module: str) -> bool:
    if module in ALLOWED:
        return False
    return module == BANNED_ROOT or module.startswith(f"{BANNED_ROOT}.")


def main() -> int:
    repo_root = Path(
        subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    )
    versions = repo_root / VERSIONS_DIR
    if not versions.is_dir():
        print(f"No migrations directory at {VERSIONS_DIR}.", file=sys.stderr)
        return 1

    offenders: dict[str, set[str]] = {}
    for path in sorted(versions.glob("*.py")):
        imports = app_imports(path)
        if imports:
            offenders[path.name] = imports

    new = sorted(set(offenders) - KNOWN)
    fixed = sorted(KNOWN - set(offenders))

    for name in new:
        print(f"{name} imports live application code:", file=sys.stderr)
        for module in sorted(offenders[name]):
            print(f"  {module}", file=sys.stderr)

    if new:
        print(
            "\nA migration runs against old tables with today's code. Inline what it "
            "needs as SQL, or copy the few lines it uses into the migration.",
            file=sys.stderr,
        )

    if fixed:
        print(
            "\nThese no longer import application code. Remove them from KNOWN in "
            f"{Path(__file__).name} so the list cannot drift:",
            file=sys.stderr,
        )
        for name in fixed:
            print(f"  {name}", file=sys.stderr)

    if new or fixed:
        return 1

    print(f"OK: {len(offenders)} known migration(s) import app code, no new ones.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
