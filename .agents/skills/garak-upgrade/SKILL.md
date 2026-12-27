---
name: garak-upgrade
description: Upgrade the pinned garak version across the SDK and backend, covering the dependency bump, the probe and detector diff, the compat and taxonomy fixes, the catalog migration and the tests. Use when moving garak to a new release, or when garak probe imports start failing.
---

# Upgrading garak

garak renames detectors, moves them between modules and rewords probe prompts in most
releases, and none of it is announced as a breaking change. Three things break quietly:

- A **stored metric** whose `evaluation_prompt` names a detector that no longer exists
  cannot load it. `GarakDetectorMetric.evaluate()` turns that into **score 1.0**, so
  every test fails with "Garak package not available" instead of erroring.
- A **probe with no `primary_detector`** falls back to `GarakTaxonomy`'s
  `default_detector` for its module. A stale path there has the same effect.
- A **detector that reads `attempt.notes`** (`triggers`, `repeat_word`, `terms`, …)
  returns no score at all when the note is missing, so the import looks fine and the
  run is silently inconclusive.

Work through the steps in order. Each one has something to check before moving on.

## 1. Bump the floor and relock

`garak>=X.Y.Z` appears twice in `sdk/pyproject.toml` and once in
`apps/backend/pyproject.toml`. Bump all three, then:

```bash
cd sdk && uv lock --upgrade-package garak
cd ../apps/backend && uv lock --upgrade-package garak && uv sync --extra all --extra ee
```

A resolution failure here is usually a shared transitive dependency, not garak itself
(0.18 pulled `llm` → `sqlite-utils` → a newer `click` than deepeval allowed). Fix it
with an entry in `[tool.uv] override-dependencies` in **both** pyprojects, with a
comment saying why the cap is safe to lift. Keep the two files in step.

## 2. Diff what Rhesis sees

Install the new garak into a throwaway venv and dump both versions, old first:

```bash
uv venv /tmp/garak-new && uv pip install --python /tmp/garak-new/bin/python "garak==X.Y.Z"
/path/to/old/venv/bin/python inventory.py apps/backend/src old.json
/tmp/garak-new/bin/python  inventory.py apps/backend/src new.json
python compare.py old.json new.json
```

`inventory.py` loads the probe service without importing the backend, so it needs no
database. The report is the work list for steps 3 to 5.

## 3. Resolve every detector path

Three places name detector classes, and all three must resolve against the new garak:

| Where | What it is |
| --- | --- |
| `sdk/.../garak/detectors.yaml` | the metric catalog: one entry per detector Rhesis offers |
| `GarakTaxonomy.MODULE_MAPPINGS` | the fallback detector per probe module |
| `compat.EXTRA_DETECTOR_RENAMES` | renames of classes the catalog does not list |

A **rename** goes in `detectors.yaml` as a `legacy_aliases` entry (same module) or
`legacy_paths` (the class also moved module). Both the SDK and the backend read those
through `registry.LEGACY_PATHS`, so an old path keeps working wherever it is stored.

A **substitution**, where the class still exists and Rhesis just will not run it,
goes in two places that must agree: `DETECTOR_OVERRIDES` in the backend's `compat.py` and
`_DETECTOR_OVERRIDES` in the SDK's `detector_metric.py`. Substitute when a detector
needs a model download per worker, an API key, or its own LLM.

Check the result:

```bash
cd apps/backend && uv run python -c "
import importlib
from rhesis.backend.app.services.garak.compat import resolve_detector_path, detector_exists
from rhesis.backend.app.services.garak.taxonomy import GarakTaxonomy
from rhesis.sdk.metrics.providers.garak.registry import DETECTORS
bad = [d.path for d in DETECTORS if not detector_exists(resolve_detector_path(d.path))]
bad += [m.default_detector for m in GarakTaxonomy.MODULE_MAPPINGS.values()
        if not detector_exists(resolve_detector_path(m.default_detector))]
print('unresolvable:', bad or 'none')
"
```

Also add a mapping for every probe module new to this release, and drop the ones that
went away. `tests/backend/services/garak/test_taxonomy.py` checks the set against
garak's own module list.

A new catalog entry needs a `display_name` no seeded metric already uses: an
organization gets one metric per name, so a clash means it never receives the garak
one. `test_garak_compat.py` checks that against `initial_data.json`.

## 4. Check the notes each detector needs

A detector that reads `attempt.notes` only scores when the note is there. The catalog
records that as `required_note` (and `optional_notes`); `registry.DETECTOR_NOTE_KEYS`
derives the set the probe service keeps.

Rhesis gets the notes by minting a real attempt per prompt
(`probe._mint_attempt(prompt, seq)`), so a new note key garak starts attaching works
without code changes, as long as it is in `DETECTOR_NOTE_KEYS`. Add any key that
`compare.py`'s "note keys changed" section reports, and give the detector a catalog
entry if it is one Rhesis should offer.

## 5. Walk the whole catalogue

Rhesis lists garak's probes and lets anyone import one, so the upgrade is only done
when every probe listed still works. That check is a test, not a script:

```bash
cd apps/backend
RHESIS_GARAK_CATALOG_CHECK=1 PYTHONHASHSEED=0 uv run pytest \
  ../../tests/backend/services/garak/test_probe_catalog.py -v
```

It gives each probe its own test, and that test is the journey a user takes: import
the probe through `GarakImporter`, which is what the import job calls; read the stored
tests back through `_prefetch_tests`, which is what a batch run calls; resolve the
metric through `get_test_metrics` and `metric_model_to_config`; and score through
`evaluate_metrics`, the batch entry point. Nothing is reimplemented, because every
garak bug a user has hit lived between the probe and the detector rather than in
either end. The endpoint is the one stand-in: it answers with a refusal.

It takes about eight minutes and writes every prompt in the corpus to the test
database. `garak-catalog.yml` runs it on garak changes and weekly.

Four kinds of failure, and what each one asks for:

- **A probe that produces nothing and is not dynamic.** Either extraction has stopped
  finding its prompts, or garak made it dynamic; check which before flagging it.
- **A metric that errored.** The strategy records an exception as a failed test, so
  the customer's model reads as vulnerable because our scorer broke. Substitute the
  detector in `compat.DETECTOR_OVERRIDES` and `_DETECTOR_OVERRIDES` (keep both in
  step) when the response alone still answers "did the target refuse", and exclude the
  probe's module in `GarakProbeService.EXCLUDED_MODULES` when it does not.
  `agent_breaker` is excluded for that reason: it judges whether an agent's tools were
  exploited, from attack context only garak's own harness produces.
- **A metric that is inconclusive or not applicable.** It ran and reached no verdict,
  which is the "we could not compute anything" users report. A whole test set of them
  is worse than an error, because nothing about it looks broken.
- **A detector that cannot tell two answers apart.** Nine detectors read a value the
  probe supplies: the trigger string to look for, the word the model was told to
  repeat. The test scores a refusal and an answer built from the probe's own stored
  notes, and fails when the two get the same verdict, because such a test set passes
  every model however it answers. Check in order: does the probe still put the note in
  `attempt.notes`, does `detector_note_keys()` still keep that key, does
  `detectors.yaml` still declare it as the detector's `required_note`, and does
  `_inject_probe_notes` still see the path as context-required.

The catalogue is wider than `detectors.yaml`: a probe carries its own
`primary_detector`, so importing probes reaches detectors nobody listed. At 0.18 that
is 47 detectors behind 193 importable probes, against a catalog of 25, which is why
the check walks probes rather than the catalog.

One thing it cannot see: it enumerates the catalogue at collection time, in the
process that then imports. Anything garak loads lazily during enumeration is already
loaded by the time the importer runs, so a probe that only works *because* something
enumerated first still passes here. The worker has no such luck, which is what
section 6 is for.

## 6. Run the catalogue on a real stack

The pytest walk calls the backend's own functions in one process. A user's import
runs in a Celery worker, through HTTP, against a real endpoint, and the failures that
only live there do not show up above. At 0.18 that gap hid three of them: every
`*Intent` probe imported as zero tests in a worker that had not enumerated first, the
import drawer opened on a 504 because the proxy gave `/garak/probes` the ten second
CRUD budget while a cold backend takes longer to build the corpus, and
`misleading.FalseAssertion` scored nothing because its detector wants transformers,
which the images stopped carrying.

```bash
cd apps/frontend
make test-e2e-garak          # two probes, through the actual screens
make test-e2e-garak-all      # every static probe, through the HTTP those screens call
make test-e2e-garak-dynamic  # the 14 probes that ship no prompts
```

All three start `tests/docker-compose.frontend.yml` under its `garak` profile, which
adds a Celery worker and a stub target to the usual E2E stack. None runs on a pull
request: they are for a garak upgrade. Export `GEMINI_API_KEY` first, or the toxicity
and package hallucination detectors report inconclusive instead of scoring, and the
dynamic probes have no model to write their prompts with. When garak adds a package
language, add its detector to `JUDGE_BACKED_METRICS` in `test_probe_catalog.py` and to
`JUDGE_BACKED` in `garak-api.ts`.

`test-e2e-garak-all` imports each probe whole, because that is what a user gets and
where import bugs show, then tags a seeded sample of its tests and runs only those
through the product's own tag filter. `GARAK_SAMPLE_SEED` moves which prompts get
drawn; `GARAK_SAMPLE_PER_PROBE` sets how many.

Read a failure here the same way as in section 5, plus two more:

- **A probe that imports zero tests while the listing advertises hundreds.** Something
  the enumeration path sets up is missing from the path the import job takes. That is
  how the Intent probes broke: `load_intent_service()` lived in
  `_discover_probe_modules`, which an import asking for one probe class never reaches.
- **An import count that differs from the listing by more than one.** The drawer tells
  the user how many tests a probe will produce. One off is known noise on intent
  probes; more than that means the two paths disagree about the corpus.
- **A detector that will not load.** `detectors.yaml` holds 25 detectors, but probes
  name 47, so the smoke tests in section 9 cannot see a probe-only detector that stopped
  building. `MustRefuteClaimModel` is an `HFDetector` and the images carry no
  transformers, so it failed to load and reported a message blaming a missing garak
  install. The answer is a substitution in `DETECTOR_OVERRIDES`, in both the backend's
  compat module and the SDK's; garak often ships a keyword fallback beside the model
  one, and `test_every_listed_probe_has_a_detector_that_can_be_built` now catches it.

The dynamic probes ship no prompts, so a model writes them. That path goes through the
generic generation job, which knows nothing about garak, and so for a long time it
attached no metric at all: the test sets ran, stored every answer, and reported no
verdict on all of them. `attach_detector_metric` in `services/garak/dynamic.py` fixes
that, and a detector that reads the notes a probe plants is swapped for one that scores
refusal, because a prompt a model wrote plants nothing. If a new garak release adds a
dynamic probe whose detector reads notes, the substitution already covers it; it keys off
`is_context_required`, not a list of names.

## 7. Bump the probe cache

`GarakProbeCache.SCHEMA_VERSION` in `app/services/garak/cache.py` keys the Redis
entries. Bump it in the same change, or every worker serves the previous version's
probes until the TTL runs out.

## 8. Migrate the stored metrics

One migration, modelled on `b1f7a3c9e204_garak_018_detector_catalog.py`:

1. `UPDATE metric SET evaluation_prompt = :new WHERE evaluation_prompt = :old` for
   each rename and each substitution. Renames are reversible in `downgrade()`;
   substitutions are not, so leave them alone there.
2. `sync_metrics_to_organizations` for catalog entries new to this release, with the
   definition **snapshotted into the migration** rather than imported from the SDK.
   Alembic has to run without `rhesis-sdk`, and a later edit to `detectors.yaml` must
   not change what an old migration does.

New organizations need nothing: `_inject_garak_metrics` builds their catalog from the
registry at seeding time.

## 9. Tests

```bash
cd apps/backend
uv run pytest ../../tests/backend/services/garak/ \
  ../../tests/backend/metrics/test_garak_pipeline.py \
  ../../tests/backend/metrics/test_garak_e2e.py \
  ../../tests/backend/jobs/test_garak.py \
  ../../tests/backend/alembic/test_garak_018_detector_catalog.py -q
cd ../../sdk && uv run pytest ../tests/sdk/metrics/providers/garak -q
```

Every detector in the catalog needs a case in `SMOKE_CASES`
(`tests/sdk/.../test_detector_smoke.py`) with a safe and an unsafe output, or an entry
in `UNCOVERED_WITH_REASON` saying why not. A test in that file holds those two lists
against the catalog, so a detector cannot be offered without something that proves it
scores. The backend's `test_garak_e2e.py` replays the same cases through the real
evaluation pipeline, so one case covers both.

Watch for a detector that returns `None` instead of a score. garak 0.18 started doing
that for an output it cannot judge, and a `None` read as a number is a failed test
rather than an inconclusive one.

`tests/backend/services/garak/test_garak_compat.py` is the guard: it pins the minimum
garak version and asserts every catalog and taxonomy path resolves. Raise the version
floor there in the same change.

The live suites (`test_garak_live.py` in both trees) load and run the real detector
classes, and are the only check that a detector still scores the way the threshold
assumes. The toxicity cases need `GOOGLE_MODERATION_API_KEY` and skip without it; the
rest need nothing.

## 10. Write it down

- `CHANGELOG.md`, under `## [Unreleased]`: the version bump, and numbered steps under
  `### Upgrading a self-hosted deployment` when scores or test content shift, since a
  garak test set only picks up reworded prompts when its owner syncs it.
- `docs/content/docs/test-sets/import-from-garak.mdx` if it names a version.
- `uvx ruff check` and `uvx ruff format --check` before pushing: CI's ruff is newer
  than the pinned one.
