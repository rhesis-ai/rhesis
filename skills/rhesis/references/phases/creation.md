# Creation phase

Execute the approved plan exactly — no extra entities.

## Order (mandatory)

1. Reuse lookup — resolve IDs via `list_*` + `$filter` if needed
2. `create_project` — only when the user asked for a **new** project. The session already has one; never create a project to "hold" this work
3. `create_requirement` — **(new)** only; name + description
4. Resolve all requirement IDs
5. Saved targets: `create_saved_target` for each new one the plan names, before the metrics that follow it
6. Metrics — **(reuse)** skip; **(improve)** `improve_metric`; **(new)** `create_metric` with plan name, **`config: {"target": {"on": ...}}`** from the plan's target (or **`saved_target_name`** when the plan has the metric follow a saved target), `score_type`, `evaluation_prompt`, plus `description`, `evaluation_steps`, `reasoning`, `explanation` written to the depth in `metric-authoring.md`. Do NOT use `generate_metric`
7. `add_requirement_to_metric` — all mappings before generation
8. `assign_tag` — if planned (PRD path); `entity_type` `Requirement` or `Metric`
9. `generate_test_set` — per set; `name` and `description` from the plan, `config.requirements`, `generation_prompt`, `simulations`, optional `sources`. **Send the plan's `simulations`** for each test set: `"all"` or `"mixed"` when the plan says so. Prefer over `create_test_set_bulk` unless importing verbatim user prompts.
10. **Wait for generation** — call `await_task` with the `task_id`(s) from the responses. Do NOT poll `get_job_status` manually; the system resumes when all tasks finish.
11. `get_test_set` + `list_test_set_tests` spot-check the generated tests **and requirement
    attribution** — every test's `requirement` must be one the plan asked for. If tests came back
    on requirements you never named (`Compliance`, `Reliability`, `Robustness` are the seeded
    org defaults), stop and tell the user rather than continuing to execution
12. Summarize by name (never IDs); offer execution: "Would you like me to run these against [endpoint name]?"

**Critical:** test sets are generated LAST, only after every requirement, metric, and requirement→metric link is in place. Calling `generate_test_set` before that point is rejected with "Cannot generate test sets yet…". Wait until the "Plan progress" line shows N/N for requirements, metrics, and mappings.

## Messages and simulations

A test is a list of messages. A written test sends the user messages you wrote. A test with a `simulation` has a simulated user who works toward a goal. One set can hold both. Two things go wrong here: a set meant to have simulations that has none, and tests attributed to requirements nobody asked for. Verify both at step 11.

- **`generate_test_set`**: pass `simulations: "all"`, or `"mixed"` for some of each. The synthesizer then writes goals and instructions. Omitting `simulations` produces written messages only, whatever the set is called.
- **`create_test_set_bulk`**: a test takes `messages`, `simulation` or both. `simulation` needs a `goal`; `restrictions`, `scenario`, `instructions`, `min_messages` and `max_messages` are optional. Expected replies go in `expect.replies`, one `{response, tool_calls}` per user message in order. There is no set-level type. The old fields (`turns`, `expect.goal`, `expect.restrictions`, `max_turns`, `prompt`, `test_type`, `test_configuration`) are refused, with an error naming what replaced each.

## Naming

Title Case, 2–5 words. No snake_case or `check_` prefixes.

## Metric depth

Send the full metric, not the minimum the API accepts. `description`, `evaluation_steps`,
`reasoning`, and `explanation` go on every `create_metric` call, written out — one sentence each is
a threadbare metric, not a shortcut. `evaluation_steps` uses the `Step N:` / `---` format. See
`metric-authoring.md` for the field-by-field requirements, worked examples, and anti-patterns.

## Field constraints

- `metric_type`: `"custom-prompt"`; `backend_type`: `"custom"`
- `score_type`: `"numeric"` or `"categorical"` only
- `config.target.on`: the plan's target, such as `"turn"` or `"conversation"`. Left out, a custom judge gets `"turn"`. In Architect, a call whose target differs from the saved plan is refused
- `saved_target_name`: the saved target the plan has the metric follow. Its conditions replace the metric's; send only the pass rule (`aggregate`, `min_share`) in `config.target`, with the saved target's `target`, when it isn't "all"
- `evaluation_steps`: steps joined by a line containing only `---`, each prefixed `Step N:` on its
  own line
- `threshold_operator`: `=`, `<`, `>`, `<=`, `>=`, `!=`
- `simulations`: `"none"`, `"all"` or `"mixed"`
- `priority`: integer, not string
- `config.requirements`: non-empty list of requirement **names**

## Never send

`id`, `user_id`, `organization_id`, `created_at`, `updated_at`, `owner_id`, `assignee_id`, `status_id`, `model_id`, `backend_type_id`, `metric_type_id`
