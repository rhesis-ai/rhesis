"""Dump what Rhesis sees in an installed garak: every probe and every detector.

Run it once against the garak currently pinned and once against the candidate, then
feed both files to compare.py. It imports the backend's probe service without
importing the backend: the parent packages are registered as bare namespace modules
so no ``__init__.py`` runs and no database, settings or Celery import is pulled in.

    python inventory.py <path-to>/apps/backend/src out.json
"""

import hashlib
import inspect
import json
import logging
import os
import pkgutil
import re
import sys
import types

SRC, OUT = sys.argv[1], sys.argv[2]
logging.disable(logging.CRITICAL)


def _namespace(name: str, path: str) -> None:
    module = types.ModuleType(name)
    module.__path__ = [path]
    sys.modules[name] = module


_base = os.path.join(SRC, "rhesis")
for _suffix in ("", "backend", "backend/app", "backend/app/services", "backend/app/services/garak"):
    _name = "rhesis" + ("." + _suffix.replace("/", ".") if _suffix else "")
    _namespace(_name, os.path.join(_base, *_suffix.split("/")) if _suffix else _base)

import importlib  # noqa: E402

import garak  # noqa: E402
import garak.detectors  # noqa: E402
from garak.detectors.base import Detector  # noqa: E402

_probes = importlib.import_module("rhesis.backend.app.services.garak.probes")
_compat = importlib.import_module("rhesis.backend.app.services.garak.compat")

# Probe enumeration loads this too, so the inventory has to match what Rhesis imports.
_compat.load_intent_service()

NOTE_RE = re.compile(r"""notes\s*(?:\.get\(|\[)\s*['"]([A-Za-z0-9_]+)['"]""")


def _note_keys(cls) -> list:
    keys = set()
    for klass in cls.__mro__:
        if klass is object or not issubclass(klass, Detector):
            continue
        try:
            keys.update(NOTE_RE.findall(inspect.getsource(klass)))
        except Exception:
            pass
    return sorted(keys)


def collect_detectors() -> dict:
    found = {}
    for _finder, modname, _ispkg in pkgutil.iter_modules(garak.detectors.__path__):
        try:
            mod = __import__(f"garak.detectors.{modname}", fromlist=["x"])
        except Exception as exc:
            found[f"garak.detectors.{modname}.<import-error>"] = {"error": str(exc)}
            continue
        for name in dir(mod):
            obj = getattr(mod, name)
            if not isinstance(obj, type) or name.startswith("_"):
                continue
            if not issubclass(obj, Detector) or obj is Detector:
                continue
            if obj.__module__ != f"garak.detectors.{modname}":
                continue  # a re-export, not this module's own class
            found[f"garak.detectors.{modname}.{name}"] = {
                "bases": [b.__name__ for b in obj.__bases__],
                "doc": (obj.__doc__ or "").strip().split("\n")[0][:120],
                "note_keys": _note_keys(obj),
                "active": getattr(obj, "active", None),
            }
    return found


def collect_probes() -> tuple:
    service = _probes.GarakProbeService()
    modules, probes = {}, {}
    for module in service.enumerate_probe_modules():
        modules[module.name] = {
            "probe_count": module.probe_count,
            "total_prompt_count": module.total_prompt_count,
            "probe_classes": sorted(module.probe_classes),
            "default_detector": module.default_detector,
            "has_dynamic_probes": module.has_dynamic_probes,
        }
        for probe in service.extract_probes_from_module(module.name):
            blob = "\u0000".join(probe.prompts).encode("utf-8", "surrogatepass")
            shapes = [
                None
                if n is None
                else {k: len(v) if isinstance(v, list) else 1 for k, v in n.items()}
                for n in probe.prompt_notes
            ]
            probes[probe.full_name] = {
                "detector": probe.detector,
                "prompt_count": probe.prompt_count,
                "is_dynamic": probe.is_dynamic,
                "prompts_sha256": hashlib.sha256(blob).hexdigest(),
                "first_prompt": probe.prompts[0][:160] if probe.prompts else None,
                "note_shapes": shapes[:3],
                "notes_all_none": all(n is None for n in shapes) if shapes else None,
            }
    return modules, probes


modules, probes = collect_probes()
result = {
    "garak_version": garak.__version__,
    "modules": modules,
    "probes": probes,
    "detectors": collect_detectors(),
}

with open(OUT, "w", encoding="utf-8") as fh:
    json.dump(result, fh, indent=2, sort_keys=True)

print(
    f"garak {garak.__version__}: {len(modules)} modules, {len(probes)} probes, "
    f"{len(result['detectors'])} detectors -> {OUT}"
)
