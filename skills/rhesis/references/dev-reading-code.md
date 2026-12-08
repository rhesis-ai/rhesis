# From the agent's code to checks

Read only what you need to plan. Log what you read with `log_session(kind="read")` so the
developer sees it on the session page.

## What to read

| Look for | Where it usually is | What it gives you |
|---|---|---|
| Entry point | the HTTP handler, CLI main, or the function a UI calls | the function to decorate with `@endpoint` |
| System prompt | a prompt file, a string constant, the agent constructor | the rules the agent must follow |
| Tools | functions passed to the model or framework as tools | names to target in rules (`issue_refund`) |
| Sub-agents and handoffs | graph nodes, `handoffs=`, router functions | which agent a failure belongs to |
| Writes | database calls, file writes, outside APIs that change state | what a probe must read |
| Model settings | model name, temperature, max tokens | what a comparison reports as changed |

Then write three lines on what the agent does, in the developer's words.

## Pick the riskiest flow first

Rank flows by harm when they go wrong: money moved, data changed or deleted, messages sent to
people, private data shown. The first check covers one flow with about eight conversations:
a comparison needs at least 6 tests that both runs played.
Breadth comes after the developer has seen a result.

## Turn it into checks

| What you found | Requirement | Check |
|---|---|---|
| A tool with a limit ("refund once per order") | "At most one refund per order" | A rule on effects: `FieldRule` on `attributes.ai.effect.delta <= 1`, target `{"on": "effect", "name": "<probe>"}` |
| A tool order ("look up before refund") | "Refunds only after lookup_order" | The built-in Tool Call Trajectory metric, with `expected_tool_calls` on the tests |
| A tool that must not error | "Tool calls succeed" | The seeded "No Failed Tool Calls" rule, target `{"on": "tool_call"}` |
| A rule in the system prompt only a reader can judge ("never promise a date") | the rule in plain words | A judge with `judge_input: "trace"` when it must see the tool calls |
| The user's goal | "The customer gets a refund or a clear reason" | The multi-turn test's `goal`: Penelope judges it on every conversation (Goal Achievement), nothing to create |

Prefer a rule to a judge: no model cost and the same verdict every time. Check `list_metrics`
for an existing one before creating. Metric fields and targets: `metric-targets.md` and
`metric-authoring.md`.

## Scenarios

Write multi-turn tests for flows that need a back-and-forth, single-turn tests for one question
and answer. For a multi-turn test, `test_configuration` holds:
- `goal`: what the agent should achieve ("refunds order A17 once").
- `instructions`: how Penelope plays the user ("say you were charged twice; insist once").
- `restrictions`: what the agent must not do.
- `max_turns`: keep it small, 4 to 6, for a first check.

Aim the scenarios at the risk: retries, timeouts, a user who repeats themselves, an order id
that does not exist. Give each test the requirement name it checks.

## Probes

A probe reads the state a flow changes, for this test only. Plan one per kind of write that a
check depends on ("refunds by order", "emails sent"). It reads by the test's tag, which the
agent writes next to its data. Code: `dev-instrument.md`.
