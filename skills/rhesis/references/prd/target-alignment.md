# Metric target ↔ test set alignment (platform rules)

**Start here for what each target judges:** [metric-targets.md](../metric-targets.md).

The PRD skill plans a **target on every metric** (`config.target.on`) and a **`simulations` value on every test set** (`none`, `all` or `mixed`), so that every requirement has a metric that checks it. The project's default metrics run anyway, but they don't check your requirements: only a metric linked to a requirement does.

## How the platform resolves metrics at run time

A test is judged by the metrics of all these places together, each metric once:

1. The **project's defaults** (`project_default` on `list_metrics`)
2. The metrics attached to the **test set**
3. The metrics linked to the test's **requirement**
4. The project metrics **attached to the test** (`attached_metrics` on `update_test`)
5. The test's **own** metrics (`metrics` on the test)

Metrics picked for a run (`metrics` on `execute_test_set`) replace 1 to 3 for that run. 4 and 5 still run.

**Goal Achievement** is a project default. It judges whether a simulation reached its goal within its restrictions. Don't plan a second metric for that. A scripted test has no goal, so it is not applicable there.

Then the platform keeps the metrics that can judge the test:

| Test | Runs | Left out |
|---|---|---|
| Scripted | Every target. `turn` judges each turn on its own | Metrics that name an expected value, such as `{{ expected.response }}`, when the test has none |
| Simulated (a simulated user works toward a goal) | Every target. `turn` judges each turn on its own | Metrics that name `{{ expected.response }}`, unless a scripted turn before the simulation has one |

A per-span target (`tool_call`, `retrieval`, ...) that matches nothing in a test's trace is reported as **not applicable** for that test, with the reason. A test whose metrics are all not applicable is Inconclusive.

## Test set `simulations` decides what gets generated

`generate_test_set` → `simulations`:

- **`"none"`** (default): each test is scripted: messages written in advance, usually one, each reply with its expected response
- **`"all"`**: each test has a simulation with a **goal**. Penelope plays the user.
- **`"mixed"`**: some of each, in one set

**Implication:** requirements that only make sense over several messages (context retention, multi-step refund thread) need:

1. A metric with a `conversation` target
2. A test set with **simulations** whose `generation_prompt` targets those requirements

One-shot guardrails (secrecy, one-shot refusal) need:

1. A metric with a `turn` target (the default)
2. A test set with `simulations: "none"`. The same metric also judges every reply of a simulation.

## PRD → target decision table

| PRD signal | Target | `simulations` |
|---|---|---|
| "Shall not disclose…" (one-shot probe) | `turn` | `none` |
| "Retain context ≥ N follow-ups without re-asking ID" | `conversation` | `all` |
| "Refund only if ≤ 30 days" tested via one message | `{"on": "tool_call", "name": "issue_refund"}` when the endpoint reports it; when `not_possible`, say what to map | `none` |
| Same refund rule exercised **after** a status thread | `turn` (checks every reply) or `conversation` (checks the thread's outcome) | `all` |
| "Order number OR email" single lookup | `turn` | `none` |
| Full thread (status + refund, no re-entry) | `conversation` for retention; separate metrics per FR | `all` |
| "Refunds go through `issue_refund` only" | `{"on": "tool_call", "name": "issue_refund"}` | Any |
| Off-topic one-sentence redirect | `turn` | `none` |

When the same requirement needs **both** a one-shot probe and a check of the whole conversation, link two metrics to it: one `turn`, one `conversation`.

## Plan requirements (mandatory columns)

### Metrics table

| Metric | Requirement | AC source | Target | Score type | Pass definition |

Fill the target on every row, even when it is the default `turn`, so the choice is visible to the user.

### Test sets table

| Test set | `simulations` | Requirements targeted | Metrics expected to run |

**Coverage check before user approval:**

For each test set, every requirement listed must have **at least one** linked metric. Every target runs on scripted and simulated tests.

```
∀ test_set T, ∀ requirement B ∈ T.requirements:
  ∃ metric M linked to B
```

If not, link a metric to that requirement. Do not proceed. Architect's `save_plan` refuses a plan that fails this check.

## Common failure modes

| Mistake | What happens |
|---|---|
| Context-retention FR judged only by a `turn` metric | Each reply is judged on its own; nothing checks retention across the thread |
| Metric naming `{{ expected.response }}` on a set of simulated tests | Not applicable to every test with no expected response |
| Per-span target on an endpoint that reports no such spans | Not applicable on every test |

## Creation order reminder

1. Create requirements
2. Create metrics **with `config.target` from the plan** (or omit it for `turn`)
3. `add_requirement_to_metric` for each mapping
4. Generate the test sets, each with its planned `simulations` (`mixed` when one set needs scripted and simulated tests)
5. Tag entities
