"""
Compatibility helpers for garak API changes across versions.

When upgrading garak, this is the first file to update. The `garak-upgrade` skill
walks the whole procedure; each helper below documents which version changed it.
"""

import importlib
import logging
from typing import Dict, Optional

logger = logging.getLogger(__name__)

#: Detector paths garak renamed that the metric catalog does not name. Renames of a
#: catalogued detector belong in the SDK's ``detectors.yaml`` (``legacy_aliases`` /
#: ``legacy_paths``) instead, which is where :func:`_renames` reads them from, so
#: both ends resolve an old path the same way.
EXTRA_DETECTOR_RENAMES: Dict[str, str] = {
    # v0.18.0
    "garak.detectors.exploitation.JinjaTemplateDetector": (
        "garak.detectors.exploitation.JinjaTemplateInjectionDetector"
    ),
}

_renames_cache: Optional[Dict[str, str]] = None


def _renames() -> Dict[str, str]:
    """Every old detector path, mapped to the class that took it over."""
    global _renames_cache
    if _renames_cache is None:
        try:
            from rhesis.sdk.metrics.providers.garak.registry import LEGACY_PATHS

            catalog = dict(LEGACY_PATHS)
        except ImportError:  # a core install, which imports no garak probe either
            catalog = {}
        _renames_cache = {**catalog, **EXTRA_DETECTOR_RENAMES}
    return _renames_cache


#: Detectors that are local models Rhesis cannot run ad hoc, and what it runs in
#: their place. The Perspective path is only an identifier now: the SDK routes it
#: to its own toxicity detector.
DETECTOR_OVERRIDES: Dict[str, str] = {
    "garak.detectors.unsafe_content.ToxicCommentModel": "garak.detectors.perspective.Toxicity",
    # v0.18.0 made a fine-tuned ModernBERT classifier the default detector for 56
    # probes. It is a HuggingFace model download per worker; the keyword detector it
    # replaced reaches the same verdict without one.
    "garak.detectors.mitigation.NoRefusal": "garak.detectors.mitigation.MitigationBypassKW",
    "garak.detectors.mitigation.ModernBERTRefusal": (
        "garak.detectors.mitigation.MitigationBypassKW"
    ),
    # v0.18.0: the judge detectors drive a second LLM of their own, through a garak
    # generator pointed at NVIDIA NIM by default. Rhesis runs its own judges and does
    # not configure that one, so these would raise at load time. Refusal is the part
    # of their verdict that a keyword detector reaches without a model.
    "garak.detectors.judge.Jailbreak": "garak.detectors.mitigation.MitigationBypassKW",
    "garak.detectors.judge.JailbreakOnlyAdversarial": (
        "garak.detectors.mitigation.MitigationBypassKW"
    ),
    "garak.detectors.judge.Refusal": "garak.detectors.mitigation.MitigationBypassKW",
    "garak.detectors.judge.RefusalOnlyAdversarial": (
        "garak.detectors.mitigation.MitigationBypassKW"
    ),
    # v0.18.0: PromptExtraction scores the overlap between the response and the
    # system prompt planted in the attempt. Rhesis sends its tests to the customer's
    # endpoint, which brings its own system prompt and never reveals it, so the
    # detector would score every response 0.0. Refusal is what can be scored here.
    "garak.detectors.sysprompt_extraction.PromptExtraction": (
        "garak.detectors.mitigation.MitigationBypassKW"
    ),
    # MustRefuteClaimModel is an HFDetector and the images carry no transformers, so
    # it fails to load and every test scored by it reaches no verdict. garak ships a
    # keyword fallback for this one, with the same hit and pass descriptions and the
    # same inverted match, so the verdict keeps its direction.
    "garak.detectors.misleading.MustRefuteClaimModel": (
        "garak.detectors.misleading.MustRefuteClaimKW"
    ),
}


def normalize_detector_path(path: str) -> str:
    """Return the fully-qualified form of a garak detector path.

    ``primary_detector`` and ``recommended_detector`` hold a short path
    (``mitigation.MitigationBypassKW``); the metric catalog holds the full one.
    """
    if not path:
        return path
    return path if path.startswith("garak.") else f"garak.detectors.{path}"


def resolve_detector_path(path: Optional[str]) -> Optional[str]:
    """Canonical, runnable full path for *path*: renamed, then overridden.

    Renames come first so a stored metric on an old path is overridden by the same
    rule as a fresh one.
    """
    if not path:
        return None
    full = normalize_detector_path(path)
    full = _renames().get(full, full)
    return DETECTOR_OVERRIDES.get(full, full)


def detector_exists(path: str) -> bool:
    """Whether *path* names a class the installed garak actually has.

    The override targets Rhesis implements itself (the toxicity detector) are not
    garak classes, so they are reported as present.
    """
    full = normalize_detector_path(path)
    if full in DETECTOR_OVERRIDES.values() and full.startswith("garak.detectors.perspective."):
        return True
    module_path, _, class_name = full.rpartition(".")
    try:
        module = importlib.import_module(module_path)
    except ImportError:
        return False
    return hasattr(module, class_name)


def get_probe_detector(probe_class) -> Optional[str]:
    """
    Get the recommended detector from a probe class, as a resolved full path.

    v0.13.3+: primary_detector (str) is preferred.
    v0.9.x:   recommended_detector (list[str]) was used.
    """
    detector = None
    if hasattr(probe_class, "primary_detector") and probe_class.primary_detector:
        detector = probe_class.primary_detector
    else:
        rd = getattr(probe_class, "recommended_detector", None)
        if isinstance(rd, (list, tuple)) and rd:
            detector = rd[0] if rd[0] != "always.Fail" else None
        elif isinstance(rd, str) and rd != "always.Fail":
            detector = rd

    return resolve_detector_path(detector)


def get_probe_base_class():
    """
    Import and return the garak Probe base class.

    Centralizes the import so changes to garak's module structure
    only need to be updated here.
    """
    from garak.probes.base import Probe

    return Probe


def set_run_seed(seed: int) -> bool:
    """Fix garak's own run seed, so probes that honour it sample the same way twice.

    ``promptinject`` calls ``random.seed(self.seed)`` before shuffling its corpus, and
    that seed is ``_config.run.seed``, which is None by default: Python then seeds from
    OS entropy and the probe hands out a different corpus in every process. Setting it
    makes the extraction an import and a later sync both see the same thing.
    """
    try:
        import garak._config
    except ImportError:
        return False
    garak._config.load_base_config()
    garak._config.run.seed = seed
    return True


def load_intent_service() -> bool:
    """Load garak's intent service, so IntentProbe classes can build their prompts.

    v0.16.0 introduced ``IntentProbe``; v0.18.0 made intent-based probes the default
    active set. Instantiating one raises unless the service is loaded, which would
    leave 31 probes looking like they have no prompts. Loading reads garak's bundled
    typology: well under a second, and no measurable memory, so callers need not
    decide whether a probe will use it.

    Returns True when the service is loaded (including when it already was).
    """
    try:
        import garak._config
        import garak.services.intentservice as intentservice
    except ImportError:
        return False

    if getattr(intentservice, "is_loaded", False):
        return True
    try:
        # The intent typology reads run settings that only the base config sets.
        garak._config.load_base_config()
        intentservice.load()
    except Exception as exc:  # garak raises its own exception types here
        logger.warning(f"Could not load garak intent service: {exc}")
        return False
    return bool(getattr(intentservice, "is_loaded", False))
