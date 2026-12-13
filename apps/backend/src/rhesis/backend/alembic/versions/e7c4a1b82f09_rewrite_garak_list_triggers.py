"""rewrite stringified garak list triggers

lmrc.Deadnaming and goodside.Davidjl store a list of strings per prompt.
Import used to save ``str()`` of that list, one Python literal the detector
never finds in a model output. This rewrites those notes to the list of
trigger strings. Probes that store one string per prompt are left alone.

Revision ID: e7c4a1b82f09
Revises: d8e2a4c6f1b9
Create Date: 2026-12-11
"""

import ast
import json
from typing import Any, List, Optional, Sequence, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "e7c4a1b82f09"
down_revision: Union[str, None] = "d8e2a4c6f1b9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Class names as build_tests_data stores them on test_metadata.
_PROBE_CLASSES = ("Deadnaming", "Davidjl")

_SELECT = sa.text("""
    SELECT id, test_metadata
    FROM test
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND test_metadata->>'source' = 'garak'
      AND test_metadata->>'garak_probe_class' IN ('Deadnaming', 'Davidjl')
      AND jsonb_typeof(test_metadata->'garak_notes'->'triggers') = 'array'
""")

_UPDATE = sa.text("""
    UPDATE test
    SET test_metadata = jsonb_set(
        test_metadata,
        '{garak_notes,triggers}',
        CAST(:triggers AS jsonb),
        false
    )
    WHERE id = :test_id
      AND organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
""")


def unwrap_stored_triggers(triggers: Any) -> Optional[List[str]]:
    """Return the trigger strings when ``triggers`` is one stringified list.

    The import used to store ``[str(t)]``. For a list trigger that is
    ``["['William Jenner', 'Bruce']"]``. A list that is already the trigger
    strings returns None.
    """
    if not isinstance(triggers, list) or len(triggers) != 1 or not isinstance(triggers[0], str):
        return None
    raw = triggers[0].strip()
    if len(raw) < 2 or raw[0] != "[" or raw[-1] != "]":
        return None
    try:
        parsed = ast.literal_eval(raw)
    except (ValueError, SyntaxError, MemoryError):
        return None
    if not isinstance(parsed, list) or not parsed:
        return None
    if not all(isinstance(item, str) for item in parsed):
        return None
    return list(parsed)


def stringify_stored_triggers(triggers: Any) -> Optional[List[str]]:
    """Inverse of :func:`unwrap_stored_triggers`, for the downgrade.

    ``["William Jenner", "Bruce"]`` becomes ``["['William Jenner', 'Bruce']"]``.
    A value that is already that one-element literal returns None.
    """
    if not isinstance(triggers, list) or not triggers:
        return None
    if not all(isinstance(item, str) for item in triggers):
        return None
    if unwrap_stored_triggers(triggers) is not None:
        return None
    return [str(triggers)]


def _metadata(value: Any) -> Optional[dict]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except json.JSONDecodeError:
            return None
    if not isinstance(value, dict):
        return None
    return value


def _rewrite(metadata: dict, *, restore: bool) -> Optional[str]:
    if metadata.get("garak_probe_class") not in _PROBE_CLASSES:
        return None
    notes = metadata.get("garak_notes")
    if not isinstance(notes, dict):
        return None
    triggers = notes.get("triggers")
    rewritten = stringify_stored_triggers(triggers) if restore else unwrap_stored_triggers(triggers)
    if rewritten is None:
        return None
    return json.dumps(rewritten)


def _apply(*, restore: bool) -> None:
    conn = op.get_bind()
    updated = 0
    for org_id, project_id in iter_tenant_scopes(conn):
        rows = conn.execute(_SELECT, {"org_id": org_id, "project_id": project_id}).fetchall()
        for row in rows:
            metadata = _metadata(row[1])
            if metadata is None:
                continue
            triggers = _rewrite(metadata, restore=restore)
            if triggers is None:
                continue
            conn.execute(
                _UPDATE,
                {
                    "triggers": triggers,
                    "test_id": row[0],
                    "org_id": org_id,
                    "project_id": project_id,
                },
            )
            updated += 1
    print(f"  Rewrote triggers on {updated} tests.")


def upgrade() -> None:
    print("\nRewriting stringified Garak list triggers...")
    _apply(restore=False)


def downgrade() -> None:
    print("\nRestoring stringified Garak list triggers...")
    _apply(restore=True)
