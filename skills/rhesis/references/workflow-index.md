# Workflow index

Read this file first when routing a request. Do **not** answer platform mechanics from memory — open the listed references before planning or creating.

---

## Shared skeleton (every full workflow)

```text
resolve by name → get_endpoint report (metrics for an endpoint) → list_requirements + list_metrics once → plan → user approval → create in order → optional execute → analyze

(Platform test design. The development cycle, `dev-cycle.md`, has no approval step.)
```

Creation order: requirements → metrics (with targets) → mappings → tags (if planned) → generate_test_set → verify.

Details: `phases/creation.md`, `entity-model.md`, `metric-targets.md`, `metric-authoring.md`.

---

## Route by user intent

| Intent | Read first | Then | Skip |
|---|---|---|---|
| Vague `/rhesis` or "help me test" | This file → `SKILL.md` intake | Matching path below | — |
| Named endpoint + explore/test | `phases/discovery.md` | `exploration-strategies.md` → `phases/planning.md` | Spec workflow |
| Pasted PRD / spec / FRs | `spec-workflow.md` | `use-case-bracketfeld.md` (target shape) → `metric-targets.md` | `explore_endpoint` unless user asks |
| "Run tests" / "analyze" / "compare runs" / "is it reliable?" / Insights summarize | `phases/execution.md` → `phases/analysis.md` | `result-analysis.md`, `insights-summary.md` (Insights handoff) | New plan |
| Agent code in the repo + "run my tests" / "test my agent" / "fix it and show me the evidence" / "prove it" | `dev-cycle.md` | `dev-instrument.md`, `dev-other-languages.md`, `metric-targets.md` | Four-path menu, exploration |
| "Run the tests on every pull request" / GitHub Actions / CI | `ci.md` | `dev-cycle.md` if there are no test set files yet | Four-path menu |
| Single action ("list test sets", "fix metric X") | `phases/direct-requests.md` | `tool-catalog.md` if needed | Full phases |
| "Who changed X?" / "what changed since …" / audit log | `audit-log.md` | `odata-patterns.md` | Full phases, menu |
| Entity / OData / tool questions | `entity-model.md` | `odata-patterns.md`, `tool-catalog.md` | — |
| Terminology / "what is X?" | [Glossary](https://docs.rhesis.ai/glossary.md) (`glossary/<id>.md`) | `definitions.md` if concepts are mixed up | — |

---

## Context detection (before showing menu)

| Signal | Default path |
|---|---|
| PRD paste, numbered FRs, "spec doc" | Spec → test foundation |
| Endpoint name + "test" / "explore" | Exploration (Quick unless they said comprehensive) |
| Test run id, "compare runs", "last run", "summarize insights" | Run / analyze |
| "Audit log", "who changed", "who deleted", "what changed since" | Audit log review (`audit-log.md`) |
| Agent code in the repo, "run my tests", "test my agent", "fix it and show me the evidence", "prove it" | Build or change an agent (`dev-cycle.md`) |
| "On every pull request", "GitHub Actions", "in CI" | Test the agent in CI (`ci.md`) |
| OpenAPI or a hosted endpoint only | Quick exploration of implied endpoint |
| None of the above | Four-path menu below |

## Four-path menu (ambiguous start)

When intent is unclear, present **one** menu and wait for the user's choice:

<!-- canonical: intents.yaml — keep these labels in sync -->

```text
What would you like to do?

1. Quick exploration — fast scan of an endpoint's domain and boundaries
2. Comprehensive exploration — full capability and boundary analysis
3. Build test foundation from a spec — requirements, metrics, and test sets
4. Run or analyze existing tests — execute a test set or review/compare past runs
```

| Choice | Next |
|---|---|
| 1 Quick | `phases/discovery.md` → Quick strategy |
| 2 Comprehensive | `phases/discovery.md` → Comprehensive strategy |
| 3 Spec | `spec-workflow.md` — match `use-case-bracketfeld.md` |
| 4 Run / analyze | `phases/execution.md`, `phases/analysis.md` |

Skip the menu when intent is already clear. Spec and run/analyze paths skip exploration unless the user asks later.

**Write gate (platform test design only):** No `create_*` / `generate_*` until the user
approves the plan. The development cycle says the plan and starts.

---

## Reference catalog

| File | Contents |
|---|---|
| [Glossary](https://docs.rhesis.ai/glossary.md) | Canonical terms — `glossary/requirement.md`, `glossary/test-result.md`, `glossary/tag.md`, … |
| `definitions.md` | Confusions and PRD traceability only (glossary first) |
| `entity-model.md` | Entity graph and tool chains |
| `metric-targets.md` | What a metric judges and which test types it runs on |
| `metric-authoring.md` | Writing metric fields the judge and a reviewer can both use |
| `spec-workflow.md` | Spec → test foundation pipeline |
| `use-case-bracketfeld.md` | **Golden example** — full plan shape (fictional spec doc) |
| `exploration-strategies.md` | `explore_endpoint` strategies |
| `phases/discovery.md` | Discovery phase |
| `phases/planning.md` | Planning and reuse |
| `phases/creation.md` | Creation order and field constraints |
| `phases/execution.md` | Running tests |
| `phases/analysis.md` | Results and comparison |
| `phases/direct-requests.md` | One-off commands |
| `dev-cycle.md` | Build or change an agent from its code: the loop, verdicts, stop rules |
| `ci.md` | Run the agent's tests on every pull request, with GitHub Actions or another CI system |
| `dev-instrument.md` | `@endpoint`, `@probe`, tags, frameworks, agents not written in Python |
| `dev-other-languages.md` | An agent not written in Python: OpenTelemetry export and the bridge |
| `audit-log.md` | Who changed what: audit log questions and filters |
| `odata-patterns.md` | `$filter`, `$select`, batch lookups |
| `result-analysis.md` | Stats modes and presentation |
| `insights-summary.md` | Insights page → Architect handoff |
| `tool-catalog.md` | MCP tool listing |
| `intents.yaml` | Canonical intent definitions — menu labels, signals, next references |

---

## Grounding rule

Before citing **metric targets**, **creation order**, **field constraints**, or **spec extraction rules**, read the reference above — do not paraphrase from memory. For spec plans, match the section structure in `use-case-bracketfeld.md`.
