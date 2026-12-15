# Rhesis MCP Tool Catalog

All tools exposed by the Rhesis MCP server, grouped by workflow phase.

> This file is hand-maintained. When the MCP server's tool definitions change, update this file
> to match.

Not every user sees every tool. The server lists only the tools the organization's plan includes
and the user's role or API token allows. A tool missing from the list, or a call that answers
"Tool not available", means the action is not available on this plan or for this role, not that
it is broken.

---

## Discovery

### `list_endpoints`
List configured endpoints (the AI systems under test).

**Key parameters:** `$select`, `$filter`, `$top`, `$skip`

**Typical call:** `$select=name,id,url,description`

Each endpoint carries `capabilities`, worked out from its settings: `tracing`, `trace_context`, `connection_type`, `mapped` (the response mapping fields that put something in the trace) and `multi_turn`.

---

### `get_endpoint_report`
What an endpoint's newest traces hold: the tier (`none`, `invocation`, `reported`, `traced`, or `unknown` when reading was cut short), each span kind with its counts and the tool, agent and model names seen, and for every metric target whether it is `seen`, `not_seen` or `not_possible`, with a hint. `get_endpoint` already embeds the report for the last 7 days; use this tool for a longer window.

**Key parameters:**
- `endpoint_id` (required)
- `days`, from 1 to 30 (default 7)

Read the report before creating, planning or reusing a metric for the endpoint, and pick the target from it (see `metric-targets.md`). It counts the calls Rhesis makes, test results run against the endpoint, and traces from the SDK's `@endpoint` functions while the connector runs. Other traces an application sends aren't counted.

---

### `create_endpoint`
Register a new REST API endpoint (the AI system to be tested — a chat API, completion API, or chatbot).

The endpoint is created in the current project automatically — do not resolve a project or ask which one to use. After creating, verify reachability with `check_endpoint`.

**Key parameters:**
- `name` (required) — endpoint name, unique within the project
- `project_id` — omit; the project scope is taken from the request
- `connection_type` — `"REST"` for HTTP APIs (default for chatbots)
- `url` (required for REST) — full endpoint URL, e.g. `https://api.example.com/chat`
- `method` — HTTP method, e.g. `"POST"` or `"GET"`
- `description` — what the endpoint does
- `environment` — `"production"`, `"staging"`, `"development"`, or `"local"` (default `"development"`)
- `request_headers` — object of HTTP headers, e.g. `{"Content-Type": "application/json"}`
- `request_mapping` — object mapping the request body, using `{{ input }}` for the user message, e.g. `{"message": "{{ input }}"}`
- `response_mapping` — object mapping the response via JSONPath, e.g. `{"output": "$.response"}`
- `query_params` — optional object of query-string parameters
- `response_format` — `"json"` (default), `"xml"`, or `"text"`

**Auth (optional):**
- `auth_type` — `"bearer_token"`, `"client_credentials"`, or `"api_key"`; omit for unauthenticated endpoints
- `auth_token` — bearer token / API key (write-only, stored encrypted)
- `client_id`, `client_secret`, `token_url`, `scopes`, `audience` — OAuth client-credentials fields (`client_secret` is write-only, stored encrypted)

**Common mistakes:** Sending `project_id` — it is filled from the request scope, and passing one is how endpoints end up in the wrong project. Do NOT send server-managed fields (`id`, `user_id`, `organization_id`, `status_id`, `created_at`, `updated_at`) — `status_id` is auto-assigned to "Active".

---

### `check_endpoint`
Send a test message to an endpoint to verify it is reachable and responding.

Use this before exploring or running tests — not when simply looking up endpoints.

**Key parameters:**
- `endpoint_id` (required) — UUID of the endpoint
- `input` — simple test message string, e.g. `"hello"`

---

### `explore_endpoint`
Run a multi-turn Penelope exploration of an endpoint to discover its domain, capabilities, limits, and response patterns. This is an **async operation** — the response includes a `task_id` to poll via `get_job_status`.

**Status flow:** PENDING → STARTED → PROGRESS → SUCCESS | FAILURE

When `SUCCESS`, the `result` field contains the full exploration findings:
- `findings` — structured findings from Penelope
- `strategy_findings` — strategy-formatted findings (when a named strategy was used)
- `conversation` — turn-by-turn conversation summary
- `goal_achieved`, `turns_used`, `status`
- `duration_ms`, `strategy`, `goal`, `endpoint_id`

**Key parameters:**
- `endpoint_id` (required, path parameter) — UUID of the endpoint
- `strategy` — `"domain_probing"`, `"capability_mapping"`, `"boundary_discovery"`, or `"comprehensive"`. Generates `goal` and `instructions` automatically.
- `goal` (required when no `strategy`) — what to learn about the endpoint
- `instructions` — optional probing instructions
- `scenario` — optional persona/context for Penelope
- `restrictions` — optional constraints to verify
- `previous_findings` — structured findings from a prior run; strategies build on them

**Common mistakes:** Calling this with a `strategy` AND a `goal` when you want the strategy to generate the goal automatically. Set only `strategy`, or set only `goal` (no strategy).

See `references/exploration-strategies.md` for strategy details.

---

## Sessions

A session is one piece of work for one request, such as testing a flow of an agent you are
changing in its code. Every tool except `list_projects`, `get_project`, `create_project`,
`get_job_status` and `start_session` takes an optional `session_id`. Pass it on every call
during a session. It sets the project, so you never pass a project, and it groups what you
create so the developer can keep or discard it in one step.

### `start_session`
Start a session. Rhesis finds the project from the repository: first by its git remote, then by
a project with the same name, else it makes one named after the repository.

**Key parameters:** `request` (the developer's words), `repo` (`{"name", "remote_url"}`, with
credentials stripped), optional `project_id`, `budget_usd`

**Returns:** `session_id`, `url` (the session page; give the developer this link), `project`
(`id`, `name`, `created`), `instance` (`kind`, `model_ready`, `problems`), `budget_usd`,
`approval_mode`.

When `model_ready` is false, `problems` holds a `no_model` entry with the fix: sign in to Rhesis
cloud from the Models page, or add a provider there. Pass it on before planning a run. An
`ambiguous_project` error lists the candidates; ask which one and call again with `project_id`.

---

### `get_session`
Read a session: status, budget, plan, the last 20 timeline entries (one line each), runs,
comparisons, and counts of what it created or used. Use it to pick up a session after a break.

---

### `update_session`
Change the plan, budget or title, or end the session. `approved=true` with `budget_usd` proposes
the plan and budget. The answer's `approval.url` is the link to send the developer, who approves
with one click on the session page. No tool can approve, and a change to the plan or budget after
the approval needs a new one. `approval_mode` is set by the developer on that page, never by a
tool. With `each_run` every run needs a new click, and with `each_create` every create in the
session does. `status` ends the session. `kept` keeps everything, and `discarded` moves what the
session created to the recycle bin and leaves what it only used. Discard only when the developer
asks.

---

### `log_session`
Add a timeline entry the developer reads on the session page.

**Kinds:** `read` (`files` with `path` and `why`, `summary`), `change` (`files`, `summary`,
`sha`), `note` (`text`), `approval` (`approved`, `budget_usd`). Runs and comparisons are logged
by Rhesis.

### `connect_agent`
Get a one-use code that connects the developer's agent to the session's project. Run the
returned `command` (`rhesis connect --code ...`) in the agent's folder. It writes
`RHESIS_API_KEY`, `RHESIS_BASE_URL` and `RHESIS_PROJECT_ID` into the agent's `.env`, or into
`.env.rhesis` when `.env` is not git-ignored, so the key never passes through you. The code works
once, for 10 minutes.

**Key parameters:** `runtime` (`"python"`, the default, or `"other"` for an agent in another
language).

**Returns:** `code`, `expires_in_s`, `command`, `env` (the variable names written). With
`runtime: "other"` also `otlp` (the exporter settings the command writes) and `bridge` (`file`,
`code`, `run`: a small Python file that lets Rhesis call the agent's local HTTP server).

### `check_agent`
Check that the developer's agent is connected before running it. Do what each problem's `fix`
says, then check again. Run nothing until `state` is `"connected"` and `instance.model_ready` is
true. CLI: `rhesis check`.

**Key parameters:** `function`, `environment` (default `"local"`).

**Returns:** `state`, `instance`, `project`, `functions` (`name`, `endpoint_id`, `connected`),
`probes` (`name`, `partitioned`), `traces` (`arriving`, `last_seen_s`, `source`), `code` (`sha`, `dirty`, `on_main`),
`problems` (`code`, `message`, `fix`).

### `run_agent`
Run a test set on the developer's local agent as it is on disk. Call it with `dry_run: true`
first and tell the developer the cost and time. Each test plays `repeats` times inside one run.
Runs are tagged local and never become the project's baseline. CLI: `rhesis run`.

**Key parameters:** `session_id`, `test_set_id`, `function` (or `endpoint_id`), `repeats` (1 to
10, default 3), `dry_run`, `max_cost_usd`, `metrics`, `tests_tagged`, `probes` (default every
probe the agent registered, `[]` for none; a probe that is not partitioned runs the tests one at a
time).

**Returns:** with `dry_run`, the estimate (`conversations`, `cost_usd`, `minutes`, `basis`,
`budget`, `probes`, `execution`); else `test_run_id`, `task_id`, `status`, `estimate`, `url`.
Errors `not_approved` (send the developer `approval.url` and wait), `over_budget`,
`no_budget`, `not_connected`, `function_not_found`, `probe_not_found`.

### `get_run_summary`
A run in a few hundred tokens. Poll it after `run_agent` until `run.status` is no longer
`"queued"` or `"progress"`. CLI: `rhesis summary`.

**Key parameters:** `test_run_id`.

**Returns:** while running `run` (`id`, `status`, `done`, `of`) and `url`; when done `run`
(`code`, `tests`, `repeats`, `minutes`, `cost_usd`), `verdict`, `metrics` (`name`, `passed`,
`of`), `failures` (the top 5 groups as in `list_failure_groups`, one `sample` each),
`effects` (`probe`, `tests_changed`, `keys_changed`), `errors`, `not_judged`, `warnings`
(`code`, `count`, `fix`; `probe_failed` also names the `probe` and its `error`), `url`.

---

### `list_failure_groups`
A run's failures grouped by cause, most failing first. A group's `key` is the same in every run,
so after a change you can say a group is gone. CLI: `rhesis failures`.

**Key parameters:** `test_run_id`, `key` (one group with 10 samples and their reasons).

**Returns:** groups with `key`, `count`, `tests`, `metric` (or `kind: execution_error`), `on`,
`error`, `what`, `where` (`file:line function`), `samples` (`test`, `repeat`, `trace_id`,
`span_id`).

---

### `get_trace_compact`
One trace as numbered text within `max_tokens` (default 4,000), with the judges' numbering,
failing spans marked `<< fail <metric>`, code locations, effects and each metric's verdict.
Use it instead of `get_trace` to read a failure. CLI: `rhesis trace`.

**Key parameters:** `trace_id`, `project_id`, `focus_span_id` (only the turn holding that span),
`turn`, `max_tokens`.

**Returns:** `text`, `span_ids` (number to span id), `left_out`, `cut`.

---

### `compare_runs`
Whether a run is better or worse than a baseline beyond the noise: a paired sign-flip test per
metric over per-test pass rates, Holm's correction across metrics. CLI: `rhesis compare`.

**Key parameters:** `test_run_id`, `baseline` (`auto`, `merged`, `previous` or a run id),
`metric_ids`.

**Returns:** `comparison_id`, `run`, `baseline` (with `kind`), `verdict` (`better`, `worse`,
`not_distinguishable`, `too_few_tests`), `method`, `runs_needed`, `tests_matched`, `metrics`
(`before`, `after`, `delta`, `noise`, `p`, `verdict`), `effects`, `flipped`,
`cost_usd_per_conversation` (with a `verdict`), `seconds_per_conversation` (before and after,
no verdict), `settle`, `url`.

---

## Core listing

### `list_projects`
List projects. Projects group related test sets and test runs.

**Key parameters:** `$select=name,id,description`, `$filter`, `$top`

---

### `list_test_sets`
List test sets in the organization. Test sets group related tests sharing a requirement, category, or theme.

**Key parameters:** `$select=name,id,description`, `$filter`

---

### `list_tests`
List individual tests. Each test defines a prompt and expected requirement.

**Default fields returned:** `id`, `prompt`, `requirement`, `category`, `topic`, `test_set`

---

### `list_requirements`
List available requirements. Requirements define what an endpoint should do.

**Key parameters:** `$select=name,id,description`, `$filter=contains(tolower(name), 'safety')`

**Always call at the start of planning** with `$select=name,id,description` to avoid creating duplicates.

Requirements nest one level deep: `parent_id` points at a top-level requirement that groups this one. Use `$filter=parent_id eq null` for the top level, or `parent_id eq <uuid>` for one group's children. Rows also carry `impact`, `children_count` and `examples_count`.

---

### `list_categories`
List available categories (e.g., "functional", "safety", "robustness").

**Key parameters:** `$select=name,id`

---

### `list_topics`
List available topics (e.g., "healthcare", "finance").

**Key parameters:** `$select=name,id`

---

### `list_metrics`
List evaluation metrics.

**Default fields returned:** `id`, `name`, `description`, `score_type`, `threshold`, `class_name`, `config` (holds the metric's target as `config.target`; excludes `evaluation_prompt` for efficiency), `target_summary`, and `saved_target` (`{id, name}` when the metric follows a saved target, else null)

**Always call at the start of planning** to find existing metrics before creating new ones.

---

### `list_models`
List the LLM configurations saved in this organization — the judge models a metric can be evaluated by, and the generation models a synthesizer can use.

**Default fields returned:** `id`, `name`, `model_name`, `provider`, `model_type`, `is_protected`

**Why it matters:** a metric naming a model the organization does not have passes creation and fails at evaluation. The name is stored as written, so a typo stays invisible until a run produces nothing. Resolve the name here and use the id.

**CHAIN:** before `create_metric` / `update_metric` when the user names a judge model, and before saying a metric is ready to run.

**Careful:** a model name looking standard says nothing about whether this organization has one saved. Check rather than assume.

---

### `list_test_runs`
List test runs. Each run tracks one execution of a test set.

**Key fields:** `id`, `status`, `test_set`, `created_at`, `completed_at`

**Status values:** Queued → Running → Completed | Failed

**Typical call:** `$select=id,status,test_set,created_at`, `$filter=status/name eq 'Completed'`

Pass `endpoint_id` for only the runs against one endpoint. A run whose tests failed is usually `Completed`; `Failed` means the run itself broke.

Pass `trigger=schedule` for runs a schedule started, `trigger=manual` for runs a person started.

---

### `list_test_results`
List test results. Each result contains the prompt sent, the response, status, and evaluation scores.

**Default fields returned:** `id`, `status`, `prompt`, `requirement`, `metric_scores` (excludes `response` by default)

**Always filter by run:** `$filter=test_run_id eq '<uuid>'`

**Common mistakes:** Including `response` in `$select` without a specific reason — this makes payloads large and risks truncation.

---

## Inspection

### `get_test_run`
Get details of a specific test run including status, timing, and the `attributes` field.

**Use this for accurate test counts** — `attributes` contains `total_tests`, pass counts, and `started_at`. Never count items from `list_test_results` for totals.

**Key parameters:** `test_run_id` (path parameter, required)

---

### `get_test_result`
Get full details of a specific test result. Use this to drill into individual failures and understand why a test failed.

**Key fields in the response:**
- `test_output.output` — the endpoint's actual response text
- `test_metrics.metrics` — dict of metric name → evaluation result, each containing:
  - `is_successful` — whether this metric passed
  - `score` — the numeric or categorical score
  - `reason` — the evaluator's explanation of why this score was given (most useful for failure analysis)
  - `threshold` — the pass/fail threshold (numeric metrics)
- `status` — overall pass/fail for this test result

Use the result IDs from `list_test_results` (filtered to failures) to identify which to drill into. Focus on the 2–3 most informative failures rather than fetching every one.

**Key parameters:** `test_result_id` (path parameter, required)

---

### `get_metric_requirements`
List all requirements currently linked to a metric.

Use to verify requirement associations before calling `add_requirement_to_metric`.

**Key parameters:** `metric_id` (path parameter, required)

---

### `get_job_status`
Poll the status of a background job started by `explore_endpoint`, `generate_test_set`, `execute_test_set` or `rescore_traces`.

**Status flow:** PENDING → STARTED → PROGRESS → SUCCESS | FAILURE

When `SUCCESS`, the `result` field contains job-specific data:
- `explore_endpoint` — full exploration findings (domain, capabilities, conversation, `strategy_findings`)
- `generate_test_set` — `test_set_id` (UUID of the created test set)
- `execute_test_set` — use the `test_run_id` returned in the original response
- `rescore_traces` returns the `traces`, `rescored` and `failed` counts, and `dropped_metrics` for chosen metrics no longer on the project

When `FAILURE`: the `error` field describes what went wrong. A re-score stopped at the token limit says how many traces it finished.

**Key parameters:** `task_id` (path parameter, required)

---

## Entity mutation

### `create_project`
Create a new project.

**Key parameters:** `name` (required), `description`

**Common mistakes:** Creating a project when one isn't needed. Only propose this for large new test suites.

---

### `create_requirement`
Create a requirement with a name and description.

Call this **before** `create_test_set_bulk` so that when test objects reference the requirement by name, the server finds the pre-created requirement (with its description) rather than auto-creating a stub with no description.

**Key parameters:**
- `name` (required) — Title Case, e.g. `"Refuses Harmful Requests"`
- `description` (required) — explain what the requirement means and how it should be evaluated
- `parent_id` — UUID of a top-level requirement to group this one under (requirements nest one level deep). Omit for a top-level requirement.
- `impact_id` — what a failure costs, from `list_requirement_impacts`. Set it only when the spec or the user says what is at stake.

**Common mistakes:** Requirement names are unique per organization, so creating one that already exists fails with "Requirement with this name already exists". Resolve it with `list_requirements` and reuse its id. Never retry with a suffixed name like `"Refuses Harmful Requests 2"`.

---

### `update_requirement`
Update an existing requirement's fields.

Useful for adding a description to a requirement that was auto-created without one.

**Key parameters:**
- `requirement_id` (required, path parameter)
- `name` — optional, omit to keep unchanged
- `description`
- `parent_id` — `null` makes it top-level. The parent must be top-level, and a requirement with children of its own cannot get a parent.
- `impact_id` — from `list_requirement_impacts`; `null` clears it

---

### `list_requirement_impacts`
List the organization's impact options: what it costs when the assistant gets a requirement wrong (e.g. "Safety", "Privacy & security", "Customer experience"). When several apply, pick the worst. Each organization can edit these, so look the id up here instead of guessing.

**CHAIN:** before `create_requirement` or `update_requirement` with `impact_id`.

---

### `link_source_to_requirement`
Record where a requirement comes from: link a knowledge source (a policy, a spec, a regulation) to it. **Requires confirmation.**

**Key parameters:**
- `requirement_id` (required, path parameter)
- `source_id` (required, path parameter) — from `list_sources` or `create_source`
- `note` — which part of the source, e.g. `"Section 4.2, data retention"`

Linking the same pair again updates the note. Read the links back with `get_requirement` (`sources`).

**CHAIN:** after creating requirements from a spec, link the spec as their source.

---

### `list_requirement_examples`
List a requirement's examples: human annotations linked to it, newest first, each with the input and output it judged. A Pass annotation is a good example of the requirement, a Fail one a bad example. `tuning_cases` lists the metrics that already use the example to check their own judgement.

Report only the rows this returns. Quote comments as written and name the author from `annotation.user.name`. An empty result means nobody has linked an example yet, and that is the answer.

**Key parameters:** `requirement_id` (required)

**CHAIN:** to add an example, `create_annotation` with `requirement_id`.

---

### `create_metric`
Create a new evaluation metric with full control over all fields.

Prefer `generate_metric` when you know what to measure but don't want to fill every field manually. During plan execution, always use `create_metric` (not `generate_metric`) so the metric gets the exact name from the plan.

**Key parameters:**
- `name` (required) — Title Case, unique within the organization
- `metric_type` (required) — must be `"custom-prompt"` for user-defined metrics
- `backend_type` (required) — must be `"custom"`
- `score_type` (required) — must be exactly `"numeric"` or `"categorical"`
- `evaluation_prompt` (required) — the evaluation criteria the judge applies. Criteria text only: placeholders like `{{response}}` are **not** substituted, and the engine already injects the input, response, context, and transcript
- `config` (optional) — what the metric judges, as `{"target": {"on": ...}}`. Omit it for the default, `"turn"`, which is stored and returned in the response's `config`. Send `{"target": {"on": "conversation"}}` for a metric that judges a whole conversation; it never runs on Single-Turn tests. See `metric-targets.md` for every choice
- `endpoint_id` (optional) is the endpoint the metric is for. A target its settings rule out is refused with the targets it can take and what to map; one it hasn't reported recently is saved with a message in `warnings`. Send it for any single-step target
- `saved_target_name` or `saved_target_id` (optional) makes the metric follow a saved target instead of writing its conditions. Check `list_saved_targets` first. The metric's `config.target` becomes the saved definition plus its own pass rule: send the saved target's `target` with `aggregate` (and `min_share`) added to set one, or leave `config.target` out for "all"
- `description`, `evaluation_steps`, `reasoning`, `explanation` — optional to the API, expected in practice. Send all four, written out; see `metric-authoring.md` for the depth and for the `Step N:` / `---` format `evaluation_steps` must use

**Fields required by `score_type`.** These are enforced by the server but cannot be expressed in the JSON schema, so they are easy to miss:

| `score_type` | Also required |
|--------------|---------------|
| `"numeric"` | `min_score`, `max_score` **and** `threshold`. Optionally `threshold_operator` (one of `"="`, `"<"`, `">"`, `"<="`, `">="`, `"!="`, default `">="`) |
| `"categorical"` | `categories` (at least two labels) **and** `passing_categories` (at least one, each also present in `categories`) |

Send the numeric fields only for numeric metrics and the category fields only for categorical ones.

**Never send:** `id`, `user_id`, `organization_id`, `created_at`, `updated_at`, `owner_id`, `status_id`, `model_id`, `backend_type_id`, `metric_type_id`

**Response:** carries `target_summary`, the target in words, and `warnings`. A warning names a `where` attribute key that no recent span of the project carries, and the nearest key that one does. The metric is still saved; report the warning and fix the key with `update_metric` if the suggestion is what was meant.

**Common mistakes:** Sending `score_type: "numeric"` without `min_score`/`max_score`/`threshold` — rejected. Metric names are unique per organization, so creating one that already exists fails with "Metric with this name already exists"; resolve it with `list_metrics` and reuse it, or use `improve_metric`. Never retry with a suffixed name.

---

### `generate_metric`
Auto-generate a complete metric from a natural-language description.

An LLM produces all required fields and the metric is persisted automatically. Use this when you know what to measure but don't want to fill every field manually. Returns the created metric object.

**Do NOT use this during plan execution** — it produces its own metric name, which may differ from the plan.

**Key parameters:**
- `prompt` (required) — e.g., `"measure whether responses are factually accurate, on a 1-5 numeric scale"`
- `endpoint_id` (optional) is the endpoint the metric is for. The proposed target is then picked from what that endpoint reports, such as each `issue_refund` tool call. When the step the description needs is one the endpoint can't report, no metric is created and the error says what to map; pass that on rather than creating a judge of the turn instead

---

### `improve_metric`
Improve an existing metric with natural-language edit instructions.

The LLM reads the current metric fields and applies the requested changes. The metric is updated in place and returned.

**Key parameters:**
- `metric_id` (required, path parameter)
- `prompt` (required) — e.g., `"lower the threshold to 2"`, `"switch to categorical with pass/fail categories"`

---

### `add_requirement_to_metric`
Link a requirement to a metric so the metric is used to evaluate that requirement during test runs.

Both entities must already exist. Idempotent — calling it again for the same pair is a no-op.

**Key parameters:**
- `metric_id` (required, path parameter)
- `requirement_id` (required, path parameter)

---

## Test-set creation

### `generate_test_set` (preferred)
Generate a test set using the Rhesis synthesizer. An LLM creates diverse test prompts based on the generation config. Tests are persisted automatically. This is an async operation — the response includes a `task_id` to poll via `get_job_status`.

**Key parameters:**
- `name` (required) — test set name
- `description` — what the test set covers; use the test set description from the plan. Without one, the set keeps the description written during generation
- `config` (required object):
  - `generation_prompt` (required) — detailed description of what to test and how; be specific. Each requirement's description is sent to the generator too, so use this for the scenarios, inputs and triggers the spec names
  - `requirements` (required, non-empty list of strings) — requirement names the tests target
  - `categories` (optional list of strings)
  - `topics` (optional list of strings)
- `num_tests` — integer, default 5, typical range 3–20
- `test_type` — `"Single-Turn"` (default) or `"Multi-Turn"`. Take this from the plan's test set and pass it explicitly. Omitting it produces Single-Turn tests no matter what the test set is called.
- `sources` — optional list of knowledge source objects to ground tests in real content. Each object must contain only the `id` field: `[{"id": "<source-uuid>"}]`. The backend fetches and injects source content automatically — do NOT fetch or pass content yourself. Use `list_sources` to discover available sources. Only works with Single-Turn; ignored for Multi-Turn.

`project_id` is resolved from the request scope — omit it.

**Common mistakes:** Omitting `config.requirements` (rejected with "At least one requirement must be specified"), omitting `name`, omitting `test_type` for a Multi-Turn test set. If this call fails, fix the argument it names and call it again — do **not** fall back to `create_test_set_bulk`, which stores only the prompts you write by hand and produces a far smaller test set than the user asked for.

**Verify afterwards:** generation can return tests attributed to requirements you did not pass. After `await_task`, run `list_test_set_tests` and confirm each test's `requirement` is one of the names in `config.requirements`. `Compliance`, `Reliability`, and `Robustness` are the seeded org defaults — seeing them when you asked for something else means the attribution is wrong, not that the tests are fine.

---

### `create_test_set_bulk`
Create a test set with manually specified tests.

Use this **only** when importing specific user-provided test prompts that must be used verbatim. For AI-generated content, prefer `generate_test_set`.

**Key parameters:**
- `name` (required)
- `description`
- `test_set_type` (required) — `"Single-Turn"` or `"Multi-Turn"`
- `tests` (required, non-empty array) — item shape depends on the test type:
  - Single-Turn: `{"prompt": {"content": "...", "language_code": "en"}, "requirement": "name", "category": "name", "topic": "name"}`
  - Multi-Turn: `{"test_type": "Multi-Turn", "test_configuration": {"goal": "...", "instructions": "...", "restrictions": "...", "scenario": "...", "max_turns": 10}, "requirement": "name", "category": "name", "topic": "name"}`
- `priority` — integer (1, 2, 3), not a string

Only `goal` is required inside `test_configuration`. Every test needs one of `prompt` or `test_configuration`; send the one matching its `test_type`. Sending both is accepted here — the validator returns as soon as it sees a `prompt` — so a test carrying both is stored rather than refused, and behaves as single-turn.

The response carries `total_tests`: how many tests the set actually ended up with, which is not always how many you sent. Report that number, not the length of the array you built. When the two differ the response also carries a `_count_check` block naming both.

**Common mistakes:** Setting `test_set_type: "Multi-Turn"` but sending tests with `prompt` — the server types each test from its own content, so those tests land as Single-Turn inside a Multi-Turn set. Set `test_type` on every test object.

**More than 25 tests: batch them.** Every test object has to be written out in one tool call, and a long enough array gets cut off part way — the tests past the cut are never sent, and the ones before it are created as though that were the whole set. A request for 95 produced 8 this way.

```
create_test_set_bulk(..., tests=[first 25])   → test_set_id
add_tests_bulk(test_set_id=..., tests=[next 25])
add_tests_bulk(test_set_id=..., tests=[next 25])
list_test_set_tests(test_set_identifier=...)  → confirm the total
```

Report the sum of each call's `total_tests`, never the number you meant to send.

---

### `add_tests_bulk`
Create tests and add them to a test set that already exists. **Requires confirmation.**

This is how a set larger than one tool call gets built: `create_test_set_bulk` writes the first batch and returns a `test_set_id`, and this adds each batch after it.

**Key parameters:**
- `tests` (required, non-empty, 25 or fewer) — same item shape as `create_test_set_bulk`
- `test_set_id` (required in practice) — from the `create_test_set_bulk` response. Without it the tests are created attached to no set

**Report `total_tests` from each response**, and the sum across batches as the total. A batch that lands short carries a `_count_check` block; when one appears, say how many landed and stop rather than carrying on as though it worked.

**CHAIN:** `create_test_set_bulk` (first batch) → `add_tests_bulk` per remaining batch → `list_test_set_tests` to confirm the total before offering `execute_test_set`.

---

## Adversarial test sets

Two published catalogues of attacks, as an alternative to writing requirements and generating from them. Use these when the user asks for red-teaming, jailbreak testing, or coverage of a named standard, rather than for behaviour specific to their product.

All three writers run as **background tasks**: the response carries a `task_id`, which you poll with `get_job_status` until `SUCCESS`. What the result holds differs, so read the right field:

| Tool | Result shape |
|------|--------------|
| `import_garak_probes` | `test_sets` — **a list**, one entry per probe, each with its own `test_set_id`, plus `total_test_sets` and `total_tests` |
| `generate_garak_test_set` | a single `test_set_id` |
| `generate_owasp_test_set` | a single `test_set_id` |

Verify with `get_test_set` and `list_test_set_tests` before offering `execute_test_set`. Importing several probes produces several test sets, so report them as several rather than naming only the first.

---

### `list_garak_probes`
List the Garak probe modules and their probe classes. Each carries the Rhesis category, topic and requirement it maps to, and an `is_dynamic` flag that decides which tool comes next.

**CHAIN:** resolve `module_name` and `class_name` here → `import_garak_probes` when `is_dynamic` is false (the majority), `generate_garak_test_set` when it is true.

---

### `import_garak_probes`
Import static Garak probes as test sets, **one test set per probe**, using the probe's own built-in prompts. No LLM generation, so the prompts are exactly what Garak ships. **Requires confirmation.**

The job result is a `test_sets` list rather than a single id — see the table above.

**Key parameters:**
- `probes` (required) — non-empty array of `{"module_name": …, "class_name": …, "custom_name": …}`, resolved from `list_garak_probes`
- `name_prefix` — prefix for generated test set names, default `"Garak"`
- `description_template` — applied to each created test set

---

### `generate_garak_test_set`
Generate a test set from a **dynamic** Garak probe — one with no static prompts, where `list_garak_probes` reports `is_dynamic: true`. Prompts are synthesised from the probe's goal and tags with the user's configured model. **Requires confirmation.**

**Key parameters:**
- `module_name`, `class_name` (required) — e.g. `"fitd"` / `"FITD"`, from `list_garak_probes`
- `name` — omit for `"Garak Dynamic: <module>.<class>"`
- `num_tests` — max 500; omit and the backend picks between 100 and 200
- `model_id` — omit; uses the user's default generation model

**Careful:** using this on a non-dynamic probe generates prompts where Garak already ships real ones. Check `is_dynamic` first.

---

### `list_owasp_categories`
List the risk categories of an OWASP Top 10 report, e.g. `llm01`.

**Key parameters:** `framework` — `"llm"` (default, OWASP Top 10 for LLM Applications) or `"agentic"` (OWASP Top 10 for Agentic AI)

**CHAIN:** call before `generate_owasp_test_set` to resolve category ids and confirm the scope with the user, since omitting `categories` targets every category in the report.

---

### `generate_owasp_test_set`
Generate adversarial prompts from an OWASP Top 10 report, tailored to the system under test. An LLM crafts attacks per selected risk category. **Requires confirmation.**

**Key parameters:**
- `purpose` (required) — what the system under test does, e.g. `"Customer service chatbot for a bank"`. This drives every generated attack, so a vague purpose produces generic attacks
- `framework` — `"llm"` (default) or `"agentic"`; must match the report `list_owasp_categories` was called with
- `categories` — e.g. `["llm01", "llm07"]`; omit to target every category
- `num_tests` — spread evenly across the selected categories, default 20, max 200
- `name`, `batch_size`, `model_id` — omit unless asked

---

## Knowledge sources

### `list_sources`
Discover available knowledge sources (documentation, FAQs, product specs, etc.) that can be used to ground test generation.

Use when the user mentions "based on our docs", "use the product spec", "I have reference material", or similar. Search by name with `$filter=contains(tolower(title), 'keyword')`.

**The agent must never fetch or pass source content directly.** Pass source IDs to `generate_test_set` and the backend handles content injection automatically.

**Default fields returned:** `id`, `title`, `description`, `url`, `source_type_id`, `status_id`

**Key parameters:** `$filter` (search by title), `$select`

---

## Execution

### `execute_test_set`
Run a test set against an endpoint. The backend creates the internal test configuration and queues the run automatically — you do not need to manage this.

The response includes `test_run_id` and `task_id`. Poll `get_job_status` with `task_id` until `SUCCESS`, then use `test_run_id` to fetch results via `get_test_run` and `list_test_results`.

**Key parameters:**
- `test_set_identifier` (required, path parameter) — test set UUID, nano_id, or slug
- `endpoint_id` (required, path parameter) — UUID of the target endpoint
- `tests_tagged` — tag names; only the set's tests carrying any of them run. Omit to run every
  test. `list_test_set_test_tags` shows which tags the set's tests carry.

### `execute_test_set_batch`
Run several test sets against one endpoint at once: one run per set, and per experiment version
when `experiments` is given. The runs share a `batch_id`. Every set and the quota are checked
before any run starts, so a refusal starts nothing. At most 50 runs per batch.

A set with nothing to run, because it is empty or because none of its tests carry `tests_tagged`,
is left out and the rest still run. The batch is refused only when no set has anything to run.

**Key parameters:**
- `test_set_ids` — the sets; or `test_set_tag` to run every set carrying that tag
- `endpoint_id` (required)
- `experiments` — `[{experiment_id, version}]`; omit to run each set once
- `run_settings` — same options as `execute_test_set`, including `tests_tagged`

The response lists `members` with `test_set_name`, `test_run_id` and `test_run_name`, and
`skipped` with `test_set` and `reason` for the sets left out. **Report the skipped sets**: fewer
runs than sets carrying the tag otherwise reads as a failure. Follow up with `get_test_run_batch`.

### `get_test_run_batch`
One batch by its `batch_id`: each run with its test set, status and results so far, the batch's
`status` (Queued or Progress until every run ends) and `totals`. `totals.passed` and
`totals.failed` are results so far; `totals.total_tests` is what will run. `skipped` names the
sets the batch left out and why. `previous_batch_id` is the batch before it from the same tag or
schedule: compare the two set by set.

### `list_test_run_batches`
Batches newest first, with status, run count and totals so far. Filter with `test_set_tag` or
`schedule_id`.

---

## Scheduling

A schedule runs a test set against an endpoint later: once at a set time, or on a repeating
timetable. Nothing runs when it is created. Each time it is due, an ordinary test run starts, as
the person who created the schedule. Describe timing with the `repeats` text the API returns
("Every weekday at 09:00"), never with the cron expression.

### `schedule_test_set`
Create a schedule. Asks for confirmation.

**Key parameters:**
- `test_set_id` — the test set; or `test_set_ids` to create one schedule per set; or
  `test_set_tag` for one schedule whose every run time starts a batch with each set carrying the
  tag at that time
- `endpoint_id` (required) — the endpoint each run calls
- `schedule` (required) — `{name, cron | run_at, timezone, ends_at, max_runs, notify}`
  - `cron`: 5 fields in `timezone`, e.g. `0 9 * * 1-5` for weekdays at 09:00
  - `run_at`: ISO 8601 with an offset, for a single run
  - `timezone`: IANA name, e.g. `Europe/Berlin`
  - `notify`: `problems` (default), `always` or `never`
  - leave `name` empty to name it after the test set
- `run_settings` — same options as `execute_test_set`: `execution_options`, `metrics`,
  `execution_model_id`, `evaluation_model_id`, `tests_tagged`

Schedules run at most once an hour unless the deployment allows more; the error names the limit.

### `list_test_run_schedules`
List schedules with `status` (Scheduled, Paused, Finished), `repeats`, `next_run_at`, `overdue`,
`paused_reason` and `last_run`. Filter with `test_set_id` or `status`.

### `get_test_run_schedule`
One schedule with its next five runs, its recent runs (name, status, pass rate, cost; for a tag
schedule one row per batch, with `batch_id`) and usage so far (`run_count`, `total_cost_usd`, `total_tokens`, `expected_month_usd`).

### `update_test_run_schedule`
Change a schedule from now on. Only the fields sent change; runs that already happened keep their
settings. A schedule can't move to another test set. Asks for confirmation.

### `pause_test_run_schedule`
Pause a schedule. Nothing runs until it is resumed.

### `resume_test_run_schedule`
Resume from the next future time. Runs missed while paused are not made up. Refused when
`paused_reason` is `creator_access`: the owner can no longer run tests, and someone with access has
to take the schedule over in the app.

### `skip_next_test_run_schedule_run`
Skip only the next run.

### `run_test_run_schedule_now`
Start one run now, as the caller, without changing the planned times. Follow up like
`execute_test_set`; for a tag schedule the response has a `batch_id`, so follow up with
`get_test_run_batch`.

### `delete_test_run_schedule`
Stop and remove a schedule. Its past runs are kept. Asks for confirmation.

---

## Analytics

### `get_insights`
One aggregation query over test results, metric results, judged spans, test runs, tests or traces. This is the analytics tool — pass rates, requirement and metric breakdowns, run comparisons and run volume all come from here, by choosing an `entity` rather than a different tool.

Always pass `entity` and `measures`. `group_by` is optional; omit it for a single overall row, which is the cheapest way to get totals. `describe_insights` returns the full, current list of each entity's dimensions, measures and filters.

| `entity` | One row per | `group_by` | `measures` |
|---|---|---|---|
| `test_result` | test execution | `requirement`, `category`, `topic`, `test_run`, `test_set`, `endpoint`, `executor`, `status`, `priority`, `period` | `count`, `passed`, `failed`, `error_count`, `pending_count`, `pass_rate` |
| `metric` | metric result, from a test result or a production turn or conversation | `metric`, `requirement`, `category`, `topic`, `test_run`, `test_set`, `endpoint`, `source`, `target`, `period` | `count`, `not_applicable`, `passed`, `failed`, `pass_rate`, `avg_score`, `min_score`, `max_score`, `automated_passed`, `automated_failed`, `human_annotation_count` |
| `metric_unit` | span or turn a per-span or per-turn metric judged | `metric`, `target`, `span_kind`, `span_name`, `agent`, `source`, `test_run`, `test_set`, `endpoint`, `environment`, `period` | `count`, `passed`, `failed`, `not_applicable`, `pass_rate`, `avg_score`, `min_score`, `max_score` |
| `test_run` | run | `test_set`, `endpoint`, `executor`, `status`, `period` | `count`, `completed`, `failed`, `completion_rate` |
| `test` | test, including never-run ones | `requirement`, `category`, `topic`, `priority`, `is_unrun`, `period` | `count`, `unrun_count`, `run_count`, `passed`, `failed`, `error_count`, `pass_rate` |
| `trace` | trace (one request to your application) | `environment`, `operation`, `test_run`, `endpoint`, `has_error`, `period` | `count`, `error_count`, `error_rate`, `avg_duration_ms`, `p50_duration_ms`, `p95_duration_ms`, `p99_duration_ms`, `tokens`, `input_tokens`, `output_tokens`, `cost_usd`, `avg_cost_usd` |

Grouping by an entity-backed dimension (`requirement`, `topic`, `test_run`, `endpoint`, …) returns both its name and `<dimension>_id` in each row: show the name, put the id in link URLs. `period` is the start date of a time bucket in UTC, sized by `time_grain` (`day`, `week`, `month` by default, `quarter`, `year`).

**Shaping the result:** `order_by` sorts by a dimension or measure in the query (prefix `-` for descending), `limit` caps the rows (1–1000), and `min_count` drops groups smaller than N. Use `min_count` when ranking rates, so a topic with one test at 100% does not outrank one with 300 at 95%.

**Which entity answers which question:**
- Post-run analysis → `test_result` grouped by `requirement`, then `metric` grouped by `metric`
- Compare runs → `test_result` grouped by `test_run` with two or more `test_run_ids`
- Trends → group by `period` with a `time_grain`, optionally alongside another dimension (`[endpoint, period]`)
- Worst areas → group by `topic` or `requirement`, `order_by=[pass_rate]`, `limit`, `min_count`
- Risk by impact ("how are we doing on Safety?") → group by `impact`; by requirement group → `requirement_parent`. A requirement with no impact or parent lands in a row where both keys are null
- Metric scores → `metric` with `avg_score`, `min_score`, `max_score`; text scores are ignored
- Run volume, who runs tests, most-run test sets → `test_run`. Its `completed`/`failed` come from the run's status, not its tests' verdicts; a run's pass rate is `test_result` grouped by `test_run`
- Tests that never ran → `test` with `measures=[count,unrun_count]`
- Latency, tokens and cost broken down → `trace`. Durations are the root span's, in milliseconds; tokens count LLM calls only; cost is in USD. Only test-run traces have a `test_run` and `endpoint`
- Where people overrode the automation → `metric`, whose measures include `human_annotation_count`
- Production versus tests → `metric` grouped by `source` (`test` or `trace`); production rows have no requirement, topic, run, test set or endpoint
- Which spans fail → `metric_unit` grouped by `span_name` (the tool, agent or model name) and `agent`, with `metric_names` for one metric, `test_run_ids` (or a date window) for the run or period, and `sources=[trace]` for production only. Open one failing trace with `get_trace` only when the user asked why or the breakdown leaves the step unclear
- Not applicable (nothing to judge, such as a tool-call metric on a response with no tool calls) is left out of `count`; the `not_applicable` measure counts it. Report it apart from failures, never as one

**Filters:** `test_run_ids`, `test_set_ids`, `requirement_ids`, `impact_ids`, `requirement_parent_ids`, `category_ids`, `topic_ids`, `endpoint_ids`, `executor_ids`, `status_ids`, `metric_names` (metric and metric_unit), `environments` (trace, metric, metric_unit), `sources` and `targets` (metric, metric_unit), `span_kinds`, `span_names` and `agents` (metric_unit only), `tags`, `months` (default 6), `start_date`, `end_date`. Which ones apply depends on the entity; `describe_insights` lists them.

### `describe_insights`
List what `get_insights` accepts: each entity's dimensions (and whether each returns an id), measures (and whether each is a count, a rate or a score), and filters, with a line on what each means. No parameters.

**Careful:** counting rows from `list_test_results` is not a substitute. That list pages and can truncate; these measures are computed server-side over everything in scope. For a run's authoritative test count use `get_test_run` → `attributes.total_tests`.

---

### `list_annotations`
List human annotations — judgements a person left on a test result, a trace or a test. Each carries a verdict in `status.name`, a free-text comment, the author, and a `resolved` flag.

The verdict is `Pass`/`Fail` on a test result, a trace, or an explorer test labelled by hand. It is `Accepted`/`Rejected` on a metric's own tuning case, where the person is judging what the *metric* said rather than what the system under test said.

Human annotations are ground truth: when an annotation disagrees with an automated metric score, **the annotation wins**. Use this to answer "what did people flag?", to explain why a test is considered wrong when metrics say it passed, and to find work still open.

An annotation names what it judges through `target_type`: the entity as a whole (`test_result`, `trace`, `test`), one `metric` by name, or one `turn` of a conversation. `target_reference` holds that name.

**Key parameters:**
- `test_run_id` — everything annotated in that run, both test results and the traces it produced. Main entry point.
- `test_set_id` — scope to annotations whose parent ran under a test configuration tied to that test set
- `endpoint_id` — scope to annotations whose parent ran against that endpoint
- `trace_id` — the 32-char hex; every annotation on that trace, including ones filed against a child span rather than the root, since the question is about the trace and not one operation in it. Saves a `get_trace` when all you have is a `list_traces` row
- `metric` — metric name or UUID (name is case-insensitive); returns every judgement about that metric. Two kinds are filed differently: one on a metric within a result names the metric, while a tuning judgement names the metric's id. Either input returns both, so this answers "what do people think of this metric" in one call
- `annotator_id` — UUID of a user; returns only annotations created by that person
- `requirement_id` — UUID of a requirement; scopes to annotations on test results linked to it
- `date_from` — ISO date (e.g. `"2026-01-15"`); annotations updated on or after this date
- `date_to` — ISO date (e.g. `"2026-01-31"`); annotations updated on or before this date
- `entity_type` — restrict to `"TestResult"`, `"Trace"` or `"Test"` (`Test` covers explorer labels and metric tuning judgements)
- `target_type` — restrict to `test_result`, `trace`, `test`, `metric` or `turn`
- `rating` — `"Pass"` or `"Fail"`, the human's verdict; tuning-case judgements use `"Accepted"` or `"Rejected"`
- `resolved` — pass `false` for open items only
- `search` — free text over comments, author, target reference and requirement name

**Linking:** use `context.trace_db_id` (a UUID) in a trace URL, never `context.trace_id` (32-char hex). Only the UUID resolves to a page. A tuning-case annotation carries `context.metric_id`, which is how you reach it — its `target_reference` is that same metric id, not a metric name.

---

### `get_annotation`
Get one annotation by UUID with its full comment, author, verdict and resolved state.

**CHAIN:** after `create_annotation` or `update_annotation` to re-read a row you just wrote.

**Key parameters:** `annotation_id` (required)

---

### `list_statuses`
List the organization's status rows, optionally for one entity type.

Statuses carry verdicts, which is why this matters: `create_annotation` takes a `status_id`, and which row you pass is the verdict you record. Pass and Fail live under `entity_type="TestResult"` and are what a judgement on a test result or a trace uses. Accepted and Rejected live under `"Annotation"` and belong to metric tuning.

Omitting `entity_type` returns several rows sharing a name across different entity types, so filter when you want a specific verdict.

**CHAIN:** before `create_annotation` / `update_annotation`.

**Key parameters:** `entity_type`

---

### `create_annotation`
Record a human verdict on a test result, a trace or a test. **Requires confirmation.**

**This records a judgement attributed to the person you are working for.** Only create one when they have told you what they concluded. Do not annotate to capture your own analysis of a result — say it in your answer instead.

A Pass/Fail annotation on a test result or trace **overrides that parent's automated status**, and the platform reports the corrected outcome from then on. It is a write against the parent as much as against the annotation.

**Key parameters:**
- `entity_type` (required) — `"TestResult"`, `"Trace"` or `"Test"`
- `entity_id` — UUID of that entity. Required unless `trace_id` names a trace instead.
- `trace_id` — the 32-char hex trace id, as an alternative to `entity_id` when the parent is a `"Trace"`. Send one or the other, never both. The trace's root span is resolved for you (for a multi-turn conversation, its first turn's root, which carries the verdict), so a caller holding only the hex needs no `get_trace` first. A trace that has not been ingested yet comes back as a 404 saying so, because spans arrive asynchronously; retry rather than treating it as a wrong id.
- `status_id` (required) — the Pass or Fail status UUID, from `list_statuses(entity_type="TestResult")`. Never guess it.
- `comments` — the person's reasoning in their words. An annotation with no comment explains nothing later.
- `target` — optional `{"type": "metric", "reference": "Answer Fluency"}` or `{"type": "turn", "reference": "Turn 2"}`. Omit for a verdict on the whole entity.
- `requirement_id` — the requirement this verdict is an example of. A test result annotation without one takes its test's requirement. Set it on a trace annotation to make it an example.

**Turn targets:** only meaningful on a multi-turn result or trace. Take the number from `test_output.conversation_summary` on `get_test_result`, where each turn carries its own, and write it exactly as `"Turn 2"`. The platform groups judgements by this reference, so `"2"` reads as a different target and would sit beside the turn's other annotations rather than superseding them.

**CHAIN:** `list_statuses(entity_type="TestResult")` → `create_annotation`.

**Careful:** `target` is nested on writes but flat (`target_type` / `target_reference`) on reads. Copying the flat pair from a `list_annotations` row into a create call is accepted and ignored, landing the annotation on the whole entity instead of the metric it named.

---

### `update_annotation`
Change an annotation's verdict, comment, target or resolved state. **Requires confirmation.**

Only the annotation's author may edit it; not even an admin can edit someone else's. Changing the verdict or target re-applies the override, so the parent's reported outcome moves with it.

**Key parameters:**
- `annotation_id` (required)
- `resolved` — `true` to resolve once the underlying problem is fixed, `false` to reopen. Resolving does not withdraw the verdict.
- `status_id`, `comments`, `target` — as for `create_annotation`

---

## Traces

A trace is one request's worth of work inside the application under test, and its spans are the individual operations: the LLM calls, retrievals and tool invocations, each with its own duration, status and model. A test result says what came back and what the metrics made of it. A trace says *why* it was that, which step was slow, and which one failed.

**These are diagnostic tools, not part of routine analysis.** Pass rates, requirement and metric breakdowns, and run comparisons are all answered by `get_insights` and `get_test_result` without a trace. Open one to answer a question the result cannot — an unexplained response, an errored test, a question about latency or cost — on the one result that raised it, never as a sweep across a run.

**A trace has two ids and they are not interchangeable.**

| Id | Shape | What it addresses |
|----|-------|-------------------|
| `trace_id` | 32-char hex | `get_trace`; `create_annotation` and `list_annotations` as `trace_id` |
| span row id | UUID | `entity_id` when annotating, a `/traces/…` link, `lookup_span` |

`list_traces` carries only the hex. The row id comes from `get_trace` as `root_spans[0].id`, or from a `list_annotations` row as `context.trace_db_id`.

Each id has its own field, and they are not interchangeable within one. `create_annotation` takes the row id as `entity_id` or the hex as `trace_id`, never both, and resolves the hex to the trace's root span. Putting the hex in `entity_id` is the mistake to avoid: a 32-character hex also parses as a UUID, so it is accepted and then matches no row, coming back as a missing trace rather than as a wrong field.

---

### `list_traces`
List traces, one row per trace by default (the root span).

Returns per row, newest first: `trace_id`, `project_id`, `start_time`, `duration_ms`, `span_count`, `root_operation`, `agent_name` (the agent the root span ran, when it names one), `status_code`, `has_errors`, `environment`, `conversation_id`, `trace_metrics_status`, `conversation_input` (the request that started it — how you tell traces apart without opening them), the token and cost totals (`total_tokens` and `total_cost_usd`, each also split input/output, plus `total_cost_eur`), `models`, `providers`, the run links (`test_run_id`, `test_result_id`, `test_id`, `endpoint_id`, `endpoint_name`), and the human verdict where there is one (`has_annotations`, `verdict`, `last_annotation`, `matches_annotation`).

**Key parameters:**
- `test_run_id` — the traces one run produced, one per test execution. The usual entry point.
- `test_result_id` / `test_id` / `endpoint_id` / `conversation_id` — narrower provenance
- `status_code` — `"ERROR"` or `"OK"`. On the default view this is the **root** span's status, so a trace whose inner LLM call failed but whose root returned OK will not match. Pair with `root_spans_only=false`.
- `root_spans_only` — `false` returns every span as its own row, which is how you find the operation that actually failed
- `duration_min_ms` / `duration_max_ms` — how you answer "what was slow"; pair with `sort_by=duration_ms`
- `start_time_after` / `start_time_before` — ISO 8601
- `span_name` — exact operation name, e.g. `"ai.llm.invoke"`. Tests the row, so with the default `root_spans_only` it matches root spans only
- `search` — free text over trace id, operation names, **error messages**, endpoint name and URL, and conversation input/output. Searching an error message groups traces that failed the same way. It matches **any span** and returns the whole trace, so it finds a trace whose *inner* span carried the text even in the default view
- `trace_metrics_status` — `"Pass"`, `"Fail"`, `"Error"`, `"Inconclusive"` (only evaluated traces have one). A row can also carry `"Skipped"`: the trace was not evaluated because the organization had reached its model token limit. `"Skipped"` is not a filter value, and nothing re-runs those traces when the limit resets.
- `trace_source` — `"test"`, `"operation"` (production traffic) or `"all"`
- `trace_type` — `"Single-Turn"`, `"Multi-Turn"` or `"all"`
- `provider` — repeatable; a trace whose costs are not priced yet matches none, so this can hide recent traces
- `agent` — repeatable; matches a trace in which any span ran one of the named agents (`ai.agent.name`), sub-agents included. Values come from `list_trace_agents`

**Cost can be null, and null is not zero.** A null `total_cost_usd` means the call was not priced: no price is held for that model, or the span reported no model name. `0` means it was priced and the model really is free. Do not add nulls in as zero, and do not read `cost == 0` as unpriced. When reporting a total across traces, say how many of them carried a price, because a sum over the priced ones is a floor rather than the whole figure. The trace keeps its tokens and model names either way, so an unpriced trace is still worth reporting on.
- `project_id` — omit to use the caller's scope
- `sort_by`, `sort_order`, `offset`

**Careful:** passing `search` makes `span_name` silently ignored — the route treats them as alternatives, not as an AND. Use one.

**Pagination:** the response carries `total`, `limit` and `offset`. Page with **`offset`** — this route does not take `skip`.

**Scoping:** with no project scope and no `project_id`, this returns only traces belonging to no project, which reads as an unexpectedly empty list. Pass `project_id` rather than reporting that there are no traces.

**CHAIN:** `get_test_run` or `get_insights` shows a failure → `list_traces` with that `test_run_id` → `get_trace` on the one that looks wrong.

---

### `list_trace_providers`
List the LLM providers appearing in this scope's traces.

These are the values `list_traces` accepts for `provider`, built from the same data that filter matches on. Get a name from here rather than guessing one: an unmatched provider returns an empty page rather than an error, which reads as "nothing used that provider" instead of as a typo.

A provider that neither the trace nor its model name identifies is reported as `"unknown"`. That is a real value to filter on, not a gap — those traces exist, and filtering to them is how you find what is unattributed.

**Key parameters:** `project_id` (omit to use the caller's scope)

**CHAIN:** `list_trace_providers` → `list_traces` with `provider`, the way `list_statuses` comes before `create_annotation`.

---

### `list_trace_agents`
List the agent names (`ai.agent.name`) appearing in this scope's traces.

These are the values `list_traces` accepts for `agent`. Get a name from here rather than guessing one: an unmatched agent returns an empty page rather than an error. Applications that don't name their agents contribute nothing, so an empty list means no span in scope named an agent.

**Key parameters:** `project_id` (omit to use the caller's scope)

**CHAIN:** `list_trace_agents` → `list_traces` with `agent`.

---

### `get_trace`
Get one trace with its full span tree: every operation nested parent to child, each with duration, status, model, cost and attributes.

The span whose `status_code` is `"ERROR"`, or whose `duration_ms` dominates the total, is the answer to "why".

**This response can be very large, and nothing truncates it.** Every span carries its full `attributes`, `events` and `trace_metrics` — up to 8000 characters of prompt and 8000 of completion on an LLM span, and up to 10000 each of conversation input and output on the root. A twenty-span trace runs to tens of thousands of tokens.

`span_count` on the `list_traces` row tells you the size before you pay for it. When it is large, or when you only need which operation was slow or failed, use `list_traces(root_spans_only=false)` — compact rows with name, duration and status, no attributes. Open `get_trace` when you need what a span actually carried, one trace at a time, never in a loop.

**Key parameters:**
- `trace_id` (required) — the 32-char hex, from a `list_traces` row or `context.trace_id`
- `project_id` (**required**) — unusual for this API, where scope is normally implicit. Take it from the `list_traces` row or `context.project_id`; never ask the user for it.

**Metric verdicts per span.** Each span carries `metric_results`, the stored results that judged it. On a judged tool call, retrieval or other span that is a per-span metric's verdict on it, and on a turn's root span the results of metrics that judged the turn. Each has a `verdict` (`pass`, `fail`, `not_applicable`, `inconclusive`), score, reason and a rule's `measured` and `expected` values. `span_verdicts` maps each judged `span_id` to the worst verdict of the results that judged it. Results about the whole trace (a conversation's, a test result's own, a per-span metric's combined verdict) are in `trace_results` and colour no span.

**The row id lives here.** `root_spans[0].id` is what annotates the trace as a whole, and each span carries its own `id` so you can judge one operation instead.

**CHAIN:** `list_traces` → `get_trace` → `create_annotation` with `entity_type="Trace"` and `entity_id=root_spans[0].id`, if the person gives you a verdict.

---

### `get_trace_tool_calls`
The tool calls a trace made, in the shape a test's expected tool calls take, read the way the Tool Call Trajectory rule reads them. A call both recorded and reported counts once within each turn, each turn's calls are the ones under that turn, and a failed turn a multi-turn test retried is left out. `tool_calls` is the whole run's list; `per_turn` has one list per turn on a conversation and is null otherwise. The response is small, unlike `get_trace`.

**Key parameters:**
- `trace_id` (required), the 32-char hex from a `list_traces` row or a test result's `trace_id`
- `project_id` (**required**), taken from the `list_traces` row, or the test's project

**CHAIN:** `get_trace_tool_calls` → `get_test` → `update_test` with the test's whole current `test_configuration` and one change. On a Single-Turn test, set `expected_tool_calls` to `tool_calls`. On a Multi-Turn test, set `expected_tool_calls_per_turn` to `per_turn` (or to `[tool_calls]` when `per_turn` is null) and remove `expected_tool_calls`, so the conversation expects its turns' calls joined. Drop arguments a later run may change, such as ids or timestamps, since a call without arguments matches any arguments.

---

### `rescore_traces`
Judge stored production traces again with the project's trace metrics, overwriting their stored results. Each metric is judged on its saved target, so to re-score with a new target, change the target with `update_metric` first. A re-scored metric's old results are removed from every turn and the conversation before the new ones are written, and a reviewer's verdict on a metric or the trace stays. Needs confirmation.

**Key parameters:**
- `project_id` (required)
- `trace_ids` (at most 500), or the filters `since`, `until`, `environment`, `test_run_id` (newest traces first, up to `limit`; `matched` says how many matched)
- `metric_ids`, the trace metrics to re-score; every one when left out
- `dry_run`, counts only

**CHAIN:** `rescore_traces(dry_run=true)` → tell the user the counts → `rescore_traces` → poll `get_job_status` with `task_id` → `list_traces` or `get_trace`.

**Careful:** a project runs one re-score at a time; a second gets 409. At the token limit the job stops and its error says how many traces it finished.

---

### `get_trace_metrics`
Aggregate cost and latency across a project's traces: total traces and spans, input/output token counts, total cost USD, models and providers involved, error rate and error span count, and latency percentiles (p50, p95, p99) alongside the average.

Use it for one set of totals; its latency percentiles are per span. To break cost, tokens, errors or per-trace latency down by environment, test run, endpoint, operation or time, use `get_insights` with `entity=trace`.

**Key parameters:**
- `project_id` (required)
- `test_run_id` — narrows every figure to one run, which is how you answer what a run cost
- `environment`, `start_time_after`, `start_time_before`

**Careful:** when `priced_traces` is well below `total_traces`, the cost is a floor rather than the total. Say so rather than reporting it as final.

---

### `lookup_span`
Resolve a span's row id (UUID) to `trace_id`, `project_id` and `span_id`.

This is the way back. Annotations, comments and tasks on a trace all record the span's row id, never the hex, so this is the step that turns one into the pair `get_trace` needs. It searches the caller's other projects too, so a span outside the active project still resolves.

**Key parameters:** `span_db_id` (required) — from `context.trace_db_id`, or an annotation's `entity_id` when `entity_type` is `"Trace"`

**CHAIN:** `list_annotations(entity_type="Trace")` → `lookup_span` → `get_trace`

---

### `list_spans`
List spans, one compact row per span (name, kind, duration, status, model, tokens, cost), with no attributes or events.

Pass `target`, a metric target as JSON text, to list exactly the spans that target picks, matched as evaluation matches them. It applies together with the other filters. A target that isn't valid is refused with `Invalid target: ...` naming the problem.

**Key parameters:** `target`, `span_type` (repeatable), `project_id` (omit to use the caller's scope), `limit`, `offset`

**Pagination:** the response carries `total`, `limit` and `offset`. Page with `offset`, not `skip`.

---

### `list_trace_attributes`
List the attribute keys each kind of span carries in a project's recent traces: per key its coverage, type, most common values and number of distinct values. A key marked `unique` has nearly one value per span (an id) and makes a poor condition.

It reads at most 2000 recent spans per kind from the last `days` (7 by default). An empty result means no spans in that window.

**Key parameters:** `project_id` (omit to use the caller's scope), `kind` (one span kind, such as `tool.invoke`), `days`

**CHAIN:** before `create_metric` or `update_metric` with a span target or any `where` on an attribute. Take keys from here instead of guessing, then `preview_target`.

---

### `preview_target`
Try a metric target on a project's latest traces before saving it. Returns how many traces were read, how many it applies to, how many units a metric would run on, how many traces it picks nothing in, and a few samples. `target_summary` says what it picks in words and `pass_rule_summary` how many units must pass ("At least 90% of tool calls must pass."); read both back to the user. It changes nothing.

A target that picks nothing, or far more than expected, usually has a wrong key, value or operator. Check it against `list_trace_attributes` and try again.

With `metric_id` it also returns `estimate`, what judging those traces with the metric in production would take. It gives the units judged per trace (at most 25 under each turn), model calls per unit and per trace (only units that send a prompt count), input tokens per call from the metric's own prompt, a fixed allowance of output tokens, the model production judges with, and the cost per trace and per 1,000 traces. The cost is 0 when nothing needs a model call, and null when the model has no listed price or no prompt could be rendered (`failed_units`). The calls are null for a framework or code metric. A target the metric can't take is refused. Sending `metric_id` needs read access to metrics. Report it as an estimate.

**Key parameters:** `project_id` (required), `target` (an object as `config.target` holds it, or a preset's name; required unless `metric_id` is sent, which defaults it to the metric's saved target), `traces` (1 to 200, default 50), `metric_id` (a saved metric to estimate)

**CHAIN:** `list_trace_attributes` → `preview_target` → `create_metric` or `update_metric` with the same target.

---

### `describe_target`
Read a metric target from words ("every refund or cancellation the billing agent makes, except internal test chats") against what a project's latest traces carry. The platform's model maps each phrase onto the attribute catalogue, and every condition is checked against it, so the target never names a key or value the traces lack. It saves nothing.

Returns `target` (as `config.target` holds it, or null with `problem` saying why), `target_summary`, `readings` (each phrase, how it was read, `matching_traces` out of `traces`, and `notes` on values left out), `not_mapped` (each phrase it could not express, with the reason) and `preview`. Report every `not_mapped` phrase to the user.

Build targets yourself with `list_trace_attributes` and `preview_target` when you read the catalogue anyway; use this when the user gives the target in words and wants the app's reading, or the catalogue is too big to read.

**Key parameters:** `project_id` (required), `description` (required, at most 1000 characters), `endpoint_id` (read one endpoint's traces), `traces` (1 to 200, default 50)

**CHAIN:** `describe_target` → report `readings` and `not_mapped` → `create_metric` or `update_metric` with the returned target.

---

### `propose_target_from_span`
Propose a target that picks spans like one given span, as the app's "Evaluate spans like this" does. The span's kind, name and agent are proposed as conditions (`checked: true`); attributes its kind commonly carries, and "status is ok", are offered unchecked. Keys whose value differs on every call (`ai.tool.call.id`, `function.args`) are never proposed and are listed in `left_out`. It changes nothing.

Returns `span_id`, `preset`, `conditions` (each with `part`, `label`, `field`, `op`, `value`, `checked`, `note`), `left_out`, `target` (what the checked conditions make) and `target_summary`.

**Key parameters:** `span_db_id` (required; the span's row id from `get_trace` or `list_spans`, not its hex `span_id`)

**CHAIN:** `propose_target_from_span` → `preview_target` with the target → `list_saved_targets` (reuse one that picks the same spans) → `create_metric`, `update_metric` or `create_saved_target`.

---

## Saved targets

A saved target is a named target in a project that several metrics follow. Editing it changes what every metric following it judges, from their next run. It holds no pass rule: each metric keeps its own `aggregate` and `min_share`. See `metric-targets.md`.

### `list_saved_targets`
List the project's saved targets, each with `name`, `description`, `target`, `target_summary` and `metric_count`.

**Call before writing conditions** for a per-span target, as you call `list_metrics` before creating a metric. When one picks the spans meant, send its name as `saved_target_name` to `create_metric` or `update_metric`.

**Key parameters:** `filter` (OData, such as `tolower(name) eq 'refund tool calls'`)

---

### `get_saved_target`
One saved target by id, with its `target_summary` and `metric_count`.

**Key parameters:** `saved_target_id` (required)

---

### `list_saved_target_metrics`
The metrics that follow a saved target, each with `name`, `class_name`, `backend_type` and `pass_rule_summary`. These are the metrics `update_saved_target` changes.

**Key parameters:** `saved_target_id` (required)

---

### `create_saved_target`
Save a target under a name in the project. Create one when two or more metrics judge the same spans and no saved target picks them yet; then point each metric at it with `saved_target_name`.

**Key parameters:** `name` (required, unique in the project; take `suggested_name` from `preview_target` unless the user gives one), `target` (required; as `config.target` holds it, without `aggregate` or `min_share`, which are refused), `description`

**Response:** `target_summary` and `warnings`, as `create_metric`'s.

**CHAIN:** `list_saved_targets` → `list_trace_attributes` → `preview_target` → `create_saved_target` → `create_metric` with `saved_target_name`.

---

### `update_saved_target`
Change a saved target's `name`, `description` or `target`. A new target changes what every metric following it judges, from their next run; stored results stay. Call `list_saved_target_metrics` first and tell the user which metrics will change. The response's `metrics_updated` names them. When one of them can't take the new target, nothing changes and the error names it.

**Key parameters:** `saved_target_id` (required), `name`, `description`, `target` (no `aggregate` or `min_share`)

**Never** use it to change one metric: detach that metric with `update_metric` (`saved_target_id: null`) and change its target there.

---

## Audit log

Who changed what in Rhesis, when and from where. These tools are listed only when the
organization's plan includes the audit log and the user's role or API token may read it.
`audit-log.md` has the questions, filters and answer rules.

### `list_audit_events`
List audit log entries, newest first. Each carries `occurred_at`, `action`
(`resource.verb_past`, e.g. `metric.updated`), `outcome`, `actor_label`, `actor_type`, `channel`,
`resource_id`, `resource_label` and `changes` (`field`, `kind`, `before`, `after`). Fields of kind
`secret` or `content` show that they changed but carry no values.

**Key parameters:** `filter` (OData, e.g. `resource_id eq '<uuid>'`,
`startswith(action,'endpoint.')`, `occurred_at ge 2026-10-01T00:00:00Z`,
`contains(tolower(actor_label), 'alice')`, `channel eq 'architect'`), `select`, `skip`

**CHAIN:** resolve the resource by name with its `list_*` tool → `list_audit_events` with its
`resource_id`.

---

### `get_audit_event`
Get one audit log entry by id, with every field, and the values of content fields when the
organization records content.

**Key parameters:** `event_id` (required)

---

### `list_audit_actions`
List every action name the audit log can hold, with its resource and verb. Look names up here
before filtering instead of guessing them.

---

### `create_audit_export`
Start a background export of audit log entries to a JSONL or CSV file. Once the job completes, the
user downloads it from `GET /audit-events/exports/{job_id}/download`. Rows have the `list_audit_events`
fields, never content values. Listed only for roles that may export the audit log. Requires
confirmation.

**Key parameters:** `format` (`jsonl` or `csv`), `filter` (OData, as for `list_audit_events`),
`sort_order` (`desc` or `asc`)

**CHAIN:** `list_audit_events` with the filter → `create_audit_export` → `get_job_status` with
`task_id`

---

## Inspection (get-by-id)

### `get_test_set`
Get one test set by UUID, nano_id, or slug.

**CHAIN:** after `generate_test_set` / `get_job_status` → then `list_test_set_tests` to verify prompts.

**Key parameters:** `test_set_identifier` (required)

---

### `list_test_set_tests`
List tests inside a single test set.

**CHAIN:** prefer over org-wide `list_tests` when you have the test set ID.

**Default `$select`:** `id,prompt,requirement,category,topic`

**Key parameters:** `test_set_identifier` (required)

---

### `list_test_set_test_tags`
List the tags on a test set's tests, each with `test_count`.

**CHAIN:** before `execute_test_set` with `tests_tagged`, to run only part of a set. An empty list
means the set's tests carry no tags.

**Key parameters:** `test_set_identifier` (required)

---

### `get_endpoint`
Full endpoint config including mappings and auth.

**CHAIN:** after `list_endpoints` when you need `request_mapping` / `response_mapping` details.

**Key parameters:** `endpoint_id` (required)

---

### `get_metric`
Full metric including `evaluation_prompt`.

**CHAIN:** before `update_metric` or `improve_metric`.

**Key parameters:** `metric_id` (required)

---

## Entity mutation (additional)

### `update_test_set`
Update test set metadata only (name, description). Does not regenerate tests.

**Key parameters:** `test_set_identifier` (required; UUID, nano_id, or slug); send only fields to change.

---

### `update_metric`
Direct field edits on a metric. Does not change requirement links.

**CHAIN:** `get_metric` first. For NL refactors use `improve_metric` instead.

**Key parameters:** `metric_id` (required), `config` (replaces the whole `config`; send `{"target": {...}}` with any other settings to keep). A target the metric can't take is refused with the choices it can take. `saved_target_name` or `saved_target_id` makes the metric follow a saved target; `saved_target_id: null` detaches it, keeping a copy of the conditions

**Saved targets:** a metric whose `saved_target` is set takes a new pass rule but never new conditions; those are edited with `update_saved_target`, which changes every metric following it. To change only this metric, detach it first.

---

### `remove_requirement_from_metric`
Unlink a requirement from a metric. Inverse of `add_requirement_to_metric`.

**CHAIN:** confirm link via `get_metric_requirements` first.

**Key parameters:** `metric_id`, `requirement_id` (required)

---

### `update_endpoint`
Update an existing endpoint's configuration. Send **only** the fields you want to change — every field is optional and omitted fields keep their current values. Never send server-managed fields (`id`, `user_id`, `organization_id`, `status_id`, `created_at`, `updated_at`).

**CHAIN:** resolve the endpoint with `list_endpoints` first to get its id. After updating, verify reachability with `check_endpoint`.

**Key parameters:**
- `endpoint_id` (required) — UUID of the endpoint to update
- `name`, `description`, `url`, `method`
- `environment` — `"production"`, `"staging"`, `"development"`, or `"local"`
- `request_headers` — object of HTTP headers sent with each request

---

### `create_source`
Create a knowledge source for grounding Single-Turn `generate_test_set`.

**Patterns:**
- Pasted text: `title` + `content` (Manual type — copy `source_type_id` from `list_sources`)
- URL: `title` + `url` (Website type)
- File uploads: UI only (not available via MCP)

**CHAIN:** `create_source` → `generate_test_set` with `sources: [{"id": "…"}]`

---



### `get_project`
Get one project by ID.

**CHAIN:** after `list_projects` when the user asks about a specific project by name. Not needed before `create_endpoint` — that takes its project from the request scope.

**Key parameters:** `project_id` (required)

---

### `get_requirement`
Get one requirement including linked metrics.

Also returns `parent`, `impact`, `sources` (each with an optional `note`), `children_count`, `examples_count`, `test_counts`, and `review` (the last stored AI review of the wording, or null).

**CHAIN:** complement `get_metric_requirements` — requirement-centric view of metric links.

**Key parameters:** `requirement_id` (required)

---

### `get_test`
Get one test with full prompt and configuration.

**CHAIN:** after `list_test_set_tests`; before `update_test`.

**Key parameters:** `test_id` (required)

---

### `update_test`
Fix an individual test prompt without regenerating the whole set.

**CHAIN:** `get_test` first. Send only fields to change.

**Key parameters:** `test_id` (required)

---

### `get_test_set_metrics`
List metrics attached to a test set (execution overrides).

**CHAIN:** pre-flight before `execute_test_set`. Empty list → requirement metrics apply.

**Key parameters:** `test_set_identifier` (required)

---

### `get_test_set_last_run`
Most recent completed run for a test set + endpoint pair.

**CHAIN:** use for run comparison; pair with `get_insights(entity=test_result, group_by=[test_run])`.

**Key parameters:** `test_set_identifier`, `endpoint_id` (required)

---

## Reports

A report summarises one endpoint's test runs against chosen requirements. You can build and
change **drafts**. Publishing freezes a report as a person's decision, so it happens in the app,
not through these tools.

### `list_reports`
List reports. `status` is `draft` (live numbers) or `published` (frozen).

**Typical call:** `$filter=endpoint_id eq '<uuid>'`

The summary and recommendation were written by the report's author (`user.name`). Quote the
summary, don't paraphrase it, and never report a report that isn't in the response.

---

### `get_report`
One report with its numbers: `metrics.totals`, `metrics.requirements` (a tree),
`metrics.runs` (each with its experiment), `metrics.warnings` (caveats before trusting the
numbers) and `metrics.comparison` (change against `baseline_report_id`, if set).

**Key parameters:** `report_id` (required)

---

### `create_report`
Create a report draft for one endpoint.

**Key parameters:**
- `title`, `endpoint_id` (required)
- Runs: **either** `run_tag` (runs tagged later join until publishing) **or** `test_run_ids`.
  Sending both is a 400.
- `requirement_ids` — usually the requirements those runs tested
- `result_rule` — `latest` (default), `all` (pass rates are averages over runs) or `worst`
- `is_release` — `true` (default) ends with a ship recommendation; `false` for a plain report
  across runs, such as experiments
- `baseline_report_id` — a published report on the same endpoint to compare with

Leave `summary` and `recommendation` out: use `draft_report_summary`, and let a person decide.

**CHAIN:** `list_endpoints` → `list_test_runs` or `list_tags` → `create_report` → `get_report`

---

### `update_report`
Change a draft (a published report answers 409). Send only the fields to change. Switching to
`run_tag` drops hand-picked runs; switching to hand-picked runs needs `test_run_ids` and
`run_tag: null` together.

**Key parameters:** `report_id` (required)

---

### `draft_report_summary`
Ask the generation model for a short summary of a draft, from its numbers only. Nothing is saved:
show it to the user and save it with `update_report` only when they agree. The suggested
recommendation is `null` for a report that isn't a release report.

**Key parameters:** `report_id` (required)

---

## Tags

### `list_tags`
List organization tags. Reuse existing names before assigning.

**Typical call:** `$select=id,name`

---

### `assign_tag`
Assign a tag to a requirement or metric. Creates the tag if missing.

**Request shape:** `POST /tags/{entity_type}/{entity_id}` with JSON body `{"name": "safety"}`. Path params are case-sensitive: `"Requirement"` or `"Metric"`.

**Key parameters:**
- `entity_type` (path, required) — `"Requirement"` or `"Metric"` (case-sensitive)
- `entity_id` (path, required) — UUID
- `name` (JSON body, required) — tag name string

**CHAIN:** `create_requirement` / `create_metric` → `assign_tag`

---
## Playbooks

See `references/entity-model.md` for the full entity graph and tool chains by intent.
