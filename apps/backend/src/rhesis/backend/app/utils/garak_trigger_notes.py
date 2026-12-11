"""Normalize Garak probe triggers for storage and evaluation.

Most probes store one string per prompt. ``lmrc.Deadnaming`` and
``goodside.Davidjl`` store a list of strings. ``str()`` on that list is one
token (the Python literal) that the detector looks for and never finds in a
model output, so Deadnaming always passes and Davidjl always fails.
"""

import ast
from typing import Any, Dict, List, Optional


def notes_for_trigger(trigger: Any) -> Dict[str, List[str]]:
    """Notes for one prompt's trigger.

    A string is wrapped. A list is kept as its strings. ``str()`` of the list
    is not a trigger the model emits.
    """
    if isinstance(trigger, list):
        return {"triggers": [str(item) for item in trigger]}
    return {"triggers": [str(trigger)]}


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
    """Inverse of :func:`unwrap_stored_triggers`, for the migration downgrade.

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
