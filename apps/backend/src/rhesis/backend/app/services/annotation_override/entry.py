"""A reviewer's verdict on one stored metric entry, on a test result or a trace.

The entry keeps what the judge left inside ``override``: its value, and its error or its
"not applicable" when it had one. Those two leave the entry itself, since every reader takes
them to mean that there is no verdict.
"""

from datetime import datetime, timezone
from typing import Any, Dict

from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.services.metric_results import (
    ORIGINAL_ERROR_KEY,
    ORIGINAL_NOT_APPLICABLE_KEY,
    ORIGINAL_VALUE_KEY,
    OVERRIDE_KEY,
)

_IS_SUCCESSFUL = MetricEntryKey.IS_SUCCESSFUL.value
_ERROR = MetricEntryKey.ERROR.value
_NOT_APPLICABLE = MetricEntryKey.NOT_APPLICABLE.value


def automated_entry(entry: Dict[str, Any]) -> Dict[str, Any]:
    """The entry as the judge left it, before any reviewer's verdict."""
    override = entry.get(OVERRIDE_KEY)
    if not isinstance(override, dict) or ORIGINAL_VALUE_KEY not in override:
        return entry
    automated = {k: v for k, v in entry.items() if k != OVERRIDE_KEY}
    automated[_IS_SUCCESSFUL] = override[ORIGINAL_VALUE_KEY]
    if override.get(ORIGINAL_ERROR_KEY) is not None:
        automated[_ERROR] = override[ORIGINAL_ERROR_KEY]
    if override.get(ORIGINAL_NOT_APPLICABLE_KEY):
        automated[_NOT_APPLICABLE] = True
    return automated


def revert_entry(entry: Dict[str, Any]) -> None:
    """Take the reviewer's verdict off the entry."""
    automated = dict(automated_entry(entry))
    entry.clear()
    entry.update(automated)


def override_entry(
    entry: Dict[str, Any], passed: bool, annotation_id: str, user_id: str, now: str = ""
) -> None:
    """Put a reviewer's verdict on the entry, or none when the judge already said the same."""
    revert_entry(entry)
    original = entry.get(_IS_SUCCESSFUL, False)
    error = entry.pop(_ERROR, None)
    not_applicable = entry.pop(_NOT_APPLICABLE, None)
    entry[_IS_SUCCESSFUL] = passed
    if passed == original and not error and not not_applicable:
        return
    override = {
        ORIGINAL_VALUE_KEY: original,
        "annotation_id": annotation_id,
        "overridden_by": user_id,
        "overridden_at": now or datetime.now(timezone.utc).isoformat(),
    }
    if error:
        override[ORIGINAL_ERROR_KEY] = error
    if not_applicable:
        override[ORIGINAL_NOT_APPLICABLE_KEY] = True
    entry[OVERRIDE_KEY] = override
