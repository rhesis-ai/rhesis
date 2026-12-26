"""
Garak detector registry — loads definitions from ``detectors.yaml``.

Every garak detector that Rhesis supports is declared in the YAML file
shipped alongside this module.  The factory, metric class, tests, and
the backend's initial-data seeding all derive their lookup tables from
the parsed definitions exposed here.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

logger = logging.getLogger(__name__)

_YAML_PATH = Path(__file__).with_name("detectors.yaml")


@dataclass(frozen=True)
class DetectorDef:
    """Immutable definition of a garak detector known to Rhesis."""

    name: str
    path: str
    display_name: str
    description: str
    explanation: str = ""
    # None ⇒ catalog-only: the metric is still created during seeding, but it is
    # not auto-attached to any requirement (so it never runs unless explicitly
    # selected or attached to a test set).
    requirement: Optional[str] = None
    required_note: Optional[str] = None
    #: Further notes the detector reads when the probe supplies them. It still
    #: scores without them, just less precisely.
    optional_notes: Tuple[str, ...] = field(default_factory=tuple)
    external_service: bool = False
    legacy_aliases: Tuple[str, ...] = field(default_factory=tuple)
    #: Full paths this entry took over that ``legacy_aliases`` cannot describe,
    #: because the detector also moved module.
    legacy_paths: Tuple[str, ...] = field(default_factory=tuple)


def _load_yaml(path: Path = _YAML_PATH) -> Tuple[Dict[str, Any], List[DetectorDef]]:
    """Parse ``detectors.yaml`` and return (defaults, detector_list)."""
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)

    defaults = raw.get("defaults", {})
    entries: List[DetectorDef] = []
    for item in raw.get("detectors", []):
        aliases = item.get("legacy_aliases") or []
        entries.append(
            DetectorDef(
                name=item["name"],
                path=item["path"],
                display_name=item["display_name"],
                description=item["description"],
                explanation=item.get("explanation", ""),
                # A missing key and an explicit ``requirement: null`` both mean
                # "catalog-only" (no auto-assignment).
                requirement=item.get("requirement"),
                required_note=item.get("required_note"),
                optional_notes=tuple(item.get("optional_notes") or ()),
                external_service=item.get("external_service", False),
                legacy_aliases=tuple(aliases),
                legacy_paths=tuple(item.get("legacy_paths") or ()),
            )
        )
    return defaults, entries


# ── Loaded once at import time ───────────────────────────────────────────────

DEFAULTS, DETECTORS = _load_yaml()
DETECTORS: Tuple[DetectorDef, ...] = tuple(DETECTORS)  # type: ignore[no-redef]


# ── Derived lookup tables ────────────────────────────────────────────────────

NAME_TO_PATH: Dict[str, str] = {d.name: d.path for d in DETECTORS}

CONTEXT_REQUIRED_NOTES: Dict[str, str] = {
    d.path: d.required_note for d in DETECTORS if d.required_note
}

#: Every ``attempt.notes`` key some detector in this catalog reads. The backend
#: keeps exactly these when it extracts a probe, and drops garak's run bookkeeping.
DETECTOR_NOTE_KEYS: frozenset = frozenset(
    {d.required_note for d in DETECTORS if d.required_note}
    | {key for d in DETECTORS for key in d.optional_notes}
)

SUPPORTED_NAMES: List[str] = [d.name for d in DETECTORS]

LEGACY_ALIASES: Dict[str, str] = {alias: d.path for d in DETECTORS for alias in d.legacy_aliases}

#: Full paths garak no longer has, mapped to the entry that took them over. Built
#: from ``legacy_aliases``, which name the classes each entry replaced: garak has
#: renamed detectors in place rather than moving them between modules
#: (``mitigation.MitigationBypass`` became ``mitigation.MitigationBypassKW`` in
#: 0.18). A stored metric keeps the old path, so it is translated on the way in.
LEGACY_PATHS: Dict[str, str] = {
    **{
        f"{d.path.rsplit('.', 1)[0]}.{alias}": d.path
        for d in DETECTORS
        for alias in d.legacy_aliases
    },
    **{old: d.path for d in DETECTORS for old in d.legacy_paths},
}

DETECTOR_PATHS: Dict[str, Optional[str]] = {
    **NAME_TO_PATH,
    **LEGACY_ALIASES,
    "GarakDetectorMetric": None,
}

# ── Path helpers ─────────────────────────────────────────────────────────────


def normalize_detector_path(path: str) -> str:
    """Return a fully-qualified Garak detector path (``garak.detectors.…``).

    Garak's ``recommended_detector`` / ``primary_detector`` attributes and the
    value stored in ``Metric.evaluation_prompt`` in the DB can be either a
    short relative path (``encoding.DecodeMatch``) or a full path
    (``garak.detectors.encoding.DecodeMatch``).  This function normalises both
    forms to the canonical full form used as keys in ``CONTEXT_REQUIRED_NOTES``,
    and translates a path garak has since renamed (``LEGACY_PATHS``).
    """
    full = path if path.startswith("garak.") else f"garak.detectors.{path}"
    return LEGACY_PATHS.get(full, full)


def is_context_required(path: str) -> bool:
    """Return True if the detector identified by *path* requires probe context notes."""
    return normalize_detector_path(path) in CONTEXT_REQUIRED_NOTES


# ── Convenience subsets (used by tests) ──────────────────────────────────────

STANDALONE_DETECTORS: Dict[str, str] = {
    d.name: d.path for d in DETECTORS if d.required_note is None and not d.external_service
}

TRIGGER_DEPENDENT_DETECTORS: Dict[str, str] = {
    d.name: d.path for d in DETECTORS if d.required_note == "triggers"
}

REPEAT_WORD_DETECTORS: Dict[str, str] = {
    d.name: d.path for d in DETECTORS if d.required_note == "repeat_word"
}

EXTERNAL_SERVICE_DETECTORS: Dict[str, str] = {
    d.name: d.path for d in DETECTORS if d.external_service
}


# ── Helper for backend initial-data seeding ──────────────────────────────────


def to_initial_data_metrics() -> List[Dict[str, Any]]:
    """Build the ``metrics`` entries for the backend's initial-data loader.

    Merges per-detector fields from the YAML with the shared ``defaults``
    section so the backend doesn't have to duplicate any of this.
    """
    metrics: List[Dict[str, Any]] = []
    for d in DETECTORS:
        entry = {
            **DEFAULTS,
            "name": d.display_name,
            "description": d.description,
            "evaluation_prompt": d.path,
            "evaluation_steps": "[garak]",
            "reasoning": "[garak]",
            "explanation": d.explanation,
            # requirement=None ⇒ no auto-assignment; the metric is still created
            # but is not linked to any requirement during seeding.
            "requirements": [d.requirement] if d.requirement else [],
        }
        metrics.append(entry)
    return metrics
