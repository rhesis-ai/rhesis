# Terminology — confusions only

> **Canonical terms:** [Glossary](https://docs.rhesis.ai/glossary.md) — fetch `glossary/<id>.md` per term.
> Start with: `requirement`, `metric`, `metric-target`, `test-set`, `endpoint`, `test`, `test-run`, `test-result`, `topic`, `tag`, `knowledge`.

Use this file when concepts get mixed up. Do **not** duplicate glossary definitions here.

---

## Common confusions

**Requirement vs metric** — Requirement = *what* should happen. Metric = *how* you measure it. Every requirement in a test set needs at least one linked metric before generation.

**Requirement vs topic** — Topics organize tests. A topic is a path whose first level is the category (`Safety > Jailbreak`). Topics do not replace requirements or metrics. See glossary: `topic`, `requirement`.

**Simulation vs metric target** — A **scripted** test holds messages written in advance. A **simulated** test has a simulated user who works toward a goal, and can start with scripted messages. The difference is only whether the test has a `simulation`, not how long it is, and one test set can hold both. A metric's target is what it judges. Every target runs on every test: a `conversation` target judges a test of one message as a conversation with one reply.

**Message vs reply** — A message is what the test sends. A reply is what the endpoint answers. There is no "turn" in a test; traces and Penelope still use the word for one message and its reply. See `metric-targets.md` and glossary `metric-target`.

**Target vs saved target.** A target is part of one metric (`config.target`). A saved target is a named target in the project that several metrics follow (`saved_target_name`); editing it changes all of them. It holds no pass rule: each metric keeps its own `aggregate` and `min_share`. See `metric-targets.md`.

**PRD section title vs requirement** — "Security" or "Operate Safely" is not a requirement. Split numbered requirements and acceptance criteria into testable expectations (see `spec-workflow.md`).

**Source vs pasted PRD** — Pasted chat text is ephemeral. For large specs, `create_source` then pass the source id into `generate_test_set`. See glossary: `knowledge`.

**Endpoint vs MCP** — Endpoint = the AI app under test. MCP has two meanings: knowledge import vs Rhesis agent tool server. See glossary: `endpoint`, `mcp`.

---

## PRD traceability

| Term | Definition |
|---|---|
| **FR / AC** | Numbered functional requirement or acceptance criterion — primary source for **metrics**, not requirement titles. |
| **Assumption** | Something underspecified in the PRD that you infer; must be listed in the plan for user confirmation. |
| **TBD** | Requirement too vague to score — flag in plan; do not invent a numeric rubric. |

---

## Workflow terms (agent skill only)

| Term | Definition |
|---|---|
| **Metric coverage** | Every requirement in a test set must have ≥1 linked metric. |
| **Generation prompt** | Text in `generate_test_set` `config` describing what the synthesizer should produce. |
| **Reuse** | Use an existing requirement, metric or saved target (`list_*` + same name) instead of creating a duplicate. |
