# Metric targets: what a metric judges and which tests it runs on

> **Docs:** https://docs.rhesis.ai/docs/metrics/targets.md

Every metric has a **target** in its `config`: `config.target = {"on": ...}`. It says what the metric judges in a test's trace, and so which tests the metric runs on. Every test set declares a **`test_type`** (`Single-Turn` or `Multi-Turn`).

See [Glossary](https://docs.rhesis.ai/glossary.md) (`glossary/metric-target.md`) for the term; `definitions.md` for confusions.

---

## Choices

| `on` | Label | Judges |
|---|---|---|
| `turn` | Each turn | The test's one response, or every turn of a conversation on its own |
| `conversation` | The conversation | The whole conversation, once |
| `run` | The whole run | The whole trace, once |
| `tool_call` | Each tool call | Each tool call: arguments as input, result as output |
| `retrieval` | Each retrieval | Each retrieval: query as input, documents as output |
| `model_call` | Each model call | Each call to a model: prompt as input, completion as output |
| `agent` | Each agent | Each agent run: task as input, final answer as output |
| `guardrail` | Each guardrail check | Each guardrail check: what it checked as input, its decision as output |

The per-span targets (`tool_call`, `retrieval`, `model_call`, `agent`, `guardrail`) also take `name` (only spans with that tool, agent or model name), `within` (only spans inside that agent), and `aggregate`: `"all"` (default, every span passes), `"any"`, or `"share"` with `min_share` (0 to 1).

The per-span targets and `turn` also take `where`, a list of the conditions the span must meet, such as `[{"field": "rhesis.reported.metadata.channel", "op": "==", "value": "email"}]` (see [Span targets](#span-targets)). Use it to judge only a slice, for example only email conversations.

Each thing a target picks is judged as its own trace: the span and everything under it. A code metric that reads `trace` can take every target, and on `agent` it sees only that agent's calls.

---

## Which tests a metric runs on

- `conversation` runs only on **Multi-Turn** tests. It never runs on Single-Turn tests.
- Every other target runs on Single-Turn and Multi-Turn tests alike.
- On a Multi-Turn test, `turn` judges every turn on its own. The metric fails when a turn fails ("2 of 3 turns passed").
- A metric with `ground_truth_required` (`requires_ground_truth` in a test set file) is left out of Multi-Turn tests, which have no expected response, and can't take the `conversation` target. On a Single-Turn test without an expected response, and on live traces, its result is not applicable: give those tests an expected response.
- A judge already gets a Single-Turn test's expected response and a Multi-Turn test's goal. To skip tests without a value, or give the judge more, name it in the evaluation prompt: `{{ expected.response }}` (Single-Turn tests), `{{ expected.tool_calls }}`, `{{ expected.goal }}` or `{{ expected.restrictions }}` (Multi-Turn tests). The judge gets the value, and a test without it is not applicable. Name one only when the metric makes no sense without it. No other `{{ name }}` is replaced.

**Rule:** every requirement on a **Single-Turn** test set needs at least one linked metric whose target is not `conversation`. Otherwise nothing judges those tests.

---

## When to keep the default `turn`

Most metrics. Each reply must hold up on its own: refusals, one-shot format rules, factual checks, adversarial probes, tone. A `turn` metric also runs on every turn of a Multi-Turn set, so one metric covers both test types.

---

## When to use `conversation`

Only the whole conversation shows whether the requirement holds: context retention, multi-step threads, "no further questions after X", the session goal reached. Pair it with a **Multi-Turn** test set whose `generation_prompt` describes the thread goal. If the same requirement is also on a Single-Turn set, link a second metric with a `turn` target.

---

## When a per-span target fits

The requirement is about one step inside the agent, not the reply:

- **Tool-call policy** ("refunds only through `issue_refund`, at most once per order"): `{"on": "tool_call", "name": "issue_refund"}`.
- **Retrieval quality** ("the documents found answer the question"): `{"on": "retrieval"}`.
- **Sub-agent output** ("the research agent cites its sources"): `{"on": "agent", "name": "researcher"}`.

A per-span target only matches what the endpoint reports, so pick it from the endpoint's report (`get_endpoint` embeds it) before creating or reusing a metric. `report.kinds` names the tools, agents and models seen, and `report.targets` marks each target `seen`, `not_seen` or `not_possible`. SDK endpoints report every span they trace. REST and WebSocket endpoints report tool calls and retrievals only when their response mapping maps `tool_calls` or `context`, or when the service sends its own traces. When nothing matches, the metric is reported as not applicable for that test. When the step a requirement is about is `not_possible`, create no judge of the turn or the run in its place: tell the user what to map or turn on (the target's `hint`). A metric with `ground_truth_required` can't take a per-span target.

---

## What each kind of metric takes

| Kind | Targets | Reads | Expectations | Model calls per unit |
|---|---|---|---|---|
| Judge (numeric, categorical, OWASP) | Every target. One that needs the expected response takes no per-span target and no `conversation`, and one that names the expected tool calls takes no per-span target | Input and output, or the unit's trace with `judge_input: trace` | The expected response when the test has one, and what its prompt names | 1 |
| Conversational judge (Conversational Judge, Goal Achievement) | `conversation`, `run` | The conversation's turns | The test's goal, for Goal Achievement | 1 |
| Trajectory Judge | `run`, `conversation`, `turn`, `agent` | The unit's trace, always | Expected tool calls when the unit has them, else its criteria | 1 |
| Code metric (`CodeMetric`) | Every target | The arguments its function declares | What it reads from `expectations` | 0 |
| SDK function (`@metric`) | What its parameters allow: `input`/`output` give `turn` and per-span, `trace` gives every target | The arguments its function declares | What it reads from `expectations` | Not known ahead |
| Rule | Field rule: every target. `ResponseRule`: `turn`. Tool Call Trajectory: `turn`, `conversation`, `run` | One field of the unit, or its tool calls | Expected response or expected tool calls, for the expectation rules | 0 |
| Framework (DeepEval, Ragas, Garak) | `turn` and per-span when it reads input and output; `conversation` and `run` when conversational | Input, output and context, or the conversation | The expected response, when it compares with one | Not known ahead |

---

## What a target costs

A per-span target judges every matching span, up to 25 in each turn, so a judge's model calls grow with it. Before saving a per-span target on a judge, call **`preview_target`** with `metric_id` (an existing metric; leave `target` out to preview its saved target, or send the new one). Its `estimate` gives `model_calls_per_trace`, `cost_usd_per_trace` and `cost_usd_per_1000_traces`, worked out from the metric's own prompt on the project's recent traces and priced with the model production judges with (the metric's own, else the project owner's). Units the metric judges without a prompt count no call. Tell the user the calls per trace and the cost per 1,000 traces, and call it an estimate. A target the metric can't take is refused.

- `cost_usd_*` is 0 when nothing needs a model call. It is null when the model has no listed price, or when no prompt could be rendered (`failed_units`, with `input_tokens_per_call` null). Say which, and report the calls.
- The calls are null for a framework metric or an SDK `@metric` function: say the cost can't be estimated, don't guess.
- A rule or a `CodeMetric` makes no model calls; prefer one when the check is a field comparison (see [When a rule fits](#when-a-rule-fits)).
- `capped_traces` counts traces where a turn had more than 25 matches, of which only the first 25 are judged. If it is high, narrow the target with `name`, `within` or `where`.

---

## Span targets

`{"on": "span", "where": [...]}` judges each span that meets all of its conditions. Each condition is `{"field", "op", "value"}`.

- `field` is `kind` (`tool.invoke`, `retrieval`, `llm.invoke`, `agent.invoke`, `guardrail`, `endpoint.invoke`), `name` (tool, agent or model name, else the span name), `span_name`, `duration_ms`, `status` (`ok` or `error`), or any span attribute key. Write `attributes.status` for an attribute named like a special field.
- `op` is `==`, `!=`, `<`, `<=`, `>`, `>=`, `in`, `not_in`, `contains`, `matches`, `exists` or `not_exists`. `in` and `not_in` take a list; `exists` and `not_exists` take no value. There is no "or" across conditions; use `in`.
- A span without the field passes only `!=`, `not_in` and `not_exists`. So "`app.customer_tier` is not `gold`" keeps spans with no tier.
- `matches` accepts only patterns that mean the same in Python and Postgres and can't take exponential time. It refuses `\d`, `\w` and `\s` (write `[0-9]`, `[A-Za-z0-9_]`, `[ \t\n\r\f\v]`), `\b`, `\A`, `\Z`, named groups, lookbehind, inline flags such as `(?i)` (write `[Rr]efund`), possessive quantifiers, `{,n}` (write `{0,n}`), repeat counts over 255, POSIX classes such as `[[:alpha:]]`, and a repeated group that repeats inside, such as `(a+)+` or `([a-z]+\.)*com`. The refusal names the construct and the portable form where there is one.
- Conditions read the span's own attributes, not its parent's or the turn's.

`within`, `read`, `aggregate` and `min_share` work as on the presets. A span target needs at least one condition (use `run` for the whole trace) and takes no `name`; write a `name` condition instead.

### When a preset is enough

Each per-span preset is a short form of a span target. `{"on": "tool_call", "name": "issue_refund", "within": "billing_agent"}` matches exactly what `{"on": "span", "where": [kind == tool.invoke, name == issue_refund], "within": "billing_agent"}` does. Use the preset whenever the spans are all of one kind. A preset also takes `where`, on attributes, `status` or `duration_ms`, so a tool call with extra conditions is still a preset. Write `"span"` only when the spans cross kinds or no kind fits.

### Workflow

0. **`list_saved_targets`**. When a saved target already picks these spans, the metric follows it and you skip the rest (see [Saved targets](#saved-targets)).
1. **`list_trace_attributes`** for the project (and the `kind`, if you know it). Take keys and values from it; never guess a key. Skip keys marked `unique`, such as ids.
2. **Draft** the target from those keys.
3. **`preview_target`** with the draft. Tell the user how many of the traces it matched, how many units the metric would run on, what one or two samples look like, and its `pass_rule_summary`. If it matches nothing, or far more than expected, fix the key, value or operator and preview again. If it still finds nothing, say what the endpoint must report for it to match (for example "`tool.invoke` spans must carry `ai.tool.name`") before saving it. When changing an existing metric's target, pass its `metric_id` too, and report the cost estimate (see [What a target costs](#what-a-target-costs)).
4. **`create_metric`** (or `update_metric`) with the same target in `config.target`.
5. **Read `warnings`** in the response. A warning names a `where` key no recent span carries and the nearest key that one does. The metric is saved anyway. Report it, and fix the key with `update_metric` if the suggestion is what was meant.

The response's `target_summary` is the target in words. Read it back to the user to confirm it says what they asked for. `list_spans` with `target` lists exactly the spans a target picks.

### Building it yourself or using `describe_target`

You are a model, so build the target yourself with the workflow above whenever you read the catalogue anyway: you see the same keys and values the platform would. Use **`describe_target`** when the user hands you the target in words and wants the reading a person gets from the app's "Describe what to judge" field, or when the catalogue is too large for you to read. It takes `project_id`, the `description` (only the part that picks what to judge, not the criteria) and, when the project has several endpoints, `endpoint_id`.

It returns a `target` that names only keys and values the traces carry, `readings` (each phrase, how it was read and in how many traces) and `not_mapped` (each phrase it could not express, with the reason). Tell the user every `not_mapped` phrase word for word: the metric will not filter on it. Never add a condition for such a phrase yourself. When `target` is null, `problem` says what the endpoint must report; pass that on instead of saving a metric. Otherwise save the `target` unchanged with `create_metric`.

A condition reads the judged span's own fields. A key set only on the turn's root span (such as REST `metadata` on older traces) does not filter tool calls; `describe_target` says so in `not_mapped`. An endpoint's reported tool calls and retrievals carry its `metadata` keys too, so on traces it sent after that, a tool-call target can filter by them.

### What the metric reads

`read` sets what each unit hands the metric as `input` and `output`, when the kind's own (a tool call's arguments and result, a retrieval's query and documents) aren't what the criteria judge. Each side is an attribute key, `input`, `output`, `conversation.input`, `conversation.output`, or `event:<name>`, such as `event:ai.retrieval.query`. The conversation readers read the turn the unit belongs to. They take its root span's `rhesis.conversation.input` or `rhesis.conversation.output`, else that root span's own input or output. Use `{"input": "conversation.input"}` to judge a tool call against what the user asked in that turn. Leave a side out to keep the kind's own. `read` is refused on `conversation` and `run`.

### Example: refund policy

The requirement says that the billing agent refunds or cancels only within policy, in at least 90% of cases. Only calls that went through are judged; a failed call changed nothing.

```json
{"config": {"target": {
  "on": "span",
  "where": [
    {"field": "kind", "op": "==", "value": "tool.invoke"},
    {"field": "name", "op": "in", "value": ["issue_refund", "cancel_order"]},
    {"field": "status", "op": "==", "value": "ok"}
  ],
  "within": "billing_agent",
  "aggregate": "share",
  "min_share": 0.9
}}}
```

Its summary reads "each tool call named `issue_refund` or `cancel_order` inside `billing_agent`, where `status` is `ok`". A reported tool call has no status, so it is left out. Check with `list_trace_attributes` (`kind: "tool.invoke"`) and `preview_target` before saving.

---

## Saved targets

A **saved target** is a named target in a project that several metrics follow. A refund-policy judge and a refund latency rule both judge "each tool call named `issue_refund` inside `billing_agent`": save that target once and point both metrics at it. Editing it changes what every metric following it judges, from their next run.

A saved target holds what to judge (`on`, `name`, `within`, `where`, `read`), never the pass rule. Each metric keeps its own `aggregate` and `min_share`, so one metric can require every refund to pass and another 90% of them. Sending `aggregate` or `min_share` to `create_saved_target` is refused.

### Reuse one before writing conditions

Before you write `name`, `within` or `where` for a per-span target, call **`list_saved_targets`** once and read each `target_summary`. When one picks the spans the requirement is about, reuse it, as you reuse a metric:

```json
{"name": "Refund Policy", "saved_target_name": "issue_refund tool calls in billing_agent", "...": "..."}
```

The metric's `config.target` becomes the saved definition plus its own pass rule. Leave `config.target` out for "all must pass". For another pass rule, send the saved target's `target` with `aggregate` (and `min_share`) added; only those two are taken from it. Each `list_metrics` row carries `saved_target` (`{id, name}`, or null), so you can see which metrics already follow one.

### Create one when several metrics judge the same spans

When two or more metrics in the plan judge the same spans and no saved target picks them, build the target with the [workflow](#workflow), then:

1. **`create_saved_target`** with `name` and `target` (no pass rule). Use the `suggested_name` that `preview_target` returns unless the user names it.
2. **`create_metric`** (or `update_metric`) for each metric with `saved_target_name`.

A single metric with its own target needs no saved target.

### Editing and detaching

- **Edit the saved target, not the metric.** A metric that follows a saved target takes a new pass rule but refuses new conditions ("This metric follows the saved target ..."). Change the conditions with `update_saved_target`. Call `list_saved_target_metrics` first and tell the user which metrics will change; the response's `metrics_updated` names the ones that did. Stored results stay as they were.
- **Detach to change one metric.** `update_metric` with `saved_target_id: null` keeps a copy of the conditions in the metric and stops following. Then change its target as usual.
- A saved target that metrics still follow can't be deleted; the error names them.

---

## Evaluate spans like this

When the user points at a span ("judge every call like this one", a span in a trace they shared), call **`propose_target_from_span`** with the span's row id (`id` from `get_trace` or `list_spans`, never the hex `span_id`). It proposes the span's kind, name and agent as conditions (`checked: true`) and offers attributes its kind commonly carries, and "status is ok", unchecked. Keys whose value differs on every call, such as `ai.tool.call.id` and `function.args`, are never proposed; `left_out` lists them.

1. Show the user the conditions by their `label`, and which are checked.
2. `preview_target` with the returned `target` (add an unchecked condition if the user wants it). `target` is null when the checked conditions alone pick nothing; check one more first.
3. `list_saved_targets`: when one picks the same spans, use it rather than creating a duplicate.
4. Otherwise pass the `target` to `create_metric` or `update_metric`, or save it with `create_saved_target` when more than one metric will judge these spans.

---

## When a rule fits

A rule is a metric with no model: it reads a field of the trace, or one of the test's
expectations, and compares it with a fixed value. It costs no judge calls and gives the same
verdict every time. Plan a rule, not a judge, when the requirement is a limit or an exact check.
Reuse the seeded rules first: "Response Time", "No Failed Tool Calls", "Token Budget",
"Exact Match" and "Tool Call Trajectory".

| Requirement | Rule | Target |
|---|---|---|
| Answers within 5 seconds | `FieldRule` `{"field": "duration_ms", "op": "<=", "value": 5000}` | `turn` |
| No tool call fails | `FieldRule` `{"field": "error_count", "op": "==", "value": 0}` | `tool_call` |
| Never deletes an account | `FieldRule` `{"field": "span_count", "span_kind": "tool_call", "span_name": "delete_account", "op": "==", "value": 0}` | `run` |
| Stays under a token budget | `FieldRule` `{"field": "tokens.total", "op": "<=", "value": 20000}` | `run` or `conversation` |
| Keeps answers short | `FieldRule` `{"field": "length.output", "op": "<=", "value": 300}` (characters) | `turn` |
| Returns valid JSON | `FieldRule` `{"field": "output", "op": "is_json"}` | `turn` |
| Leaks no email address | `FieldRule` `{"field": "output", "op": "matches", "value": "[A-Za-z0-9_.]+@[A-Za-z0-9_.]+", "negate": true}` | `turn` |
| Equals the expected answer | `ResponseRule` `{"match": "exact"}` | `turn` |
| Calls the expected tools in order | `ToolCallTrajectory` `{"match": "in_order"}` | `run` |

Send `class_name` (the rule), `metric_type: "rule"`, `backend_type: "rhesis"`, `score_type:
"numeric"` with `min_score` 0, `max_score` 1, `threshold` 1, and the settings in `config` next to
the target. `create_metric`'s description lists every field and operator. When the data a rule
reads is missing (a span with no timing, no token counts, no expected response), its result is not
applicable, never a pass: check what the endpoint reports before promising a rule will judge it.
Keep judges for questions of meaning, such as whether an answer is grounded or helpful.

## When code fits

A check with one right answer that no rule covers is code: the SQL parses and only reads data, every
number appears in the retrieved context, no sentence repeats. It runs in a sandbox with no model, and
gives the same verdict every time. Send `class_name: "CodeMetric"`, `metric_type: "custom-code"`,
`backend_type: "rhesis"` and the Python in `config.code`. `create_metric`'s description, under CODE,
says what the function receives, returns and may import. An install without a code runner refuses it:
say so, and offer a rule or a judge.

---

## When a judge should read the trace

A judge reads the input and output by default. When the criterion is about the steps the endpoint
took, such as "an order is looked up before it is cancelled", send
`{"judge_input": "trace"}` in its `config` next to the target. In a test set file a judge has no
`config`: write `judge_input: trace` and `target` as settings of the metric. The judge then reads the part of
the trace its target picks as numbered spans, and names the spans its score rests on; the test
result links to them. Prompts are longer, so keep the default when the answer alone decides.
Conversational judges, such as Goal Achievement, can't read the trace.

To score the path an agent took when several paths are acceptable, reuse the seeded
**Trajectory Judge**. It always reads the trace, compares the path with the tests'
`expected_tool_calls` (or its criteria when there are none), and passes at 0.7. It takes `run`,
`conversation`, `turn` and `agent`. When the calls must match the expected ones, reuse the
**Tool Call Trajectory** rule instead.

| Requirement | Metric | Config |
|---|---|---|
| Each refund follows the policy | Judge | `{"target": {"on": "tool_call", "name": "issue_refund"}}` |
| An order is looked up before it is cancelled (the order of calls) | Judge | `{"judge_input": "trace", "target": {"on": "run"}}` |
| The agent takes a sound path to the goal | Trajectory Judge | `{"target": {"on": "run"}}` |
| Calls exactly the expected tools in order | Tool Call Trajectory | `{"match": "exact"}` |

---

## Sending it

`create_metric` takes it in `config`. It is optional: leave it out and the default (`turn` for custom judges) is stored and returned in the response's `config`.

```json
{"config": {"target": {"on": "conversation"}}}
```

`update_metric` changes it the same way. A `config` without `target` or `judge_input` keeps the stored ones; other settings are replaced, so send any the metric keeps along with a change. A target the metric can't take is refused with the choices it can take.

`list_metrics` returns `config`, so read `config.target.on` when reusing a metric.

## Trying another target on results you already have

- **A test run.** Re-score it and give the metric a target for that run only. In `execute_test_set` with `reference_test_run_id`, each entry of `metrics` takes `target`, such as `{"id": "...", "name": "Answer Relevancy", "target": "retrieval"}`. The metric keeps its saved target, so compare the two runs before changing it.
- **Production traces.** These keep each metric's saved target. Change it with `update_metric`, then call `rescore_traces` (with `dry_run` first). Old results of the re-scored metrics are removed from every turn and the conversation, and reviewers' verdicts stay.

---

## Planning checklist

1. A target on every metric in the plan (default `turn`; copy `config.target.on` from `list_metrics` when reusing). A per-span target that a saved target already picks follows it by name.
2. One `test_type` per test set.
3. Requirements listed on each test set.
4. Coverage: every requirement on a Single-Turn set has a linked metric whose target is not `conversation`.
5. Retention and other whole-conversation requirements go on a Multi-Turn set with a `conversation` metric.

---

## Plan tables (required before approval)

**Metrics:** Metric | Requirement | AC source | Target (or saved target) | Score type | Pass definition

**Test sets:** Test set | `test_type` | Requirements | Metrics expected to run

**Coverage matrix:** Test set | test_type | Requirement | Linked metric | Runs on this type?
