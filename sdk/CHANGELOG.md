# SDK Changelog

> **Migration Notice:** As of May 2025, this SDK has been migrated from its own repository
> (https://github.com/rhesis-ai/rhesis-sdk) into the Rhesis main repo
> (https://github.com/rhesis-ai/rhesis). All releases up to v0.1.8 were made in the original repository.
> While the SDK is at version 0.1.8 internally, it's included in the repository-wide v0.1.0 release tag
> for the initial release. After this, the SDK will continue with its own versioning using sdk-vX.Y.Z tags.

All notable changes to the Rhesis SDK will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `TestSet.execute(endpoint, test_ids=[...])` runs only those tests of the set.
- `rhesis.sdk.spec.TestOutput`, what a test result stores about its run: its `turns` (`OutputTurn`, each with `source`, `input`, `reply`, `files`, `context`, `metadata`, `tool_calls`, `fields`, `reasoning` and `error`), `stop_reason` (`StopReason`), `error` (`RunError`, with an `ErrorKind`), `trace_id`, `conversation_id`, `simulation` (`SimulationSummary`) and `version_info`. `EndpointFailure` and `SentFile` come with it. See [test runs](https://docs.rhesis.ai/sdk/entities/test-runs).
- `EndpointCapabilities.takes_history`: whether the endpoint's request mapping sends `{{ messages }}`, so tests with given history can run on it.
- **Breaking: judges read every test as a conversation.** The goal, if any, then each turn as "Turn i of N" with its input, reply, expected response, tool calls, context and metadata. A turn target on one turn reports "1 of 1", and the conversation target takes metrics that compare with a reference answer. `Trace.is_conversation`, `TestOutput.single_reply`, `TestOutput.is_conversation` and `TestOutput.text()` are removed; `Trace.turns()` returns `TraceTurn`s. `Trace.tool_calls_per_turn()` and `Trace.copied_tool_calls()` always return one list per turn.

### Changed

- `ContextSynthesizer` takes `facet`, so it can write simulated tests grounded in its context. Every generated test carries a `language_code`.
- The Architect's plan accepts a requirement whose only metric judges the conversation, on any set, since every test is a conversation of one or more turns.
- The Architect's check on bulk writes counts a test with a simulation or more than one turn as a conversation.
- The Architect's test set plan takes `facet` (`scripted`, `simulated` or `both`), and its check on bulk writes compares only whether each test simulates. A saved plan with the old `test_type` and no `facet` reads as scripted, including a "Multi-Turn" one.
- `Trace.conversation()` reads a test result's turns from `test_result.test_output.turns`: each turn's number is its `index + 1`, its user message its `input` and its reply its `reply`.
- `TestResult` has `execution`, `verdict`, `repeat_index`, `test_spec` (a `TestSpec`) and `test_output` (a `TestOutput`), typed instead of plain dicts.
- A target on each turn leaves out given turns (root spans with `rhesis.turn.source` set to `given`): their replies were written in the test, not given by the endpoint. Conversation metrics still read them.
- `Traces.rescore()` takes `evaluation_model_id`, the judge for a production re-score; the project's evaluation model judges otherwise.
- `Trace.to_test(turn=N)` drafts a scripted test of turns 1 to N: the earlier turns as given history with the replies they got, turn N sent and expecting its reply. It drafted turn N alone, so a reply that depended on earlier turns lost them.
- **Breaking: prompts and categories are gone.** The `Prompt` and `Category` entities are removed with the platform's routes. `Trace.to_test()` asks the platform for a scripted or simulated draft (`facet`) and builds the test from the turns, simulation and expectations it returns. A test read from the platform no longer carries old fields, so passing one to `Test` always raises. The project migration tool writes only the new shape and refuses a target older than it.
- **0.25.0 is the oldest SDK the platform registers.** The platform refuses an older connector at registration with the version to install. The connector logs a warning when the platform it connects to names a newer minimum (`min_sdk_version` on the `connected` message).
- **Breaking: `Test` has the test's own shape.** A test is `turns`, an optional `simulation`, `expect` and its own `metrics` (the `rhesis.sdk.spec` models), with `topic`, `requirement`, `test_parameters`, `metadata`, `origin` and `language_code`. `Test(input=..., expected_response=...)` writes a test of one turn; `goal` and `restrictions` go on `expect`; `instructions`, `scenario`, `min_turns`, `max_turns` or `simulate=True` make it simulate. `test.spec` checks it against the saved-test rules and `test.facet` says scripted or simulated. Shorthands describe a new test; a stored one is pulled and its `turns`, `expect` or `simulation` changed. Reading, pushing, pulling and copying a test or a set keep every turn and test metric. An update sends only the parts of the shape that were set, and a test metric without an id keeps the stored id of its name. `prompt`, `test_type`, `test_configuration` (with its `goal`, `instructions`, `restrictions`, `scenario`, `min_turns`, `max_turns`, `expected_tool_calls` and `expected_tool_calls_per_turn`), the `TestConfiguration` model, the `category` property and `is_multi_turn` are gone, as are `TestType`, `TestSet.test_set_type` and `TestSet.categories`. Passing an old field to `Test` raises an error naming what replaced it.
- **Breaking:** `TestSet.to_csv()` writes `input` and `expected_response` for a test of one written turn, `turns` (JSON) for anything a flat row can't hold, `goal`, `restrictions`, `expected_tool_calls`, `simulate` with the simulation's settings, `metrics`, `language_code`, and `metadata` and `test_parameters` (JSON). `to_json()`/`to_jsonl()` write each test's full shape. `from_csv()`, `from_json()` and `from_jsonl()` read both, and files exported by older SDKs, including a `test_configuration` cell holding JSON text. A row without `simulate` simulates when it sets `instructions`, `scenario`, `min_turns` or `max_turns`, or has a goal and no input or turns; a goal next to an input or turns doesn't simulate. A cell that isn't valid JSON, or a `test_configuration` that isn't a JSON object, raises a `ValueError` naming its column. `records.RECORD_KEYS` lists the keys a record may hold, and `unread_keys(record)` names the ones it doesn't read.
- `Test.expect_tool_calls(trace)` puts each written turn's calls on that turn and clears the whole-conversation list; a simulated test gets every call on its `expect.tool_calls`. It refuses calls on a turn the test doesn't send.
- **Breaking:** synthesizers take `facet` (`GenerationFacet.SCRIPTED`, `SIMULATED` or `BOTH`, default scripted) instead of a test type, write scripted tests of one or more turns, and return tests in the new shape (`turns`, `simulation`, `expect`, `metrics`); `MultiTurnSynthesizer` is folded into them. Sources ground conversations too, and generation leaves the requirement empty when none is asked for. Tests generated from sources carry `origin="document"`, OWASP tests `origin="probe"`. `Trace.to_test()` drafts a test with `origin="trace"`.
- A topic is a list of levels, shown `Harmful › Jailbreak` (`Topic.levels`). `Test(topic=...)` takes a list or a typed path, split on `›` or ` > `, never on `/`.
- **Breaking:** `TestSet.rescore()` posts to `POST /test_runs/{id}/rescore` and no longer takes `mode`; it returns the new run's `test_run_id`, `task_id` and `source_run_id`. A re-score is a new run that keeps the old results. `Traces.rescore()` starts a re-score run and its `TraceRescore` has `test_run_id`; with `test_run_id` it re-scores that run. Execution no longer sends `reference_test_run_id`.
- `Expectations.turns` is a list of `TurnExpectations` (`response`, `tool_calls`) by the turn's place in the test, with `turn(place)`. A turn unit is held to its place's expectations, a span to its turn's, and metrics comparing tool calls can take `turn`. Unplaced expectations work as before. `TestSpec.expectations()` reads them from a spec.
- A trace's turns are keyed by `rhesis.turn.index` when its roots carry it: one root per place, the last attempt that didn't fail when a turn was retried. `Trace.turns_stamped` says whether they do; unstamped traces keep their turns by position. A target's conditions on `rhesis.turn.index` read the stamp from the span's turn, so a step target can pick turn 2's retrievals.
- `BaseMetric.TEST_NEEDS` names the expectations a test must have for a metric to judge it at all. A test without them leaves the metric out instead of marking it not applicable. `GoalAchievementJudge` needs a `goal`, so the platform's Goal Achievement default skips tests without one.
- `TestSet.execute(metrics=...)` replaces the project's default, test set and requirement metrics for that run. Each test's own metrics still run.
- `TestRun.experiment_summary` reads the parameters a run resolved from its `run_config`, where the platform now keeps them, instead of its `attributes`.
- **Breaking:** the `TestConfiguration` entity is gone, and `TestRun.test_configuration_id` with it. `TestRun` has `endpoint_id`, `test_set_id`, `schedule_id` and `run_config` instead. Spans no longer carry `rhesis.test.configuration_id`. The platform links test traces by run and test id, so older SDKs still link.
- `Test.annotate()` records a note on the test itself that the platform keeps for people to read; runs, metrics and metric tuning don't use it. To judge how an endpoint did, annotate a test result. Test Explorer no longer labels tests, and labels it set before stay in `Test.get_annotations()`.

### Removed

- The `categories` input from `GenerationConfig`, `Synthesizer` and the Architect's test set plan. Pass topics instead. A generated test still puts its category first in its topic path.
- `MetricResultKey` from `rhesis.sdk.spec`. Nothing read it.

### Fixed

- A test with given history is held to its sent turn's expected response, and to its sent turns' tool calls joined. Its given turns were counted as turns, so a ground-truth metric found no reference and Tool Call Trajectory no expected calls. `Expectations.of_test()` takes `given`, the places of the turns that aren't sent.
- In contract scoring, `GoalAchievementJudge` still matches a verdict to its criterion when the judge copies the prompt's `R1.` / `P1.` label or changes trailing punctuation, instead of placing it by its position in the reply.
- In contract scoring, two criteria that differ only by a label or trailing punctuation (such as `Offer a refund` and `Offer a refund?`) no longer turn that matching off for the whole contract: only those two are compared on exact text.

## [0.24.0] - 2026-12-18

A metric no longer judges only the reply. It judges a **target**, which says what to read. A
target can pick the whole conversation, a single turn, or each span that meets its conditions,
such as a tool call or a retrieval. `Target.spans(...)` and `Condition(...)` build one,
`MetricScope` is gone, and `Traces.rescore(...)` judges stored traces again with a metric's
current target.

### Breaking Changes

- The connector behind `@endpoint` and `@metric` runs in the project of its API key, so
  `RhesisClient` needs only an API key. An organization-level key (one without a project) can no
  longer register a connector: the backend closes the socket and the SDK logs why. Create an API
  key with a project selected. A `project_id` passed to `RhesisClient` or set in
  `RHESIS_PROJECT_ID` is still sent and must match the key's project. `from_environment()` no
  longer needs `RHESIS_PROJECT_ID`, `@endpoint` no longer raises without a project, and a failed
  lookup of the key's project is logged as a warning.
- `MetricScope` and `MetricConfig.metric_scope` are removed. A metric's `target` says what it
  judges and so which tests it runs on: judges take `target=` (such as `"conversation"` or `{"on":
  "tool_call", "name": "issue_refund"}`), `MetricConfig.target` holds it, and `push()` and
  `pull()` carry it in the metric's `config`. A metric pushed without one is stored with its
  default: each turn for a judge, the conversation for a conversational metric. Earlier SDK
  releases send `metric_scope`, which the platform now refuses.
- The Architect's plan gives each metric a `target` (default `"turn"`) instead of `metric_scope`.
  `save_plan` refuses a Single-Turn test set whose requirement is linked only to metrics judging
  the conversation, and a `create_metric` call whose target differs from the planned one.
- The Architect no longer reads `metric_scope` from a saved plan. Plans stored on the platform are moved to `target` by a migration; a plan kept elsewhere needs a `target` on each metric, or its metrics judge each turn.
- `matches`, in `FieldRule` and in target conditions, accepts only regular expressions that mean the same in Python and Postgres and can't take exponential time. Refused are `\d`, `\w`, `\s` and their negations (inside classes too), `\b`, `\B`, `\A`, `\Z`, `\z`, `\G`, `\N{...}`, `\x` followed by a third hex digit, a named group or backreference, a lookbehind, an atomic group, a comment, a conditional group, inline flags such as `(?i)`, a possessive quantifier, `{,n}`, a repeat count over 255, a POSIX class, collating element or equivalence class, and a repeated group whose body repeats something or whose alternatives can start with the same character, such as `(a+)+` (`check_backtracking`). The error gives the portable form where there is one, such as `[0-9]` for `\d`, `[A-Za-z0-9_]` for `\w`, `{0,n}` for `{,n}` and `[Rr]efund` for `(?i)refund`. These checks apply when a rule or target is saved. A stored rule that fails them still loads and runs with Python's meaning, and is refused on its next save until the pattern is rewritten. The same goes for an empty list under `in` or `not_in`, and a list under `==`, `!=` or `contains`, which compare with one value.
- A target's `where` is a list of conditions. Attribute values by key are refused.
- A metric dict's `"scope"` is no longer sent. Give the metric a `target` instead.

### Added

- Span targets. `{"on": "span", "where": [...]}` judges each span that meets its conditions, built in Python with `Target.spans(kind=, name=, where=, within=, read=)`. A `Condition(field, op, value)` reads `kind`, `name`, `span_name`, `duration_ms`, `status` or any span attribute, with the rule operators plus `not_exists`. A span without the field passes only `!=`, `not_in` and `not_exists`.
- `read` on a per-unit target says what the metric gets as input and output: an attribute key, `input`, `output`, `conversation.input`, `conversation.output` or `event:<name>`.
- `Target.expand()` writes a preset as the span target it stands for, and matching uses that form. `Target.describe()` and `describe(short=True)` give the target in words, and `Target.select(trace)` returns the units it picks, as the platform matches them.
- `Project.trace_attributes(kind=None, days=7)` returns the attribute keys the project's recent spans carry, by span kind, and `target.preview(project, traces=50)` returns what a target picks in the project's latest traces. Both return the API's response as a dict.
- The Architect's `MetricSpec.target` holds a full `Target`, and a plan with a bare kind string still loads. `plan_check` compares expanded targets, so a preset and its span form are equal. Before planning a span target, the Architect reads the project's attribute keys and previews the target.
- `TestSet.rescore()`, `execute()` and `preflight()` take a metric as a dict with `"id"` or `"name"` and an optional `"target"` (a preset name, a target dict or a `Target`) that judges the metric on another target in that run only. `Traces.rescore(project_id=..., trace_ids=... or since/until/environment/test_run_id, metrics=[...], dry_run=...)` re-scores stored production traces with each metric's saved target and returns a `TraceRescore` with the counts (`matched` is how many traces matched before the limit) and, once queued, `job_id` and `task_id`.
- `Endpoint.capabilities` and `Endpoint.report(days=7)`, which returns an `EndpointReport`: what the endpoint's newest traces hold and which metric targets it can give (`report.target("tool_call").availability`). `TargetPreset.mapping_field` names the response mapping field that reports a preset's spans. `MetricSynthesizer.generate()` proposes any preset target, with an optional `name`, and takes a `report` to choose one the endpoint reports. The Architect reads an endpoint's report before planning a single-step target.
- An `@endpoint` function's span carries `endpoint.id`, the platform endpoint it belongs to, once the connector has registered and the backend has sent the id. Its traces then show in the endpoint's report. Without a connector nothing is added. Upgrade the SDK so its multi-turn conversations link to the right endpoint: the platform continues a conversation's trace only for the endpoint its root span names.
- `Test.expect_tool_calls(trace, arguments=True)` sets a test's expected tool calls from a trace: `expected_tool_calls` on a single-turn test, `expected_tool_calls_per_turn` on a multi-turn one (whose whole-conversation list is cleared). A stored trace is read by the platform (`Trace.copied_tool_calls()`), which reads it the way evaluation does and leaves out a failed turn the conversation retried. `Trace.expected_tool_calls()` and `Trace.tool_calls_per_turn()` return a trace's calls as `ExpectedToolCall`s, read the way `ToolCallTrajectory` reads them, and `ExpectedToolCall.from_call()` turns one call into an expectation.
- Stored metric results. The platform's stored rows, one per metric and one per span or turn a per-span or per-turn metric judged, read as `StoredMetricResult` objects in a `StoredMetricResults` list, with the API's field names (`metric_name`, `level`, `source`, `unit_span_id`, `unit_index`, `span_kind`, `span_name`, `agent_name`, `is_successful`, `not_applicable`, `score`, `reason`, `measured`, `expected`) and a computed `verdict`. Not to be confused with `rhesis.sdk.metrics.MetricResult`, what a metric returns when it runs. `failing()` keeps the failures, leaving out not applicable and inconclusive rows, `units()` keeps the per-span and per-turn rows, and `by_span()` groups those by `unit_span_id`. A level, source or verdict a newer platform adds is kept as its text.
- `Span.metric_results` holds the results that judged that span. `Trace.trace_results` holds the results about the whole trace (a conversation's, a test result's own, and per-span metrics' combined verdicts), `Trace.span_verdicts` the worst verdict per judged span, and `Trace.metric_results` all of them; each loads the trace detail. `TestResult` carries `trace_id`, and `metric_results` when read with `TestResults.pull()`. A platform that doesn't return the rows gives empty lists.
- Each judged unit's row in a per-unit result carries where the unit is: the span `kind`, the innermost named `agent` it ran inside, `turn` for a turn, and `trace_id` when the trace is a stored one rather than built in memory. A rule's row carries what it `measured` and the `expected` value. The combined result carries `label`, the units' plural noun ("tool calls named `issue_refund`").
- When the Architect explains a failure, it counts the failing metric's units by span name and agent with the `metric_unit` insights entity, within the run or period it is analysing, and names the step and the count. It opens a failing trace only when the user asked why or the breakdown leaves the step unclear. Not applicable units are reported apart. Its chart guidance covers results by span and production versus tests.

- `NumericJudge` and `CategoricalJudge` take `judge_input` (`JudgeInput.INPUT_OUTPUT`, the default, or `JudgeInput.TRACE`). Reading the trace, the judge gets the unit's spans as numbered text (`rhesis.sdk.metrics.trace_text.render_trace`, capped at 40,000 characters, set with `trace_text_max_chars`), with `trace_text`, `span` and `span_index` in its template, and returns `relevant_spans` in its details, one `{index, span_id, kind, name}` for each span it cites. On a conversation, `relevant_turns` comes from the cited spans. `push()` and `pull()` carry both settings in the metric's `config`. Conversational judges refuse `JudgeInput.TRACE`. With the default, prompts are unchanged.
- `TrajectoryJudge` is a numeric judge of the path an agent took. It reads the trace, scores from 0 to 1 and passes at 0.7. It compares with `expectations.tool_calls` when given and with its criteria otherwise, and takes the `run`, `conversation`, `turn` and `agent` targets. A class can limit its targets with `SUPPORTED_TARGETS`.
- `BaseMetric.MODEL_CALLS_PER_UNIT` gives the model calls one judged unit costs. Native judges declare 1 and rules 0. Other metrics leave it `None`.
- `ResultKey.RELEVANT_SPANS`, and per-unit rows carry each unit's `relevant_spans`.
- `evaluate_unit(metric, target, unit)` in `rhesis.sdk.metrics.targets` evaluates a metric on one unit a target picked, as `evaluate_target` evaluates each unit, and refuses a target the metric can't take. `Target.hint` says how an endpoint that reports none of a target's spans can report them, for presets and span targets alike.
- Architect tool executions now emit structured `ToolOutcome` logs that categorize call results (such as server refusals, tool errors, unknown tools, parameter loads, or held-back execution) and attach outcome details directly to `ToolResult`.
- `scoped_request_timeout()` in `rhesis.sdk.models.request_timeout` sets the timeout for every model call made inside it, whatever the provider, and can carry a time budget that stops `llm_retry` from retrying past it. `JevDecisionModel` and `RhesisLLM` take a `timeout` argument.

- The `rhesis` command. `rhesis login`, `logout` and `whoami` sign in through the browser. `rhesis init` keeps cloud or local and the project per repo in `.rhesis/settings.local.json`. `rhesis mcp` is a stdio MCP server for platform work. `connect`, `check`, `run`, `summary`, `discard`, `failures` and `trace` are the development cycle, which runs on the CLI only, and `--json` prints the JSON answer. `rhesis tool <name> --args '<json>'` calls any other MCP tool, so an agent with only a shell can create checks and scenarios too. `rhesis link-cloud` lets a local instance use your cloud account's models. The login callback ignores a request whose `state` doesn't match, and CLI calls send the SDK's User-Agent.
- With `RHESIS_ENVIRONMENT` unset, an agent started inside a checkout that `rhesis init` or `rhesis connect` set up registers in `local-<checkout id>`, read from `.rhesis/settings.local.json`, so a process that skipped the env file still answers this checkout's runs. The variable still wins, and a copy of the repo without that (never committed) file stays on `development`.
- `rhesis serve <module:function>` starts the agent for Rhesis: it runs `rhesis connect` first when the env file has no key, starts a supervisor in the background that runs the agent with the project's own Python (`uv run` when there is a `pyproject.toml`) and the env file loaded, restarts it when a source file changes, and returns once the function is registered. Output goes to `.rhesis/serve.log`; `rhesis serve --stop` ends it.
- `rhesis run` needs no ids: it takes this branch's test set and the only function the checkout serves, runs each test 3 times, waits, and prints the summary with what the run cost and the verdict against the branch's previous run (the first run is the baseline). `--no-wait` returns at once, and `--fail-on worse` (or `not-better`) exits with code 2 when the verdict is reached, for CI.
- `rhesis connect --otlp` writes the bridge file Rhesis calls for an agent not written in Python (`rhesis_bridge.py`, left alone when it exists) and prints how to start it.
- `rhesis connect` shows a `.env` linked from elsewhere by its path in the repo, and checks that path against the repo's ignore rules.
- `rhesis connect --code` sends the code only to a confirmed instance and refuses a key for another address. It never writes an env file git tracks, and creates a new one readable only by you.
- Credentials from `rhesis login` go to Rhesis cloud, to an instance the developer confirmed with `rhesis init`, and to a Rhesis on this machine, meaning an API URL whose host is literally `localhost`, in `127.0.0.0/8` or `::1`. The host is parsed, so `localhost.evil.com`, `http://localhost@evil.com` and names that only resolve to loopback still need `rhesis init`. An API key in `RHESIS_API_KEY` goes only to `RHESIS_BASE_URL`, or to Rhesis cloud when that is unset.
- Each checkout gets a `checkout_id` in `.rhesis/settings.local.json`. `rhesis connect` writes `RHESIS_ENVIRONMENT=local-<checkout id>`, and every `rhesis` command sends the checkout id, git branch, remote and repository name as headers, so Rhesis groups the work by checkout and branch and runs it against this checkout's agent only. `rhesis init` and `rhesis login` print the branch and the environment this checkout's agent registers in, without calling Rhesis. The connector accepts `local-<id>` environments.
- When `rhesis mcp` is not signed in, it tells the coding agent to run `rhesis login` itself, which opens the developer's browser for one click, and to run `rhesis init --local --url <address>` first for a local or self-hosted Rhesis. `rhesis login` against an instance without browser sign-in says the same.
- The connector sends the code an agent runs on (git commit, branch, changed files with their hashes, never their contents) when it registers and with every test result. Untracked log, pid, temp and swap files the agent writes while it runs are left out.
- `current_test()` returns the test in progress (`test_run_id`, `test_id`, `repeat_index`, `tag`), or None outside a test. Spans of a repeated test carry `rhesis.test.repeat`.
- `@probe(name, partitioned, description)` registers a function that reads the state a test may change; Rhesis calls it before and after each test with a `ProbeContext`. Targets take `on="effect"` for the changes it finds. A probe request with a bad phase or repeat index gets an error answer.
- `@endpoint` and `@observe` spans carry `code.function.name`, `code.file.path` (relative to the git root) and `code.line.number`.
- `render_trace(trace, max_chars, marks=None)` marks failing spans and shows code locations and effects when given `marks`; without them the judges' text is unchanged.
- `auto_instrument("openai")` traces direct OpenAI SDK calls: `chat.completions.create()` and `.parse()` on the sync and async clients, streamed or not, as an `ai.llm.invoke` span with the messages, model, provider, token counts and errors. A plain `auto_instrument()` enables it too. Calls made by LangChain, or inside a Pydantic AI or Microsoft Agent Framework model span, are left to those integrations.
- `MCPClientFactory.from_provider("monday", ...)` builds a client for monday.com from a `MONDAY_TOKEN`, running the official `@mondaydotcomorg/monday-api-mcp` server pinned and in read-only mode. (#2044)
- `SavedTarget` saves a metric target under a name in a project (`push()`), loads one (`pull(name=...)`) and lists them (`list()`). A metric's `target` takes a saved target or its name, and the metric follows it with its own pass rule. `Target.suggested_name()` gives the name the platform suggests for a target.
- The Architect checks the project's saved targets before writing a target's conditions. A planned metric can name one (`saved_target`), sent to `create_metric` as `saved_target_name`, and the plan check refuses a call that follows another saved target, or none, or a different pass rule.
- `Target.describe(pass_rule=False)` leaves the pass rule out, and `Target.describe_pass_rule()` says it as a sentence: "All turns must pass.", "At least 90% of tool calls must pass." It is None for the conversation and the whole run.
- `end_conversation()` marks the conversation of the call in progress as over. Called while the endpoint answers the last turn, it sets `rhesis.conversation.ended` on the turn's root span, and the platform judges the conversation's metrics as soon as that turn is stored instead of after the quiet period.
- `TestRunSchedules` schedules a test set, several, or every set carrying a tag, and pauses, resumes, runs or skips one. Scheduling was previously only reachable through the API.
- `TestRunSchedules.update()` changes a schedule's name, times, timezone, end, run ceiling, notifications, endpoint or run settings, and `TestRunSchedules.delete()` stops and removes one. Only the fields passed change, and past runs keep what they ran with.
- `TestSets.execute_batch()` runs several test sets, or every set carrying a tag, as one batch of runs sharing a `batch_id`. `TestRuns.get_batch()` reads a batch's runs and totals, and `TestRuns.list_batches()` lists batches, newest first, narrowed by `test_set_tag` or `schedule_id`.
- `TestSet.test_tags()` gives the tags on a set's tests, each with how many tests carry it, which is where the names for `tests_tagged` come from.
- `tests_tagged_match` on `TestSet.execute()` and `TestSets.execute_batch()`: `"any"` (default) runs a test carrying any of `tests_tagged`, `"all"` only the tests carrying every one.

### Changed

- **MetricSynthesizer**: the structured-output schema asks for every field, so models that leave optional ones out (such as Gemini with `max_score` or the target) answer each one, with null where it doesn't apply. With an endpoint report, the prompt picks the step the description is about, by name, and still proposes it when the endpoint marks it `not_possible`, so the platform can say what to map. The Architect reads the endpoint report before creating or reusing a metric, and reuses a metric only when its target fits.
- `Target.describe()` states a pass rule other than "all must pass": "each turn (at least 90% of turns must pass)", "each tool call (at least one tool call must pass)". Two conditions on `kind` are both said instead of the second reading as the noun. A bad condition in `where` is named by its place: "Condition 2: ...".
- `Target.preview()` takes `endpoint` (an `Endpoint` or its id) to read only that endpoint's latest traces.
- `Trace.tool_calls` on a conversation prefers recorded over reported calls turn by turn, so a turn that only reported its calls keeps them when another turn recorded its own. The whole conversation's calls are now its turns' calls joined, and `ToolCallTrajectory` on "The conversation" or "The whole run" sees those reported-only calls where it used to drop them. A result on such a conversation can change.
- `MetricSynthesizer` proposes a `target` (`"turn"` or `"conversation"`) instead of a scope.
- Upgrade rhesis-sdk together with the platform: older SDKs can't read targets that use `where`, `read` or `on: span`.
- Each unit a target picks is judged as its own trace: the span and everything under it. Targets take `where`, attributes a unit's root span must have (a list means any of its values). A metric reading `trace` can take every target.
- `Span.duration_ms` is `None` when timing is unknown, for reported spans and for traces built with `Trace.from_response` or `Trace.from_conversation`, instead of 0.
- Built and reported invocation spans have the kind `endpoint.invoke`, and each `metadata` key is its own attribute (`rhesis.reported.metadata.<key>`). A reported `usage` becomes an `llm.invoke` span with the token counts.
- Rules: `FieldRule` checks a field of the trace (duration, status, errors, span counts, tokens, cost, input, output, length, attributes) and `ResponseRule` compares the output with the expected response (exact, contains, regex, or ROUGE-L or edit-distance similarity). Neither needs a model, and both have the new `MetricType.RULE`. `ToolCallTrajectory` is a rule too, and is not applicable instead of raising on a test without expected tool calls. Missing data makes a rule not applicable, and a per-unit target leaves those units out of its verdict. Rules are also not applicable on missing or empty input or output, a blank expected response, a non-number under a numeric comparison, and `status` or `error_count` on reported spans. A call both recorded and reported counts once.
- `Expectations.tool_calls_per_turn` and `Test(expected_tool_calls_per_turn=...)`: a turn unit is held to its own expected tool calls, and metrics comparing tool calls can take `turn`.
- The Architect plans a rule, not a judge, for a requirement that is a limit (`MetricSpec.rule`, `rule_settings`), and checks a planned rule is created with that class.
- `metric.evaluate()` without `target=` uses the metric's own target, so a pulled metric judges a trace locally the way the platform does.
- `UnsupportedTarget`: a target this SDK can't read, such as one a newer Rhesis version wrote, raises it with the valid targets and a note to upgrade `rhesis-sdk`, instead of a validation error.
- Agents mark their system prompt for the provider's prompt cache when the model supports it (Anthropic, and Gemini on AI Studio or Vertex AI), so its tokens are read from the cache on every step after the first. Models report support through the new `BaseLLM.caches_marked_prompts`. For the Architect on `gemini-3.1-flash-lite` this cut uncached input tokens per call by about a third.
- Read-only Architect tool calls with unloaded parameters are now checked against known schemas to execute immediately if valid, avoiding extra round-trip parameter loading requests.
- `RHESIS_DISABLE_CONTENT_CAPTURE` now also applies to `@observe` and `@endpoint`, LangChain and LangGraph, and the SDK's own agents. If you set it, those spans no longer carry arguments, results, prompts, completions, tool input and output, or retrieved documents, and metrics that read tool arguments or a turn's input and output have nothing to judge. Names, timing, status and token counts stay. So do exceptions, whose message can quote the input. The error text a tool returns, such as an MCP error reply, is the tool's output and is left out, though the call still shows as failed.
- A `NumericJudge` or `CategoricalJudge` judging a conversation labels the goal "Conversation Goal" and the transcript "Full Conversation (N turns)", and leaves out the expected response, which a conversation doesn't have.
- The DeepEval conversational metrics have `MetricType.FRAMEWORK`, and `ConversationalJudge` and `GoalAchievementJudge` default to `MetricType.CUSTOM_PROMPT`.
- Describing a target reads an agent the same way whether the model named it as the agent its spans run inside or by a reported metadata key such as `rhesis.reported.metadata.agent`: when the traces hold agent spans for it, as inside the agent, with a note naming the metadata key whose steps that leaves out.
- `Target.from_description(project, text, endpoint=None)` reads a target from words on the platform and returns a `TargetDescription`: the `target` (or None with the `problem`), how each phrase was read and in how many traces, the phrases it could not map, and the preview.
- A REST or WebSocket endpoint's reported child spans carry its reported `metadata` keys, and a judge reading the trace shows them once, on the turn.
- The Architect reads an endpoint's report once per conversation and decides metric reuse from `list_metrics`, which already carries each target, instead of reading every candidate. Planning took 2 to 4 more model calls per turn.

### Fixed

- `BaseEntity.from_csv` reads CSV files that start with a UTF-8 byte order mark, as Excel's "CSV UTF-8" saves them, and `to_csv` always writes UTF-8.
- `VertexAILLM` accepts the LiteLLM constructor arguments the other providers take, such as `on_usage` and `api_base`, instead of raising `TypeError`.
- The Jira MCP server starts again. Its template pins `markdown-to-confluence==0.6.6`, as the Confluence template does, because `mcp-atlassian` fails to import with 0.6.7.
- Embedders accept and forward `api_base` (and `timeout` where it was dropped): `LiteLLMEmbedder` now stores `api_base` and passes it to LiteLLM's `embedding`/`aembedding` calls, and `OpenAIEmbedder`, `GeminiEmbedder`, `BedrockEmbedder` and `VertexAIEmbedder` forward it instead of raising `TypeError` or silently ignoring a custom endpoint. `scoped_request_timeout` now applies to their requests too.
- OpenAI SDK traces (`chat.completions.create` and `.parse`, sync and async, streamed or not) record `message.refusal` and `delta.refusal` as the completion when `content` is empty, instead of `[No content]`.
- Gemini's tool-use prompt tokens (`tool_use_prompt_token_count`) count as input. They sit outside `prompt_token_count` and inside `total_token_count`, so input counts and computed totals match what Google bills.
- `PolyphemusLLM` strips trailing slashes from `base_url` (including `DEFAULT_POLYPHEMUS_URL`), so requests no longer go to `//generate` and `//generate_batch`.
- `rhesis tool` and `rhesis mcp` no longer fail with a JSON error when an event-stream reply contains U+2028, U+2029 or U+0085.
- The LiteLLM proxy provider returns the model's `refusal` text when `content` is empty, and raises a `ValueError` naming the refusal when a schema was requested. Before, it returned nothing or raised a `TypeError`.
- `RhesisEmbedder` now honors a `timeout` passed at construction (including via `get_model(..., model_type="embedding", timeout=...)`), on a single call, or through `scoped_request_timeout`, instead of always using the default request timeout.
- `get_model` for `polyphemus` and `litellm_proxy`, and the `PolyphemusLLM` and `LiteLLMProxy` constructors, apply `timeout=` to requests instead of raising `TypeError`, so a metric with a judge model from either provider no longer falls back to the default judge.
- In contract scoring, `GoalAchievementJudge` no longer counts a criterion as met when the judge skipped it and repeated another criterion's verdict in its place.
- A sync generator traced with `@observe` records its span when the stream is read: status OK and `function.output_chunks` when it finishes, status ERROR and an exception event when it raises. The next direct call then starts a trace of its own. A normal call that raises records that exception once.
- `MCPClient.list_tools` and `MCPClient.list_resources` follow `nextCursor`, so they return every tool and resource of a server that paginates its lists, not only the first page.
- **Generated metrics name the steps they read**: `MetricSynthesizer.generate()` asks the model which steps the description is about. With a report that marks one of them `not_possible`, the proposed target is that step, not the turn or the conversation, so the platform answers with what to map. The Architect's `save_plan` takes a metric's `requirement` as its mapping, which it used to drop and then refuse the plan on every retry.
- `PlatformRefusedCall`, `PlatformThrottledCall` and the MCP errors now survive pickling, so they reach a Celery job result as themselves. Other exceptions that take more than a message can use `rhesis.errors.RebuiltFromInitArgs` for the same.
- An `@endpoint` function called directly by the application, not through Rhesis, records the turn's input and output (`rhesis.conversation.input` and `rhesis.conversation.output`) on its root span, read through its `request_mapping` and `response_mapping`. Production traces from such calls had neither, so trace metrics never judged them.
- Each direct call of a traced function starts a trace of its own. The tracer kept the first call's trace id, so later calls in the same thread were treated as nested: they got no conversation id and kept a reference to every result.
- `@observe.retrieval` records the query (an `ai.retrieval.query` event), so a retrieval span has an input and metrics on each retrieval can judge it.
- Citations of a reported span (a tool call from the response mapping, stored with the trace) keep its span id, so the trace view marks the span as cited and the drawer links to it. Only spans added in memory, whose ids name nothing stored, drop it.
- Rule reasons print large values as whole numbers with separators (`25,401`), not in exponent form (`2.54e+04`).
- Architect tool calls held back by the agent are marked as deferred on `ToolResult` instead of being reported downstream as execution failures.
- Unanswered calls and unrecognized tool names in the Architect are now accurately categorized as `tool_error` and `unknown_tool` rather than false server refusals.
- Tool arguments JSON-encoded as strings by LLMs are now automatically decoded before schema validation and Architect execution, preventing 422 errors and redundant model retries.
- The `@observe` and `@endpoint` decorators now respect `RHESIS_DISABLE_CONTENT_CAPTURE` to skip payload capture when configured.
- Registered `base.TriggerListDetector` so probe trigger events are correctly dispatched and received.
- Cached prompt tokens in OpenAI Responses API usage (`input_tokens_details.cached_tokens`), as traced for Haystack's `OpenAIResponsesChatGenerator`, are recorded as cache reads instead of full-price input.
- Gemini's cached prompt tokens (`cached_content_token_count`) are recorded as cache reads instead of full-price input, and its thinking tokens (`thoughts_token_count`) count as output, so totals and costs match what Google bills.
- A metric run through the connector that reports `details["error"]`, such as a judge that can't read its model's reply, is now sent as an error instead of a success. Before, the result could fail to send, or be stored as a Fail.
- An empty or whitespace-only provider API key now counts as unset. The next environment variable is tried (a blank `GEMINI_API_KEY` falls back to `GOOGLE_API_KEY`), surrounding whitespace is stripped, and with no key left the model raises `ValueError` when it is created instead of failing on its first call.
- `OllamaLLM` now reads the `OLLAMA_API_BASE` env var when `api_base` is not passed, instead of always using `http://localhost:11434`.
- Numeric rule and target comparisons preserve exact values, so distinct large IDs no longer compare equal and tiny nonzero values such as `1e-999` no longer equal zero; the existing finite-float input checks still apply.
- When a model refuses (`message.content` empty, `message.refusal` set), `LiteLLM.generate`, `a_generate` and `generate_batch` return the refusal text instead of `None`, and with a `schema` raise a `ValueError` carrying it instead of a `TypeError` from `json.loads`.

### Deprecated

- `ConversationalJudge`: use `NumericJudge(target="conversation")`, which judges a conversation the same way and can take any other target. Creating one warns. It stays as the base of `GoalAchievementJudge`.

### Removed

- `MetricType.CONVERSATIONAL`. Whether a metric judges a conversation is its target, not its type.

## [0.23.1] - 2026-11-28

### Changed

- Architect lists most tools by name with their required arguments instead of their full parameters, which cuts the tools in each prompt from about 27k tokens to 3k-7k. The full parameters of a core set of lookup tools, the tools of the current mode, and any tool the agent loads with the new `load_tools` are always shown. A call to a tool whose parameters were not loaded is sent back to the agent with them instead of being run or shown for approval. Loaded tools are kept across turns in the saved session state.

### Fixed

- Architect no longer asks the user to approve work they already approved. Approved requirements, metrics and test sets stay approved across messages until they are created, a later confirmation no longer withdraws an earlier one, and linking a requirement to a metric approved in an earlier message is covered. Other approved calls, such as an update, still run only in the reply to the Accept. A step that mixes approved and new calls runs the approved ones and asks only about the rest.
- Architect checks a create or update call's arguments and the saved plan before asking for approval, so the user is never asked to approve a call that would be rejected and then asked again about the corrected one.
- The backend's `[TASK_COMPLETED]` resume message no longer counts as approving an open confirmation, and no longer closes it.
- `MetricSynthesizer` returns only metrics the platform accepts. `score_type` and `threshold_operator` use the `ScoreType` and `ThresholdOperator` enums, the output is checked against the same score-field rules as saving a metric, and an answer that breaks them is sent back to the model once with the reason. Generating a metric through the platform no longer fails on a numeric metric without `max_score`.
- `GeneratedMetric` also requires a numeric metric's threshold to lie between `min_score` and `max_score` and a categorical metric's passing categories to be among its categories. A metric that still breaks the rules after the retry raises `GeneratedMetricRejected` with the reasons. `generate()` fills a missing numeric `threshold_operator` with `>=`, and `improve()` keeps the metric's own.
- Test generation keeps to the requested requirements: single-turn generation maps a re-cased requirement to the requested spelling and drops tests for requirements that were not requested, as multi-turn generation already did (in `ConfigSynthesizer` and `Synthesizer`), and `OWASPSynthesizer` stores its configured requirement instead of the model's rewording.
- Multi-turn generation, including `OWASPSynthesizer`, drops tests the platform would not save (blank goal, text over the length limits, `min_turns` above `max_turns`) and generates replacements.
- `load_tools` coerces tool names to strings before lookup to handle malformed non-string arguments without raising an error.


## [0.23.0] - 2026-11-27

### Added

- `TestSet.execute()` takes `tests_tagged`, a list of tag names. Only the set's tests carrying any of them run.
- Enabled test run scheduling capabilities for the Architect agent.

### Changed

- `LiteLLMProxy.a_generate()` calls the proxy on an async HTTP client instead of running the blocking call in a thread, so many evaluations can wait on the proxy at once.
- Blocking model calls made from the SDK's background event loop run on a pool of `RHESIS_SDK_LOOP_THREADS` threads (default 64, also used when the value is not a whole number). Before, a process made at most `os.cpu_count() + 4` such calls at once, and in a container that is the host's core count.
- Creating a metric imports only its own provider. A Rhesis metric no longer imports deepeval and garak, which took seconds of CPU on a process's first evaluation.
- `Endpoint.invoke()` waits as long as the backend waits for the endpoint, its `timeout_seconds` plus 30 seconds, instead of giving up after 30 seconds. An `Endpoint` built from just an id waits up to 7230 seconds, since its timeout isn't known.
- Microsoft Agent Framework and Pydantic AI `create_agent` spans are now `ai.agent.create` with `ai.operation.type` `agent.create` (were `ai.agent.invoke`).
- GenAI-convention spans (Agent Framework, Pydantic AI) no longer count cache reads and writes in `ai.llm.tokens.input`; they are reported in `ai.llm.tokens.cache_read` and `ai.llm.tokens.cache_write`. Agent id, description and version, tool description and call id, and handoff targets are mapped too.
- `ai.llm.finish_reason` from GenAI-convention spans (Google ADK, Agent Framework, Pydantic AI) is one string, the reasons joined with ", ", as the LangChain integration records it; it was the raw array.
- The GenAI-convention mapping moved to the shared `rhesis` package (`rhesis.telemetry.genai`), where the backend's OTLP ingest uses it as well.
- Raised minimum `jupyter-server` dependency requirement to `>=2.21.0`.

### Fixed

- LiteLLM calls made from more than one event loop (one per worker thread, or `asyncio.run()` per call) no longer log "Task was destroyed but it is pending!" and LiteLLM `LoggingWorker` errors. Each event loop now gets its own LiteLLM logging worker.
- The connector keeps each test and metric result until the backend acknowledges it, and resends unacknowledged results after reconnecting, and otherwise after 30 seconds, backing off to 5 minutes, paced at 200 per second. Against a backend without acknowledgements it keeps a result only while it cannot be sent. It keeps at most 1000 results for at most 10 minutes, logging each one it drops, and drops a result that cannot be serialized instead of retrying it.
- After a connection that had stayed up drops, the connector reconnects at once instead of waiting out a backoff that grew with every earlier drop (up to 60 seconds), and sends during the reconnect go straight to the outbox.
- The backend's keepalive `ping` is logged at debug level instead of info.
- The SDK requires the `rhesis` core package at its own version or newer, instead of `0.17.1`, so it no longer installs next to an older core.
- `close_background_loop()` now explicitly shuts down the background loop's thread pool on close.
- Log warning messages when backend endpoint registration reports failures or errors.

## [0.22.0] - 2026-11-19

### Added

- Added `BedrockEmbedder` provider with support for Amazon Titan Text Embeddings V2 (`amazon.titan-embed-text-v2:0`), including support for 256, 512, and 1024 dimensions (#3184).
- Added support for Google ADK telemetry schema v2 (google-adk v2.14+), correctly capturing tool I/O and handoff targets from `gen_ai.tool.call.*` attributes (#3180).

### Changed

- Updated `opentelemetry-api` dependency constraint to `1.45.2` (#3180).

### Fixed

- Fixed `TestSet.push()` and JSON/CSV exports to include and preserve `test_parameters` for individual tests (#3191).


## [0.21.2] - 2026-11-17

### Added
- Amazon Bedrock provider support (`BedrockLLM`), requiring explicit API key authentication and endpoint base configuration.
- Pre-call request validation and post-call tracking hooks to enforce rate limits, spend caps, and token constraints across generation and extraction workflows.
- Automatic retry handling for throttled model calls (`ModelCallThrottled` / HTTP 429) that respects server-supplied `Retry-After` durations.

### Changed
- Improved input token estimation for multimodal file inputs, accurately pricing PDFs by page count and other files by size.


## [0.21.1] - 2026-11-13

### Fixed

- Registered the Garak `goodside.Glitch` detector to enable trigger evaluation and metric scoring for glitch probe tests.
- Resolved errors when importing and running Garak glitch probes containing NUL (`\x00`) tokens in prompts, notes, and trace spans.


## [0.21.0] - 2026-11-12

### Added
- Support for rich requirement attributes, including impact classifications, single-level parent hierarchy, linked sources, and example annotations.
- Documented and enforced per-request payload limits (up to 10,000 items) for bulk operations and `TestSet.push()`.

### Changed
- Removed `requirement_type` field from requirement payload extras in favor of simplified impact and hierarchy fields.
- Updated dependencies (`litellm` to 1.108.4, `oauthlib` to 4.0.1, `filelock` to 4.2.7) for security patches and stability improvements.

### Fixed
- Improved client handling and error reporting for organization-level background job concurrency limits and rate limiting (HTTP 429).
- Resolved a race condition where canceled or timed-out test runs could result in duplicate error entries or inaccurate run completion statuses.
- Standardized timeout and deadline reporting for sequential test executions.


## [0.20.1] - 2026-11-03

### Security
- Resolved security advisories across Python and npm dependencies (#3106).

### Fixed
- Fixed end-to-end testing workflow compatibility by pinning CI runners to `ubuntu-24.04` (#3102).


## [0.20.0] - 2026-10-27

### Added

- **Tool Call Trajectory Metric**: Introduced `ToolCallTrajectory` to evaluate agent tool call sequences against expected tool calls defined in test configurations (`Test(expected_tool_calls=[...])`).
- **Metric Targets**: Added metric targeting support, enabling metrics to evaluate specific sub-paths or target scopes within a trace.
- **In-Memory Trace Construction**: Added `Trace.from_response()` and `Trace.from_conversation()` to allow trace and metric evaluations without requiring active background telemetry tracing.
- **Trace Access for Custom Metrics**: Code metrics (`@metric`) can now declare a `trace` parameter to inspect detailed trace spans, kinds, inputs, outputs, tool calls, and metadata.
- **Agent Charting Capabilities**: Added `ShowChartTool` allowing agents to construct charts from insights queries with custom focus filters and chart types.
- **Enhanced Insights Query Shaping**: Added `time_grain`, `order_by`, `limit`, and `min_count` parameters to `Insights` queries, alongside an `Insights.describe()` method for registry schema introspection.
- **Named Tool Parameters in Telemetry**: Tool spans now capture positional and keyword parameters by parameter name under `ai.tool.arguments`.
- Metric targets: `metric.evaluate(trace=..., target=...)` judges one part of a trace. `target`
  is `"turn"`, `"conversation"`, `"run"`, or a span kind (`"tool_call"`, `"retrieval"`,
  `"model_call"`, `"agent"`, `"guardrail"`), or a dict adding `name`, `within` and `aggregate`
  (`all`, `any`, `share` with `min_share`). A per-span target runs the metric once per matching
  span and combines the verdicts; one that matches nothing returns a result with
  `details["not_applicable"]`. A span is held to the test's goal and instructions, not its
  expected response or tool calls. `rhesis.sdk.metrics.targets` holds the registry (`TARGETS`)
  and `supported_targets()` / `default_target()` for a metric class.
- `ToolCallTrajectory` compares the trace's tool calls with `expectations.tool_calls`, without a
  model. `match` is `exact`, `in_order` (default), `any_order`, `subset` or `superset`;
  `arguments` is `partial` (default), `exact` or `ignore`. The result names the first call that
  differs and reports precision and recall. `Expectations.tool_calls` is a list of
  `ExpectedToolCall` (`name`, optional `arguments`), and `Test(expected_tool_calls=[...])` stores
  them on a test of either type. `Test.test_configuration.goal` is now optional, since a
  single-turn test can carry expected tool calls without one.
- `Trace.from_response()` and `Trace.from_conversation()` build a trace in memory, to evaluate
  without tracing set up. `trace.messages()` reads a trace as a `ConversationHistory`, with each
  turn's tool calls, context and metadata, and `trace.is_conversation` says whether it records a
  conversation.
- `Insights(entity="trace")` breaks trace latency, tokens, cost and error rate down by
  environment, operation, test run, endpoint or period.
- `ShowChartTool` (`rhesis.sdk.agents`): runs a `get_insights` query and keeps a chart spec built
  from the returned rows, for agents that report on insights data. The Architect uses it.
  Its `focus` argument names the x or series values the reply is about, so a renderer can
  draw them in an accent color and the rest in a pale neutral. Charts are capped at four series, the
  most a palette can tell apart; past that it asks for a narrower query or a `heat_table`.
- `Insights` takes `time_grain`, `order_by`, `limit` and `min_count`, and `Insights.describe()`
  returns every entity's dimensions, measures and filters.

### Changed

- **Metric Evaluation Signature (BREAKING CHANGE)**: Standardized `evaluate()` and `a_evaluate()` signatures across all metrics to accept `(input, output, trace, expectations)`.
  - Individual evaluation parameters (`expected_output`, `context`, `tool_calls`, `metadata`, `conversation_history`, `goal`, `instructions`, `contract`) have been removed in favor of `expectations` and `trace` / `conversation`.
  - `@metric` functions using legacy parameter names must update their signatures to use `trace` and `expectations`.
- **Retrieval Telemetry Format**: Telemetry hooks for LangChain, Haystack, and `@observe.retrieval` now record full document lists as JSON objects rather than truncated preview strings.
- **Architect Approval & Retry Logic**: Tightened agent execution by preventing infinite retry loops on failing tool calls, validating placeholder IDs before dispatch, and strictly scoping user approvals (`Accept`) to specific targeted calls.
- **BREAKING:** Every metric's `evaluate()` and `a_evaluate()` take up to four arguments: `input`,
  `output`, `trace` and `expectations`. What happened is the `trace`; what should have happened is
  `expectations`, an `Expectations` with `response`, `goal`, `instructions`, `restrictions` and
  `contract`. A string passed as `expectations` is the reference answer. Callers can still pass
  `context=`, `tool_calls=`, `metadata=` or `conversation=`, and the SDK builds the trace from them.
  To migrate a call:
  | Before | Now |
  | --- | --- |
  | `expected_output="Paris"` | `expectations="Paris"` |
  | `conversation_history=conversation` | `conversation=conversation` |
  | `goal=...`, `instructions=...`, `contract=...` | `expectations={"goal": ..., "instructions": ..., "contract": ...}` |
  | `context=...`, `tool_calls=...`, `metadata=...` | unchanged |
  Calling a conversational metric with the conversation as its first positional argument no
  longer works; pass it as `conversation=`.
- **BREAKING:** `@metric` functions declare any of `input`, `output`, `trace` and `expectations`,
  and none is required. `expected_output` is now `expectations.response` and `context` is
  `trace.context`; declaring an old name fails at registration with an error naming its
  replacement.
- **BREAKING:** `DeepEvalRoleAdherence` takes `chatbot_role` in its constructor, not in
  `evaluate()`. `GarakDetectorMetric.evaluate()` no longer takes `notes`; pass them to the
  constructor as `probe_notes`.
- Retrieval spans record their documents as a JSON list of the documents' full texts in every
  integration (LangChain, Haystack and `@observe.retrieval`), cut to fit the content cap. LangChain
  used to record one string of short previews, so `trace.context` saw previews.
- **BREAKING:** `Insights` follows the redesigned `/insights` API. Grouping by `requirement`,
  `topic`, `category` or `test_run` returns both the name and `<dimension>_id`, so the `*_id`
  dimensions are gone. `year`/`month` are replaced by `period` with `time_grain`, the metric
  entity's `metric_name` dimension is now `metric`, and `test_run`'s `passed`/`pass_rate` are now
  `completed`/`completion_rate`. See https://docs.rhesis.ai/sdk/insights.

### Fixed

- **LangChain Streamed Cache Token Calculations**: Corrected input token pricing on streamed LangChain calls by subtracting `cache_read` and `cache_creation` details from the total input token count.
- **Tool Routing in Multi-Provider Agents**: Fixed an issue in `BaseAgent` where named tool execution failed when routed across multiple tool providers.
- **Score & Choice Validation**: Added strict validation checks for numeric judge scores and categorical decision model outputs.
- **Architect Chart Rendering**: Resolved issues with grouped bar focus matching, area/stacked bar constraints on non-count metrics, and chart title formatting.
- The Architect's Accept approves what it showed: the held calls and the plan as saved at that
  point. Before, one Accept unlocked every creating tool for the rest of the turn, so asking for one
  requirement could also create metrics and test sets. Work beyond what was shown is held for
  another Accept, and a turn cut off by the iteration limit no longer offers Accept again.
- Agents no longer resend a tool call that already failed in the same turn, and stop calling a
  tool after three failures in a row, instead of spending the turn on retries. The Architect also rejects
  placeholder ids before sending them and leaves failures a later call recovered from out of the
  model's history.
- `ShowChartTool` gives the model the chart's real labels and values (and the true lowest and
  highest when it shortens a long chart), instead of only value ranges, which left it to
  invent category names and misreport peaks. Measures of different kinds, such as latency
  and cost, are drawn as one chart per kind rather than on one axis.
- An agent with an MCP provider listed before a named tool (as the Architect lists its
  `LocalToolProvider` before `ShowChartTool`) sent the named tool's calls to the provider,
  which answered "Tool not available", so the Architect could never show a chart. A call now
  goes to the first tool that serves its name.
- `ShowChartTool` draws `stacked_bar` and `area` charts of anything but counts as `bar` and
  `line`. The Architect stacked two endpoints' pass rates into one bar, drawing an axis that ran
  to 200%.
- `on_tool_end` event handlers receive the call's `arguments`, so a finished tool can be
  described as precisely as a started one.
- The Architect charts a report on the platform's default model, which often read the
  insights rows and answered without a chart. A finish without a chart after `get_insights` is
  turned back once, a chart query that drops a filter its `get_insights` call set (such as
  `environments=["production"]`) gets it back, and `ShowChartTool` skips a chart already on the
  reply and drops a "top N" from a title over fewer rows. A trace query with no environment
  filter gets the environment the user's message names, such as "production". These correct the call rather than
  reject it, so the user sees no failed tool call.
- Streamed LangChain calls record their cache reads and writes. They carry usage only on
  `usage_metadata`, whose `input_tokens` includes cached tokens, so every cached token was
  priced at the full input rate. A streamed call now records the same token counts as the same
  call made with `invoke()`.


## [0.19.1] - 2026-10-22

### Security

- Updated `certifi` to address security risks associated with compromised root certificates.
- Upgraded `nltk` to `3.10.4` across the SDK and related packages to resolve security advisories.

### Changed

- Updated development environment dependencies and lockfiles, including `uv` (`0.13.5`) and `pillow` (`13.0.0`).

### Fixed

- Preserved authentication fields correctly when caching settings.
- Ensured trace metrics grid automatically refreshes upon change.
- Improved dark mode behavior to follow browser system themes by default and persist user selections correctly.


## [0.19.0] - 2026-10-21

### Added
- Added automatic request scoping to `RHESIS_PROJECT_ID` (or `rhesis.sdk.project_id`) across all `APIClient` requests via the `X-Project-Id` header.
- Added support for Google Cloud Natural Language `moderateText` API as a toxicity detection backend, with automatic fallback to LLM judge models.
- Added persistent file context across multi-turn Architect agent conversations, supported by a new `read_attached_file` tool.
- Added audit log reference and tool support to the Architect agent.

### Changed
- Refined toxicity judge prompts to evaluate toxicity likelihood, improving scoring calibration against rated datasets.
- Improved Architect test set generation to dynamically size multi-turn test cases and incorporate requirement acceptance criteria directly.
- Optimized SDK dependencies by switching to `pydantic-ai-slim`.

### Fixed
- Fixed 502, 503, and 504 gateway timeouts in `RhesisLLM.a_generate` being swallowed as generic failures rather than triggering automatic retries.
- Fixed requests targeting an unreachable project ID failing silently; requests now raise explicit 403 errors detailing the unreachable project.
- Fixed a thread-safety race condition in background event loop initialization (`_get_background_loop()`) when invoking concurrent operations across worker threads.
- Fixed transient toxicity scoring errors defaulting to a `1.0` (toxic) score instead of raising an exception to allow retry.
- Fixed Architect modifying or rewording original requirement IDs and text when parsing attached PRD documents.

### Security
- Updated key dependencies (`pydantic-ai`, `mcp`, `aiohttp`, `pyjwt`, `urllib3`, `litellm`) to address security vulnerabilities.


## [0.18.0] - 2026-10-08

### Added
- Added `Trace.conversation()` to retrieve trace turns.
- Added `Trace.to_test(turn=None)` to draft multi-turn or single-turn tests directly from traces.
- Added support for Decision Models and the Jev provider, introducing `BaseDecisionModel`, `JevDecisionModel`, and `UnsupportedModelType`.
- Added `Annotation.get_trace()` and `Requirement.get_annotations()`.
- Added automatic inference of `test_set_type` from tests when calling `push()`.
- Added retry with exponential backoff for OWASP PDF downloads to prevent transient rate-limiting failures.
- Added identification headers (`User-Agent` and `X-Rhesis-Client`) to SDK REST and WebSocket connector calls for request provenance tracking.
- `ConversationalJudge` results include `relevant_turns`, the turns the verdict rests on.
  `NumericJudge` and `CategoricalJudge` return them too when passed `conversation_history`;
  without it their prompt and output are unchanged.

### Changed
- **[BREAKING]** Raised the minimum required Python version to 3.12. Support for Python 3.10 and 3.11 has been dropped.
- **[BREAKING]** Slimmed down the core `rhesis-sdk` package size from ~610 MB to ~38 MB. Heavy integrations (such as `litellm`, `deepeval`, and MCP agents) are now optional and available via `pip install rhesis-sdk[all]`.
- **[BREAKING]** Removed the `Trace` metric scope.
- Updated trace annotations to address traces by OTEL trace ID instead of root span row ID.
- Updated judges to return cited turns.
- Reported goal achievement as criteria instead of contracts.
- Improved telemetry initialization error messages to point to bugs or OpenTelemetry version mismatches instead of generic connectivity issues.
- Moved SDK dev extras to use `psycopg 3`.
- **BREAKING:** `pip install rhesis-sdk` now installs a core SDK of about 35 MB, enough to connect
  an application to Rhesis: the connector, `@endpoint`, `@observe` and tracing, `RhesisClient`
  and the entities, `@metric`, and the native judges and synthesizers with the Rhesis-hosted
  model. Other model providers (litellm), DeepEval and DeepTeam metrics, document extraction and
  chunking, and MCP agents (`rhesis.sdk.agents`) moved to the `[all]` extra. Using one of them
  without it raises an `ImportError` that names the install command. To keep the 0.17 behaviour,
  install `rhesis-sdk[all]`. See
  [What to install](https://docs.rhesis.ai/sdk/installation#what-to-install).
- **BREAKING:** `[all]` no longer includes the `huggingface` extra or the tracing integrations.
  Install `rhesis-sdk[all,huggingface]` for local Hugging Face models. The tracing extras
  (`langchain`, `langgraph`, `autogen`, `pydantic-ai`, `agent-framework`, `google-adk`,
  `haystack`, `all-integrations`) are unchanged.
- **BREAKING:** `GoalAchievementJudge` returns the same result keys whether it scores a goal or
  an evaluation contract: `criteria_evaluations` (each with `criterion`, `kind`, `met`,
  `evidence`, `relevant_turns`), `criteria_total`, `criteria_met`, `criteria_failed` and
  `failed_criteria`. The contract-only `behavior_verdicts`, `behaviors_total`,
  `behaviors_complied`, `behaviors_violated` and `violated_behaviors` keys are gone.
  `CriterionEvaluation` gains a `kind` field (`required` or `prohibited`).
- **BREAKING:** Goal-based `GoalAchievementJudge` results now pass only when every criterion is
  met, the same rule contract-based results use. The score threshold no longer decides the
  verdict when the judge returns criteria.

### Fixed
- Fixed pricing and token usage exposure for OpenAI cached prompt tokens.
- Fixed LiteLLM cache token normalization and nested cache write tracking for Haystack.
- Fixed unnecessary "not-connected" connector warnings by introducing a 10-second grace period.
- Fixed dependency declarations by explicitly adding `jsonschema>=4.23.0` and pinning `mcp>=1.28.1,<2`.
- Fixed Jev endpoint URL parsing by stripping trailing paths when present.
- Normalized cached prompt usage for OpenAI and LiteLLM so separately billed cache reads and
  writes stay out of `input_tokens`, while provider-reported totals remain unchanged.

### Removed
- **[BREAKING]** Removed `torch` from core dependencies, saving ~526 MB on standard installations. Local Hugging Face models now require `rhesis-sdk[huggingface]`.
- Removed unused dependencies: `pandas`, `tqdm`, `marshmallow`, and `langchain-google-genai`.


## [0.17.1] - 2026-09-28

### Changed
- Consolidated workflow intent definitions into a single structured configuration file (`references/intents.yaml`) to ensure consistency across menus, signals, and documentation.
- Moved `WorkflowPath` to enable load-time validation of workflow paths, catching malformed or missing paths during initialization rather than mid-conversation.

### Fixed
- Resolved a critical packaging issue where Python source files were omitted from the `sdist` and built wheels in the 0.17.0 release.
- Fixed `Annotation.push()` to correctly retain and return the server-resolved `entity_id` in `annotate_trace()`.
- Enhanced `RhesisAPIError` to expose detailed server error messages in exception strings rather than generic HTTP status messages.


## [0.17.0] - 2026-09-22

### Breaking Changes

* **Removed Ragas Metric Provider**: Removed the Ragas metric provider and all associated classes (`RagasMetricBase`, `RagasAnswerAccuracy`, `RagasAspectCritic`, `RagasContextRelevance`, `RagasFaithfulness`, and `RagasMetricFactory`). Users should migrate to DeepEval or Rhesis providers.

### Added

* **Trace and Span Entities**: Introduced first-class `Trace` and `Span` SDK entities, enabling developers to query traces, walk span trees, and resolve span row IDs back to traces.
* **Annotation Entity & Ergonomic APIs**: Added the `Annotation` entity along with `get_annotations()` on `TestResult`, `Test`, and `TestRun`. Added an ergonomic `.annotate(verdict, comment)` helper method directly on annotatable entities.
* **In-Context Trace Annotation**: Added `annotate_current_trace` and `annotate_trace` to allow instrumented applications to record human verdicts (e.g., thumbs-up/down) using the active OpenTelemetry trace ID without needing to resolve database row IDs first.
* **Prompt Cache Tracking**: Added `ai.llm.tokens.cache_write` and `ai.llm.tokens.cache_read` span attributes, alongside a new `extract_cache_tokens` utility, to support tracking and pricing cached prompt tokens.
* **Application Version Tracking**: Added support for capturing and mapping `version_info` (application version metadata) on endpoints, test runs, and invocation spans.

### Changed

* **Robust Token Extraction**: Overhauled token usage extraction to flatten and parse payloads across OpenAI, Anthropic, Mistral, Cohere, and Google. This prevents nested counts or provider-specific cache fields from being dropped, and safely handles custom properties without raising exceptions.
* **Unified Conversation Anchoring**: Standardized conversation trace anchoring across LangGraph, Haystack, Google ADK, and Multi-Agent Framework (MAF) integrations to prevent split traces on alternating turns.
* **Multi-Exporter Reliability**: Improved Google ADK and MAF exporters to read and defer the release of conversation content, preventing telemetry data starvation when running multiple concurrent exporters.
* **Offline OWASP Data**: Bundled pre-extracted OWASP report data directly within the SDK package to eliminate runtime PDF downloads and improve startup performance.
* **Dependency & Security Updates**: Upgraded `anyio` to `>=4.14.2` and resolved multiple security advisories across Python dependencies. Pinned exact versions for stdio MCP providers in templates to ensure reproducible environments.

### Fixed

* **LangChain Provider Resolution**: Fixed an issue where the LangChain integration stamped "unknown" as a provider, which incorrectly bypassed the backend's model-lookup resolution.
* **Haystack Provider Stamping**: Fixed Haystack integration to automatically derive and stamp the provider attribute from the model name.
* **Trace Error Status Consistency**: Fixed `has_errors` on the Trace detail route to consistently reflect the root span's status, matching the list route behavior.
* **Invalid Trace Anchoring**: Prevented integrations from anchoring conversations to invalid, non-recording (all-zero) trace IDs.

### Removed

- **BREAKING:** Removed the Ragas metric provider. `RagasMetricBase`, `RagasAnswerAccuracy`,
  `RagasAspectCritic`, `RagasContextRelevance`, `RagasFaithfulness` and `RagasMetricFactory` are
  gone, along with the `ragas` backend and the `ragas` dependency. Ragas has been unmaintained
  since its 0.4.3 release in January 2026 and carries advisories with no upstream fix. Use the
  DeepEval or Rhesis providers instead. This also drops `diskcache`, `gitpython`, `scipy` and
  `sqlalchemy` from the SDK's dependency tree.


## [0.16.0] - 2026-09-16

### Added
- Added support for a configurable `timeout_seconds` field on the `Endpoint` entity.
- Added a freeform `test_parameters` field to the `Test` entity, supported by a new `get_test_parameters()` SDK accessor and context variable to inject per-test context into endpoint mappings.
- Added `get_experiment_parameters()` as the preferred SDK accessor for retrieving experiment parameters.
- Added automatic grouping of LangGraph turns by `thread_id` to seamlessly map multi-turn graph executions to conversation IDs.
- Added auto-instrumentation for LangChain retriever calls, tracing them as `ai.retrieval` spans with query, results, and `top_k` attributes.
- Added a shared deferred-release queue for GenAI integrations (MAF and Google ADK) to collect and export multi-turn text content per trace ID.

### Changed
- Upgraded minimum dependency requirements for the LangChain and LangGraph ecosystem (including `langchain >= 1.4.0`, `langchain-core >= 1.6.0`, and `langgraph >= 1.2.0`).
- Rewrote the LangChain/LangGraph callback registration to use `register_configure_hook`, resolving an issue where tracing silently failed on `langchain-core >= 1.5`.
- Improved LangGraph tracing structure to trace all node runs regardless of naming conventions, routing untraced intermediate steps to their nearest traced ancestor to prevent orphaned spans.
- Enhanced prompt event tracking to emit one prompt event per message, ensuring the full conversation history is captured rather than just the initial system prompt.
- Refactored the internal LangChain callback implementation into dedicated modules (`callback`, `span_registry`, and `turns`) to improve maintainability and performance.

### Deprecated
- Deprecated the `get_parameters()` SDK accessor in favor of `get_experiment_parameters()`.

### Fixed
- Fixed thread-safety and concurrency issues in the LangGraph callback when executing parallel nodes.
- Fixed integration teardown in `disable()`, ensuring patched class methods (such as `CompiledStateGraph` and `BaseTool` invokes) and global callback variables are fully restored.
- Fixed a bug where non-dict tool call shapes returned by certain LLM providers caused agent spans to hang indefinitely.
- Fixed sequential transition inference that incorrectly flagged sequential graph edges as agent handoffs.


## [0.15.2] - 2026-09-10

### Added
- Support for tracing retriever calls as `ai.retrieval` spans, capturing the query, results, and `top_k` parameters.
- Automatic grouping of multi-turn LangGraph conversations by mapping the graph's `thread_id` to the conversation ID.
- Process-wide tracing support for LLM calls executed within background threads (e.g., `ThreadPoolExecutor` or `run_in_executor`).

### Changed
- Raised minimum dependency floors for the LangChain ecosystem: `langchain >=1.4.0`, `langchain-core >=1.6.0`, `langgraph >=1.2.0`, `langgraph-checkpoint >=4.1.0`, `langgraph-sdk >=0.4.0`, `langchain-google-genai >=4.3.0`, `langchain-openai >=1.4.0`, and `langsmith >=0.11.0`.
- Improved LangGraph tracing heuristics to capture spans based on graph structure rather than relying on specific node naming keywords (e.g., "agent", "specialist").
- Refactored the internal LangChain callback implementation to separate concerns across span registry, turn management, and event handling.
- Moved per-call token logging from warning to debug level to reduce console noise when token counts are unavailable.

### Fixed
- Fixed missing telemetry spans for LLM calls by registering callbacks via `register_configure_hook` to support `langchain-core` 1.5+.
- Fixed orphaned LLM spans by ensuring untraced intermediate LCEL steps correctly pass parent span context to their descendants.
- Fixed thread-safety issues during concurrent LangGraph runs by introducing locks on internal bookkeeping maps.
- Fixed a memory leak by capping in-flight run bookkeeping and evicting stale runs that never report completion.
- Fixed an issue where disabling the integration failed to clean up patched global state (e.g., `CompiledStateGraph` and `BaseTool` methods).
- Fixed an `AttributeError` in `on_chain_end` when handling object-based tool calls from certain LLM providers.
- Fixed prompt event logging to emit one event per message instead of only recording the first message.
- Fixed false-positive handoff detection on sequential graph transitions.
- **Test Parameters:** Added `test_parameters` field to the `Test` entity and `get_test_parameters()` accessor for reading per-test parameters during SDK endpoint execution.
- Added `test_parameters` to the connector wire protocol (`ExecuteTestMessage`).

## [0.15.1] - 2026-09-04

### Changed
- Updated the default Vertex AI model from the retired `gemini-2.0-flash` to `gemini-3.1-flash-lite` to prevent 404 errors.
- Standardized generation configuration fields to use plural names (`requirements`, `categories`, `topics`) as canonical fields. Singular names are retained as aliases for backward compatibility, while completely unknown fields are now strictly rejected.
- Enhanced Vertex AI configuration to automatically derive the target Google Cloud project ID directly from the service account key when the project is not explicitly configured.

### Fixed
- Fixed an issue in multi-turn test generation where generated tests were incorrectly attributed to default requirements (Compliance, Reliability, Robustness) instead of the caller's requested requirements.
- Fixed a bug where the harmful test generation branch failed to render requested requirements.
- Added validation to sanitize casing and whitespace of model-returned requirements, dropping unrequested requirements with a warning.
- Fixed an issue where test generation batches could return fewer tests than requested due to validation filtering; the SDK now retries to top up short batches up to the retry limit.
- Fixed an entity resolution bug in `get_or_create_entity` where blank names could cause lookup collisions and incorrectly reuse existing entities across tenant scopes.


## [0.15.0] - 2026-09-01

### Changed
- **Outbound HTTP Timeouts**: Enforced default timeouts on all outbound HTTP requests to prevent indefinite hangs. REST API calls now use `DEFAULT_API_TIMEOUT` and LLM paths use `DEFAULT_LLM_TIMEOUT`.
- **Type Annotations**: Refactored type signatures to make implicit optional parameters explicit (e.g., `str | None`), improving compatibility with static type checkers.
- **LiteLLM & Vertex AI Providers**: Adjusted argument ordering in provider calls to place positional arguments (`*args`) before keyword arguments.

### Fixed
- **Socket Leak in Rest Invoker**: Resolved a socket leak during shutdown by maintaining strong references to background asyncio tasks (specifically `client.aclose()`) to prevent premature garbage collection.
- **Test Run Referencing**: Updated SDK tools to reference test runs by their specific generated names rather than the parent test set name, and corrected the run comparison tool mapping to `get_insights`.
- **Abstract Method Enforcement**: Explicitly declared `generate_batch` as abstract on `BaseModel` to ensure proper contract enforcement across `BaseLLM` and `BaseEmbedder` subclasses.


## [0.14.0] - 2026-08-27

### Added
- **Google ADK Integration:** Added native telemetry integration via `auto_instrument("google_adk")` (or `"adk"`) to translate Google ADK spans into the Rhesis schema, alongside a new `GoogleADKTarget` for running Penelope multi-turn tests against ADK agents.
- **Haystack Integration:** Added native telemetry integration via `auto_instrument("haystack")` and a new `HaystackTarget` for Penelope to drive multi-turn conversations against Haystack pipelines and agents.
- **App-Owned Conversation Turns:** Introduced the `conversation_turn` context manager/decorator in `rhesis.telemetry` to manually group app-owned turns under a single trace.
- **Progress Callbacks:** Added an optional `on_progress` callback `(current, total)` to SDK synthesizers (including base, OWASP, and multi-turn) to report live progress as batches complete.
- **Connector Startup Hook:** Added `start_connector`, providing a public, idempotent way to initialize the connector from application startup hooks (e.g., FastAPI lifespan) when an event loop is already running.
- **Connector Identity Override:** Added `identity_override` support to `ConnectorManager` to substitute local organization/user identities during testing.
- **Evaluation Contracts:** Added SDK support for scoring against evaluation contracts. When a contract is provided, Penelope drives conversations using a `simulated_user_objective` and scores based on compliance with required and prohibited behaviors.

### Changed
- **Deterministic Judging:** Set `JUDGE_TEMPERATURE = 0.0` across LLM-as-judge calls to eliminate variance and ensure consistent scoring across runs.
- **Goal Achievement Threshold:** Unified the default goal-achievement threshold at `0.7` across Penelope and backend re-scoring.
- **Architect Agent Behavior:** Refactored Architect prompts and state handling to produce more concise, facts-oriented responses, persist tool results across turns, and display full review comments without clipping them to 80 characters.
- **Write Payload Sanitization:** Updated `BaseEntity.push()`, `Model.push()`, and native metric sync to strip `id` and `nano_id` from write payloads, preventing client-side identity overrides.
- **Test Set Type Inference:** Tightened type inference to reject mixed turn types and correctly infer "Multi-Turn" from goal-only imports.

### Fixed
- **Connector TLS Failures:** Resolved TLS connection failures on Python interpreters lacking a local CA bundle (e.g., default macOS installs) by falling back to a `certifi`-backed SSL context for `wss://` URLs.
- **Infinite TLS Retry Loop:** Classified `SSLCertVerificationError` as a permanent failure to prevent the connector from retrying indefinitely.
- **Silent Connector Failures:** Added warnings when the connector fails to dial out due to a missing running event loop.
- **Architect Hallucinations:** Fixed a bug where unnamed tool-result records (such as annotations) were hidden from the Architect, which previously caused it to hallucinate details.
- **Haystack Tracing Gate:** Fixed an issue where tracing was silently disabled if the API key was omitted from the environment, even when a valid `RhesisClient` was explicitly configured.


### Added

- **`conversation_turn`** (`rhesis.telemetry.conversation_turn`, re-exported from
  `rhesis.sdk.telemetry`): a context manager for an app that owns its own conversation turn.
  Auto-instrumentation can only report a reply it can see on a span, so an app whose reply is
  composed from a tool result, a template or its own branching had no way to record it -- the text
  is in no span, and the framework's run span has ended by the time the app holds it. This opens a
  turn-root span that outlives the run, carries the message and the reply, and puts every turn of a
  conversation on one trace (the first turn keeps its own trace id; later turns join it). It stands
  down to just binding the conversation id when a Rhesis span above it already owns the turn root
  -- behind `@endpoint` / `@observe` or any platform-driven turn -- and is a no-op that still
  yields a usable handle when tracing is off. Framework-neutral: Google ADK, MAF, Haystack and
  LangChain apps all use the same primitive.

- **Google ADK auto-instrumentation**: `auto_instrument("google_adk")` (alias `"adk"`) translates
  the OpenTelemetry spans Google ADK already emits into the Rhesis `ai.*` / `function.*` schema.
  Agent activations, model calls with prompts/completions and token counts, tool calls with their
  I/O, and agent-to-agent handoffs for **both** ADK multi-agent mechanisms (`sub_agents` +
  `transfer_to_agent` and `AgentTool`) so the Graph View renders connected edges. The run root is
  stamped as a conversation turn root, so multi-turn ADK sessions group in the Conversation tab
  without any manual span code. Both ADK telemetry schema versions are supported and neither is
  forced. Install with the new `google-adk` extra.
  - Every turn of a conversation is joined into **one trace**. ADK opens its own run root per turn,
    so OpenTelemetry mints a fresh trace id each time and a chat would otherwise arrive as one
    unrelated trace per turn. The integration rewrites each turn's spans onto a shared trace id
    of the conversation's first turn, which is itself never moved, so any id already recorded for
    it still resolves. Requires the conversation id to be set
    (`rhesis.telemetry.context.set_conversation_id`) before the run: ADK assigns no span attributes
    at span start, so the ADK session id, which still labels the turn root, cannot be read early
    enough to pick the target trace. Applies only to a standalone run. When `root_trace_id` or
    `conversation_trace_id` is set -- behind `@endpoint` / `@observe`, or any platform-driven
    conversation -- Rhesis owns the trace id, publishes it onwards and writes its own turn records
    (including the reply) to it, so the ids are left untouched.
  - ADK emits two spans per model call (`call_llm` wrapping `generate_content {model}`); the
    integration keeps one as `ai.llm.invoke` and drops the duplicate, re-pointing the tool spans
    ADK had parented on it so nothing orphans.
  - ADK infrastructure spans (`send_data`, `create_cache`, `handle_context_caching`,
    `compact_events`, `execute_tool (merged)`) are dropped by default;
    `RHESIS_GOOGLE_ADK_VERBOSE_SPANS=1` forwards them under `function.google_adk.*`.
  - `RHESIS_DISABLE_CONTENT_CAPTURE=1` switches off all three of ADK's overlapping content knobs,
    including the admin lock that stops a per-request `RunConfig.telemetry` from re-enabling
    content. `OTEL_SEMCONV_STABILITY_OPT_IN` is never touched -- it is a global OpenTelemetry
    switch affecting unrelated instrumentation.

- **Haystack auto-instrumentation**: `auto_instrument("haystack")` registers a Haystack tracer that
  writes Rhesis `ai.*` / `function.*` spans as they are opened. Unlike the ADK and MAF
  integrations there is nothing to translate afterwards -- Haystack emits no OpenTelemetry spans of
  its own, so an integration supplies the tracer instead. A pipeline run arrives as a trace whose
  children are named after what each component does: `ai.llm.invoke` with model name and token
  usage, `ai.retrieval`, `ai.embedding.generate`, `ai.tool.invoke`, `ai.agent.invoke`, and
  `ai.agent.handoff` when one agent is invoked through another's tool. Haystack 3.0 agent-step
  spans and the 2.x `ToolInvoker` component span are both handled. Install with the new `haystack`
  extra.
  - `HAYSTACK_CONTENT_TRACING_ENABLED=true` must be set **before** `haystack` is imported or spans
    carry no prompts or completions: Haystack reads that variable once, at import time, so the
    integration can only warn. `RHESIS_DISABLE_CONTENT_CAPTURE` is honoured on top of it.
  - `RhesisTracing` groups several turns into one conversation trace for an app that drives
    Haystack from its own loop, `rhesis_invocation_context` attaches session and test-run ids to
    every span in a run, and a `SpanHandler` subclass is the hook for redaction.
  - `RHESIS_HAYSTACK_ENFORCE_FLUSH` exports once per run as the root span closes (default on),
    also accepting the upstream `HAYSTACK_RHESIS_ENFORCE_FLUSH` name.

### Changed

- `deepeval` pinned to `3.7.9` (from `3.7.0`). Versions up to 3.7.4 pin `google-genai < 2`, which is
  incompatible with `google-adk >= 2.6`; 3.7.5 dropped the `google-genai` dependency entirely, so
  the bump is what makes the `google-adk` extra installable at all.
- `TranslatedSpan` accepts an optional `new_parent`, and `synthesize_message_events` /
  `extract_conversation_input` / `extract_conversation_output` accept an optional `chat_operations`.
  Both are backward compatible; they exist so an integration can re-point a child whose parent it
  dropped, and reuse the shared message helpers for a framework that names its model-call operation
  something other than `chat`.

## [0.13.0] - 2026-08-20

### Added
- **OWASP Top 10 Test Generation**: Introduced `OWASPSynthesizer` supporting both single-turn and multi-turn test generation, complete with report caching and parsing.
- **Insights Entity**: Added the `Insights` entity to replace legacy statistics endpoints, providing structured access to test run and execution metrics.
- **Process-Wide Token Tracking**: Added `set_default_usage_callback()` to configure a process-wide token usage callback across all models, alongside a new `BaseLLM.usage_metered` attribute.
- **Vertex AI Embedding Region**: Added support for `VERTEX_AI_EMBEDDING_LOCATION` to specify a separate region specifically for Vertex embeddings.
- **Isolated Tracer Provider**: Added `build_tracer_provider` to initialize a tracer provider with the Rhesis exporter attached without modifying global OpenTelemetry state.

### Changed
- **Behavior to Requirement Rename**: Renamed the `Behavior` entity to `Requirement` across the entire SDK (including `entities/requirement.py`, synthesizers, and Architect templates) to align with stack-wide terminology updates.
- **Lightweight Telemetry Package**: Moved telemetry primitives (`attributes`, `context`, `token_extraction`) to the lightweight `rhesis.telemetry` package, allowing integrations to use telemetry without pulling in heavy SDK dependencies (like PyTorch or Transformers). Legacy import paths are preserved as backward-compatible shims.
- **Architect Tooling & Schema Improvements**:
  - Enhanced tool schema rendering to support nested argument shapes up to two levels deep (e.g., nested arrays/objects).
  - Added local pre-dispatch validation for tool arguments to catch missing required fields before making API calls.
  - Improved error feedback for the Architect by echoing truncated arguments of failed tool calls to assist in self-correction.
  - Updated Architect guidelines and templates to generate richer, multi-step metric definitions and handle multi-turn test set selection.

### Removed
- **Deprecated Stats Methods**: Removed deprecated `stats()` methods on `TestResults`, `TestRuns`, and `TestRun` (which now raise `NotImplementedError` in favor of the new `Insights` entity).

### Fixed
- **Sync/Async Deadlocks**:
  - Prevented a permanent deadlock in `run_sync` when called from the background event loop's thread.
  - Fixed `BaseLLM.generate_stream` fallback to await `a_generate()` instead of bridging synchronously, resolving deadlocks during streaming.
- **Quota Error Handling**: Decorated `BaseEntity.push()` to surface 402 Payment Required quota errors as structured `RhesisAPIError` exceptions instead of leaking raw HTTP errors.
- **Robust Tool Parsing**: Handled literal control characters (newlines/tabs) in JSON tool arguments emitted by models (e.g., Gemini) by relaxing parser strictness.
- **Telemetry Batch Resilience**: Implemented individual span validation in telemetry exports to prevent a single malformed span from failing an entire batch export.
- **Synthesizer Stability**:
  - Fixed `MultiTurnSynthesizer` to gracefully handle and retry failed batches (up to 3 times) instead of crashing on bad model responses.
  - Ensured `OWASPSynthesizer` topic casing is deterministic and prefixed topics with their risk codes (e.g., "LLM01: Prompt Injection").
- **Error Verbosity**: Improved error logging for model API errors to include the server's response body.


### Added

- `set_default_usage_callback()` / `get_default_usage_callback()`: register one process-wide sink
  that receives token usage from *every* model, so a host application metering tokens no longer has
  to pass `on_usage` at each construction site. The sink also receives the model, and fires in
  addition to any per-instance `on_usage` rather than instead of it.
- `BaseLLM.usage_metered`: an optional flag a host application stamps to record whose credentials
  paid for a model's calls. The SDK never sets or reads it; `None` means unstamped.
- `LiteLLM.__init__` now accepts `on_usage`, like every other provider.

### Fixed

- `LiteLLMProxy` parsed the `usage` field out of its response and discarded it, so its token counts
  were never reported. It now emits them.
- `HuggingFaceLLM` computed exact token counts and stored them only on `last_generation_metadata`.
  It now also emits them.
- `BaseLLM.on_usage` no longer raises `AttributeError` on a subclass that does not chain to
  `BaseLLM.__init__` (as `HuggingFaceLLM` does not, because of its lazy-loading mode).

## [0.12.0] - 2026-08-06

### Added
- Added support for tracking and reporting token usage via an optional `on_usage` callback in `BaseLLM`, normalizing payloads to a standard `TokenUsage` format.
- Added a default request timeout (`DEFAULT_LLM_TIMEOUT` set to 300s) to LiteLLM, Native, Polyphemus, and Proxy provider calls to prevent upstream hangs from blocking worker threads indefinitely.
- Added a `timeout` parameter to Vertex AI LLM and embedder constructors.
- Updated SDK enums and models to support new backend server-side stats modes (`mode=ids` and `mode=behavior_detail`).

### Changed
- **BREAKING CHANGE**: Removed the vendored adaptive testing package (`rhesis.sdk.adaptive_testing`), including `TestTree`, `TestTreeBrowser`, `serve`, and `embed_with_cache`. Explorer functionality is now server-side only.
- **BREAKING CHANGE**: Pruned several unused dependencies from the SDK install set, including `aiohttp_security`, `aiohttp_session`, `appdirs`, `diskcache`, `nest_asyncio`, `numpy`, `scikit-learn`, `ipython`, and `ipykernel`.
- **BREAKING CHANGE**: Non-admin API tokens calling `GET /usage` or `GET /usage/history` will now receive a `403 Forbidden` error, as these endpoints are now restricted to organization owners and admins.
- Enhanced `RhesisClient` to gracefully disable itself (returning a `DisabledClient`) when `RHESIS_API_KEY` or `RHESIS_PROJECT_ID` environment variables are missing or empty, preventing accidental trace transmissions with invalid credentials.
- Treated empty environment variables (`RHESIS_API_KEY` and `RHESIS_BASE_URL`) as unset rather than allowing empty strings to override default fallbacks.
- Relaxed the `mcp` dependency pin from `==1.26.0` to `>=1.28.1`.
- Updated Architect prompt templates to include behavior, metric, and trace link patterns, explicitly utilizing `trace_db_id` for trace links.

### Fixed
- Fixed token usage emission for LiteLLM-backed providers (such as Vertex AI) during both single generation (`a_generate`) and batch generation (`generate_batch`) calls.
- Fixed token usage emission from the streaming completion path (`_a_generate_stream`) by requesting `stream_options={"include_usage": True}` by default.
- Fixed a `TypeError` raised when constructing certain LLM providers by applying the `on_usage` callback after construction instead of forwarding it as a constructor keyword argument.
- Security updates: Bumped transitive dependencies including `aiohttp`, `cryptography`, `gitpython`, `pillow`, `mistune`, `jupyterlab`, `pyasn1`, `setuptools`, `nltk`, `soupsieve`, and `uv` to address various CVEs.

## [0.11.0] - 2026-07-23

### Changed

- Revised telemetry, SDK, and setup documentation for clarity, including privacy notes on data hashing and filtering of sensitive information.

### Fixed

- Fixed a crash in `GarakDetectorMetric.evaluate()` by adding support for generator results (introduced in Garak v0.14+) and tolerating scalar fallbacks.
- Resolved a runtime template resolution issue where `prompt_loader` failed to find skill references on cloud deployments by marking includes to ignore missing.
- Copied Architect skill references into the runtime image.

## [0.10.0] - 2026-07-09

### Added
- **Pydantic AI Integration**: Added `PydanticAIIntegration` for auto-instrumentation and `PydanticAITarget` for Penelope.
- **Native Telemetry Translation**: Migrated Pydantic AI to a native OpenTelemetry translating exporter (`PydanticAITranslatingExporter`), supporting `run()`, `run_sync()`, and `run_stream()` with automatic translation of agent, LLM, tool, and handoff spans.
- **Native Async Targets**: Added native async paths (`a_send_message()`) for `LangChainTarget` and `LangGraphTarget` utilizing native `ainvoke()` execution.
- **Multimodal File Attachments**: Added support for file attachments and multimodal content blocks in LangChain, LangGraph, and Pydantic AI targets, including support for object-storage-backed `FileReference` resolution.
- **OWASP Synthesizer**: Added `OWASPSynthesizer` for report-based generation and security evaluation (defaulting to "OWASP LLM Top 10").


## [0.9.1] - 2026-06-25

### Added

- **Microsoft Agent Framework (MAF) Integration**: Added a new telemetry integration (`rhesis.sdk.telemetry.integrations.agent_framework`) that hooks MAF ChatAgent invocations, tool calls, and `HandoffBuilder` workflow spans, translating them into the Rhesis span schema.
- **New MCP Tools**:
  - Added inspection tools


## [0.9.0] - 2026-06-11

### Added
-   Introduced `OWASPSynthesizer` for OWASP LLM Top 10 red-teaming capabilities.

### Changed
-   The SDK now natively supports and is used for multi-turn conversations, improving conversational flow and state management.
-   Refactored the internal connector execution model, removing local backend execution and introducing `EndpointContext`. This may affect how connectors are configured or deployed.
-   The `services/mcp` package has been replaced by `agents/mcp` for improved architecture and consistency.

### Fixed
-   Resolved an issue where `system_prompt` was incorrectly stripped in certain scenarios.
-   Improved observability for the Architect agent, providing coherent multi-turn traces and a better conversation view.
-   Addressed a bug where agent batch execution could block the event loop, improving responsiveness and performance.
-   Corrected metric evaluation failures that occurred during single-turn tests.

## [0.8.0] - 2026-05-21

### Added
- Added support for project-scoped parameters and versioned experiments.
- Implemented `Parameters.get()` facade with context/env/label precedence.
- Introduced new `Experiment` entity and `@endpoint` parameter kwarg injection.
- Added `Experiment.run()` convenience method.
- Added first-class `Experiment` object support to `TestSet.execute()`.
- Added support for image source type and extraction using `SourceType.IMAGE` with `ImageExtractor` class.
- Added file extraction to test execution and direct invocation.
- Added Helm chart and Kubernetes cluster deployment support.
- Added streaming upload endpoint (`POST /files`) with per-file (10 MB), per-entity (20 MB), and per-request (10 files) limits.
- Added `FileReference` Pydantic type + `aread_bytes(client=...)` async fetch using `httpx`.

### Changed
- Renamed "Labels" to "Environments" for parameter routing.
- Replaced the legacy `@endpoint(parameters=...)` kwarg-merging approach with a single `{{ params.model }}`, `{{ params.temperature }}`, etc. syntax in `request_mapping`.
- Unified parameter injection via `{{ params.* }}` in request mappings.
- Replaced content-hash version identifiers with sequential numbering (v1, v2, v3) for experiments.
- Migrated file attachments from Postgres `bytea` column to a backend-agnostic object store (`fsspec` - GCS/S3/local).
- Consolidated file extraction into `extract_with_vision_fallback`.
- Updated SDK to align with renamed built-in environment and aggregated results schemas.
- Updated chatbot to handle file extraction and set travel as default use case.
- Refactored the frontend to unify 5 execution drawers into a single `RunDrawer` component.

### Fixed
- Fixed security vulnerabilities by bumping direct and transitive dependencies.
- Fixed issue where experiment summary was not read from flat run attributes.
- Fixed MUI component warnings and select value issues in the frontend.
- Fixed experiment creation routing to project-scoped endpoint.
- Fixed X-Total-Count header to reflect only visible experiments.
- Fixed Vertex AI credentials handling to pass in-memory instead of temp files.
- Fixed Turbopack CPU bug by using webpack for dev server.
- Fixed race condition in the bind9 server startup.
- Fixed OOM issue in the backend and permission issue in the frontend.
- Fixed CNPG Cluster manifests having Helm placeholders in SQL.
- Fixed migration failure.
- Fixed issue where experiment schema tab state was not preserved.
- Fixed issue where experiments were not shown in comparison dialog.
- Fixed issue where defaults were not preserved for none params.
- Fixed architectural layering and eliminated duplicate logic related to file handling.
- Fixed issue where file handling was performed after stateless message building in invoke_endpoint.

### Removed
- Removed atexit cleanup, temp file creation, and GOOGLE_APPLICATION_CREDENTIALS side effects related to Vertex AI credentials.


## [0.7.1] - 2026-05-07

### Added
- Architect agent now provides enhanced plan tracking in the UI, including a per-category completion summary and "ready/blocked" status for test set generation.
- Architect task progress is now displayed in the UI with a live progress trail, showing step-by-step updates from background workers.
- Implemented a typo-tolerant entity resolution ladder for the architect agent, improving the agent's ability to resolve misspelled or partial entity names.
- Added `aiohttp` and `langchain-openai` as constraint dependencies.

### Changed
- Exploration progress trail in the architect agent is now collapsed and hidden after the task is completed, improving UI clarity.
- Unified exploration progress trail into the streaming bubble, displaying task progress rows alongside regular tool calls.
- Updated system prompt for the architect agent to include plan-progress guidance, validation pitfalls, pagination guidance, and tightened `save_plan` argument rules.
- The Accept/Change confirmation UI for the architect agent is now triggered only when a tool is blocked in the current turn.
- Narrowed base exception handler to provide model capability hints only for specific error types.

### Fixed
- Restored "Done." marker and show "Executing" label during architect task execution.
- Fixed issue where the plan widget would jump inconsistently due to mid-execution `save_plan` calls. `save_plan` is now prohibited during the Creating Phase.
- Fixed ghost empty bubbles appearing after multi-iteration resumed turns in the architect agent.
- Fixed an OR-cascade bug in `_match_mapping` that incorrectly marked multiple behaviors complete when a metric was shared across them.
- Fixed OData filter hint to use `tolower(name) eq 'x'` for consistency.
- Fixed issue where IDs were not captured when no plan existed yet.
- Fixed issue where plan widget was dismissed when plan was not complete.
- Fixed issue where reconciliation was not performed before execution-order guard in `generate_test_set`.
- Fixed issue where event loop errors were occurring due to fire-and-forget cleanup tasks.
- Fixed potential false plan completions caused by name collisions with other entity types.

### Style
- Applied ruff formatting to `agent.py`.
- Applied prettier formatting to architect components.


## [0.7.0] - 2026-04-23

### Added
- Introduced Rhesis Architect, an AI agent for test suite design and execution.
- Implemented adaptive testing embeddings and diversity-aware suggestions.
- Added flexible model selection and execution model support.
- Enhanced telemetry exporter with a retry mechanism and exponential backoff for improved reliability.

### Fixed
- Corrected Rhesis Architect to prevent the inclusion of metric links in its output.
- Resolved issues with Garak probe-coupled detectors, improving overall pipeline reliability.
- Fixed LiteLLM proxy strict JSON schema handling for structured output.
- Addressed an issue with model connection endpoint passthrough.
- Patched vulnerable dependencies identified by `pip-audit`.

## [0.6.12] - 2026-04-09

### Added
- Introduced a lightweight `rhesis-telemetry` package to serve as a foundation for telemetry.
- Added a built-in "echo" use case to the chatbot that returns user input verbatim without invoking an LLM or consuming rate limits.
- Added a POST `/test_runs/{id}/cancel` endpoint to cancel running tests.
- Implemented a "Cancel Test Run(s)" button in the frontend to allow users to cancel queued or in-progress test runs.
- Implemented mid-flight cancellation of tests via an asyncio watchdog, allowing tests to be cancelled while running.
- Added user feedback functionality for suggestion generation in adaptive testing.
- Exposed per-metric evaluation details in the backend.
- Added optional metrics on tree nodes in the SDK.
- Implemented a mop-up pass to retry transient failures after the main batch of tests.

### Changed
- Repurposed the `rhesis` meta-package as a lightweight telemetry foundation.
- Replaced chord fan-out with an async batch execution engine for improved performance.
- Switched the Celery worker from a prefork pool to a threads pool to eliminate fork-related crashes.
- Invokers, the endpoint service, and metrics now support asynchronous operations.
- The default sort order for test retrieval in adaptive testing is now descending, prioritizing the most recent tests.
- Adaptive testing now defaults to overwriting existing outputs when generating evaluations.
- Increased the default per-test timeout from 300s to 1800s (30 minutes).

### Fixed
- Fixed unique ordered model IDs in LiteLLM listings.
- Fixed SIGTRAP/SIGKILL during concurrent Vertex AI tests by passing credentials directly.
- Fixed a stuck "Progress" status on TestRun by catching Celery task failure and task revoked signals.
- Fixed bugs in the batch engine and invoker layer, including misplaced docstrings and thread-safety races.
- Prevented negative duration on failed test runs in the frontend.
- Disabled raw HTML parsing in markdown to prevent React errors.
- Bound telemetry tasks to the Redis Celery app to prevent broker unavailability issues.
- Restored `timeout_error` and `connection_error` to `_TRANSIENT_ERROR_TYPES`.
- Improved telemetry ingestion error logging with stage tracking and tracebacks.
- Restored backward-compatible API and fixed broken tests in invokers.
- Fixed an RPC close bug and eliminated per-invocation object construction for performance improvements.
- Persisted error records for failed tests.
- Fixed lazy loading of metrics, services, models, and synthesizers in the SDK.

### Removed
- Removed the option to overwrite existing outputs in adaptive testing, defaulting to true.


## [0.6.11] - 2026-03-26

### Added
- Added `TokenChunker`, `SentenceChunker`, and `RecursiveChunker` classes, backed by the `chonkie` library, for enhanced text chunking capabilities.
- Added `chonkie` as an explicit SDK dependency.

### Changed
- Replaced the custom chunker implementation with `chonkie`-backed strategies for improved performance and flexibility.
- Replaced instances of the deprecated `SemanticChunker` with `RecursiveChunker` in `synthesizers/base.py` and `examples/config-synthesizer.ipynb`.
- Removed strict input validation from base judge to support conversational trace metrics evaluation.

### Fixed
- Fixed an issue where long-running test executions could block the main WebSocket listener loop, leading to connection drops. Test and metric executions are now non-blocking.
- Fixed Pyright typing errors related to async callback signatures in `WebSocketConnection`.
- **Security**: Pinned the `litellm` dependency to version `<=1.82.3` due to compromised versions after 1.82.3.

### Removed
- Deprecated the custom-written `SemanticChunker` class. Consider using `RecursiveChunker` or the `SemanticChunker` provided by the `chonkie` library.

## [0.6.10] - 2026-03-23

### Added
- Added `TestRuns.stats()` and `TestResults.stats()` collection methods with typed Pydantic response models and optional pandas DataFrame conversion.
- Added NIST-aligned password hardening with zxcvbn strength scoring, context-specific word blocking, and HaveIBeenPwned breach checks. Minimum password length raised to 12 characters.

### Changed
- Made SDK metrics evaluation async-first, enhancing performance and aligning with the async-first architecture of the SDK.
- Refactored MetricEvaluator to use a strategy pattern for backend metric evaluation, improving flexibility and maintainability.
- Exposed `format_conversation()` as a stable public API and improved handling of tool-call-only assistant messages.
- Updated RhesisLLM to utilize a shared aiohttp.ClientSession for concurrent batch requests, enhancing performance through connection pooling.

### Fixed
- Fixed test run stats display by using `metadata.total_test_runs` for empty-state check.
- Fixed backend issue where `status_breakdown` was incorrectly required in the `TestRunTimelineData` schema.
- Fixed backend issue where `result_distribution` was classifying test runs by execution status instead of actual test outcomes.
- Fixed frontend issue where `FRONTEND_ENV` was not exposed to client-side code.
- Fixed backend issue where the package version was falling back to 0.1.0 due to missing `pyproject.toml` in the runtime image.
- Fixed onboarding `StaleDataError` caused by RLS session variable loss after `db.commit()`.
- Fixed test run advanced filters to only show metrics used in the current test run.
- Fixed tests grid random reordering by adding a stable secondary sort.
- Fixed counts including soft-deleted records.
- Fixed MCP auth to use the system default model and fixed credential testing for HTTP providers.
- Fixed Notion integration link to internal integrations page.
- Fixed frontend issue where tasks created from the single-turn test result drawer did not store `test_run_id` in task_metadata.
- Fixed frontend issue avoiding unsafe UUID cast for optional user_id.

### Removed
- Removed `lm-format-enforcer` dependency due to incompatibility with `transformers>=5.0.0`.
- Removed ToxicCommentModel and replaced it with PerspectiveToxicity.


## [0.6.9] - 2026-03-12

### Added
- Added per-turn retrieval context (RAG sources) separate from metadata in conversational metrics.
- Added `tool_calls` as a Rhesis-controlled field to the evaluation pipeline, flowing from endpoint response mapping through Penelope conversation turns, backend evaluation, SDK metric judges, DeepEval adapter, and Jinja2 prompt templates.
- Added batch processing capability to the RhesisLLM class by implementing the `generate_batch` method.
- Added per-turn metadata to conversational metrics, allowing each turn of a Penelope conversation to carry endpoint metadata through the full evaluation pipeline.
- Implemented batch size reduction and retry mechanism to synthesizer.
- Added explicit `a_generate` to sync-only LLM providers.
- Added `close_background_loop` for async_utils cleanup.
- Added logging filter to suppress SSL transport errors in LiteLLM.

### Changed
- Converted LiteLLM provider from sync `completion()` to async `acompletion()`, making `a_generate()` the primary implementation.
- Updated the RhesisLLM class to support asynchronous operations by replacing synchronous HTTP requests with aiohttp.
- Refactored synthesizer batch generation with retry mechanism.
- Made SDK model generation async-first.
- Updated garak to v0.14 with dynamic probe generation and code quality fixes.
- Centralized garak detectors in yaml registry.
- Converted RhesisLLM to async-first model with aiohttp integration.
- Converted VertexAILLM.generate to async a_generate.
- Updated various services to use async methods for testing model connections and generating test configurations.
- Renamed the docs/content/penelope directory to docs/content/conversation-simulation and updated the nav label to "Conversation Simulation".

### Fixed
- Fixed Bad Request Polyphemus Provider.
- Fixed issue where `_build_prompt` was duplicating description.
- Fixed env var clobbering that broke test migrations.
- Fixed Alembic migration parameterized SQL.
- Fixed no-op migration by sourcing garak v0.14 detector metrics directly from the SDK registry.
- Fixed issue where Goal line was not omitted in `_build_prompt` when no dedicated goal exists.
- Fixed hanging bug by updating litellm to 1.82.1.
- Fixed mutable default argument in synthesizer init.
- Fixed DeepEval test by using valid `tool_calls` data.
- Fixed issue where `add_message()` was storing the caller's dict by reference in `MessageHistoryManager`.
- Fixed null type in ProjectsQueryParams.$filter type.
- Fixed 21 Dependabot security vulnerabilities.
- Fixed disambiguation of duplicate project names and metric scope filter in frontend.

### Removed
- Removed unused auth0-lock dependency.


## [0.6.8] - 2026-03-05

### Added
- Added multi-file attachment support for tests, traces, and playground. This includes the ability to upload, download, and delete files associated with tests and test results.
- Added file format filters (to_anthropic, to_openai, to_gemini) for transforming input files into provider-specific content formats.
- Added file upload support to the `/chat` endpoint, allowing users to include files in chatbot conversations.
- Added file attachment support to WebSocket communication, enabling file transfers in chat applications.
- Added file upload button and drag-and-drop support to Playground chat.
- Added file download functionality to FileAttachmentList and MessageBubble components.
- Added file attachment support to multi-turn tests in Penelope.
- Added File entity to the SDK with upload, download, and delete capabilities.
- Added Azure AI Studio and Azure OpenAI providers as new LLM providers.
- Added `connect()` blocking API for connector-only scripts.
- Added JSON and Excel file upload support to the Playground.
- Added metadata and context as collapsible sections in the Test Run detail view.
- Added trace drawer and file sections to the Test Run detail view.
- Added required field validation to the metric creation form.

### Changed
- Renamed `run_connector` to `connect` in the SDK.
- Replaced test type magic strings with constants.
- Moved the file attachment button inside the text input in the Playground chat.
- Enhanced the constructors of OpenAILLM and OpenRouterLLM to accept additional keyword arguments.
- Updated Node.js version to 24 in CI configurations and Dockerfiles.
- Standardized file data field name from `content_base64` to `data`.
- Increased WebSocket max message size from 64KB to 10MB.

### Fixed
- Fixed an issue where `test_set_type_id` was not included when creating test sets from the manual writer.
- Fixed test set association and navigation issues in the manual test writer.
- Fixed focus loss in metric evaluation steps TextFields.
- Fixed lazy-load failures in mixin relationship properties in the backend.
- Fixed an issue where the test_type_id was overwritten on test updates.
- Fixed an issue where the polyphemus_access was null in user settings.
- Fixed an issue where the websocket tests were hanging due to incorrect MAX_MESSAGE_SIZE.
- Fixed an issue where MetricDataFactory was generating invalid metric test data.
- Fixed an issue where MarkdownContent was crashing when rendering JSON objects.
- Resolved TypeScript errors in model providers and test creation.
- Resolved focus loss in metric evaluation steps TextFields.
- Rebased file migration on litellm provider migration.
- Handled optional prompt_id in test components.
- Prevented test_type_id overwrite on update.
- Addressed PR review feedback.
- Added default for user_id in TestRunCreate schema.

### Removed
- Removed the `[DEBUG]` prefix from API error logs.


## [0.6.7] - 2026-03-02

### Added
- Added explicit `min_turns` parameter for early stop control in test configurations.
- Added test association methods (`add_tests()`, `remove_tests()`) to `TestSet` for bulk linking tests to test sets.
- Added `min_turns` and `max_turns` to import/export functionality (CSV, JSON, JSONL) and synthesizer.

### Changed
- Replaced instruction-based regex parsing for minimum turns with an explicit `min_turns` parameter on `execute_test()`.
- Replaced the max turns input on the frontend with a turn configuration range slider, allowing control of both `min_turns` and `max_turns`.
- Standardized naming: `max_iterations` is now `max_turns` throughout the SDK and backend.
- Improved turn budget awareness and deepening strategies for the Penelope agent.
- Enhanced metric update functionality to prevent overwriting with null values.
- Updated metrics page to paginate metrics fetch, ensuring all backend type tabs are displayed.
- Improved client-side pagination for the metrics grid.

### Fixed
- Prevented the goal judge from creating spurious turn count criteria.
- Addressed premature stopping and turn budget confusion in the Penelope agent.
- Stopped leaking turn budget into goal judge instructions.
- Corrected turn counting in conversational metrics to count user-assistant pairs.
- Prevented early stopping before reaching `max_turns`.
- Fixed focus loss and stale save button in the metric editor.
- Handled `None` turn parameters in test configuration.
- Fixed max-turns stop reason detection.
- Ensured conversational metrics receive `conversation_history` during evaluation.
- Fixed metric ID not being set after creation.
- Fixed default metric_scope for ConversationalJudge and GoalAchievementJudge.
- Fixed pagination robustness guards in the frontend.


## [0.6.6] - 2026-02-26

### Added
- Added debug logging to the synthesizer pipeline and LLM providers for diagnosing test generation failures.
- Added retry with exponential backoff to all LLM providers for handling transient errors.
- Added core Polyphemus integration, including service delegation tokens, access control, and a request/grant workflow.
- Added frontend support for Polyphemus model access, including an access request modal and model card UI states.
- Added conversation-based tracing across the SDK, backend, and frontend to link multi-turn conversation interactions.
- Added turn navigation to the sequence view in traces UI.
- Added a refresh button to trace filters.
- Added a full view button to the graph timeline.
- Added per-turn conversation I/O to trace spans for reconstructing multi-turn conversations.
- Added Redis-backed conversation linking cache with in-memory fallback for multi-worker environments.

### Changed
- Improved documentation for AI model configuration, clarifying dependencies between `RHESIS_API_KEY` and default models.
- Updated default generation and evaluation models to `rhesis/rhesis-default`.
- Restructured self-hosting AI configuration documentation.
- Updated dependencies to address security vulnerabilities, including `langchain-core`, `cryptography`, `pillow`, `fastmcp`, `redis`, `langgraph-checkpoint`, `marshmallow`, `virtualenv`, `mammoth`.
- Replaced `python-jose` with `PyJWT` for JWT handling.
- Improved traces UI with clickable responses and filter cleanup.
- Improved conversation detection and time formatting in traces.
- Improved traces UI with resizable width to trace detail drawer.
- Improved traces UI with turn labels on edges and slider marks in graph view.
- Improved traces UI with progressive agent invocation count on timeline.
- Improved traces UI with turn labels on edges in individual turn views.
- Updated edge handle routing in trace graphs for better visualization.
- Updated the traces UI to show the full trace ID in span details and truncate it in the list.

### Fixed
- Fixed Polyphemus configuration and connection test logic.
- Fixed issues with accessing response attributes in logging during tests.
- Fixed handling of LLM error responses in `TestSet.set_properties`.
- Fixed batch loop shortfall and added a zero-progress guard to prevent infinite loops.
- Fixed schema class name leaking into test set name.
- Fixed `ConversationalJudge` missing `id` attribute.
- Fixed security vulnerabilities reported by Dependabot.
- Fixed infinite loop in notification-dependent `useEffect` hooks.
- Fixed trace deduplication in list endpoint.
- Fixed conversation ID resolution in trace detail endpoint.
- Fixed bidirectional edges sharing connection points in trace graphs.
- Fixed missing `test_set_type` requirement on test set creation.
- Fixed potential data leakage by redacting request/response bodies from Polyphemus provider logs.
- Fixed a bug where missing `owner_id`/`user_id` would become the string `'None'` in a migration.
- Fixed the use of `FROM_EMAIL` for access review emails, replacing it with `POLYPHEMUS_ACCESS_REVIEW_EMAIL`.

### Removed
- Removed the duration filter (All/Normal/Slow) from TraceFilters in the UI.
- Removed `python-jose` from worker and polyphemus dependencies.


## [0.6.5] - 2026-02-18

### Added
- Added AI-powered auto-configuration for endpoints, analyzing reference material to generate request/response mappings. Includes LLM-driven analysis, endpoint probing, and prompt engineering.
- Added `Endpoint.auto_configure()` class method for code-first auto-configuration.
- Added Rhesis as the default embedding model provider.
- Added `Test Explorer` feature with adaptive testing support.
- Added drag-and-drop functionality to move tests between topics in the Test Explorer.
- Added `AddTestDialog` component for creating/editing tests in the Test Explorer.
- Added edit and delete actions to tests grid in the Test Explorer.
- Added `TopicDialog` component for creating/renaming topics in the Test Explorer.
- Added `DeleteTopicDialog` with impact summary in the Test Explorer.
- Added topic CRUD actions to tree view in the Test Explorer.
- Added clickable breadcrumb navigation for topics in the Test Explorer.
- Added `AdaptiveTestSetDrawer` for creating and editing test sets.
- Added `TestSet.pull()` with tests and `fetch_tests()` method.
- Added validation method to `TestTree` for topic marker checks.
- Added adaptive testing endpoints and service.
- Added adaptive testing pages and navigation.
- Added create topic endpoint and UI button.
- Added create test endpoint and UI.
- Added update test endpoint and edit dialog.
- Added drag-and-drop tests to topics.
- Added delete test endpoint and confirmation dialog.
- Added update topic endpoint with rename support.
- Added create adaptive test set endpoint and UI.
- Added generate outputs backend.
- Added Generate outputs UI and improve Add/Edit test form.
- Added topic selection and generate outputs button next to table.
- Added endpoint selection for output generation in AdaptiveTestingDetail component.
- Added metric selection functionality in AdaptiveTestingDetail component.

### Changed
- Unified `get_language_model()` and `get_embedding_model()` into a single `get_model()` method with auto-detection.
- Standardized terminology to 'language model' and 'embedding model'.
- Updated OpenAI generator to use new model initialization.
- Updated llm_endpoint prompts to include specific insurance offerings and guidelines for user interactions.
- Updated rhesis_scorer prompts to clarify the context of the insurance chatbot and its compliance rules.
- Updated TestTreeBrowser to utilize new functions for score removal and evaluation status setting, improving code clarity and maintainability.
- Updated TestTreeBrowser to dynamically generate new topic names based on the current topic, improving usability.
- Updated the TestTree class to store all relevant node fields (tree_id, output, label, labeler, model_score) in metadata for complete round-trip support.
- Updated the logic for building node kwargs in the TestTree class to prioritize using the test.id (database ID) when available, falling back to the tree_id from metadata if not.
- Updated the navigation items to include the 'Adaptive Testing' page only in the development environment, enhancing the development experience without affecting production.
- Renamed `create` method to `add_topic` for clarity.
- Renamed `Topic` to `TopicNode` for clarity.
- Migrated from `requests` to `httpx` for async support in `RestEndpointInvoker`.
- Enhanced output generation with concurrent endpoint invocations.

### Fixed
- Fixed redirect after endpoint creation.
- Fixed ambiguous label queries in auto-configure tests.
- Fixed test timeouts in auto-configure tests.
- Fixed UnmappedClassError in tests.
- Fixed auth token substitution to support custom headers.
- Fixed topic formatting and assertions in test cases.
- Fixed get_all_parents returning strings instead of TopicNodes.
- Fixed test tree order in TestSet round-trip.
- Fixed get_all_parents returning strings instead of TopicNodes.
- Fixed frontend test filtering logic to only check for exact matches with the selected topic.
- Fixed frontend to allow creating topic when no topics in adaptive testing.
- Fixed frontend to ensure InputLabel shrinks for topic selection in AdaptiveTestingDetail component.
- Fixed backend to use per-task db sessions in generate_outputs_for_tests.
- Fixed tests to reset worker cache in telemetry enrichment service tests.

### Removed
- Removed get_language_model(), get_embedding_model(), and get_embedder(). Use get_model() instead.
- Removed llm_endpoint function.
- Removed description field from TestTree and TestTreeBrowser.
- Removed obsolete sequence classification tests CSV file.
- Removed global embedder state in adaptive testing.
- Removed unused str property from TestTree.
- Removed profanity filter from LLMGenerator.
- Removed adaptive testing router, schemas, and service.
- Removed profanity dependency from adaptive testing.
- Removed test explorer feature.

### Security
- Added API key detection and redaction for auto-configure to prevent real API keys from being sent to the LLM.
- Added SSRF protection to block cloud metadata services while allowing localhost.

### Breaking Changes
- Removed `get_language_model()`, `get_embedding_model()`, and `get_embedder()`. Use `get_model()` instead which auto-detects model type from name or accepts explicit `model_type` parameter.


## [0.6.4] - 2026-02-12

### Added
- Added split-view playground and test creation from conversations, including endpoints and a drawer with LLM-extracted pre-filled fields for both single-turn and multi-turn tests.
- Added file import for test sets, supporting CSV, JSON, JSONL, and Excel formats with column mapping, auto-mapping with confidence, and user-friendly error handling.
- Added flat convenience fields (goal, instructions, restrictions, scenario) for multi-turn test configuration on the `Test` entity in the SDK.
- Added server-side filtering to the test sets grid, enabling column filters for name, type, creator, and tags.
- Added `rescore()`, `last_run()`, and metric management methods (`get_metrics()`, `add_metric()`, `remove_metric()`) to `TestSet` for enhanced test execution control.
- Added `get_available_embedding_models` and `get_available_llm_models` factory functions, and `get_available_models` and `push` methods on `BaseEmbedder` and `LiteLLMEmbedder` for embedding model support.
- Added user-configurable embedding model support, including a new `DEFAULT_EMBEDDING_MODEL` constant and embedding settings in user preferences.
- Added support for testing embedding model connections in addition to LLM models.
- Added `ExecutionMode` enum (`PARALLEL`, `SEQUENTIAL`) and validation for `execute()` and `rescore()`.

### Changed
- Refactored the multi-turn synthesizer to use a flat schema for batch generation, improving efficiency and consistency.
- Replaced Auth0 with a native authentication system, including email/password, Google OAuth, and GitHub OAuth providers.
- Updated default generation model to `rhesis/default` for out-of-the-box functionality without external API keys.
- Improved error messages for model configuration and worker availability, providing clear, actionable guidance to users.
- Reduced access token lifetime to 15 minutes and introduced opaque refresh tokens with rotation and reuse detection for enhanced security.
- Updated `bulk_create_tests` to return a list of ID strings instead of `models.Test` objects for memory optimization.

### Fixed
- Enforced newline-separated steps in synthesizer instructions for better LLM parsing.
- Restored the copy button on assistant messages in the frontend.
- Fixed an issue where multi-turn imports were incorrectly created as single-turn during file import.
- Fixed session hijacking vulnerabilities in the file import flow by adding user/organization ownership verification.
- Resolved numerous pytest warnings in the SDK test suite.
- Fixed retry kwargs dropping `reference_test_run_id` and `trace_id` in the execution pipeline.
- Fixed an issue where the UI flickered during auto-advance in the file import mapping UI.
- Fixed handling of optional dimension and demographic in `create_prompt` to avoid `NotNullViolation`.
- Fixed an open redirect vulnerability in the native authentication system by implementing exact domain validation.
- Fixed an issue where the verification banner didn't hide immediately after email verification.
- Fixed a bug where the quick start admin user was not marked as email verified.
- Fixed an issue where the Rhesis default model validation was not being performed correctly.
- Fixed a bug where validation warnings were not cleared when models were no longer defaults.
- Resolved Python security vulnerabilities in dependencies.

### Removed
- Removed user-configurable embedding dimensions, as these are now determined automatically by the model provider.
- Removed duplicated `push()` function from `LiteLLMEmbedder`.
- Removed Azure OpenAI and Auth0 secrets from workflows and deployment configurations.


## [0.6.3] - 2026-02-05

### Added
- Added a new interactive endpoint playground accessible under the "Testing" section. This allows real-time WebSocket communication for conversational endpoint testing, including chat message handling, TraceDrawer integration, and session management.
- Added JSON and JSONL import/export functionality for TestSets, enabling users to easily load and save test data.
- Added a "Playground" button to the endpoint detail page, pre-selecting the endpoint in the playground.
- Added markdown rendering to playground chat bubbles for improved readability.
- Added a copy button to playground message bubbles for easy content sharing.
- Added a graph view for trace visualization, providing an alternative to the tree view.
- Added framework-agnostic agent tracing support with new span types and attributes for multi-agent systems.
- Added CompiledGraph patching for LangGraph auto-instrumentation, simplifying callback injection.
- Added lm-format-enforcer as a new provider.

### Changed
- Increased the default SDK function timeout from 30s to 120s, configurable via the `SDK_FUNCTION_TIMEOUT` environment variable.
- Increased SDK connector ping interval/timeout defaults to 60s/30s, configurable via `RHESIS_PING_INTERVAL` and `RHESIS_PING_TIMEOUT` environment variables.
- Standardized `session_id` as the canonical name for conversation tracking, normalizing various field names.
- Enhanced the WebSocket retry mechanism with increased reconnect attempts, a maximum reconnect delay, and a manual reconnect method.
- Improved token extraction from LLM responses with support for various token sources and metadata formats.
- Refactored the LangChain integration for better modularity and maintainability.
- Adjusted the trace detail view split to 70:30, giving more space to the trace visualization.
- Replaced the agent icon with a brain icon for better visual consistency.
- Updated Gemini model example to `gemini-2.0-flash`.

### Fixed
- Fixed an issue where synchronous endpoint functions would block the event loop, causing WebSocket ping timeouts. Now, they run in a thread pool.
- Fixed Redis URL configuration to prioritize `BROKER_URL` for consistency.
- Fixed connector test isolation issues by addressing mock behavior and executor input handling.
- Fixed trace_id propagation from the SDK to the frontend for trace linking in synchronous functions.
- Fixed an issue where only the sessionId was reset when switching endpoints in the playground; now all state is cleared.
- Fixed AttributeError in HuggingFaceLLM `__del__` method.
- Fixed overwriting of passed kwargs.

### Security
- Upgraded `protobuf` to >=3.25.5 to address CVE-2026-0994 (JSON recursion depth bypass).
- Upgraded `python-multipart` to >=0.0.22 to address CVE-2026-24486 (arbitrary file write).


## [0.6.2] - 2026-01-29

### Added

- Added Model entity with provider auto-resolution. Accepts provider name string (e.g., "openai") instead of UUID, auto-resolves via type_lookups API, includes user settings management for default generation/evaluation models, and get_model_instance() for converting to BaseLLM. (#1132)
- Added Project entity with comprehensive integration tests for CRUD operations. (#1127)
- Added batch processing with generate_batch method for LiteLLM-based providers supporting system prompts, schemas, and multiple completions per prompt. (#1149)
- Added embedders framework with BaseEmbedder class, LiteLLMEmbedder, OpenAIEmbedder, GeminiEmbedder, and VertexAIEmbedder for generating single and batch embeddings. (#1149)
- Added Vertex AI support with VertexAIEmbedder and VertexAILLM classes including credential handling and configuration loading. (#1149)
- Added GarakDetectorMetric class for evaluating LLM responses using Garak detectors with threshold-based probability scoring. (#1190)
- Added ObservableMCPAgent with OpenTelemetry tracing for automatic LLM and tool invocation tracing using @observe decorators and semantic spans. (#1102)
- Added PATCH method to Methods enum in APIClient for partial resource updates. (#1165)
- Added context and expected response fields display support for test run detail view. (#1201)

### Changed

- Refactored metrics context validation to SDK. Metrics requiring context now return visible failure results with unified error messages ("<metric> metric requires context to evaluate. No context was provided.") instead of being silently skipped. Removed unused 'error' field from SDK metric results. (#1200)
- Enhanced Endpoint class with request_mapping, request_headers, response_mapping, auth_token, method, endpoint_path, and query_params fields for full programmatic configuration. Added write-only fields support to handle sensitive fields like auth_token in pull-modify-push workflows. (#1189)
- Separated API client from observability client (APIClient vs RhesisClient). RhesisClient is now optional in production, with from_environment() factory that gracefully falls back to DisabledClient when credentials are missing. (#1155)
- Added copy button to documentation code blocks and improved navigation spacing. (#1177)
- Upgraded security-related dependencies to address vulnerabilities. (#1174)
- Standardized context and ground truth requirements across DeepEval and Ragas metrics with consistent requires_context and requires_ground_truth attributes. (#1201)

### Fixed

- Fixed connector disabled variable handling. Changed RHESIS_CONNECTOR_DISABLE to RHESIS_CONNECTOR_DISABLED and updated workflow environment variables. (#1167)
- Fixed SDK entity bugs: TestRun.status now properly extracts status from nested dict, TestSet.test_set_type validator extracts type_value correctly. Added Endpoints collection class for name-based retrieval. (#1129)
- Fixed backend test cleanup transaction errors by combining all database operations into a single transaction. Added proper asyncio.CancelledError handling and RuntimeError prevention during SDK connector initialization. (#1142)
- Updated langchain-core to 1.2.5 and urllib3 to 2.6.3 to address security vulnerabilities. (#1160)
- Updated aiohttp to fix compatibility issues. (#1164)
- Fixed database connection leak with generator-based dependency cleanup in @endpoint decorator, similar to FastAPI's Depends with yield pattern. (#1102)
- Fixed resource leak on bind param initialization failure by ensuring cleanup handlers are populated in-place for partial failure cleanup. (#1102)



## [0.6.1] - 2026-01-15

### Added
- Implemented continuous slow retry mode for connector resilience. This new mode allows the SDK to automatically retry failed connector operations with increasing delays, improving stability and reliability in unstable network environments. (#1123)


## [0.6.0] - 2026-01-15

### Added
- Added `bind` parameter to the endpoint decorator for dependency injection, enabling more flexible endpoint configurations.
- Added name-based entity lookup in the SDK `pull` method, allowing for easier retrieval of entities.
- Added `project_id` field and `ConnectionType` enum to the `Endpoint` class.
- Added OpenTelemetry integration and a basic telemetry system for enhanced observability.
- Added Github MCP Provider for connecting to Github resources.
- Added Chatbot Intent Recognition functionality.

### Changed
- Enhanced SDK tracing with asynchronous support, smart serialization, and improved I/O display for better debugging and performance analysis.
- MCP connection logic has been improved for increased reliability and stability.
- MCP now supports multiple transport protocols.
- Implemented a bucket model for improved data handling.


## [0.5.2] - 2025-12-18

### Added
- Added support for categories and threshold operators for metrics.
- Introduced a new Polyphemus provider with schema support.

### Changed
- Improved generation prompts with research-backed Chain-of-Thought (CoT) and a balanced testing framework.
- Enhanced SDK test configuration and result reporting.
- Improved MCP (Managed Configuration Platform) error handling and usability.

### Fixed
- Fixed metric creation to support both SDK and frontend approaches with proper field handling.
- Hotfix for MCP compatibility issues with `npx` and `bunx`.


## [0.5.1] - 2025-12-01

### Added
- Added support for OpenRouter as a provider.
- Added Rhesis SDK examples.

### Changed
- Enhanced Penelope notebooks with configuration sections.

### Fixed
- Fixed API key issues in Penelope notebooks.


## [0.5.0] - 2025-11-27

### Added
- Added bidirectional SDK connector with intelligent auto-mapping.
- Added comprehensive multi-turn test support.
- Added support for Google Cloud integration (Polyphemus).
- Added functionality to list available models for providers.

### Changed
- Improved synthesizers for enhanced performance and functionality.
- Refactored base entity for improved code structure and maintainability.
- Updated MCP Tool Database functionality.

### Fixed
- Fixed multi-turn test generation response format.
- Fixed MCP Tool arguments.
- Ensured correct `test_type` for single and multi-turn tests.
- Resolved test failures and improved schema design.
- Fixed Ollama provider compatibility.

### Removed
- Removed `synthesizers_v2`.


## [0.4.2] - 2025-11-17

### Added
- Added support for custom HTTP headers in API requests. Users can now configure specific headers for authentication or other purposes.

### Changed
- Improved error handling for network requests. More descriptive error messages are now provided to the user.
- Updated the internal retry mechanism for failed API calls to be more robust.

### Fixed
- Fixed an issue where the SDK would incorrectly parse dates in certain locales.
- Resolved a bug that caused occasional crashes when handling large data responses.


## [0.4.1] - 2025-11-13

### Added
- Added support for Penelope Langchain integration.
- Added LangGraph metrics example.
- Added multi-turn test synthesizer functionality.
- Added scenarios feature for test case generation.
- Added cost heuristic for Polyphemus benchmarking.
- Added schema support for Hugging Face models.
- Added SDK support for metric scope and test set type.
- Added example workflow demonstrating MCPAgent usage.
- Added schemas for search and extraction results within MCPAgent.
- Added `stop_on_error` parameter to MCPAgent.
- Added Endpoint entity with invoke method for easier API interaction.
- Implemented structured output for tool calling via Pydantic schemas.
- Implemented native Rhesis conversational metrics with Goal Achievement Judge.
- Added core conversational metrics infrastructure, including Turn Relevancy and Goal Achievement.
- Added goal-achievement-specific template with excellent defaults for metrics.
- Added ConversationalJudge architecture demo.
- Added comprehensive GoalAchievementJudge test cases.
- Added optional `chatbot_role` support in conversational metrics.

### Changed
- Refactored MCPAgent to accept `Union[str, BaseLLM]` for the `model` parameter.
- Renamed `llm` parameter to `model` in MCPAgent for consistency.
- Refactored MCPAgent architecture for improved modularity and reusability.
- Consolidated agent ReAct loop into BaseMCPAgent.
- ConversationalJudge is now numeric by default.
- Upgraded DeepEval dependency to version 3.7.0.
- Output size now defaults to 2048 tokens.

### Fixed
- Resolved linting issues in various SDK components.
- Improved VertexAI provider reliability and error handling.
- Resolved Vertex AI empty OBJECT properties error in MCPAgent.
- Improved JSON parsing error handling in MCPAgent.
- Fixed Hugging Face model loading behavior.
- Fixed comprehensive code review fixes for multi-turn metrics.

### Removed
- Removed obsolete design documents.
- Removed non-conversational DeepEval metrics.
- Removed provider-specific filtering from MCPAgent executor.
- Removed application-specific schemas from MCPAgent.
- Removed redundant verbose output in MCPAgent.
- Removed old files after MCPAgent restructure.
- Removed sql alchemy dependency.


## [0.4.0] - 2025-10-30

### Added
- Added Vertex AI provider with hybrid authentication support.
- Added Cohere model support.
- Added support for both plain and OpenAI-wrapped JSON schemas in LLM providers.
- Added iteration context support to test generation.
- Added source_id tracking to tests generated from documents.
- Integrated Ragas metrics for evaluating RAG systems, including faithfulness and aspect critic metrics.
- Integrated enhanced DeepEval metrics, including a bias metric.
- Added DeepTeam model support.

### Changed
- Refactored metrics to use a new configuration-based initialization, improving validation and flexibility.
- Updated DeepEval integration to be compatible with v3.6.7 API.
- Improved LLM error logging with full traceback.
- Optimized Vertex AI model and region defaults.
- Enhanced AI-based test generation with improved UI and backend support.
- Simplified schema wrapping logic in RhesisLLM.
- Refactored the metrics module for improved organization and maintainability.
- Updated supported file types for source extraction.

### Fixed
- Fixed Hugging Face imports.
- Fixed `_create_ollama_llm` initialization error.
- Corrected schema type hints in `RhesisLLM` and `VertexAILLM`.
- Corrected type hint in `validate_llm_response`.
- Corrected supported params for `RhesisPromptMetricCategorical`.
- Handled OpenAI-wrapped schemas in LLM providers.
- Fixed handling of missing DeepEval metrics in older versions.
- Fixed line length linting errors.
- Fixed various bugs in metrics and tests.
- Fixed issues with Ragas metrics initialization and usage.
- Fixed issues with DeepEval model initialization.
- Fixed UTF-8 encoding for markitdown text extraction.

### Removed
- Removed optional DeepEval metric imports.
- Removed unused `LLMService` class.
- Removed unnecessary markdown stripping in `LiteLLM`.
- Removed unused `NumericDetailedJudge` from factory.


## [0.3.1] - 2025-10-16

### Added
- Added support for user-defined LLM provider generation and execution.
- Enhanced `DocumentExtractor` with `BytesIO` support for processing documents from memory.
- Added `model` parameter support to the synthesizer factory, allowing specification of the LLM model to use.

### Changed
- Updated `ParaphrasingSynthesizer` to utilize the `model` parameter for LLM selection.
- Modernized SDK documentation with Rhesis AI branding.

### Fixed
- Corrected the class name for DeepEval context relevancy metrics.
- Resolved an issue related to worker-based generation.
- Fixed an issue where the `main` branch might be missing in the Makefile git diff.
- Fixed an error when pulling metrics.
- Removed `schema` from kwargs to resolve an issue.

### Removed
- (None)


## [0.3.0] - 2025-10-02

### Added
- Added `push` functionality to `PromptMetricCategorical` and `PromptMetricNumeric` for submitting metric data.
- Added `pull` functionality to `PromptMetricCategorical` and `PromptMetricNumeric` for retrieving metric data by name or ID.
- Added `from_config` method to `PromptMetric` for easier instantiation from configuration.
- Added `sdk_config_to_backend_config` and `backend_config_to_sdk_config` functions for configuration conversion.
- Added parameter and URL parameter processing in the SDK client.
- Added metrics endpoint to the SDK client.

### Changed
- Refactored metric backend to use Rhesis instead of native.
- Refactored common metric functionality into base classes.
- Improved metric configuration to accept enums.
- Improved configuration handling for metrics.
- Updated `BaseMetric` to accept enums for categorical metrics.

### Fixed
- Resolved linting errors in test_metric.py.
- Fixed default arguments for `prompt_metric_categorical`.
- Fixed metric backend configuration.
- Fixed enum and string validation in metrics.
- Fixed handling of categories in `PromptMetric`.
- Fixed raising errors for incorrect metric types.
- Fixed prompt metric imports.
- Fixed test data leakage in `test_metric.py`.
- Fixed handling of `None` config in prompt synthesizer.


## [0.2.4] - 2025-09-18

### Added
- Added `DocumentSynthesizer` for document text extraction and chunking, enabling the creation of context from documents.
- Added `ContextGenerator` service with semantic chunking for improved context selection.
- Added support for Ollama LLM provider.
- Added document source tracking to `DocumentSynthesizer`.
- Added `strategy` parameter to `DocumentSynthesizer` for sequential vs random context selection.
- Added comprehensive user feedback for test generation plan.

### Changed
- Refactored benchmarking framework to integrate SDK modules and improve model handling.
- Refactored `PromptSynthesizer` to use context instead of documents.
- Refactored `RhesisPromptMetric` for improved performance and maintainability.
- Updated `DocumentSynthesizer` to use `Document` dataclass instead of dictionaries.
- Updated LLM providers to inherit from LiteLLM for GeminiLLM and OpenAILLM.
- Improved model factory for easier model selection and configuration.
- Metrics now accept a model directly, allowing for more flexible model integration.
- Replaced `ContextSynthesizer` with `ContextGenerator` service.
- Enforced hard size limits with semantic-first splitting in `ContextGenerator`.

### Fixed
- Fixed batch size None comparison error.
- Fixed testset generation issues.
- Fixed minor issues in LLM provider implementations.
- Fixed template path for metrics.
- Fixed Python package version conflicts.

### Removed
- Removed `pyarrow` dependency to reduce environment and Docker image sizes.
- Removed the template caching mechanism.
- Removed binary and categorical functionality from prompt metrics.
- Removed the absolute_max_context_tokens limit.
- Removed document support from `PromptSynthesizer`.
- Removed the need for API keys in some configurations.


## [0.2.3] - 2025-09-04

### Added
- Support for JSON schema definitions in LLM service requests, allowing for structured responses.
- Integration with Gemini and OpenAI LLMs via the LLM service.
- API key handling for LLM providers.
- Basic tests for base LLM and model factory.
- Tests for SDK service utilities.

### Changed
- **Breaking Change:** Renamed `rhesis_provider` to `native`.
- **Breaking Change:** Renamed `openai_provider`.
- **Breaking Change:** Renamed `gemini`.
- **Breaking Change:** Renamed `factory`.
- **Breaking Change:** Renamed `rhesisllmservice`.
- Refactored LLM service architecture, including moving `basellm`, `utils`, and `modelfactory` to new locations.
- Renamed the `response_format` argument to `schema` for clarity and consistency.
- Improved code structure and cleanliness in Gemini and OpenAI providers.
- Updated linting process to use `uvx` instead of `uv run`.
- Refactored prompt synthesizers to use helper functions for code reuse and improved maintainability.
- Renamed 'document context' to the more generic 'context' in relevant components.

### Fixed
- Fixed a bug in the Rhesis (now Native) LLM service.
- Fixed issues with the Rhesis provider.

### Removed
- Removed `pip` from SDK dependencies.


## [0.2.2] - 2025-08-22

### Added
- Support for extracting content from `.docx`, `.pptx`, and `.xlsx` file formats.

### Changed
- Migrated document extraction from `docling` to `markitdown` for improved performance and format support.
- Improved code style and consistency across the SDK.
- Enhanced linting and formatting processes using `ruff` via Makefile improvements and a pre-commit hook at the root level.

### Removed
- Support for extracting content from `.url` and `.youtube` file extensions.


## [0.2.1] - 2025-08-08

### Added
- Added `get_field_names_from_schema` method to the `BaseEntity` class. This method retrieves field names from the OpenAPI schema, enabling dynamic access to entity properties.

### Changed
- Updated the default base URL for the API endpoint.

### Fixed
- Fixed an issue with the default base URL for API endpoint.

### Documentation
- Improved the readability and logical flow of the contributing guide.
- Enhanced the styling of the contributing guide for better user experience.


## [0.2.0] - 2025-07-25

### Added
- Added `documents` parameter to `PromptSynthesizer` for enhanced document handling.
- Added `DocumentExtractor` class with support for `.txt` files.
- Added synthesizer factory to SDK for easier synthesizer creation.
- Added custom behavior informed by prompt to `PromptSynthesizer`.

### Changed
- Adjusted `PromptSynthesizer` to allow custom behaviors.

### Fixed
- Corrected typos and formatting errors in documentation and code.

### Removed
- Removed tag creation from the release script.

### Documentation
- Updated `CONTRIBUTING.md` to include MacOS setup instructions.
- Updated general documentation.

- Ongoing development within the main repo structure
- Integration with other main repo components

## [0.1.9] - 2025-05-15

### Added
- Added rhesis namespace - now accessible via `rhesis.sdk`

### Changed
- Migrated to uv for package management, a more modern approach

## [0.1.8] - 2025-04-30 (Included in repository-wide v0.1.0 release)

### Added
- Support for custom test templates
- New paraphrasing capabilities
- Additional LLM service integrations
- Better documentation structure within Sphinx

### Changed
- Versioning in documentation is linked to source files in the code base

### Fixed
- Issue with token handling in the API client
- Performance improvements in test generation
- Documentation build issues that were generating warnings in Sphinx

## [0.1.7] - 2025-04-17

### Added
- Added test set upload functionality

### Changed
- Improved synthesizers and LLM generation functionality

### Fixed
- Fixed method naming issues

## [0.1.6] - 2025-04-14

### Added
- Added run method to LLM Service for improved convenience
- Added new Prompt and Test entity classes
- Added automatic test set description generation
- Added set_attributes() method to TestSet class
- Added support for custom system prompts in synthesizers

### Changed
- Changed TestSet to work with tests instead of prompts
- Changed synthesizers to use new test-focused entity model
- Changed prompt templates to match new test entity format

### Removed
- Removed direct prompt handling from TestSet class
- Removed old prompt-based test set generation

### Fixed
- Fixed synthesizer response parsing to handle new test structure
- Fixed test set property extraction to work with nested test objects

## [0.1.5] - 2025-02-21

### Added
- Added ParaphrasingSynthesizer for generating paraphrases of test cases

## [0.1.4] - 2025-02-20

### Added
- Added CLI scaffolding for rhesis

## [0.1.3] - 2025-02-19

### Added
- Added new test set capabilities
- Added PromptSynthesizer for generating test sets from prompts
- Added example usage for PromptSynthesizer

## [0.1.2] - 2025-02-18

### Added
- Added new topic entity
- Added base entity for CRUD testing
- Added topic tests

## [0.1.1] - 2025-02-17

### Added
- Added support for Parquet files
- Added more entities and functionality

## [0.1.0] - 2025-01-26

### Added
- Initial release of the SDK
- Core functionality for test set access
- Basic documentation and examples
- Basic unit tests and integration tests


[Unreleased]: https://github.com/rhesis-ai/rhesis/compare/sdk-v0.1.9...HEAD
[0.1.9]: https://github.com/rhesis-ai/rhesis/releases/tag/sdk-v0.1.9
[0.1.8]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.8
[0.1.7]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.7
[0.1.6]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.6
[0.1.5]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.5
[0.1.4]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.4
[0.1.3]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.3
[0.1.2]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.2
[0.1.1]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.1
[0.1.0]: https://github.com/rhesis-ai/rhesis-sdk/releases/tag/v0.1.0
