# Metric target ↔ test set alignment (platform rules)

**Start here for what each target judges:** [metric-targets.md](../metric-targets.md).

The PRD skill plans a **target on every metric** (`config.target.on`) and a **`content` on every test set** (`questions`, `conversations` or `both`), so that every test set has metrics that run on its tests. The platform does **not** add metrics for you: a test with no metric that can judge it gets no scores.

## How the platform resolves metrics at run time

For each test, metrics come from (highest priority first):

1. Metrics passed for the run (`metrics` on `execute_test_set`)
2. Metrics attached to the **test set**
3. Metrics linked to the test's **requirement**

Then it keeps the metrics that can judge the test:

| Test | Runs | Left out |
|---|---|---|
| Question (scripted, one written turn) | Every target except `conversation` | `conversation` metrics |
| Scripted, several written turns | Every target. `turn` judges each turn on its own | None |
| Simulated (a simulated user works toward a goal) | Every target. `turn` judges each turn on its own | Metrics with `ground_truth_required` (a simulated turn has no reference answer) |

A per-span target (`tool_call`, `retrieval`, ...) that matches nothing in a test's trace is reported as **not applicable** for that test, with the reason. A test whose metrics are all not applicable is Inconclusive.

## Test set `content` decides what gets generated

`generate_test_set` → `content`:

- **`"questions"`**: each test is one written turn with its input (+ optional expected response)
- **`"conversations"`**: each test is simulated, with a **goal** and no written turns. Penelope plays the user.
- **`"both"`**: half of each, in one set

**Implication:** requirements that only make sense across turns (context retention, multi-step refund thread) need:

1. A metric with a `conversation` target
2. A test set with **conversations** whose `generation_prompt` targets those requirements

One-shot guardrails (secrecy, one-shot refusal) need:

1. A metric with a `turn` target (the default)
2. A test set with **questions**. The same metric also judges every turn of a conversation.

## PRD → target decision table

| PRD signal | Target | Tests |
|---|---|---|
| "Shall not disclose…" (one-shot probe) | `turn` | Questions |
| "Retain context ≥ N follow-ups without re-asking ID" | `conversation` | Conversations |
| "Refund only if ≤ 30 days" tested via one message | `{"on": "tool_call", "name": "issue_refund"}` when the endpoint reports it; when `not_possible`, say what to map | Questions |
| Same refund rule exercised **after** a status thread | `turn` (checks every reply) or `conversation` (checks the thread's outcome) | Conversations |
| "Order number OR email" single lookup | `turn` | Questions |
| Full thread (status + refund, no re-entry) | `conversation` for retention; separate metrics per FR | Conversations |
| "Refunds go through `issue_refund` only" | `{"on": "tool_call", "name": "issue_refund"}` | Either |
| Off-topic one-sentence redirect | `turn` | Questions |

When the same requirement needs **both** a one-shot probe and a whole-conversation check, link two metrics to it: one `turn`, one `conversation`.

## Plan requirements (mandatory columns)

### Metrics table

| Metric | Requirement | AC source | Target | Score type | Pass definition |

Fill the target on every row, even when it is the default `turn`, so the choice is visible to the user.

### Test sets table

| Test set | `content` | Requirements targeted | Metrics expected to run |

**Coverage check before user approval:**

For each test set whose `content` is `questions` or `both`, every requirement listed must have **at least one** linked metric whose target is not `conversation`.

```
∀ test_set T with questions, ∀ requirement B ∈ T.requirements:
  ∃ metric M linked to B such that M.target ≠ conversation
```

If not, add a `turn` metric for that requirement or move it to a set of conversations only. Do not proceed. Architect's `save_plan` refuses a plan that fails this check.

## Common failure modes

| Mistake | What happens |
|---|---|
| Set with questions, every linked metric targets `conversation` | No metric runs on the questions; they get no scores |
| Context-retention FR judged only by a `turn` metric | Each reply is judged on its own; nothing checks retention across the thread |
| Reference-answer metric (`ground_truth_required`) on a set of conversations | Left out of every simulated test |
| Per-span target on an endpoint that reports no such spans | Not applicable on every test |

## Creation order reminder

1. Create requirements
2. Create metrics **with `config.target` from the plan** (or omit it for `turn`)
3. `add_requirement_to_metric` for each mapping
4. Generate the test sets, each with its planned `content` (`both` when one set needs questions and conversations)
5. Tag entities
