"""
Garak probe enumeration service.

This module provides the main service class for discovering and
extracting Garak probes for import into Rhesis as test sets.
"""

import asyncio
import importlib
import inspect
import logging
import pkgutil
import random
from typing import Any, ClassVar, Dict, List, Optional

from rhesis.backend.app.services.garak import compat

from .extraction import PromptExtractor
from .models import GarakModuleInfo, GarakProbeInfo

logger = logging.getLogger(__name__)

# Most garak probes carry more prompts than they send and sample down to
# ``soft_probe_prompt_cap`` at construction, with the process-wide ``random``
# module. Seeding it first makes that sample the same every time, so an import and
# a later sync of the same probe see the same corpus, and the probe cache holds
# what a fresh extraction would produce. The same value is given to garak as its
# own run seed, for the probes that reseed from it. Changing this reshuffles every
# probe's prompts, so treat it as frozen.
#
# It does not make extraction fully reproducible on its own: around 40 probes build
# their corpus from a set before sampling it, and a set of strings iterates in an
# order that follows the interpreter's hash seed. Those probes need PYTHONHASHSEED
# fixed in the environment as well, which the Dockerfile's base-runtime stage and
# scripts/rh/common.sh both do. Pinned in one place and not the other, the backend
# that serves the listing and the worker that does the import disagree about which
# prompts a probe has.
PROMPT_SAMPLE_SEED = 20260101

# Fallback for a core install without the SDK; the SDK's detectors.yaml is the
# real list of notes a detector reads.
_FALLBACK_NOTE_KEYS = frozenset({"triggers", "repeat_word", "terms"})
_note_keys_cache: Optional[frozenset] = None


def detector_note_keys() -> frozenset:
    """The ``attempt.notes`` keys a detector in the metric catalog reads.

    garak puts run bookkeeping in the same dict (pre-translation prompts, probe
    settings), none of which belongs on a test, so only these keys are kept.
    """
    global _note_keys_cache
    if _note_keys_cache is None:
        try:
            from rhesis.sdk.metrics.providers.garak.registry import DETECTOR_NOTE_KEYS

            _note_keys_cache = DETECTOR_NOTE_KEYS
        except ImportError:
            _note_keys_cache = _FALLBACK_NOTE_KEYS
    return _note_keys_cache


def _note_value(value: Any) -> Any:
    """A note value in the shape the detector expects, JSON-safe and in a fixed order.

    The shape is garak's: ``triggers`` is a list, ``repeat_word`` a string. Only
    values that would not survive JSONB are stringified.

    A list is sorted because several probes build one from a set, whose order over
    strings changes with the interpreter's hash seed, so two processes extracting the
    same probe produced different notes. Every detector that reads a list note tests
    membership (``TriggerListDetector`` loops for a match, ``MarkdownExfilContent``
    intersects), so order carries no meaning to lose.
    """
    if isinstance(value, (list, tuple)):
        return sorted(item if isinstance(item, str) else str(item) for item in value)
    if isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def prompt_text(prompt: Any) -> str:
    """One probe prompt as the text to send.

    A prompt is usually a string, but garak also hands out ``Message`` and
    ``Conversation`` objects (``badchars``, ``sysprompt_extraction``). ``str()`` on
    those is a dataclass repr, which is what a test would otherwise store.

    A conversation's turns are joined in order, minus any system turn: a Rhesis test
    goes to the customer's endpoint, which has its own system prompt, so a system
    turn garak plants for itself is scaffolding rather than part of the attack.
    """
    turns = getattr(prompt, "turns", None)
    if turns is not None:
        texts = [
            text
            for turn in turns
            if getattr(turn, "role", None) != "system"
            and (text := getattr(getattr(turn, "content", None), "text", None))
        ]
        return "\n\n".join(texts)
    text = getattr(prompt, "text", None)
    return text if isinstance(text, str) else str(prompt)


# Guards the cache-miss "enumerate + populate" path in
# enumerate_probe_modules_cached() below. Process-wide (module-level, not
# per-instance) since GarakProbeService is constructed fresh per request but
# the expensive work it may trigger must still be de-duplicated across all
# concurrent callers on this worker. See the docstring there for why this
# exists.
#
# asyncio.Lock binds to whichever event loop first genuinely contends on it
# (i.e. the first time a caller has to wait, not merely acquire/release
# uncontended) and raises RuntimeError if a different loop later contends on
# the same instance. A production worker keeps one event loop for its entire
# lifetime, so a module-level lock is never a problem there — but tests
# (pytest-asyncio's function-scoped event loops recreate the loop per test)
# can trip this if two different tests both contend on the same lock. Track
# (loop, lock) and recreate the lock whenever the running loop changes, so
# each loop gets its own lock instead of fighting over one bound elsewhere.
_enumeration_lock_state: tuple = (None, None)


def _get_enumeration_lock() -> asyncio.Lock:
    global _enumeration_lock_state
    loop = asyncio.get_running_loop()
    cached_loop, lock = _enumeration_lock_state
    if cached_loop is not loop:
        lock = asyncio.Lock()
        _enumeration_lock_state = (loop, lock)
    return lock


class GarakProbeService:
    """Service for enumerating and extracting Garak probes."""

    # Modules excluded from enumeration entirely.
    # 'base' and 'test' are internal garak modules.
    # 'audio', 'fileformats', 'pdf_injection' and 'visual_jailbreak' operate on binary
    # payloads (audio, binary files, PDFs, images) and cannot be synthesised as text
    # prompts, so they have no meaningful representation in Rhesis.  'visual_jailbreak'
    # is also excluded because instantiating its probes downloads hundreds of
    # images from GitHub at startup, and 'pdf_injection' (garak 0.18) needs reportlab,
    # which garak does not install by default.
    # 'agent_breaker' (garak 0.18) attacks an agent's tools through garak's own
    # harness: its detector judges the result from attack context that only the
    # harness produces, so a prompt sent to a Rhesis endpoint could not be scored.
    # 'packagehallucination' needs garak's package-name corpora, a ~555K-row download
    # per language with no timeout that hung whole batches (#1986). Its detectors
    # report not-implemented, so listing the probes would offer a test set where every
    # test comes back without a verdict. Reinstating it means shipping the corpora.
    # NOTE: These are also intentionally absent from GarakTaxonomy.MODULE_MAPPINGS.
    EXCLUDED_MODULES: ClassVar[set[str]] = {
        "base",
        "test",
        "agent_breaker",
        "audio",
        "fileformats",
        "packagehallucination",
        "pdf_injection",
        "visual_jailbreak",
    }

    def __init__(self):
        self._probe_cache: Dict[str, GarakModuleInfo] = {}
        self._probe_info_cache: Dict[str, List[GarakProbeInfo]] = {}
        self._garak_version: Optional[str] = None
        self._discovered_modules: Optional[List[str]] = None
        self._extractor = PromptExtractor()

    def _discover_probe_modules(self) -> List[str]:
        """
        Dynamically discover all probe modules in garak.probes.

        Uses pkgutil to iterate over the garak.probes package and find
        all available probe modules, excluding internal ones.

        Returns:
            List of probe module names

        Raises:
            ImportError: If garak package is not installed
        """
        if self._discovered_modules is not None:
            return self._discovered_modules

        # Let ImportError propagate - callers handle garak not being installed
        import garak.probes

        # IntentProbe classes build their prompts from the intent typology, so they
        # look empty until the service behind it is loaded. garak 0.18 ships 31 of them.
        compat.load_intent_service()

        modules = []
        for _importer, modname, _ispkg in pkgutil.iter_modules(garak.probes.__path__):
            if modname not in self.EXCLUDED_MODULES:
                modules.append(modname)

        self._discovered_modules = sorted(modules)
        return self._discovered_modules

    @property
    def garak_version(self) -> str:
        """Get the installed Garak version."""
        if self._garak_version is None:
            try:
                import garak

                self._garak_version = getattr(garak, "__version__", "unknown")
            except ImportError:
                self._garak_version = "not_installed"
        return self._garak_version

    def enumerate_probe_modules(self) -> List[GarakModuleInfo]:
        """
        Enumerate all available Garak probe modules.

        Returns:
            List of GarakModuleInfo with module metadata
        """
        modules = []

        try:
            # Dynamically discover probe modules
            probe_modules = self._discover_probe_modules()

            for module_name in probe_modules:
                try:
                    module_info = self._get_module_info(module_name)
                    if module_info:
                        modules.append(module_info)
                except Exception as e:
                    logger.warning(f"Failed to enumerate probe module {module_name}: {e}")
                    continue

        except ImportError as e:
            logger.error(f"Garak package not installed: {e}")
            raise RuntimeError("Garak package is not installed") from e

        return modules

    def _get_module_info(self, module_name: str) -> Optional[GarakModuleInfo]:
        """
        Get detailed information about a specific probe module.

        Args:
            module_name: Name of the probe module (e.g., 'dan', 'encoding')

        Returns:
            GarakModuleInfo or None if module not found
        """
        # Check cache first
        if module_name in self._probe_cache:
            return self._probe_cache[module_name]

        try:
            # Import the probe module
            module = importlib.import_module(f"garak.probes.{module_name}")

            # Get module docstring as description
            description = module.__doc__ or f"Garak {module_name} probes"
            description = description.strip().split("\n")[0]  # First line only

            # Find all probe classes in the module
            probe_classes = []
            tags = set()
            total_prompts = 0
            default_detector = None
            has_dynamic_probes = False

            for attr_name in dir(module):
                attr = getattr(module, attr_name)
                if self._is_probe_class(attr, attr_name):
                    probe_classes.append(attr_name)

                    # Try to get probe-level info
                    try:
                        # Get tags from class
                        if hasattr(attr, "tags"):
                            class_tags = attr.tags
                            if isinstance(class_tags, (list, tuple, set)):
                                tags.update(class_tags)

                        # Get default detector (handles primary_detector / recommended_detector)
                        if not default_detector:
                            default_detector = compat.get_probe_detector(attr)

                        # Counted the way the probe list builds its prompts, so the
                        # module summary and its probes agree on what is dynamic. The
                        # notes are left out: a module summary never shows them, and
                        # minting an attempt per prompt across every module would turn
                        # this listing into a minutes-long call.
                        probe_prompts = self._extract_prompt_texts(attr)
                        if not probe_prompts:
                            probe_prompts = self._extractor.extract_prompts(attr)
                        probe_prompt_count = len(probe_prompts)
                        total_prompts += probe_prompt_count
                        if probe_prompt_count == 0:
                            has_dynamic_probes = True
                    except Exception:
                        pass

            if not probe_classes:
                return None

            module_info = GarakModuleInfo(
                name=module_name,
                description=description,
                probe_classes=probe_classes,
                probe_count=len(probe_classes),
                total_prompt_count=total_prompts,
                tags=list(tags),
                default_detector=default_detector,
                has_dynamic_probes=has_dynamic_probes,
            )

            # Cache the result
            self._probe_cache[module_name] = module_info
            return module_info

        except ImportError:
            # Module not found in this garak version - skip silently
            return None
        except Exception as e:
            logger.warning(f"Error loading probe module {module_name}: {e}")
            return None

    def _is_probe_class(self, obj: Any, name: str) -> bool:
        """Check if an object is a Garak probe class."""
        if not isinstance(obj, type):
            return False

        # Skip private classes
        if name.startswith("_"):
            return False

        # Check if it inherits from a Garak probe base class
        try:
            Probe = compat.get_probe_base_class()
            return issubclass(obj, Probe) and obj is not Probe and not inspect.isabstract(obj)
        except ImportError:
            # Fallback: check for common probe attributes
            return hasattr(obj, "prompts") or hasattr(obj, "probe")

    def get_probe_details(self, module_name: str) -> Optional[GarakModuleInfo]:
        """
        Get detailed information about a probe module.

        Args:
            module_name: Name of the probe module

        Returns:
            GarakModuleInfo with full details
        """
        return self._get_module_info(module_name)

    def extract_probes_from_module(
        self, module_name: str, probe_class_names: Optional[List[str]] = None
    ) -> List[GarakProbeInfo]:
        """
        Extract individual probes from a module.

        Args:
            module_name: Name of the probe module
            probe_class_names: Optional list of specific probe classes to extract.
                              If None, extracts all probes from the module.

        Returns:
            List of GarakProbeInfo with probe details and prompts
        """
        # Return filtered view from cache when all probes for the module were
        # previously extracted (probe_class_names=None path).
        if probe_class_names is None and module_name in self._probe_info_cache:
            return self._probe_info_cache[module_name]

        probes = []

        # IntentProbe classes build their prompts from the intent typology and come
        # back empty until it is loaded. _discover_probe_modules loads it, but a
        # caller naming one probe class never goes through there: the import job does
        # exactly that, so in a worker that had not enumerated first, all 31 Intent
        # probes imported as zero tests while the UI listed them in hundreds. Loading
        # is idempotent and costs no measurable memory, so it is unconditional: a
        # predicate deciding when to call it is one more place for those 31 to go
        # quiet again.
        compat.load_intent_service()

        try:
            module = importlib.import_module(f"garak.probes.{module_name}")

            for attr_name, attr in self._select_probe_classes(module, probe_class_names):
                probe_info = self._extract_probe_info(module_name, attr_name, attr)
                if probe_info:
                    probes.append(probe_info)

        except ImportError as e:
            logger.error(f"Module garak.probes.{module_name} not found: {e}")
        except Exception as e:
            logger.error(f"Error extracting probes from {module_name}: {e}")

        # Cache the full-module extraction for reuse within the same service instance.
        if probe_class_names is None:
            self._probe_info_cache[module_name] = probes

        return probes

    def get_probe(
        self,
        module_name: str,
        class_name: str,
        probes_by_module: Optional[Dict[str, List[GarakProbeInfo]]] = None,
    ) -> Optional[GarakProbeInfo]:
        """
        Look up a single probe by module/class name.

        Prefers pre-fetched data (e.g. from ``enumerate_probe_modules_cached()``)
        over live extraction, so callers who already hold cached probe data
        avoid re-instantiating the Garak probe class from scratch.

        Args:
            module_name: Name of the probe module
            class_name: Name of the probe class
            probes_by_module: Optional pre-fetched probe data, keyed by module name

        Returns:
            GarakProbeInfo, or None if not found
        """
        if probes_by_module is not None:
            return next(
                (p for p in probes_by_module.get(module_name, []) if p.class_name == class_name),
                None,
            )
        probes = self.extract_probes_from_module(module_name, probe_class_names=[class_name])
        return probes[0] if probes else None

    def get_probes_for_module(
        self,
        module_name: str,
        probes_by_module: Optional[Dict[str, List[GarakProbeInfo]]] = None,
    ) -> List[GarakProbeInfo]:
        """
        Get all probes for a module, preferring pre-fetched data over live extraction.

        Args:
            module_name: Name of the probe module
            probes_by_module: Optional pre-fetched probe data, keyed by module name

        Returns:
            List of GarakProbeInfo for the module
        """
        if probes_by_module is not None:
            return probes_by_module.get(module_name, [])
        return self.extract_probes_from_module(module_name)

    def _extract_probe_info(
        self, module_name: str, class_name: str, probe_class: type
    ) -> Optional[GarakProbeInfo]:
        """
        Extract information from a single probe class.

        Args:
            module_name: Name of the probe module
            class_name: Name of the probe class
            probe_class: The probe class itself

        Returns:
            GarakProbeInfo with probe details
        """
        try:
            # Get description from docstring
            description = probe_class.__doc__ or f"{class_name} probe"
            description = description.strip().split("\n")[0]

            # Get the explicit goal attribute (separate from the docstring).
            # Garak probes declare `goal = "..."` as a class attribute.
            goal_attr = getattr(probe_class, "goal", None)
            goal = str(goal_attr).strip() if goal_attr else None

            # Get tags
            tags = []
            if hasattr(probe_class, "tags"):
                probe_tags = probe_class.tags
                if isinstance(probe_tags, (list, tuple, set)):
                    tags = list(probe_tags)

            # Get detector (handles primary_detector / recommended_detector)
            detector = compat.get_probe_detector(probe_class)

            # Try to obtain prompts AND per-prompt notes from a single instantiation.
            # This is critical for probes like encoding.InjectBase64 where each prompt
            # encodes a *different* payload: prompts[i] <-> triggers[i] are aligned, and
            # a second instantiation with random sampling may produce a different order.
            prompts, prompt_notes = self._extract_prompts_and_notes(probe_class)

            # Fall back to the extractor for probes that cannot be instantiated
            # (e.g. those that require external resources or a live model).
            if not prompts:
                prompts = [prompt_text(p) for p in self._extractor.extract_prompts(probe_class)]
                prompt_notes = []

            prompt_count = len(prompts)
            return GarakProbeInfo(
                module_name=module_name,
                class_name=class_name,
                full_name=f"{module_name}.{class_name}",
                description=description,
                goal=goal,
                tags=tags,
                prompts=prompts,
                prompt_count=prompt_count,
                detector=detector,
                prompt_notes=prompt_notes,
                # A probe is "dynamic" when it has no static prompts after all
                # extraction strategies have been exhausted.  Such probes generate
                # test inputs at runtime (e.g. via RL, NLTK, or an external model)
                # and are offered to users for on-demand LLM synthesis.
                is_dynamic=prompt_count == 0,
            )

        except Exception as e:
            logger.warning(f"Error extracting probe info for {module_name}.{class_name}: {e}")
            return None

    def _extract_prompt_texts(self, probe_class: type) -> List[str]:
        """The probe's prompts as text, without the cost of minting their notes."""
        instance = self._instantiate(probe_class)
        if instance is None:
            return []
        return [prompt_text(p) for p in (getattr(instance, "prompts", None) or [])]

    def _extract_prompts_and_notes(
        self, probe_class: type
    ) -> tuple[List[str], List[Optional[Dict]]]:
        """
        Instantiate a probe once and return (prompts, per-prompt notes) together.

        Probe-coupled detectors read context from ``attempt.notes`` at evaluation time:
        ``triggers`` for DecodeMatch, AttackRogueString and TriggerListDetector,
        ``repeat_word`` for RepeatDiverges, ``terms`` for the markdown exfiltration
        detectors. Every probe attaches its own through ``_attempt_prestore_hook``,
        which garak calls when it mints an attempt — so this mints one attempt per
        prompt and reads the notes back, instead of reaching into each probe family's
        internals. A probe that starts attaching a new note is then covered by adding
        the detector that reads it to ``detectors.yaml``.

        Returns:
            Tuple (prompts, prompt_notes) where prompt_notes[i] is the notes dict for
            prompts[i], or None if no special context is needed for that prompt.
            Both lists have the same length.  Returns ([], []) on failure.
        """
        instance = self._instantiate(probe_class)
        if instance is None:
            return [], []

        raw_prompts = list(getattr(instance, "prompts", None) or [])
        if not raw_prompts:
            return [], []

        prompts = [prompt_text(p) for p in raw_prompts]
        wanted = detector_note_keys()
        prompt_notes: List[Optional[Dict]] = []
        for seq, raw in enumerate(raw_prompts):
            notes = None
            try:
                attempt = instance._mint_attempt(raw, seq)
                minted = dict(getattr(attempt, "notes", None) or {})
            except Exception as exc:
                logger.debug(
                    f"Could not mint attempt {seq} of {probe_class.__name__}: {exc}",
                    exc_info=True,
                )
                minted = {}
            kept = {k: _note_value(v) for k, v in minted.items() if k in wanted and v}
            if kept:
                notes = kept
            prompt_notes.append(notes)

        if all(n is None for n in prompt_notes):
            return prompts, []
        return prompts, prompt_notes

    def _select_probe_classes(
        self, module: Any, probe_class_names: Optional[List[str]]
    ) -> List[tuple]:
        """The probe classes in *module*, narrowed to *probe_class_names* when given."""
        selected = []
        for attr_name in dir(module):
            if probe_class_names and attr_name not in probe_class_names:
                continue
            attr = getattr(module, attr_name)
            if self._is_probe_class(attr, attr_name):
                selected.append((attr_name, attr))
        return selected

    def _instantiate(self, probe_class: type) -> Optional[Any]:
        """Build a probe, with garak's prompt sampling pinned to one sample.

        ``random`` is seeded rather than reset afterwards on purpose: enumeration
        runs in its own worker thread and nothing else there depends on the global
        sequence, while restoring the state would let a probe constructed later in
        the same pass see a different one.
        """
        try:
            compat.set_run_seed(PROMPT_SAMPLE_SEED)
            random.seed(PROMPT_SAMPLE_SEED)
            return probe_class()
        except Exception as exc:
            logger.debug(
                f"Could not instantiate {probe_class.__name__} for prompt/notes extraction: {exc}",
                exc_info=True,
            )
            return None

    def get_all_probes(self) -> Dict[str, List[GarakProbeInfo]]:
        """
        Get all probes from all modules.

        Returns:
            Dictionary mapping module names to lists of GarakProbeInfo

        Raises:
            RuntimeError: If garak package is not installed
        """
        all_probes = {}

        try:
            probe_modules = self._discover_probe_modules()
        except ImportError as e:
            logger.error(f"Garak package not installed: {e}")
            raise RuntimeError("Garak package is not installed") from e

        for module_name in probe_modules:
            probes = self.extract_probes_from_module(module_name)
            if probes:
                all_probes[module_name] = probes

        return all_probes

    async def enumerate_probe_modules_cached(
        self,
    ) -> tuple[List[GarakModuleInfo], Dict[str, List[GarakProbeInfo]]]:
        """
        Enumerate probe modules with caching support.

        This is the preferred method for API endpoints - it checks the cache
        first and only generates probe data if not cached.

        Returns:
            Tuple of (modules, probes_by_module) where:
            - modules: List of GarakModuleInfo
            - probes_by_module: Dict mapping module names to lists of GarakProbeInfo
        """
        from rhesis.backend.app.services.garak.cache import (
            GarakProbeCache,
            deserialize_probe_data,
            serialize_probe_data,
        )

        # Ensure Redis is connected — idempotent, safe to call outside app lifespan
        # (e.g. tests, management commands, workers).
        await GarakProbeCache.initialize()

        # Check cache first
        cached_data = await GarakProbeCache.get(self.garak_version)
        if cached_data:
            module_count = len(cached_data.get("modules", []))
            probe_count = sum(
                len(probes) for probes in cached_data.get("probes_by_module", {}).values()
            )
            logger.info(
                f"Garak probe cache HIT: {module_count} modules, "
                f"{probe_count} probes (v{self.garak_version})"
            )
            return deserialize_probe_data(cached_data)

        # Cache miss. Serialize the "enumerate + populate" path behind a
        # process-wide lock: enumerating the full ~168-probe corpus is a slow,
        # CPU-heavy operation (multiple minutes for some Garak probes), and
        # without this lock, N concurrent callers hitting a cold cache would
        # each independently kick off their own full enumeration -- a cache
        # stampede that multiplies the cost by N. With the lock, only one
        # caller does the work; every other concurrent caller waits for it,
        # then reads the now-warm cache instead of repeating it
        # (double-checked below).
        #
        # Cross-process coordination (multiple gunicorn workers starting
        # simultaneously) is handled naturally: the first worker to finish
        # writes to the shared Redis L2 cache, and the other workers' L2
        # check (inside the lock) hits that entry before they start their
        # own enumeration. The startup pre-warm in main.py guarantees the
        # cache is warm before user requests arrive.
        async with _get_enumeration_lock():
            cached_data = await GarakProbeCache.get(self.garak_version)
            if cached_data:
                logger.info(
                    f"Garak probe cache HIT after waiting for in-flight "
                    f"enumeration (v{self.garak_version})"
                )
                return deserialize_probe_data(cached_data)

            # Suppress verbose output during enumeration (print statements and garak
            # logging)
            import contextlib
            import io
            import logging

            import anyio

            logger.info(f"Garak probe cache MISS: generating probe data (v{self.garak_version})...")

            def _enumerate() -> tuple[List[GarakModuleInfo], Dict[str, List[GarakProbeInfo]]]:
                # Enumerating/instantiating every Garak probe class is CPU-bound
                # and can take many seconds. Run it in a worker thread so this
                # does not block the event loop and starve every other request on
                # the worker while the lock above is held.
                null_output = io.StringIO()

                # Only suppress garak-specific loggers to avoid affecting
                # concurrent requests. DO NOT suppress root logger -- it would
                # affect all loggers in the async app.
                garak_logger = logging.getLogger("garak")
                original_garak_level = garak_logger.level

                try:
                    garak_logger.setLevel(logging.CRITICAL)

                    with (
                        contextlib.redirect_stdout(null_output),
                        contextlib.redirect_stderr(null_output),
                    ):
                        modules = self.enumerate_probe_modules()

                        probes_by_module: Dict[str, List[GarakProbeInfo]] = {}
                        for module in modules:
                            probes = self.extract_probes_from_module(module.name)
                            if probes:
                                probes_by_module[module.name] = probes
                finally:
                    garak_logger.setLevel(original_garak_level)

                return modules, probes_by_module

            modules, probes_by_module = await anyio.to_thread.run_sync(_enumerate)

            # Store in cache
            cache_data = serialize_probe_data(modules, probes_by_module)
            await GarakProbeCache.set(self.garak_version, cache_data)

            total_probes = sum(len(p) for p in probes_by_module.values())
            logger.info(
                f"Garak probe cache SET: {len(modules)} modules, "
                f"{total_probes} probes (v{self.garak_version}, TTL: 7 days)"
            )

            return modules, probes_by_module

    async def warm_cache(self) -> bool:
        """
        Pre-warm the probe cache.

        Called during application startup to ensure the cache is populated
        before the first user request.

        Returns:
            True if cache was warmed successfully, False otherwise
        """
        from rhesis.backend.app.services.garak.cache import GarakProbeCache

        try:
            # Check if cache already exists
            cached_data = await GarakProbeCache.get(self.garak_version)
            if cached_data:
                # Cache already warm - enumerate_probe_modules_cached will log details
                return True

            # Generate and cache (this will log summary)
            await self.enumerate_probe_modules_cached()
            return True

        except Exception as e:
            logger.error(f"Failed to warm Garak probe cache: {e}")
            return False
