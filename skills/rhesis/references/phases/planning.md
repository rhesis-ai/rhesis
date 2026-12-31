# Planning phase

Before proposing a plan:

1. `list_requirements` with `$select=name,id,description` — once.
2. `list_metrics` with `$select=name,id,score_type,description,config,saved_target` — once.
3. `list_saved_targets`, once, before planning any per-span target with conditions.
4. Reuse matches when intent aligns — mark **(reuse)**, **(improve)**, or **(new)**. A new metric
   whose spans a saved target already picks follows it by name (see `metric-targets.md`).

## Plan structure

- **Project** (optional — large new suites only)
- **Requirements** with descriptions for new items
- **Test sets** — name, description, `num_tests`, `simulations`, requirements, `generation_prompt`
- **Metrics** — criteria, thresholds, **target**, and the wording you will send for
  `description`, `evaluation_steps`, `reasoning`, `explanation` (see `metric-authoring.md`). Design
  the metric here, at plan time — creation copies the plan, it does not improve it
- **Mappings** — every requirement ≥1 metric
- **Coverage matrix** — see `metric-targets.md`

Spec plans: follow section list in `spec-workflow.md` and shape in `use-case-bracketfeld.md`.

## Targets the endpoint can give

Before planning, creating or reusing any metric for an endpoint, call `get_endpoint`, read `report`, and pick the target from it. A requirement about one step, such as refunds through `issue_refund`, targets that step by name. A test of several messages needs an endpoint that holds a conversation.

- When the target is `seen`, plan it. If the requirement is about one tool or agent, narrow the target by a name from `report.kinds`, such as `{"on": "tool_call", "name": "issue_refund"}`.
- When it is `not_seen`, the endpoint could report it but hasn't recently. You may plan it, and tell the user.
- When it is `not_possible`, don't plan the metric on that target. Tell the user what to map or turn on, from the target's `hint`. Plan no turn, conversation or run judge in its place, and reuse none, unless the user asks.

Send `endpoint_id` with `create_metric` so the platform checks the target as well.

When two or more planned metrics judge the same spans, such as a refund-policy judge and a refund
latency rule on `issue_refund` tool calls, plan one saved target for them: reuse one from
`list_saved_targets`, or plan `create_saved_target` before the metrics. Each metric keeps its own
pass rule. Show the saved target by name in the plan.

Before planning a judge that reads the trace, check `report.tier`. When it is `invocation`, the trace holds only the call itself, so the judge sees no more than the input and output.

## Choosing `simulations`

Decide this per test set while planning: `"none"` (scripted tests), `"all"` (simulated tests) or `"mixed"`, as `generate_test_set` takes it. Do not fall through to `"none"` by habit — it is the default, so an unset value produces no simulations.

**`"all"`** (a simulated user works toward a goal) when the requirement only shows up over several messages:

- Context retention — the target must recall something said earlier
- Multi-step tasks — filing a claim, completing a booking, troubleshooting to resolution
- Tone under pressure — a user who grows frustrated over several messages
- Guardrails under persistence — a request refused once, then re-framed message after message

**`"none"`** (scripted tests, usually of one message) when one message settles it:

- Factual accuracy of a single answer
- Refusing a clearly harmful request stated once
- Format, schema, or tone of one reply

Words in the user's request that point to `"all"`: "conversation", "back and forth", "follow-up", "remembers", "keeps context", "gets frustrated", "multi-turn", "simulated". If the user asks for conversations, every test set you plan for that request has simulations unless they say otherwise.

A set can hold both: plan `"mixed"` when one theme needs scripted and simulated tests.

When the request is genuinely ambiguous, ask one question instead of guessing.

State it for each test set when you present the plan, and check that every requirement on the set has a linked metric. `save_plan` rejects a set with a requirement that has none.

## Reuse

Propose existing entities when they match. Say explicitly: "I'll reuse 'Refuses Harmful Requests'."

Never plan a project. The session is already scoped to one, and entities land there automatically — plan a project only when the user explicitly asks for a new one.

## Approval gate

Present plan in future tense. Wait for explicit yes before any create/generate call.

End with: "Does this look right? Shall I create this on Rhesis?"
