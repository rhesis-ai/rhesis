# Backend Changelog

All notable changes to the backend will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Insights by how a test runs**: `test_result`, `metric` and `test` group and filter by `facet` (`scripted` or `simulated`) and `sent_turns` (the written turns the test sends), read from the test as it ran.
- **Where a re-score came from**: run reads (`GET /test_runs/{id}` and the list) carry `rescore_source` (`{id, name}`) when the run re-scored another run.
- **A framework metric's project default**: `PUT /metrics/{id}` on a DeepEval, Garak or Ragas metric accepts `project_default` as well as its target.
- **Re-scoring production traces**: `POST /telemetry/rescore` starts a re-score run (see "One re-score") over stored production traces, judged with the project's trace metrics, each on its saved target. The caller needs `telemetry:update` in the project the body names. It takes `trace_ids` (at most 500) or `since`, `until`, `environment` and `filter` (newest first, `limit` up to 500), or `test_run_id`, and `metric_ids` (default every project trace metric). `dry_run` returns `traces`, `matched` (before the limit), `turns`, `conversations` and `metrics` only, and counts against neither the job cap nor the rate limit; otherwise the response adds `test_run_id`, `job_id` and `task_id`. The MCP server's `rescore` tool, which needs confirmation, calls it.
- **Every test is a conversation.** A test of one turn is judged, exported and annotated as a conversation of one turn: judges read the goal, if any, then each turn with its expected response. Conversation metrics run on every endpoint and on a lone production trace, metrics that compare with a reference answer can target the conversation, and every test trace carries a conversation id.
- **Run chosen tests of a set**: `POST /test_sets/{id}/execute/{endpoint_id}` takes `test_ids` and runs only those tests of the set. An id that isn't in the set is refused with 400, and only the chosen tests count toward the test execution quota.
- **Endpoints that take history**: an endpoint's `capabilities` carry `takes_history`, whether its request mapping sends `{{ messages }}`, so given turns can run on it.

### Changed

- Test generation no longer takes categories. A generation config that sends `categories` or `category` is refused with a 422 that points at `topics`, since a category is just a topic path's first level. Test config suggestions return requirements and topics only, and a test set's `attributes.metadata` no longer lists `categories`.
- A test sent with `priority` or `status_id` is refused with a 422 that points at tags, where the field used to be dropped without a word. The `Test`, `New` and `Review` test statuses leave the seed data, and a migration deletes every status of the test entity type that nothing points at.
- **Breaking: tuning cases are conversations.** `/metrics/{id}/tuning/cases` takes and returns `turns` (each `input` and `reply`, at least one) and `goal` in place of `input` and `output`; `reference_answer` stays. A tuning run judges a case as a test run judges a test: a metric on the conversation or the run reads every turn and the goal, any other metric the last turn. `POST /annotations/{id}/tuning-case` copies a conversation through the annotated turn, or every turn and the tested goal for a conversation metric. `GET /metrics/{id}/tuning/run` reports `judges_conversation`, whether the metric reads every turn and the goal. A migration moves each case's payload into its turns.
- **One stored test output.** Every `test_result.test_output` is the SDK's `TestOutput`: the turns that ran, why the run stopped, and the error that made it an Error. `POST` and `PUT /test_results` answer 422 for any other shape. A first simulated turn whose call fails is now an Error instead of being scored. See [test results](https://docs.rhesis.ai/docs/results#errors). A migration rewrites every stored output. Back up the database first. The downgrade does not restore old outputs.
- **One execution engine**: every test run is a list of plays (each test once per repeat) run on one async loop. Sequential mode is a concurrency limit of 1 on that loop, so it now also gets the per-test time limit, recovery passes for transient failures and the throttled activity log ("Test N/M succeeded"), and it wins over `BATCH_CONCURRENCY`. A revoke seen during the run marks it Cancelled in either mode, and the run is still collected: its finished tests get their counts, pass rate, Rhesis-side cost and schedule outcome, and its status stays Cancelled. The run's summary line reads "Run complete:" and `attributes.execution_mode` records the mode the run used.
- **A metric with no target judges its default target**: the one its page shows. A metric that reads the input and output judges every turn the endpoint answered, each on its own, combined into one verdict like a stored `turn` target, instead of a conversation's goal and transcript. Given turns are left out. A conversational metric still judges the conversation once, and one that reads only the trace the run. SDK metrics follow the same rule by the parameters their function declares; one from an SDK that records none judges each turn. This applies to test runs, in-place execution, re-scores and trace evaluation. A conversation now costs one judge call per sent turn for such a metric, and the `judge_calls` preflight estimate counts it that way. One-turn verdicts don't change. A test that doesn't simulate builds an evaluation model only when one of its metrics needs a judge; stored run plans that still carry `has_conversation` read as before.
- **Fewer database round trips per test**: a test's spans are stored in one write whatever its number of turns, and a new result is written without reading its trace back, so a three-turn test costs what a one-turn test does (13 statements and 2 commits, down from 37 and 7). A run reads its tests' requirement metrics and planned metrics once, sends only each test's status to the results collection, and keeps Rhesis-side model usage in memory until the collection is queued. A re-score reads its source run once instead of once per result.
- **File import reads the SDK's records**: rows go through the SDK's record reader, the one `TestSet.from_csv()` and `from_json()` use, so a test set's CSV download imports back with its turns, simulation, expectations and metrics. The mapping targets are `topic`, `category` (the topic's first level), `requirement`, `input` (was `prompt_content`, still an alias), `expected_response`, `turns` (JSON), `goal`, `restrictions`, `expected_tool_calls`, `simulate`, `instructions`, `scenario`, `min_turns`, `max_turns`, `metrics`, `language_code` and `metadata`, and a JSON record's `simulation`, `expect` and `test_parameters` are read as they are. Only `topic` (or `category`) is required. A row simulates when `simulate` is true, when it sets `instructions`, `scenario`, `min_turns` or `max_turns`, or when it has a goal and no input or turns; a goal next to an input or turns no longer makes a simulation. A row needs an input, turns or a goal, a row with both an input and turns is an error instead of a warning, and a single number in `max_turns` sets only the maximum. The preview gives the first problem with a row, and warns about columns that aren't test fields and about turns whose files were dropped (they belong to the exported test). Imported tests have `origin` `import`. `GET /test_sets/{id}/download` adds `language_code`, `metadata` and `test_parameters`.
- **Given turns and turn metrics**: a metric on each turn leaves out given turns, in evaluation, in `GET /telemetry/spans?target=` and in the judge call estimate.
- **A drafted test keeps the turns before it**: `POST /tests/extract-from-conversation` with `facet` `scripted` makes each user message a turn: the earlier ones given history with the replies that followed them, the last sent and expecting its reply. It kept only the first exchange.
- **Breaking: prompt templates are gone.** The `/prompt_templates` routes and their `prompt_template:*` capabilities are removed, and a migration drops the `prompt_template` table with the comments, tasks and tags on its rows. Nothing else read them.
- **Breaking: the old test shape is gone.** A test write (create, update, bulk, a test set's tests, in-place execute) that sends `prompt`, `prompt_id`, `test_type`, `test_type_id`, `test_configuration` or `category` gets a 422 naming what replaced each field; they are no longer translated. Test responses drop `prompt_id`, `prompt`, `test_type_id`, `test_type`, `test_configuration` and the `category` read field, results drop `prompt_id` and their test's `prompt`, in-place execute drops `prompt_id` and `test_configuration`, and `GET /tests/facets` drops `test_types`. `POST /tests/extract-from-conversation` takes `facet` (`scripted` or `simulated`) instead of `test_type` and returns `turns`, `simulation` and `expect`. The `/prompts` and `/categories` routes and the `test_type_ids` and `prompt_ids` insights filters are removed. `GET /test_sets/{id}/download` writes the SDK's CSV columns, and the run export's `prompt_content` column is `input`. A migration drops `test.prompt_id`, `test.test_type_id`, `test.test_configuration`, `test_result.prompt_id`, `prompt_template.category_id`, the `prompt`, `prompt_test_set` and `category` tables, the `TestType` and `TestSetType` lookup rows and the comments and tags on prompts and categories. A metric tuning case keeps its payload in its `test_parameters`. Test set writes refuse `test_set_type` the same way, and a test run's `attributes` no longer repeat the parameter keys of its `run_config`. File import still reads the conversation fields nested in an old `test_configuration` column.
- **Breaking: Explorer works on whole tests.** Explorer no longer calls the endpoint, judges replies or stores results. Its tests run in ordinary test runs (`test_ids` on the execute route), and a person's verdict is an annotation on the result. `POST /explorer/{id}/generate_outputs`, `/evaluate`, `/generate_suggestions`, `/generate_suggestion_outputs` and `/evaluate_suggestions` are removed. A tree node is `{id, topic, is_topic_marker, spec, result}`, where `spec` is the whole test and `result` its latest test result. `POST /explorer/{id}/tests` takes `topic` and the test's `turns`, `simulation`, `expect` and `metrics`, and `PUT /explorer/{id}/tests/{test_id}` takes only `topic`. Edit the test itself with `PUT /tests/{id}`. Import and export copy whole tests without results, and count the files left on turns in `skipped_files`. `POST /explorer/{id}/suggestion_pipeline` requires `endpoint_id`, writes whole tests with the shared generator and tries each once, judged by the session's metrics. Each try counts as a test execution, and a request for more suggestions than the quota has left is refused with 402. Its events are `suggestion`, `play`, `suggestions_done`, `summary`, `error` and `done`. A migration clears the results Explorer stored in its tests' `test_metadata`. Metric improvement no longer counts people's labels on Explorer tests, and `explorer_rejections_used` and `explorer_rejections_found` are gone from its response. A test annotation's exchange is the test's first sent turn, with no reply.
- **Given-history tests have a reference.** In platform runs, ground-truth metrics and Tool Call Trajectory find the expected response and tool calls of a test with given history, read from the turns it sends.
- **Tests are turns, a simulation, expectations and metrics.** `test` gains `turns`, `simulate`, `goal`, `restrictions`, `instructions`, `scenario`, `min_turns`, `max_turns`, `expect` (whole-conversation tool calls and the evaluation contract), `metrics` (the test's own metric configs) and `language_code`. Test create, update and bulk, and `/test_sets/bulk`, take `turns`, `simulation`, `expect` and `metrics` and check them with the SDK's `TestSpec`; a broken shape is a 422 naming the field. A test metric can't share a project metric's name. Test sets have no type and hold scripted and simulated tests together, and `GET /tests/facets` returns a set's `facets` (`scripted`, `simulated`). A migration turns each single-turn test into one turn (with its files and expected tool calls), each multi-turn test into a simulation, and each metric tuning case into one given turn.
- **One runner, with turn stamps and given turns.** Batch, sequential and in-place execution run every test through one runner. Each turn's root span carries `rhesis.turn.index` and `rhesis.turn.source` (`script`, `given` or `simulated`), and connector apps get both through the request context. Penelope continues after the written turns, in the endpoint's session. A given turn is written into the trace and not sent; it runs only on endpoints whose request mapping has `{{ messages }}`, and preflight warns otherwise. Given-turn spans are left out of trace stats and insights latency. A run needs the execution model only when a test simulates. A test whose spec breaks a rule, such as a simulation without a goal, ends in an Error result naming the rule ("expect.goal: a simulation needs a goal") instead of being skipped.
- **Generation asks for a facet.** `POST /services/generate/tests`, the generation pipeline, `POST /owasp/generate` and the MCP generate tools take `facet` (`scripted`, `simulated` or `both`) and refuse `test_type` and `content` with a 422 naming the replacement. Scripted generation writes one or more turns, each with an optional expected response. `/generate/multiturn-tests` is gone. Generating for a requirement adds its linked sources to any passed in, and generation no longer invents a requirement when none is asked for. File import takes one column set.
- **Topics are levels; category, priority and status are gone.** `topic.levels` holds a test's topic path (`["Harmful", "Jailbreak"]`) and `topic.name` its display form, `Harmful › Jailbreak`. A migration folds each test's category into its topic path as the first level, then drops `test.category_id`, `priority`, `status_id` and `source_id`. Typed paths split on `›` or ` > `, never `/`. Insights' `category` is the path's first level, the `categories` filter (names) replaces `category_ids`, and the test `priority` dimension and test `status_ids` filter are gone, so a request using them gets a 400 naming the available ones. `test.origin` (`document`, `trace`, `probe`, `import`) records where a test came from: garak, OWASP, file import and document generation set it.
- **Run again.** `POST /test_runs/{id}/run-again` and `POST /test_runs/batches/{batch_id}/run-again` start a new run (or batch) with the old run's settings. `failures_only` keeps the tests that failed or errored and are still in the set, and `parameter_versions` is `run` or `current`. A run whose test set or endpoint was deleted, or that has nothing left to run, gets a 422 with the reason. The MCP server adds `run_test_run_again` and `run_test_run_batch_again`. A batch of a set tag runs the sets carrying that tag now; this replaces `POST /test_runs/batches/{batch_id}/rerun`.
- **A run holds its settings.** `test_run` has `endpoint_id`, `test_set_id`, `schedule_id` and `run_config`, which the worker reads; `run_config` also holds the experiment parameters the run resolved. Schedules live in `test_run_schedule` with their own `test_run_schedule:*` permissions. `test_configuration`, `test_configuration_id` on runs and results, `/test_configurations` and the span attribute `rhesis.test.configuration_id` are gone. Migrations copy each run's and schedule's settings, and move the parameters.
- **Old SDK connectors are refused.** A connector below rhesis-sdk 0.25.0 (`MIN_TURN_STAMP_SDK_VERSION`), or without a version, is closed at registration with 1008 and the version to install. The `connected` message carries `min_sdk_version`, and an SDK endpoint carries `sdk_update_to` while its app is older.
- **Breaking:** `POST /services/generate/tests` and the generation stream return each test as `turns`, `simulation` and `expect` (with `requirement`, `topic`, `language_code`, `metadata`) instead of `prompt`, `test_configuration` and `test_type`.
- **One re-score: a new run over stored traces.** `run_config.rescore` holds `source_run_id` (a test run) or `window` (`environment`, `from`, `to`, `filter`, `trace_ids`, `limit`; production traces only, `to` fixed when it starts), never both (`app/services/rescore.py`); the picks and judge sit in the run's own `metrics` and `evaluation_model_id`. `jobs/execution/rescore.py` judges a source run's results (newest per test) through `a_evaluate_test` on each result's `test_spec`, with the live test's requirement, metadata and prompt, and stores a result per test pointing at the same trace; a window runs the production turn and conversation evaluations with `rescore_run_id`, writing rows of the run and leaving live rows and the span's verdict alone. Both carry the newest reviewer override of the same metric (and subject) onto the new row, with `override.carried_from`; `MetricResultRead.override_disagrees` flags a carried verdict the new judge didn't reach. Saving an entry without its override (an annotation removed) drops the copies carried from that row, and from those copies (`drop_carried_overrides`), and recalculates their results' verdicts. A window re-score takes `evaluation_model_id`, passed to the production evaluation tasks and `build_evaluator`. Test re-scores use `RESCORED_UNSTAMPED_REASON` for a turn metric left not judged. A test re-score holds an unstamped conversation to the not-judged rule, without naming an SDK version. `results_for_trace` picks the newest row per metric by `created_at`, an overridden row first; a production re-score's rows group by run. A re-score result's `trace_id` comes from its rows. Run again on a re-score starts the same re-score. Removed: `reference_test_run_id` and `is_rescore` (refused on execute, batches and schedules), `TestResultOutput`, `TraceOutput`, the batch and sequential replay, the `telemetry.rescore.rescore_traces` job and `JobType`, the `force` flag of the production evaluation tasks, `MetricMatch` and the stale-result removal. `POST /test_runs/{id}/rescore` returns `RescoreOut`; `POST /telemetry/rescore` takes `test_run_id`, `filter`, `metrics` and `evaluation_model_id`, plans through `plan_trace_rescore` and returns `test_run_id`. A production re-score still takes any metric available in the project, warns about those a stored trace can't feed, and keeps `rescored`, `failed` and `metric_counts` in its job's `job_metadata` while it runs; a dry run names one still running in `running_job_id`. The MCP `rescore_traces` tool is replaced by `rescore`.
- **A test is judged by every scope's metrics.** `app/services/metric_scope.py` resolves the union of the project's default metrics, the test set's, the requirement's and the test's own (`test.metrics`), once each by id. Metrics in `run_config.metrics` replace the first three, and the test's own still run. `metric.project_default` marks a default. One with a `project_id` runs on that project's tests, one without on every project's. The API and the MCP metric tools read and set it.
- **The metric plan groups metrics by scope.** Each group and metric carries a `scope`, groups list only the metrics that judge some test, and `source` is `scopes`, `run` or `none`.
- **Preflight checks the union.** The metric coverage check warns about tests no metric of any scope can score, and the new `judge_calls` check estimates the run's judge calls by scope.
- **Goal Achievement is a seeded default metric.** A migration adds `metric.project_default` and seeds "Goal Achievement" (`GoalAchievementJudge`, conversation target, threshold 0.5) as an org-wide default in every organization. An existing org-wide row of that name and class becomes the default instead. It applies only to tests with a goal (`TEST_NEEDS`). Penelope's goal verdict is no longer merged into results, and new plans carry no built-in goal row. Live runs pass the judge the contract they resolved, re-scores the stored one, both with the test's instructions.
- **One evaluation step on the trace.** `jobs/execution/evaluation.py` `a_evaluate_test` judges every test (batch, sequential, in place) on its trace, read once, with the test's expectations by place; production scoring calls `evaluate_trace` with no test. The single/multi-turn split (`evaluate_single_turn_metrics`, `evaluate_multi_turn_metrics` and the batch copies) is gone, as is `with_conversation_values`: `with_conversation_summary` puts each summary entry's full texts on the root stamped `turn - 1`. `fits()` and the plan's misfit `left_out` are gone, so a conversation metric judges one-turn tests.
- **Not judged on unstamped turns.** On a test run's conversation without `rhesis.turn.index` stamps, a metric that targets turns or reads a turn's expectations gets a not-applicable result marked `not_judged`, naming the endpoint's `sdk_connection.sdk_version` and `MIN_TURN_STAMP_SDK_VERSION` (`app/constants.py`). Saving the result adds it to the run's `left_out_metrics` and its plan's `left_out`.
- **One store for verdicts**: `metric_result` rows are the only store of metric results. `test_result.test_metrics` and `trace.trace_metrics` are gone; responses still carry both in the same shape, built from the rows. A row keeps the rest of its result in `details` and who overrode it in `override`, and its reason in full. One unique key, by metric id (else name), run, trace, subject span, unit and test result, replaces the two per-source keys, and `metric_id` loses its foreign key so a test's own metrics can be stored. Row writes happen in the result's transaction and raise on failure, so the hourly `reconcile_metric_results` job is gone. Each result stores `test_spec`, the test as it ran. A run's metric plan lists the metrics per test in `applies`, matched to results by metric id, instead of `cell_keys`; results keep their metric's own name, without `_1` suffixes. A migration moves what only the JSON held onto the rows, backfills `test_spec`, and drops both columns.
- **Metrics as agents write them**: `evaluation_steps` on a metric create or update may be a list, stored as numbered lines.
- **Requirement test counts are a total**: `test_counts` on requirement reads carries only `total`; `single_turn` and `multi_turn` are removed.
- **Tool calls per turn, always**: `per_turn` in `GET /telemetry/traces/{trace_id}/tool_calls` lists each turn's calls for every trace. It was null outside a conversation.
- **Strict scope mode**: with `RHESIS_SCOPE_STRICT_MODE=1` in local or development, a query on tenant data with no organization set raises an error instead of returning no rows. The backend tests run with it on.
- **General messages for database errors**: test set associations and generation, bulk restore, recycle bin counts, onboarding and explorer runs answer a database error with a general message and log the details. Quota, provider and endpoint errors keep their own text. The `/import/{import_id}` routes take a UUID and answer 422 for anything else.
- **Passwords hashed with Argon2id**: new passwords use Argon2id (19 MiB, 2 iterations, 1 lane) instead of bcrypt. Stored bcrypt hashes still verify and are replaced at the next password login.

### Fixed

- **Ground truth and judge calls count sent turns**: the `metric_compatibility` preflight check counts the sent turns of the set's scripted tests that have no expected response ("2 of 3 sent turn(s)"), where it read only tests of one sent turn and skipped scripted conversations and given history. The `judge_calls` estimate counts a simulated test's sent written turns plus its turn limit, where it counted the turn limit alone. Penelope's goal checks still count the turn limit.
- **Editing a record keeps its creator**: updating a task, test run or other record, or creating a Jira issue from a task, no longer makes the person who did it its creator.
- **Cancelled and failed test runs are recorded in full**: cancelling a queued test run from the Jobs page also cancels the run, as does cancelling one partway through or between retries. A failed run keeps its error text, and a failed or cancelled run its end time.
- **Tuning cases need one permission**: adding, editing and deleting a metric's tuning case, including from an annotation, take `metric:update`, like the rest of tuning. A role or API key with only `metric:create` or `metric:delete` can no longer add or delete cases.
- **Jira issue saved on tasks made from a comment**: creating a Jira issue from such a task now saves the link on the task, so the task shows the issue instead of offering to create it again.
- **Audit log lists only real changes**: an update of several records at once listed their name and project as changed when only other fields were. It now lists the fields that were set, and records nothing when only an ignored field was.
- **Errored Metrics Counted as Failed**: a metric result that carries an error, such as a timeout or a rate-limited judge behind an SDK metric, was counted in Insights as a failed evaluation with a score of 0.0. It now has no verdict and no score there, in report metric tables and in a run's summary, so pass rates and averages cover only what was judged. The verdict matrix shows it as an error, and a trace shows it as inconclusive with its reason. A reviewer's Fail on it is now kept as an override, as a Pass was. Rows stored before this are left as they are.
- **Errored Metrics In A Re-score**: re-scoring traces counted a metric that errored or timed out as failed. It now counts in neither `passed` nor `failed`, and a trace's verdict for a metric comes from the turns it could judge. The job's `metric_counts` also give the traces a metric errored on as `error` and those it had nothing to judge on as `not_applicable`.
- **Late spans linked for every test**: when spans of several tests arrive together after their results are saved, each test's spans are linked to its own result. Only the first test's were.

## [0.24.0] - 2026-12-18

### Changed

- **Faster telemetry reads**: queries on traces no longer carry the tenant filter's `project_id IS NULL` arm, which the column can't hold and which skewed Postgres' estimates. Scoped sessions run with `jit` off. `GET /telemetry/attributes` and the save-time key check sample 500 spans per kind and keep each catalogue for five minutes. The traces list's endpoint, search and agent filters narrow its per-trace dedup and read their matching traces once. The endpoint and agent lookups compare `attributes ->> key` as text, served by new expression indexes (`ix_trace_endpoint_id`, `ix_trace_agent_name`), because under row-level security Postgres can't use the GIN index for `@>`. `GET /telemetry/providers` reads the enrichment breakdown from root spans only, and a new partial index (`ix_trace_project_root_time`) serves the target preview's newest traces. A user runs at most two target previews at once; a third waits up to 5 s, then gets 429. An endpoint's traces count a root span whose parent wasn't sent, as the project preview does.
- **Generated metrics and their endpoint**: `POST /metrics/generate` with `endpoint_id` picks the target from what the endpoint reports. When the step the description needs is one the endpoint can't report, it creates no metric and answers 422 with what to map, instead of saving a metric on the default target. A metric saved on the default target, because no target was proposed or the proposed one doesn't fit, says so in `warnings`. The MCP `generate_metric`, `get_endpoint` and the Architect read the report before creating or reusing a metric.
- **Target preview per endpoint**: `POST /metrics/targets/preview` and the MCP `preview_target` take `endpoint_id` to read only that endpoint's latest traces. Samples carry `kind` and `reported`.

- **BREAKING: Connector Status**: `GET /connector/status/{project_id}` reports every environment, or only the one `environment` names, and reads every backend replica. The response is `{"project_id", "connected", "environments": [{"environment", "connected", "functions": [names]}]}`. Before, it reported only `development` unless asked, and only connections to the replica that answered.
- **BREAKING: Targets Replace Metric Scope**: `metric_scope` is removed from the `metric` table, the API, the MCP metric tools and the seed data, with no alias. A metric's target (`config.target`) now decides which tests it runs on: one judging the conversation never runs on single-turn tests, and every other target runs on both, so a metric judging each turn now judges every turn of a multi-turn test and fails when a turn fails. Metrics that compare with a reference answer are left out of multi-turn tests and production conversations, which have none. A migration gives every stored metric a target: `conversation` for conversational classes and metrics scoped to Multi-Turn alone, `run` for metrics scoped to both (which keeps what they did, including the OWASP metrics), Tool Call Trajectory and SDK metrics reading only the trace, and `turn` for the rest. A metric created without a target is stored with its default, which the response returns. `GET /metrics/?target=turn,conversation` replaces the `metric_scope` filter, `GET /metrics/targets` lists the choices, and each metric carries `supported_targets`. A framework metric (DeepEval, Garak, Ragas) stays read-only except its target: `PUT /metrics/{id}` accepts `config` holding a new target and nothing else, so answer relevancy can judge each retrieval. The requirement list's metric references carry `config` instead of `metric_scope`. A request that still sends `metric_scope` gets a 422 saying what replaced it, so SDK releases from before this one can't create or update metrics. Execution-time metric overrides and preflight metric references no longer take `scope`.
- **BREAKING: Target Choices Response**: `GET /metrics/targets` returns an object, `{"targets": [...], "operators": [...], "special_fields": [...], "readers": [...], "event_prefix": ...}`, instead of a list of targets. `operators` lists the operators a condition takes, with whether each takes a value and of which type. `special_fields` lists `kind`, `name`, `span_name`, `duration_ms` and `status` with their labels. `readers` lists what `read` can name besides an attribute key, and `event_prefix` is the prefix that names an event (`event:`). A core install gets empty lists and a `null` `event_prefix`.
- **BREAKING: Portable Patterns**: `matches`, in rule settings and in target conditions, accepts only regular expressions that mean the same in Python and Postgres. A pattern using `\d`, `\w`, `\s`, `\b`, `\A`, `\Z`, named groups, lookbehind, inline flags, possessive quantifiers or a nested repeat such as `(a+)+`, among others, gets a 422 naming the construct and its portable form. An existing rule with such a pattern still runs, and is refused on its next save until the pattern is rewritten.
- **Agent Path On Spans**: a migration adds `trace.agent_path`, the names of the agents above each span, and `trace.is_root`, so a target's `within`, turns and runs match in SQL. It backfills both for every project in batches of traces, and needs no manual step. Ingest and span moves keep them up to date. Spans stored by a pod still on the previous release during the upgrade may miss `within` and root filters until they are ingested again.
- **BREAKING: Target Conditions Are A List**: a target's `where` is a list of conditions. Attribute values by key are refused.
- **Every Evaluation Reads The Stored Trace**: multi-turn tests and re-scores judge the conversation's stored spans, so judges see the endpoint's own retrievals, tool calls and turn timing. A multi-turn output keeps its conversation's `trace_id`. A conversation with no stored spans (tracing off, results stored before this release) is built from its summary and has no timing, instead of invented timestamps. Explorer evaluations read the trace their endpoint call left.
- **Each Unit Is Judged As A Trace**: a per-span or per-turn metric, local or through the SDK connector, receives the unit's own trace (the span and everything under it) instead of the whole test's trace. Targets take `where`, attributes a unit's root span must have, on turns and per-span targets.
- **REST Responses Map Onto The Trace**: REST and WebSocket invocation spans have the kind `endpoint.invoke` and record the request size. Each mapped `metadata` key is its own attribute (`rhesis.reported.metadata.<key>`), cut on its own when long, and any other mapped field becomes `rhesis.reported.<name>`. A new `usage` response mapping field adds a reported model call with the token counts. Reported spans claim no timing.
- **Production Trace Metrics By Target**: a project's trace metrics are each judged once, when their target can be. Turn and per-span targets are judged as each turn arrives. In a conversation, `run` waits for the conversation to go quiet, like `conversation`, and judges the whole trace once instead of each turn's spans.
- **Rules**: a `rule` metric type for metrics with no model and no user code. `FieldRule` compares a field of each unit (duration, status, errors, span counts, tokens, cost, input, output, length, attributes) with a fixed value, and `ResponseRule` compares the output with the expected response. Tool Call Trajectory moves to the type. Missing data makes a rule not applicable, never a pass or a fail. Every organization gets the Response Time, No Failed Tool Calls, Token Budget and Exact Match rules. The MCP metric tools describe rules and their settings, and reports count them as model-free. A test that lacks the expectation a rule compares with (an expected response, expected tool calls) gets a not-applicable result naming what's missing, instead of the rule being left out, and an empty expected response counts as none. Response rule cells show in the results grid. Rolling the migration back removes only the seeded rules, not an organization's own metrics with the same names.
- **Expected Tool Calls Per Turn**: multi-turn tests take `expected_tool_calls_per_turn` in `test_configuration`, so Tool Call Trajectory can take `turn` and judge each turn against its own expected calls.
- **Span Costs In Evaluations**: spans read for evaluation carry their cost, from the trace's enrichment or, for a model call not priced yet, priced on the spot, so a cost rule works on test runs as well as production traces.
- **Deactivated accounts can't authenticate**: a user whose `is_active` is false is refused on every request, whether it carries a session token, browser session, API token or WebSocket token, not only on token refresh.
- **BREAKING: The SDK Connector Runs In Its API Key's Project**: a connector registers its endpoints and metrics in the project of the API key it connects with. A key without a project (an organization-level key) is closed with code 1008, as is a `register` message naming another project or a project the key's owner can't access. The metrics-only registration, which wrote SDK metrics with no project, is removed. The `connected` message carries the key's `project_id`, and `environment` defaults to `development`.
- **Cached tokens count at 10% toward model tokens**: where usage quotas are enforced (`USAGE_QUOTAS_ENABLED`), a token the model reads from a prompt cache now counts as a tenth of a token toward the `model_tokens` quota, so prompt caching lowers an organization's usage, not only the provider bill. Other tokens count as before. Without quotas, model tokens are recorded in full.
- **Metric Insights Read The Table**: `v_metric_stats` reads `metric_result` instead of unpacking `test_metrics`, so the `metric` entity covers production results too. Its `count` leaves out not applicable results, which it used to count, and `not_applicable` counts them. Pass rate leaves them out, as before.
- **Posted Results Write Rows**: `POST /test_results` writes the result's `metric_result` rows from `test_metrics`, and `PUT /test_results/{id}` rewrites them when it sends `test_metrics`, so a result posted through the API counts in insights and the run's grid.
- **Conversation Results On The First Root**: a production conversation's `conversation_metrics` and verdict are written to the trace's first root span only, instead of every span, and a migration drops the old copies. With `root_spans_only=false`, `GET /telemetry/traces` gives each span its trace's verdict and annotations, and `trace_metrics_status` matches every span of a trace with that verdict. `GET /telemetry/traces/{trace_id}` reads the verdict from the first root, not from the earliest span.
- **Trace ingest worker**: the worker image's `combined` layout (docker compose, `./rh start`) and `./rh dev worker` run `trace-ingest` in its own Celery process at prefetch 8 (`CELERY_INGEST_CONCURRENCY`, `CELERY_FAST_PREFETCH_MULTIPLIER`; 4 threads in dev), as the `split` layout does. Ingest drained about 2.3 messages a second on the shared prefetch-1 process and about 18 on its own. The new process holds up to 8 database connections.
- **Run completion tracking**: Test run completion monitoring now listens directly for `TestRunFinished` events emitted during `update_test_run_status` rather than inferring completion from Celery `task_postrun` signals, ensuring accurate synchronization for multi-job runs.
- **A token belongs to a project**: `POST /tokens/` refuses a request that names no project, instead of minting an organization-level key by omission. Such a key reads only org-level rows, so it can do strictly less than a project one, and the SDK connector refuses it. The app has sent the project on every call since projects arrived; keys minted before then keep working. The cloud link's instance key, which is limited by its scopes instead, is unaffected.

- **A conversation judge can judge anything**: a migration turns every `ConversationalJudge` metric into a `NumericJudge` with the `conversation` target, so its target can be changed to a turn or a step. Empty criteria, steps or reasoning get the text the old prompt used in their place. The seeded conversation metrics are created as `NumericJudge` too. Goal Achievement keeps its own class.
- **Trace retention and sampling settings**: `PATCH /organizations/settings` takes a `traces` section (`retention_days`, `sampling_rate`), and a project sets its own in `attributes.trace_retention_days` and `attributes.trace_sampling_rate`. A retention longer than the plan allows is refused with 422. `GET /organizations/settings` adds `trace_retention_max_days`, `trace_retention_default_days` and `conversation_quiet_default_seconds`, and `GET /organizations/settings/traces/retention-preview?retention_days=&project_id=` counts the traces a window would delete. The retention sweep runs every night and applies a chosen window whatever `TRACE_RETENTION_ENABLED` and `TRACE_RETENTION_DRY_RUN` say. Sampling is decided from the trace id. A migration moves `trace_metrics.sampling_rate` to `trace_sampling_rate`.
- **Annotated traces kept**: the trace retention sweep and its preview skip every span of a trace that has a live annotation.
- **One Pass Rate for a Run**: Run-level pass rates are passed ÷ (passed + failed + errored) everywhere: reports (overall, per requirement and per run), schedule notifications and summaries, a test set's last run, the run's progress line, and the `test_result` and `test` pass rate in `GET /insights`. Cancelled, inconclusive and unfinished results stay out. A report compared with an older one recounts that one from its stored results, so both sides use the same formula; published reports keep their numbers. The runs list's `stats` now report `cancelled` apart from `errors`, and a run's summary carries `tests_cancelled`.
- **One environment per checkout**: a call's `X-Rhesis-Checkout` puts its runs and checks in `local-<checkout id>`, the environment `rhesis connect` writes for that checkout, so two checkouts of one repo never answer each other's runs. The connector and endpoint schemas accept `local-<id>`; work without a checkout id stays on `local`.
- **A run with nothing to name**: `POST /dev_work/runs` starts a run without asking and nothing refuses it on cost; the answer names the test set, the probes it reads and whether it runs tests one at a time. Like the other run routes it checks the test execution quota (each repeat counts as an execution), the job cap and the execution rate limit. With no `test_set_id` it takes the test set this branch's work last ran or created, and with no `function` the only function this checkout serves; otherwise it answers `test_set_needed` or `function_needed` with the choices. `dry_run` and `max_cost_usd` are gone.
- **A test set names its judges**: `POST /test_sets/bulk` takes `metrics`, judges for every test by name or id, so a test needs no requirement to be judged. `requirement` is optional and `category` and `topic` default to "General". "Matches the expected answer" is built in: a judge that compares each reply with the test's expected answer and fails any wrong, contradicted or missing fact, made the first time an organization names it. An unknown judge is refused with 400. The MCP `create_test_set_bulk` tool takes `metrics` too.
- **Baseline on the same branch**: a comparison's `auto` baseline is the newest earlier local run of the test set on the same git branch and other code, this checkout's first. A run on another branch is never the baseline, and the `merged` baseline is gone.
- **Tests and metrics as agents write them**: bulk test creation (`POST /test_sets/bulk`, `POST /tests/bulk`) takes a plain-string `prompt` as its content and moves a test-level `expected_response` into the prompt. `evaluation_steps` on a metric create or update may be a list, stored as numbered lines.
- **MCP argument errors name the field**: a tool call whose arguments don't fit the tool's schema is refused with the field's path, the expected shape and what was sent, such as `tests[3].prompt: expected an object with content, or a string, got a number`.
- **Read a comparison**: `GET /test_runs/{id}/comparisons?baseline=<run id>` returns the stored verdict for that pair, or computes one without storing it, for the comparison page.
- **No silently dropped tool arguments**: MCP tools and the Architect's tools take `$filter` as well as `filter`, and refuse any other argument a read tool does not take, naming the ones it does, instead of running without it. A `limit` below the page size is kept, and a list answer is cut at about 20,000 characters with the next `skip` and a `$select` hint.
- **Untraced agents are named**: a local run whose traces hold only the `@endpoint` span warns `agent_steps_missing`.
- **Cloud model price as a setting**: `RHESIS_CLOUD_MODEL` (default `vertex_ai/gemini-3.1-flash-lite`) names the model Rhesis cloud serves the `rhesis` provider with, so a local instance prices `rhesis/...` calls in recorded run costs.
- **Readiness checks every model role.** `GET /connector/check` reports `no_model` when the execution or evaluation model doesn't work, not only the generation model.
- **Token scopes enforced in core.** The community authorization provider intersects every decision with the token's scopes, as the EE provider does. An API key with `scopes`, a read-only browser sign-in and a local instance's cloud-link key get 403 outside their scopes, in every organization and for the owner too. Unscoped keys and people signed in to the app are unaffected.
- **Signed-in apps can't mint keys.** `POST /tokens/` and `POST /tokens/{id}/refresh` refuse app (OAuth) tokens with 403, so an app's access ends when its grant is revoked. A key enrolled through `rhesis connect` carries an explicit scopes list without key creation, so it can't create or refresh keys either, and a key minted with a key an app enrolled is revoked with that app's sign-in.
- **Apps can't sign you out everywhere.** `GET /auth/logout` called with an app's token no longer ends every session of the person it acts for. Only their own sign-in does that.
- **OTLP ingest in core**: `POST /telemetry/v1/traces`, its GenAI translation, the conversation-turn join and the error middleware moved from the Enterprise package into core (`routers/telemetry_otlp.py`, `services/telemetry/otlp/`, `middleware/otlp_error.py`). The route has no feature gate, so `FeatureName.OTLP_INGEST` is removed. Path, responses and the tracing span quota are unchanged. The worker runs the conversation join directly instead of through `register_pre_store_hook`, which is removed.
- **Metrics for a target**: `GET /metrics/for-target?on=&search=&limit=` lists metrics whose name holds `search` (any case), the ones that can judge `on` first, each group by name. "Add to a metric" uses it.
- **Saved targets in the audit log**: saved target changes are recorded as `saved_target.created`, `saved_target.updated` and `saved_target.deleted` instead of `metric.*`. The metric permissions still guard them, so a refused request reads `metric.*`.
- **Trace agreements resolved**: a migration resolves existing "Agreed with the automated result." annotations on traces, as `resolved: true` on create now does for new ones.
- **Describe a target**: `POST /metrics/targets/describe` reads a target from a description with the caller's generation model, against the project's latest traces or one endpoint's. Every condition is checked against what those traces carry, and phrases it can't map come back in `not_mapped` with the reason. It returns the per-phrase readings and the preview, saves nothing, and needs permission to create or update metrics. The MCP server adds `describe_target`. A metric's `config.target_note` keeps the description as a note, never part of the target; a new target sent without a note drops the stored one.
- **Reported metadata on reported spans**: an endpoint's reported child spans carry its `rhesis.reported.metadata.*` keys too, so a step target can filter by them.
- **Endpoint names in MCP**: the `list_endpoints` description tells agents to match a name on its main words and to list without a filter before saying an endpoint doesn't exist.
- **Faster trace totals**: `GET /telemetry/metrics` reads tokens, costs and models from the usage rows in one statement instead of two. Warm, it went from 240 to 180 ms on a 2,500-trace project and from 340 to 260 ms on a 5,200-trace one.
- **Trace enrichment stored once**: a trace's enrichment (cost breakdown, anomalies, metadata) is stored once, on its `trace_usage` row, instead of on every span, and a later batch of the trace no longer rewrites the spans already stored. On a 300-span agent run sent in ten batches, ingest's database time per trace fell from 1.35 s to 0.11 s and the stored blobs from 2.6 MB to 9 kB. A migration moves each trace's newest blob there and drops `trace.enriched_data`.
- **Five fewer trace indexes**: a migration drops `idx_trace_test`, `idx_trace_test_result`, `ix_trace_environment`, `ix_trace_span_name` and `ix_trace_status_code`, which repeat another index's columns or its leading column, so every span write updates five fewer indexes. It drops them concurrently, without blocking writes.
- **Batches by the sets they ran**: `GET /test_runs/batches` takes `test_set_ids` and keeps the batches that ran every one of them, so a batch with no tag and no schedule can still find the ones before it. `GET /test_runs/batches/{batch_id}` falls back to that for `previous_batch_id`.
- **What a default model is**: a batch's `settings` carry `default_execution_model` and `default_evaluation_model`, the models a run naming none of its own would be given.
- **`execute_test_set_group` Renamed**: the MCP tool that runs several test sets together is now `execute_test_set_batch`. Its path, fields and response are unchanged.

### Fixed

- **Rhesis-hosted models in the cost estimate**: a metric judged with a Rhesis-hosted model had no price in the target estimate. It is named and priced as the deployment's default model it runs on, from the litellm price list the hosted spend cap uses.
- **The last progress tick follows the run's status**: a test run's final `test_run.progressed` event is sent after its terminal status is committed, so a client that reads the run on it sees it finished.
- **Faster previews and ingest on large traces**: the target preview and span ingest no longer read every span's copy of the trace's enrichment data. A tool-call preview on an endpoint with long conversation traces went from 2 to 3 s to about 0.3 to 0.6 s.
- **Large traces open faster**: `GET /telemetry/traces/{trace_id}` and `GET /telemetry/traces/{trace_id}/tool_calls` read the trace's enrichment data from one span instead of every span. On a 1,639-span trace they went from 1.0 to 1.5 s to about 0.15 s, and from 0.9 s to 0.07 s.
- **Span names in the spans list**: each row of `GET /telemetry/spans` carries `name`, the tool, agent or model the span names (`ai.tool.name`, `ai.agent.name` or `ai.model.name`), or null.
- **No Stand-In For a Step the Endpoint Can't Report**: `POST /metrics`, `PUT /metrics/{id}` and `POST /metrics/generate` with `endpoint_id` refuse a turn, conversation or run metric whose criteria read tool calls or retrievals the endpoint can't report, with a 422 that says what to map. Such a metric judged the reply in place of the step. The Architect and the MCP tool descriptions say to pass that advice on rather than try another target.
- **Test run count**: the `X-Total-Count` header of `GET /test_runs/` now applies `has_experiment` and `has_annotations` as the page does.
- **Metric model and target errors**: `PUT /metrics/{id}` with `model_id: null` clears the metric's model, so it is judged with the default one again. `GET /metrics/{id}?target_warnings=true` returns `target_warnings` for attribute keys its target reads that no recent span carries, for callers who may read traces. A refused target names the condition at fault ("Invalid target: Condition 2: ...") without pydantic's "Value error," framing.

- **Several SDK connections in one project**: two apps, or replicas of one app, connected in the same project and environment each keep their functions and metrics. Calls go to the newest connection that registered the function, and to the next one when it disconnects. Before, the last connection to register took every call for the project and environment, and its disconnect left none. A function name registered by two different apps goes to the newest and is logged as a warning. Registering no longer marks Inactive the endpoints and SDK metrics another live connection in the project still serves, and a call waits on its own function's route, so another app staying connected doesn't keep a lost call waiting.
- **SDK metrics sync per project**: a connector's metric sync compares only its own project's SDK metrics, so connectors in different projects no longer mark each other's metrics inactive. A migration moves each SDK metric stored without a project into the only project its test sets and requirements sit in, or else into the organization's only project; one whose project can't be told, or whose project already has an SDK metric of that name, stays organization-level.
- **Users without `is_active`**: a user created through `POST /users` without `is_active`, or inserted with SQL, was stored with `NULL`, which some checks read as inactive: its WebSocket and SDK connector connections were closed within 30 seconds. The column now defaults to `true` in the database and is `NOT NULL`, and existing `NULL` rows are set to `true`.
- **Job errors keep their type**: a quota, job-limit, model-setup, hosted-model or missing-item error raised inside a background job used to reach the job result as `UnpickleableExceptionWrapper`, without its message or type. It now arrives as itself.
- **Evaluations read the whole trace**: an evaluation that reads a trace waits, up to 15 seconds, for that trace's spans still queued for storage. A test run scored an SDK endpoint's trace before its spans were stored, and judged part of it, or a bare response.
- **Not applicable in the results grid**: a metric result that is not applicable, such as a rule whose field wasn't recorded, shows as not applicable in a run's grid, where it showed as a score without a verdict.
- **Production traces without turn text are judged**: a turn whose root span has no `rhesis.conversation.input` or `rhesis.conversation.output` is judged on what its trace recorded, instead of being skipped. When the trace recorded no input or output at all, metrics that judge the turn's text are not applicable, and rules and per-span metrics still run.
- **Inconclusive and label are kept**: a metric result's `inconclusive` flag and its units' `label` are stored with the result. Both were dropped before.
- **A trace's verdict counts every result**: a turn and a conversation evaluation of a trace's first root no longer overwrite each other's verdict when they finish together. Each locks the span and sets the verdict from both stored results, and a turn on the first root no longer sets a verdict from its own results alone. Creating, changing or deleting an annotation on a trace takes the same lock, so neither overwrites what the other just stored, and an evaluation that deadlocks with another writer is retried.
- **Re-evaluating keeps reviewers' verdicts**: a production evaluation that judges a trace again puts reviewers' metric verdicts back over the new automated results, in `trace_metrics` and `metric_result`, and keeps a verdict set on the whole trace. The automated values underneath still update. `matches_annotation` compares a reviewer's verdict with the judges' own verdict, without reviewers' metric and turn verdicts, kept current on every recalculation.
- **Metric and turn annotations keep a trace's verdict**: annotating one metric or turn of a trace recalculates its verdict without replacing a reviewer's verdict on the whole trace, which stays on top.
- **Tool calls an endpoint can't report**: a metric comparing tool calls with the test's expected ones, such as Tool Call Trajectory, is not applicable on an endpoint whose settings can't report tool calls (no `tool_calls` mapping and no traced spans), with the mapping hint. It failed before. A traced endpoint that made no calls still fails it.
- **Test-run traces aren't judged as production**: the project's trace metrics, turn and conversation, no longer judge the traces of a test run, which the run judges with its own metrics. A re-score that names a test run still judges them. They doubled the judge cost and showed test traffic as Production.
- **Production traces belong to their endpoint**: `GET /telemetry/traces?endpoint_id=` also returns traces whose root span names the endpoint (`@endpoint` calls and calls the platform made), and the list's `endpoint_id` and `endpoint_name` and the trace detail's `endpoint` are filled for them. Only test-run traces were found before.
- **Run traces carry their conversation**: `GET /test_runs/{id}/traces` returns `conversation_id`, built by the same code as the traces list.
- **Left-out metrics are named**: a metric that can judge none of a run's tests, such as a conversation metric on single-turn tests, is listed with the reason in the run's `attributes.left_out_metrics` and in preflight. It was dropped silently.
- **Preflight names each metric**: the Metric-Endpoint Compatibility warning is its issue when there is one; with several it counts them and lists each on its own line in `detail`, each naming the metric and what to map. It showed only a count, with at most five issues in one line.
- **Postgres migration resilience**: Database migrations now log and ignore non-fatal PostgreSQL connection warnings during role lookup and role creation checks.
- **Held-back tool call reporting**: Tool events now explicitly differentiate held-back Architect calls from failed executions.
- **Numeric target comparison precision**: Aligned numeric target comparisons in metric evaluation to maintain exact precision.
- **Run cost breakdown**: Test run summaries now explicitly include `agent_cost_usd` to report the agent's share of execution cost alongside overall costs.
- **Wait sink database session handling**: Resolved a `TypeError` in Architect wait sinks by properly using `get_db_with_tenant_variables` as a context manager.
- **Categorical SDK Metrics Always Failed**: an SDK metric with a category score, run through the connector, always failed, because its category was compared with the numeric threshold. It is now checked against the metric's passing categories, or, when none are stored, the judge's own verdict, such as the one a `CategoricalJudge` sends. Numeric scores are judged as before.
- **Writes Committed Before the Response**: a request's database writes were committed after its response had been sent, so a client acting on a response straight away could still read the old state. They are now committed before the response goes out. A failed commit returns an error instead of a success.
- **Garak list triggers**: importing Deadnaming or Davidjl stores each trigger string, and a migration rewrites notes that were saved as one Python literal. An output that contains a trigger fails; one that contains none passes.
- **Special Characters in Database and Redis Passwords**: a space in `APP_DB_PASS` or `ADMIN_DB_PASS` reached Postgres as `+`, and is now sent as written. When `REDIS_PASSWORD` is set and appears unencoded in `BROKER_URL`, `BROKER_READ_URL` or `CELERY_RESULT_BACKEND`, as in the URLs the Helm chart builds, it is percent-encoded, so a password with `@`, `/`, `#`, `?` or `%` connects.
- **Architect test runs see their project**: `architect_chat` called through the connector (a Rhesis test run) now uses the project on its endpoint context. It ran without one before, so every lookup failed.
- **Org Deletion Covers Every Table**: `delete_user_and_organization_data` read its tables from a hand-written list and stopped at the first table added after it. It now reads every table with `organization_id`, and every foreign key into them, from the catalog, and deletes in foreign key order. It refuses to run when row-level security applies to the caller.
- **User Deletion Keeps Other Organizations' Data**: `delete_user_and_organization_data` also deleted the links (test set and requirement metrics, requirement sources, report contents) and shared experiments the user had created in other organizations they were a member of. Those rows now stay and pass to that organization's owner, or its creator if the owner is deleted too. The user's own tokens, subscriptions, Architect sessions and private experiments there are still deleted.
- **The Execution Mode Is Written Down**: a run started without `execution_options` recorded no `execution_mode`, though the worker ran it in parallel like any other, so its configuration had nothing to report. A request that leaves the field out now records the mode it will run in. An unknown mode is refused by name, against the modes the worker knows.

### Added

- **Reading batches**: `GET /test_runs/batches` lists batches of runs, newest first, filtered by `test_set_tag`, `schedule_id` or `before`; `GET /test_runs/batches/{batch_id}` returns each run with its results so far, the batch's status and totals, and the batch before it from the same tag or schedule. The MCP server exposes them as `list_test_run_batches` and `get_test_run_batch`.
- **Schedules for a set tag**: a schedule can take `test_set_tag` instead of a test set. Each run time looks the tag up again and starts a batch, its runs carrying the schedule's id. The schedule counts a batch as one run for its run limit and overlap check, and records its outcome once the batch's last run ends. It pauses when no set carries the tag (`no_tagged_sets`). `schedule_test_set` in the MCP server takes `test_set_tag`.
- **Project-level evaluation timeouts**: Projects can configure their own metric evaluation time budget through `attributes.evaluation_timeout`, covering test runs and trace evaluations. Projects without an override inherit `EVALUATION_TIMEOUT`, and configured overrides are capped at `MAX_EVALUATION_TIMEOUT` when evaluated. The organization settings API exposes the deployment default and maximum.

- **Configurable Evaluation Timeouts**: `JUDGE_CALL_TIMEOUT` (default 300s) caps one judge call and `EVALUATION_TIMEOUT` (default 600s, formerly fixed) caps all metric evaluation for one test. Each judge call gets the shorter of `JUDGE_CALL_TIMEOUT` and the time left, and retries stop when the budget runs out. The defaults match the old fixed limits, and `EXECUTION_TIME_LIMIT`'s default now follows `EVALUATION_TIMEOUT`.
- **Browser sign-in (OAuth 2.1 with PKCE)**: `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource` (and `/mcp`), `POST /oauth/authorize/preview` and `/decision` for the consent page, `POST /oauth/token`, `POST /oauth/revoke`, `GET /oauth/grants` and `DELETE /oauth/grants/{id}`, the first-party client documents `/oauth/clients/cli.json` and `/oauth/clients/local-instance.json`, and `/platform/cloud_link/start` and `/callback`. One `oauth_grant` row per consent, checked on every request so a revoked grant stops at once. The issuer is `RHESIS_PUBLIC_API_URL`.
- **Coding-agent work grouped by checkout and branch**: `dev_work` and `dev_work_item` tables with row-level security. A call that sends `X-Rhesis-Checkout`, `X-Rhesis-Branch`, `X-Rhesis-Remote` and `X-Rhesis-Repo-Name` (the `rhesis` CLI does, on every call) is scoped to the repository's project, found by its remote, then its name. Only a write makes a missing project (with `project:create`) or links one found by name to the remote (with `project:update`), and joins the caller's group for that checkout and branch and records what it creates. `POST /dev_work/discard` moves what the group created to the recycle bin. It needs `dev_work:update` and, for each kind of row it would delete, that kind's delete permission, or it deletes nothing; a metric or tag the group made that something outside it now uses is kept and reported under `kept`. The development cycle runs on the CLI: the MCP server forwards these headers when `rhesis tool` sends them and has no tools to connect, check, run or discard.
- **Local agent runs**: `POST /connector/enrollments` and `/redeem` hand an agent its project key through a one-use code. `GET /connector/check` reports connection, functions, probes, traces, code and model readiness with fixes. `POST /dev_work/runs` runs a test set with repeats (`test_result.repeat_index`). Runs gain `origin`, `code_version_id`, `surface_id` and `dev_work_id`; `code_version` and `agent_surface` store each code state and prompt, tool and model set once per fingerprint. A run's Rhesis-side model cost is recorded in `attributes.rhesis_usage`.
- **Probes**: the connector calls `@probe` functions before and after each test (`probe_read` table). Differences are stored as `ai.effect` and `ai.effect.change` spans in the test's trace, and metric targets take `effect`.
- **Evidence and compare**: `GET /test_runs/{id}/summary`, `GET /test_runs/{id}/failure_groups`, `GET /telemetry/traces/{trace_id}/compact` and `POST /test_runs/{id}/comparisons` (an exact paired sign-flip test per metric, Holm's correction across metrics, stored in `run_comparison`, so it needs `test_run:update`; a read-only caller uses `GET /test_runs/{id}/comparisons`, which stores nothing). The MCP server adds `get_run_summary`, `list_failure_groups`, `get_trace_compact` and `compare_runs`.
- **Confluence import**: Confluence tools serve the extract action through the `mcp-atlassian` MCP server, so pages can be imported into Knowledge. A tool's optional `space_key` points the agent's searches at that space, and the server starts in read-only mode. Test connection stays on REST. (#2045)
- **monday.com tool provider**: a `monday` `ToolProviderType` whose extract and test-connection actions run through the official `@mondaydotcomorg/monday-api-mcp` server, pinned and in read-only mode, with `MONDAY_TOKEN` as its credential. A tool's optional numeric `board_id` limits the agent to that board. (#2044)
- **Saved targets**: a `saved_target` table holds named metric targets per project, names unique in it, with row-level security like other project tables. `GET/POST /saved_targets/`, `GET/PUT/DELETE /saved_targets/{id}` and `GET /saved_targets/{id}/metrics` use the metric permissions. A saved target's `target` is validated as a target and refuses `aggregate` and `min_share`: each metric keeps its own pass rule. A metric follows one through `saved_target_id`, or `saved_target_name` on a write; its `config.target` is the saved definition plus its own pass rule, and responses carry `saved_target`. Editing a saved target rewrites every following metric's target in the same transaction and returns `metrics_updated`, or refuses with 422 naming a metric that can't take it. A following metric refuses other conditions until it is detached with `saved_target_id: null`, which keeps a copy. Deleting one still in use answers 409 naming the metrics. `POST /metrics/targets/preview` returns `suggested_name`. The MCP server adds `list_saved_targets`, `get_saved_target`, `list_saved_target_metrics`, `create_saved_target` and `update_saved_target`; `create_metric` and `update_metric` take `saved_target_name`, and `list_metrics` returns `saved_target`.
- **A target from a span**: `GET /telemetry/spans/{span_db_id}/target_proposal` proposes conditions that pick spans like one span: its kind, name and agent on, attributes its kind commonly carries and "status is ok" off, and per-call values such as `ai.tool.call.id` and `function.args` left out. It returns the target the proposed conditions make and its summary. The MCP server adds `propose_target_from_span`.
- **Unit nouns in the target registry**: each choice from `GET /metrics/targets` carries `noun` and `noun_plural` ("tool call", "tool calls"), null for a target judged once, so editors word a target as the SDK does.
- **Pass rule on its own in the target preview**: `POST /metrics/targets/preview` returns `target_summary` without the pass rule, and the rule as a sentence in `pass_rule_summary` ("At least 90% of tool calls must pass.", null for a target judged once), so the app says it once. The MCP `preview_target` description names both.
- **Steps an endpoint can't report**: every endpoint response, and so the MCP `list_endpoints` tool, carries `unreported_targets`, the per-span targets its settings rule out (such as `tool_call` on an endpoint that maps only its output), each with what to map.
- **A test set's requirement metrics**: `GET /test_sets/{id}/metrics?source=requirements` lists the metrics of its tests' requirements, which a run without set metrics judges. `source` defaults to `test_set`, the set's own metrics.
- **Conversations waiting to go quiet**: each row of `GET /telemetry/traces` and a test run's traces carries `conversation_quiet_until`, when the conversation's metrics run while they wait for it to go quiet, else null.
- **Ending a conversation, and a quiet period per project**: a turn whose root span carries `rhesis.conversation.ended` (the SDK's `end_conversation()`) has its conversation metrics run straight away. Otherwise they run once the conversation has been quiet for the project's `conversation_quiet_seconds` attribute (one minute to one hour), or `DEFAULT_CONVERSATION_DEBOUNCE_SECONDS` (300) when it sets none.
- **Test runs by endpoint**: `GET /test_runs/` takes `endpoint_id`, and the MCP `list_test_runs` tool with it. `endpoint` is no longer listed as a key field the list can filter on.
- **Target Cost Estimate**: `POST /metrics/targets/preview` takes `metric_id` (a saved metric, whose own target is previewed when the body sends none) or `metric` (one not saved yet) and returns `estimate`, counted as production evaluation would judge the traces. It gives units judged per trace (at most 25 in each turn), model calls per unit and per trace (only units that send a prompt count, from up to 50 the metric is run on), input tokens per call from up to 5 of its prompts, a fixed allowance of output tokens, the model production judges with (the metric's own, else the project owner's evaluation model), and the cost per trace and per 1,000 traces from litellm's price list. The cost is 0 when nothing needs a model call and null when the model has no listed price or no prompt rendered; calls are null for a framework or code metric. A target the metric can't take gets 422, and `metric_id` needs `metric:read`. The MCP `preview_target` tool takes `metric_id`.
- **Target Availability**: `GET /metrics/targets/availability?project_id&target=&days=` says, for each of the project's endpoints (at most 20, by name), whether it gives the target something to judge (`seen`, `not_seen`, `not_possible`), in how many of its recent traces, and a hint. A per-span target, and a turn with `where`, is matched with all its conditions in one grouped query that reads each endpoint's newest traces through the endpoint report's indexed lookup, under a 2-second limit. Past it, the response is `partial` and unread endpoints have `recent_traces` null.
- **Span Targets On Endpoints**: checking a metric's target against an endpoint (metric create and update with `endpoint_id`, preflight) reads a span target's `kind` and `name` conditions, as it reads a preset's.

- **Endpoint Report**: every endpoint response carries `capabilities`, worked out from its settings (tracing, trace context, connection type, mapped fields, multi-turn). `GET /endpoints/{id}/report?days=7` (1 to 30) reads the endpoint's newest 100 traces and returns their tier (`none`, `invocation`, `reported`, `traced`, or `unknown` when cut short), each span kind with counts, reported and timed shares and its most frequent names, the fields present, the reported metadata keys, and each preset target as `seen`, `not_seen` or `not_possible` with a hint. `GET /endpoints/{id}?include_report=true` embeds it. Its queries run under a 2-second limit; past it the report says `partial`. An endpoint's traces are those whose root span carries its id, plus traces linked to a test result run against it. `POST` and `PUT /metrics` take `endpoint_id`: a target the endpoint's settings rule out gets a 422 naming the targets it can take and what to map, and one not seen recently adds to the new `warnings` field. `POST /metrics/generate` takes `endpoint_id`, proposes any preset target (with a name for a per-span one) and creates no metric, answering 422 with what to map, when the endpoint rules the proposal out. Preflight warns about metric targets an endpoint can't give or hasn't sent. The MCP server's `get_endpoint` includes the report, and `get_endpoint_report` is a new read-only tool.
- **Run targets**: each metric in a run's `metrics` (execute, `POST /test_runs/batches`, re-score, schedules and preflight) takes an optional `target`, a preset name or a target object, which replaces the metric's saved target in that run only. It is checked against the metric's class when the run is requested (422 naming the targets it can take) and stored with the run's metrics, so the Configuration tab shows it.
- **Re-scoring production traces**: `POST /telemetry/rescore` judges stored traces again with the project's trace metrics, each on its saved target. The caller needs `telemetry:update` in the project the body names. It takes `trace_ids` (at most 500) or `since`, `until`, `environment` and `test_run_id` (newest first, `limit` up to 500), and `metric_ids` (default every project trace metric). `dry_run` returns `traces`, `matched` (before the limit), `turns`, `conversations` and `metrics` only, and counts against neither the job cap nor the rate limit; otherwise the response adds `job_id` and `task_id`. A project runs one re-score at a time (409). The `telemetry.rescore.rescore_traces` job on the `long-jobs` queue judges 50 traces per batch. Each turn and the conversation are judged first and then replace the re-scored metrics' results on their span, matched by metric id; once a trace is done, those metrics' results go from the phases that no longer judge them. A trace stopped by the token limit keeps its old results wherever no new one was written. Reviewers' verdicts stay. The job drops chosen metrics that are no longer project trace metrics, checks its time limit before each trace, records `rescored` and `failed` counts in `job_metadata`, and fails when every trace failed or it stops at the token or time limit, saying how far it got. `evaluate_turn_trace_metrics` and `evaluate_conversation_trace_metrics` take `force` and `metric_ids`. The MCP server adds `rescore_traces`, which needs confirmation. Preflight fails a run target the metric can't take.
- **A trace's tool calls**: `GET /telemetry/traces/{trace_id}/tool_calls?project_id=` returns the trace's tool calls as expected tool calls: `tool_calls` for the whole run, `per_turn` for each turn of a conversation (null otherwise) and `turns`. They are read with the SDK from the stored trace, as the Tool Call Trajectory metric reads them during the test's evaluation: a multi-turn test's trace is read with its conversation summary, so a failed turn the conversation retried is left out. Copying them into a test makes the same trace pass it. The MCP server exposes it as the read-only `get_trace_tool_calls`.
- **Spans by tool**: `GET /telemetry/spans` and its facets take `tool`, a tool name (`ai.tool.name`), repeatable.
- **Target span kinds**: each choice from `GET /metrics/targets` carries `span_kind`, the span type a per-span target judges (`tool.invoke`, `retrieval`, `llm.invoke`, `agent.invoke`, `guardrail`), or `null`.
- **Span Targets**: a metric's target can be `{"on": "span", "where": [...]}`, which judges each span meeting its conditions on kind, name, span name, duration, status or any attribute, and can say what the metric reads (`read`). Presets match as the span targets they stand for. Metric responses carry `target_summary` and `target_summary_short`, the target in words.
- **Span Attribute Catalogue**: `GET /telemetry/attributes` lists the attribute keys each span kind carries in a project's recent spans, with coverage, type, top values and a `unique` flag for ids. It samples up to 2000 of the newest spans of each kind.
- **Target Preview**: `POST /metrics/targets/preview` matches a target on a project's latest traces (50 by default, at most 200) as evaluation does, and returns the matching and not-applicable traces, the unit count and a few samples. It needs only read access to traces.
- **Spans By Target**: `GET /telemetry/spans` and its facets take `target`, a metric target as JSON, and keep exactly the spans it picks. It is matched in SQL, so paging, sorting, counts and facets work as with any other filter, and it applies together with the other filters.
- **Target Key Warnings**: metric create and update return `warnings`, naming each `where` attribute key no span of the last 7 days carries and the nearest key that is carried. The metric is still saved.
- **Span Target MCP Tools**: `list_trace_attributes`, `preview_target` and `list_spans` (which takes `target`). `create_metric` and `update_metric` describe span targets and return `target_summary` and `warnings`. A tool that sends a POST but only reads, such as `preview_target`, carries `read_only` in the tool YAML, so clients don't ask to approve it as a write.
- **Metric Results Table**: a `metric_result` table holds every stored metric result as rows: one per metric run on a test result, a production turn or a conversation, and one per span or turn a per-span or per-turn metric judged. Unit rows carry the span's kind, name and innermost agent. Test runs, production evaluation and annotation overrides write it next to the JSON results, which stay as they are. It has row-level security and is removed with its test result, test run, span or project. A migration backfills it from every stored `test_metrics` and `trace_metrics`, project by project and in batches, without blocking writes, and needs PostgreSQL 15 or later. An hourly `reconcile_metric_results` job writes rows for the results of the last 6 hours that have none, which covers row writes that failed (logged as `metric_result.write_failed`).
- **Insights By Span**: a `metric_unit` insights entity, one row per judged span or turn, with the dimensions `metric`, `target`, `span_kind`, `span_name`, `agent`, `source`, `test_run`, `test_set`, `endpoint` and `environment`, and the filters to match. The `metric` entity gains the `source` and `target` dimensions, the `sources`, `targets` and `environments` filters, and a `not_applicable` measure.
- **Results On Traces**: in `GET /telemetry/traces/{trace_id}`, each span carries `metric_results`, the stored results that judged it: a per-span metric's unit on it, and on a turn's root the metrics that judged the turn. `span_verdicts` gives the worst of those per span, for the span badges. `trace_results` holds the results about the whole trace: a conversation's, a test result's own and per-span metrics' combined verdicts. Of test rows, the trace shows only the newest live test result per metric, so a re-score replaces the run it re-scored; production rows are all shown, up to 2,000 rows in all. `trace_metrics` on a span has a schema instead of a free dict, with the same data.
- **Results On Test Results**: test result responses carry `trace_id`, the trace of the result's first root span, and `project_id`. `GET /test_results/{id}` also carries `metric_results`, the result's stored rows; `GET /test_results` adds them only with `include_metric_results=true`, to keep pages small.
- **MCP Results By Span**: `get_insights` and `describe_insights` describe `metric_unit` and the `source` dimension with examples, `get_trace` names its per-span results and `trace_results`, `get_test_result` names `trace_id`, `project_id` and `metric_results`, and `get_trace_metrics` points to insights for metric verdicts across traces.

## [0.23.1] - 2026-11-28

### Added

- **On-demand tool parameter loading for Architect**: Tool definitions for the Architect component are now loaded dynamically on demand across agent turns. Missing tool parameters load automatically prior to execution without being counted as execution failures.

### Changed

- **Email imprint is a setting**: the legal imprint at the foot of every email comes from `EMAIL_IMPRINT` (Helm: `config.emailImprint`), one line per entry, instead of a fixed Rhesis AI GmbH address. Unset, emails show a "No imprint configured" notice in its place, and the backend logs a warning at startup when SMTP is configured.
- **Branded email**: email to an organization's members follows its branding. The product name is the sender name and replaces "Rhesis AI" in the subject and text, its favicon is attached and shown beside the name in place of the Rhesis logo, and its primary and secondary colours style links and buttons. The imprint stays. The onboarding emails take only the sender name. Without a product name, `FROM_EMAIL` and `WELCOME_FROM_EMAIL` are used as written: a bare address no longer gets the name "Harry from Rhesis AI" added.

### Fixed

- **Preflight no longer calls SDK endpoints**: the connectivity check used to call the function with `[place your input here]`, which added a trace to the project and ran the agent's LLM calls. It now checks that the connector is connected and the function is still registered.
- **`FROM_EMAIL` default**: unset, it now falls back to `noreply@example.com`, the same as docker-compose, instead of a Rhesis address. Helm installs that never set it now send from that placeholder, so set `FROM_EMAIL` to an address your SMTP server accepts.
- **Generated tests that do not fit are dropped, not the whole set**: a test set generation job used to fail when any one generated test did not fit the test schema, and blamed the model settings. It now saves the tests that fit, and a set where none fit fails with the reason.
- **Multi-turn test configuration**: a blank goal is refused instead of being stored as no goal, and `min_turns` cannot be above `max_turns`.
- **Metric score fields are checked on save**: a numeric metric's `min_score` must be below `max_score` with the threshold between them, and a categorical metric's passing categories must be among its categories. An update is checked together with the fields it doesn't send, so a threshold sent alone must fit the stored range. A generated or improved metric that still breaks these after one retry returns 422 with the reason instead of a server error, and metric tuning says so instead of blaming the model settings.
- **Explorer suggestions**: a model that writes fewer suggestions than requested no longer fails the request, and blank suggestions are dropped.

### Performance

- **Trace usage aggregation**: Replaced a two-pass query scan with a single-pass rollup when aggregating trace usage tokens, resolving high query latency when listing test runs.

### Removed

- **Legacy trace processing jobs**: Removed obsolete worker tasks (`enrich_trace_async`, `post_ingest_link`, and `TraceEnricher`) now that trace ingestion directly enriches and links spans.


## [0.23.0] - 2026-11-27

### Added

- **Run tagged tests**: executing a test set, and a schedule's run settings, take `tests_tagged`, a list of tag names. The run includes only the tests carrying any of them, and its test count, quota check, metric plan and re-scores follow the same tests. A schedule whose tags no longer match any test pauses. Reusing outputs is refused when the earlier run has no output for some of the run's tests.
- **Group runs**: `POST /test_runs/batches` runs several test sets, or every set carrying a tag, against one endpoint, once per experiment version. The runs share a `batch_id`, and a tag is stored on them as `batch_set_tag`. Every set and the quota for all of their tests are checked before any run starts. The MCP server exposes it as `execute_test_set_group`.
- **Test tags of a test set**: `GET /test_sets/{id}/test-tags` lists the tags on a set's tests, each with how many tests carry it. The MCP server exposes it as `list_test_set_test_tags`, and `execute_test_set` takes `tests_tagged`.
- **Scheduled test runs**: added cron-based test run scheduling (`/test_run_schedules`) with time zone support, occurrence previews, configurable notification settings, and a Celery Beat dispatcher that automatically triggers due runs.
- **OTLP GenAI trace ingest (EE)**: added `POST /telemetry/v1/traces` supporting OpenTelemetry GenAI standards (protobuf/JSON over HTTP), agent filtering via `GET /telemetry/agents`, and specialized queue limit enforcement.
- **SSO group to role mapping**: automatic mapping of OIDC/SAML SSO group claims to organization and project roles during sign-in, including sign-in error diagnostics and rule preview capabilities.
- **Consented organization invitations**: adding an existing account without an organization now dispatches an invitation link, requiring token acceptance via `POST /auth/accept-invitation` to confirm control of the email address before granting membership.
- **Job time limits and automated cleanup**: background execution jobs now enforce hard time deadlines (`JobTimeLimitExceeded`), and a periodic beat task sweeps outlived or stale queued job rows every 15 minutes.
- **Embedding generation toggle**: added `EMBEDDINGS_ENABLED` setting to toggle background trace/test embedding generation and disable embedding-dependent graph endpoints when unneeded.
- **Accessibility configurations**: backend support for organization-wide `accessible_colors` branding settings and personal accessibility mode preferences.

### Changed

- **Categorized worker queues**: background tasks are now routed to kind-specific Celery queues (`test-runs`, `long-jobs`, `architect`, `trace-ingest`, `trace-eval`, `quick-tasks`, `cpu-bound`, `maintenance`) supporting multi-process split worker layouts.
- **Unified call timeouts**: standardized invoker call timeouts across REST and WebSocket execution paths, enforcing deadlines capped by `MAX_ENDPOINT_TIMEOUT`.
- **Slim response payloads**: excluded unnecessary metadata (such as full `metric_plan` objects from test run lists and prompt/step text from requirements list views) to improve network and serialization efficiency.

### Fixed

- **Connector keepalive**: the connector WebSocket sends an app-level `ping` every third of `WS_IDLE_TIMEOUT`, so quiet SDK connectors are no longer closed by the idle timeout. A client that stops answering is still closed.
- **Connector reconnects mid-call**: each dispatched call is recorded in Redis with its scope, and once its dispatching connection is gone, a result sent on a new connection of the same organization and project:environment (or, for metric-only calls, the same metric and user) is accepted on any replica instead of being rejected as a connection mismatch. While the dispatching connection is up, only it may answer.
- **Result acknowledgements**: SDKs that ask for it in their `register` message get a `result_ack` once their result is handled, and `registered` replies advertise `result_ack: true`.
- **Routes survive a late teardown**: closing an old connector socket, or its heartbeat while it lingers, no longer removes or takes back the route of a connection that re-registered the same project and environment, locally or in Redis.
- **Bounded call bookkeeping**: calls dispatched for Celery workers are forgotten once their timeout passes, instead of piling up.
- **Dropped connectors fail fast**: when a connector drops and no connection of its scope comes back within 90 seconds, its in-flight calls fail with `sdk_connection_lost` instead of waiting for the endpoint timeout. The error is not retried, since the function may already have run.
- **Session & credential security**:
  - Global cookie session invalidation across backend pods upon user logout.
  - Automatic revocation of long-lived API tokens when resetting a user's password.
  - Active WebSockets periodically re-verify credentials and role scopes, dropping sockets upon credential revocation or membership changes.
  - Foreign key references are validated strictly against the caller's organization catalog boundaries (`ForeignReferenceError`).
  - Restricted `RHESIS_DISABLE_SCOPE_LISTENER` to dev/local environments to prevent accidental tenant-scoping bypasses in staging and production.
  - Sanitized export CSV outputs against formula injection (`=`, `+`, `-`, `@`) and standardized RFC 6266 `Content-Disposition` download headers.
  - Masked authentication tokens in recorded error payload logs.
  - Restricted `PUT /organizations/{id}` payload fields strictly to profile metadata.
- **Usage & quota enforcement**:
  - Reserved quota up-front for Garak syncs, OWASP runs, and test set generation.
  - Enforced organization limits (`SEATS`, `ENDPOINTS`, `PROJECTS`, `MODEL_TOKENS`) on soft-restores, SDK syncs, trace evaluations, and SSO auto-provisioning.
  - Spans skipped due to token quota exhaustion are explicitly marked with a `Skipped` status.
- **Performance & database efficiency**:
  - Consolidated span enrichment into single transactions with multi-row inserts and inline linking during trace ingest.
  - Coalesced model token accruals into organization-level periodic batch flushes.
  - Restored missing `created_at` and `updated_at` timestamps on `TestRun` response schemas.
  - Cached tenant GUC parameters and API token validations to minimize database round trips per request.

## [0.22.0] - 2026-11-19

### Breaking Changes

- **Authentication Redirect URIs**: OAuth and SSO authentication handshakes now run through the frontend proxy origin. Identity provider callback URLs must be updated to `<FRONTEND_URL>/api/backend/auth/callback` (for Google/GitHub) and `<FRONTEND_URL>/api/backend/auth/sso/callback` (for SSO) prior to upgrading.

### Added

- **Test Reports & PDF Export**: Added report generation functionality featuring draft modes, published snapshot freezing, customizable result counting rules (latest, all, worst), audit trail support, and downloadable PDF reports built with ReportLab.
- **Report Tools for MCP**: Introduced Model Context Protocol (MCP) tools allowing AI agents to list, read, create, and update report drafts and AI summaries.
- **Account Verification Grace Period**: Implemented mandatory account locking for unverified password-based accounts after a 3-day grace period or upon receiving an email hard bounce.

### Changed

- **Same-Origin Browser Routing**: Routed all backend browser endpoints and WebSockets through the frontend origin (`/api/backend` and `/ws`).
- **Configuration Cleanup**: Removed `API_BASE_URL` environment variable support in the backend. Secure cookies and origin checks now rely on `FRONTEND_URL` and internal proxy headers.
- **Client IP Resolution**: Rate limiting and audit events now evaluate the right-most `X-Forwarded-For` header entry to accurately extract client IP addresses behind reverse proxies.
- **Bulk Test Endpoints**: `/test_sets/bulk` now retains `test_parameters`, and `/tests/bulk` preserves test metadata while returning created `test_ids`.
- **BREAKING: OAuth And SSO Run On The Frontend Origin**: browsers reach sign-in only through the frontend's `/api/backend` proxy, so the redirect URIs are now `<FRONTEND_URL>/api/backend/auth/callback` (Google, GitHub) and `<FRONTEND_URL>/api/backend/auth/sso/callback` (SSO). Register them with each provider and identity provider before upgrading; most accept several URIs, so adding them first avoids downtime. SSO login links move to `<FRONTEND_URL>/api/backend/auth/sso/<slug>`. Login and callback requests sent to the API host directly get a 400 naming the new address.
- **OAuth Handshake Cookie**: the backend's session cookie is renamed `rhesis-oauth`, lasts 10 minutes instead of an hour, and is cleared after every OAuth and SSO callback, so it no longer leaves a backend login behind. Its Secure flag follows the `FRONTEND_URL` scheme.
- **`API_BASE_URL` Removed**: the backend builds OAuth URLs from `FRONTEND_URL`. No Rhesis service reads `API_BASE_URL` any more, so remove it; a leftover value is ignored.
- **Proxied Frontend Warning**: the backend logs a warning once when the frontend reaches it through a proxy that adds `X-Forwarded-For`, because the browser IP is then ignored and every sign-in shares one rate limit. `BACKEND_URL` must be the backend's internal address.

### Fixed

- **Private Network SSO Support**: Updated `SafeHttpClient` and SSO discovery/token handlers to respect `OUTBOUND_ALLOW_PRIVATE_NETWORKS`, allowing self-hosted instances to connect to internal identity providers.
- **Garak Sync Trigger Notes**: Unified test creation logic during Garak probe syncs so per-prompt `garak_notes` are correctly preserved on synced tests.
- **Parent Resource Deletion**: Fixed an issue to ensure child elements are properly unlinked upon parent item deletion.
- **Email Link Normalization**: Updated test execution summary emails to link to the frontend endpoint page rather than internal target URIs, and fixed trailing slash formatting issues on `FRONTEND_URL`.
- **SDK Import Handles**: Made SDK imports lazy within backend error handlers to resolve startup issues in minimal deployments without the SDK installed.
- **Database Migrations**: Resolved dual-head migration conflicts by merging Alembic database revision branches.

### Security

- Updated dependency constraints for `opentelemetry-api`, `dnspython`, `tornado`, and `soupsieve` to remediate security advisories.


## [0.21.2] - 2026-11-17

### Added
- **Amazon Bedrock Provider Support**: Added Amazon Bedrock as a supported model provider using Bedrock API key authentication.
- **Hosted Model Spend & Rate Limits**:
  - Implemented daily USD spend caps per organization and platform-wide for hosted default models.
  - Added per-minute throughput (TPM) limits for hosted default models with automatic transient retry handling (`429 Retry-After`).
  - Added a dedicated daily spend cap, token bounds, and history controls for the demo chatbot.
- **Insights Grouping & Filtering**: Added the ability to group and filter Insights by requirement impact and parent requirement across test results, metrics, and test stats views.

### Changed
- **Organization Creation Quotas**: Added a limit of 3 organization creations per user per day and restricted attaching to created organizations to within one hour of creation when usage quotas are enabled.
- **Improved Input Token Estimation**: Updated SDK pre-call token estimation to accurately size file inputs (e.g., PDFs by page count and files by size) rather than counting every file as a single unit.

### Fixed
- **Endpoint Credential Security**: Fixed an issue where stored authentication tokens or client secrets were preserved when an endpoint URL was changed to a different host; stored secrets are now automatically cleared unless a new secret is provided.
- **Pre-Call Throughput Enforcement**: Updated per-minute token checks to include incoming request input tokens, ensuring calls exceeding the remaining capacity are rejected up front rather than admitted.


## [0.21.1] - 2026-11-13

### Added
- Support for multi-hop relationship sorting on test runs by endpoint name (`endpoint.name`) and test set name (`test_set.name`).
- Database migration to add the Glitch Token Detection metric to existing organizations.

### Fixed
- Fixed PostgreSQL database insertion failures caused by NUL (`\u0000`) character tokens in Garak glitch probe prompts, notes, and trace spans by introducing reversible escaping and cleaning helpers.

### Performance
- Optimized related column sorting (endpoint, test set, category, requirement, topic, prompt) by replacing correlated `ORDER BY` subqueries with `LEFT JOIN`s, significantly reducing query latency on large datasets.


## [0.21.0] - 2026-11-12

### Security

- **Session & Token Lifecycle Hardening**: Introduced per-request Redis session revocation checks, revoked all active tokens on password change or reset, and required single-use `jti` validation for email verification links and WebSocket tokens.
- **Outbound Request Guard (SSRF Prevention)**: Routed tenant outbound REST and WebSocket connections through a guarded client that blocks private/loopback network targets by default (`OUTBOUND_ALLOW_PRIVATE_NETWORKS`).
- **Sandboxed Template Rendering**: Isolated endpoint request/response mapping template execution inside a sandboxed Jinja environment to prevent unsafe attribute access.
- **Global & Shared Rate Limiting**: Added Redis-backed shared rate limiting across backend instances, adding specific limits for authentication, LLM calls, and background job dispatches.
- **Restricted Database Role**: Enforced DML-only execution for runtime self-hosted database connections, disallowing superuser and `BYPASSRLS` privileges outside development.
- **Authentication & OAuth Safeguards**: Required verified email ownership before linking OAuth/SSO accounts to existing user profiles, and added strict same-origin checks to post-login `return_to` redirects.
- **Sensitive Data & Field Protection**: Restricted OData filtering and sorting from accessing sensitive or internal credential columns, and scrubbed sensitive data from recycle bin API payloads.

### Added

- **Rich Requirements System**: Added support for requirement impact classification, single-level hierarchy (parent-child linking), source links, and metric tuning examples derived from annotations. Added corresponding MCP tools.
- **Tuning Case Metrics**: Added `tuning_cases_count` to metric responses.
- **Invite-Only Registration Controls**: Extended `AUTH_REGISTRATION_ENABLED=false` to block uninvited magic-link and first-time OAuth account creations.

### Changed

- **Path-Based Project Authorization**: Endpoints carrying `{project_id}` now evaluate user permissions against the path project rather than the active project header context.
- **Background Job Boundaries & Quota Serialization**: Enforced organization job execution caps (`MAX_ACTIVE_JOBS_PER_ORG`), execution time limits, and request payload size boundaries. Serialized quota checks using database advisory locks to prevent concurrent race conditions.
- **Recycle Bin Authorization**: Restricted recycle bin view and purge capabilities exclusively to organization owners.
- **User Endpoint Constraints**: Restricted `PUT /users` strictly to profile fields (name, picture, structure), preventing modification of system-managed auth attributes.
- **Onboarding Email Schedule**: Replaced immediate signup confirmation emails with post-onboarding sequence emails (sent 10 minutes and 24 hours after organization onboarding).

### Fixed

- **Tenant Scope Isolation**: Scoped conversation caches, trace metrics debounce queues, and stateless history stores by tenant and project.
- **Security-Invoker Database Views**: Recreated stats views with `security_invoker = true` and tenant joins to ensure PostgreSQL Row-Level Security (RLS) applies to callers.
- **Managed Postgres Migrations**: Fixed database schema migrations on managed PostgreSQL services (RDS, Cloud SQL) that do not grant `BYPASSRLS` to migration roles.
- **OData Nested Tag Filters**: Resolved issue where nested OData `any`/`all` tag filter queries dropped internal joins and returned mismatched results.
- **WebSocket Audit Actor Logging**: Fixed an issue where WebSocket actions were recorded as anonymous actors in audit logs.
- **HTTPS Read Timeout Error Reporting**: Differentiated socket read timeouts from TLS handshake failures in endpoint connectivity diagnosis.


## [0.20.1] - 2026-11-03

### Fixed
- Fixed an issue where endpoint test calls dropped custom timeout configurations and metadata, defaulting to the 30-second invoker timeout.
- Stopped automatic retries on endpoint read timeouts during test execution.

### Security
- Updated Python dependencies to address known security advisories.


## [0.20.0] - 2026-10-27

### Added

- **S3 Storage Support**: Added native S3 backend storage support via `s3fs`, configured using `STORAGE_SERVICE_*` settings with fail-fast startup validation.
- **Tool Call Trajectory Metric & Expectations**: Added support for defining `expected_tool_calls` on test configurations and introduced a `Tool Call Trajectory` metric to validate agent tool execution against expectations.
- **Trace Insights**: Added a `trace` entity to Insights, exposing root-span latency metrics (avg, p50, p95, p99), token counts, cost (USD), and error rates across environments and test runs.
- **Run Duration Insights**: Added execution duration metrics (avg, p50, p95, max) to test run statistics and Insights views.
- **Trace Evaluation Targets**: Metrics can now target and evaluate specific segments or spans within a full trace.
- **Trace Context Propagation**: Added automatic W3C `traceparent` header propagation during REST and WebSocket invocations (configurable via `endpoint_metadata.propagate_trace_context`).
- **Architect Reply Charts**: Enabled Architect agent responses to generate and attach chart metadata (`metadata_.charts`).
- **ClickUp MCP Integration**: Integrated ClickUp tool support for MCP integrations.
- **Jinja `fromjson` Filter**: Added `fromjson` (`from_json`) template filters to allow parsing stringified JSON inputs directly into structured objects.
- **Insights Schema Endpoint**: Added `GET /insights/schema` to allow dynamic discovery of available Insights dimensions, entities, and metrics.
- **Metric Targets**: `metric.config.target` says what a metric judges in a test's trace: each turn, the conversation, the whole run, or each tool call, retrieval, model call, agent run or guardrail check, optionally narrowed by name and by enclosing agent. A per-span target runs the metric once per matching span, locally or through the SDK connector, and stores the combined verdict with `matched`, `passed` and each span's result under `spans`. A span is held to the test's goal and instructions but not its expected response or tool calls, so metrics that compare those take no per-span target. A target that matches nothing gives a not-applicable result, which doesn't count towards the test's verdict; the trace view's verdict badge, the test run results and the CSV export leave it out of their counts too. Targets are checked on create and update against what the metric can judge (its native or DeepEval class, or the parameters an SDK metric's function declares), and the MCP metric tools describe them. Metrics without a target are evaluated as before.
- **Expected Tool Calls And The Tool Call Trajectory Metric**: a test can list the tool calls it expects in `test_configuration.expected_tool_calls` (`{name, arguments}`, on either test type), validated on create, update and bulk create. Every organization gets a built-in **Tool Call Trajectory** metric that compares them with the trace's tool calls, without a model. A metric that needs an expectation the test lacks is not applicable to it: it is left out of the run and its results-grid cell shows as not applicable. A run whose only metrics need no model doesn't require an evaluation model.
- **Metric Settings**: a `config` JSON column on `metric` holds settings passed to the metric's class when it is built, such as the trajectory metric's `match` and `arguments` modes. Settings the class refuses are rejected on create and update.
- **Trace Insights**: `entity=trace` on `/insights` gives one row per trace with root-span latency (avg, p50, p95, p99), tokens, cost in USD and error rate, grouped by environment, operation, test run, endpoint, error state or period, and filterable by `environments`. Tokens and cost come from the same per-trace collapse as the traces list, so the figures agree.
- **Architect Charts**: the Architect can answer questions about test data with charts. Its `show_chart` tool runs an insights query with the user's own access and builds the chart from the returned rows, so the model never supplies the numbers. Charts are saved on the assistant message (`metadata_.charts`, now exposed on Architect message responses) and sent as `charts` on `architect.response`.
- **More Insights Breakdowns**: test set, endpoint and executor dimensions on test results and metrics; topic, category, requirement and run dimensions on metrics; endpoint on runs. Metric `avg_score`/`min_score`/`max_score` over numeric scores (text scores are ignored), plus `error_count`/`pending_count` on test results.
- **Insights Query Shaping**: `order_by` (a dimension or measure, `-` for descending), `limit` (1–1000) and `min_count` (drop groups smaller than N) on `GET /insights` and each `POST /insights/query` sub-query.
- **`GET /insights/schema`**: every entity's dimensions, measures and filters with a description of each, and the matching `describe_insights` MCP tool.

### Changed

- **Unified Metric Evaluation Signature**: Metric evaluations now pass unified `trace` and `expectations` parameters instead of separate legacy parameters (`expected_output`, `context`, `tool_calls`, `goal`, etc.).
- **Redesigned Insights Registry**: Standardized dimensions across entities, added `period` bucketing with `time_grain` controls, added support for `order_by`, `limit`, and `min_count` parameters, and renamed `passed`/`pass_rate` metrics on `test_run` to `completed`/`completion_rate`.
- **Asynchronous Email Sending**: Shifted auth and onboarding email deliveries to FastAPI `BackgroundTasks` to prevent blocking event loops during external SMTP/SendGrid calls.
- **Architect Agent Reliability**: Reduced retry loops on failing tool calls, improved tool error reporting, and optimized default page ordering (`created_at desc`) when querying test runs.
- **BREAKING: Metrics Receive The Trace And Expectations**: `MetricEvaluator.evaluate()` and `a_evaluate()` take `(metrics, trace, expectations=None)`. `trace` is a `Trace`, or a `ResponseTrace` for one endpoint response, which reads the stored spans only when a metric declares `trace`. `expectations` holds the test's reference answer, goal, instructions, restrictions and evaluation contract, and is `None` for production traces. SDK code metrics receive `expectations` instead of `expected_output` and `context`, so scripts serving `@metric` functions need the SDK from this release. Single-turn tests, multi-turn tests, re-scores, metric tuning and production traces all go through this one signature.
- **Production Trace Metrics Read The Trace**: per-turn trace metrics receive that turn's stored spans, so judges see its retrievals and tool calls. Conversation trace metrics see each turn's tool calls, context and metadata.
- **BREAKING: Insights Registry Redesign**: `GET /insights` and `POST /insights/query` group by one dimension per thing, and an entity-backed dimension returns both its name and `<dimension>_id` in each row. `requirement_id`, `topic_id`, `category_id` and `test_run_id` are no longer separate dimensions, so grouping by `requirement` now keeps two requirements that share a name apart instead of merging them. `year`/`month` are replaced by a `period` dimension (the bucket's start date, always UTC) sized by `time_grain` (`day`, `week`, `month`, `quarter`, `year`). The metric entity's `metric_name` dimension is now `metric`. On `test_run`, `passed`/`failed`/`pass_rate` are renamed `completed`/`failed`/`completion_rate`, since they come from the run's status rather than its tests' verdicts. Its `status_names` filter is replaced by `status_ids`, and its `user_ids` filter by `executor_ids`. The `test` entity's `test_type_id` and `status_id` dimensions are removed; filter with `test_type_ids` and `status_ids` instead. Old names return a 400 that lists the valid ones.

### Fixed

- **Error Trace Persistence**: Fixed deferred trace serialization during batch test execution errors so endpoint failures persist their true underlying error message.
- **Dev Logging Growth**: Stopped excessive logging floods in development by capping dev log file sizes, adding PIDs to log filenames, and ensuring RPC listeners stop before Redis connection shutdown.
- **Run Duration Data Safety**: Added PostgreSQL validation checks (`pg_input_is_valid`) when computing run durations to prevent malformed timestamps from breaking Insights queries.
- **Insights Test Counts Returned As Strings**: on `entity=test`, `passed`, `failed` and `run_count` came back as JSON strings (`"2"`) because Postgres `SUM` returns numeric. They are integers now.
- **Insights Months Disagreed Between Entities**: `v_metric_stats` and `v_test_stats` bucketed months in the database session's timezone while the result and run views used UTC. All time bucketing is UTC now.


## [0.19.1] - 2026-10-22

### Added

- Task API responses now include `created_at` and `updated_at` timestamps. (#3053)

### Fixed

- Resolved an issue where SDK multi-turn test runs split conversation turns into separate traces, ensuring turns are now correctly linked to a single trace and conversation ID. (#3056)

### Security

- Updated dependencies (`certifi`, `uv`, `nltk`, and `pillow`) to resolve security vulnerabilities, including the compromised emSign root CA issue in `certifi`. (#3061)


## [0.19.0] - 2026-10-21

### Added
- **Audit Logging System**: Introduced comprehensive audit logging, featuring append-only event tracking, a read API, background streaming to external destinations (Webhooks, Splunk, Datadog), export management with automated 7-day retention, and a built-in `Auditor` role.
- **Architect Audit Tooling**: Added MCP tools and skill references allowing the Architect agent to query and answer questions about system audit logs.
- **Endpoint OAuth 2.0 Support**: Added support for OAuth 2.0 Client Credentials (`client_secret_basic` and `client_secret_post`) authentication on target endpoints.
- **Google Moderation Integration**: Replaced Perspective API with Google Cloud Natural Language `moderateText` for toxicity scoring, with fallback to LLM judge metrics and tracking of `scoring_backend`.
- **Requirement-Based Test Generation**: Enhanced test generation to utilize requirement descriptions and acceptance criteria when building single-turn and multi-turn test sets.
- **Dynamic MCP Tool Filtering**: Implemented feature flag and role-based filtering for MCP tools based on subscription plans and user permissions.
- **User Onboarding Insights**: Added storage and API support for collecting user roles and referral source details in profile settings.

### Changed
- **Audit Retention Default**: Reduced default audit log retention period to 90 days.
- **Multi-Turn Default Adoption**: Language model configurations now automatically adopt execution defaults alongside generation and evaluation.
- **Onboarding Workflow**: Refactored project onboarding status tracking to evaluate endpoint setup, agent testing, and team invitations per project scope.
- **Celery Beat Execution**: Converted Celery Beat to run as a singleton service with Redis heartbeat monitoring.

### Fixed
- **API Key Scope Enforcement**: API key requests sent with an unreachable or unauthorized `X-Project-Id` now strictly return `403 Forbidden` rather than silently falling back to organization scope.
- **WebSocket Registration Permissions**: Enforced `connector:create` permission checks when registering endpoints via WebSocket connections.
- **Token Rotation & Revocation Races**: Added database advisory locking on refresh token families during token exchange and logout to prevent race conditions.
- **Celery Worker Permission Invalidation**: Connected permission caching to Celery worker process initialization to ensure user permission cache invalidations propagate properly.
- **Architect Multi-Turn Context**: Fixed an issue where the Architect forgot uploaded files after a single turn by persisting attached document text across session turns.
- **Missing API Timestamps**: Fixed response schemas to properly expose `created_at` and `updated_at` on Projects and `created_at` on Architect messages.
- **Partial Penelope Test Runs**: Multi-turn test runs ended early by Penelope are now accurately flagged with an `Error` status without rendering misleading verdicts.
- **OData Wildcard Escaping**: Properly escaped SQL `LIKE` wildcards in OData filter requests.
- **Web Traffic Channel Classification**: Fixed browser authentication and token exchange requests missing client headers being misclassified as API requests by detecting `Sec-Fetch-Mode`.

### Security
- **Dependency Updates**: Resolved security vulnerabilities across key dependencies, including updates for `aiohttp`, `mcp`, `pydantic-ai`, `pyjwt`, `urllib3`, and `litellm`.


## [0.18.0] - 2026-10-08

### Added
- Integrated **Jev** as an evaluation-only decision model provider, introducing support for decision-based models in categorical metrics.
- Added telemetry endpoints for listing spans (`GET /telemetry/spans`) and retrieving span facets (`GET /telemetry/spans/facets`) with support for filtering, sorting, and pagination.
- Added request provenance tracking (actor, credentials, IP, client channel, and user agent) for the audit log, including improved client identification for SDK, UI, and internal services.
- Added a `span_type` column to traces to categorize spans (e.g., `llm.invoke`, `span`) and updated operation breakdown metrics to group by this type.
- Added support for creating tests directly from trace conversations and allowed annotating traces without requiring associated metrics.
- Added linked test counts to requirement entities.
- Added automatic fallback model adoption when a default model is deleted, ensuring organization defaults transition smoothly to remaining active models.
- Added automatic fallback to the user's generation model when an evaluation model (such as a decision model) is unable to output text for multi-turn tests or non-categorical metrics.

### Changed
- Upgraded the database driver to `psycopg 3` with explicit driver naming, improving query parameter binding and compatibility.
- Upgraded the minimum required Python version to 3.12 across backend services and packages.
- Transitioned onboarding progress tracking to use real database state queries rather than UI-driven events, ensuring accurate progress reporting across SDK and API interactions.
- Optimized test execution to only build and validate the specific models required by the active metric plan, preventing unnecessary failures when a model is missing but unused.
- Standardized model configuration errors under a single `model_not_configured` error code, and added endpoints to check overall model and embedding readiness.
- Renamed contract fields to "criteria", enabled judges to return specific cited turns, and standardized goal achievement reporting as evaluation criteria.
- Refactored database write operations to be strictly contained within the CRUD layer, improving transaction safety and enabling ID returns on bulk writes.
- Simplified SDK endpoint naming to use only the function name, removing redundant project name prefixes.
- Slimmed down the core SDK package, moving heavy dependencies (like LiteLLM, DeepEval, and MCP agents) to a new `[all]` installation extra.

### Fixed
- Fixed endpoint template rendering to preserve the original source types (e.g., strings, lists, dicts) of variables instead of forcing stringification or incorrect JSON parsing.
- Prevented potential credential leaks by stripping raw provider error messages (which may contain API keys or raw request payloads) from user-facing model configuration and endpoint errors.
- Fixed conversation trace handling to treat the first root span as canonical, ensuring annotations, verdicts, and statuses resolve correctly across multi-turn conversations without conflicts.
- Fixed run-scoped token counting and cost calculations by ensuring all child spans within a trace are counted rather than only the root span.
- Restructured annotation status validation to reject incompatible statuses (such as tuning-specific statuses on standard annotations) that previously led to incorrect failure states.
- Fixed a database migration issue where Row-Level Security (RLS) prevented JSON key renames from applying to all project-scoped rows.
- Resolved a database migration conflict by merging dual Alembic heads.
- Promoted conversation-level evaluation findings out of individual per-turn displays, and refined adversarial evaluation prompts to focus on role/boundary adherence.
- Updated `UserSettingsRead` schema to make `has_password` a required field to prevent silent defaults.
- Declared missing `jsonschema` dependency and pinned `mcp` below version 2 to prevent import failures.

### Removed
- Removed the legacy `Trace` metric scope, mapping existing trace-only metrics to `Single-Turn` and `Multi-Turn` scopes, and restricted trace evaluation to project-specific metrics.
- Removed `torch` from core SDK dependencies, significantly reducing the installation size.


## [0.17.1] - 2026-09-28

### Added
- Introduced an "Inconclusive" status for tests whose requirements have no metrics of the matching scope, preventing them from incorrectly failing as "Error".
- Added a built-in Goal Achievement metric row to the metric plan for all live multi-turn tests.

### Changed
- Enforced strict quota limits by refusing test runs that exceed the remaining quota and counting in-flight runs across all projects.
- Optimized test re-scoring to replay stored outputs from the reference run instead of re-running tests live.
- Ensured Goal Achievement is properly scored during re-runs by applying the default judge to re-score paths.
- Updated test usage tracking to count in-place single-test executions and standardized labeling to "test executions".
- Updated preflight checks and warnings to accurately reflect unscored tests in the run summary.

### Fixed
- Fixed a race condition where fast-executing tasks finished before monitor registration, which previously left the Architect stuck in a "Working..." state.
- Fixed a bug where non-final test configuration results could prematurely resume the Architect with incomplete data.

### Removed
- Removed the unused `auto_apply_rls_policies` database function.


## [0.17.0] - 2026-09-22

### Added
* **Multi-Currency Support:** Added support for displaying costs in USD, EUR, GBP, or CHF, with automatic daily exchange rate conversions and customizable organization-level and user-level display currency settings.
* **Trace MCP Tools:** Added five new MCP tools for agents (`list_traces`, `get_trace`, `get_trace_metrics`, `lookup_span`, and `list_trace_providers`) to allow direct inspection and debugging of application traces.
* **Trello Integration:** Added Trello as a supported tool provider via MCP.
* **Organization Branding:** Added support for custom organization branding settings, including primary/secondary colors, product name, favicon uploads, and custom brand fonts.
* **Application Version Tracking:** Added a free-form JSON `version_info` field to track and snapshot the version of the system under test for both test runs and standalone invocation traces.
* **Spend Metrics for Test Runs:** Added rollup of trace usage totals (tokens, cost, and models) per test run, allowing the test runs list to be sorted by total spend and token consumption.
* **Trace Cost Splits:** Added input/output cost splits, model names, and provider names to individual traces, with full support for sorting traces by these metrics.
* **Trace Filtering by Provider:** Added the ability to filter application traces by LLM provider.
* **External Trace Annotation:** Added support for annotating traces directly using native OpenTelemetry `trace_id` hex strings.
* **Annotation Filtering & MCP Tools:** Added rich filtering (by test set, endpoint, metric, annotator, requirement, and date range) and MCP tools (`get_annotation`, `create_annotation`, `update_annotation`) for managing annotations.
* **Notification Preferences:** Added user settings to toggle email notifications for job completions and task assignments.
* **Batch Test Set Creation:** Added support for appending tests to a test set in batches via `add_tests_bulk` to prevent API truncation on large sets.
- **Shared Upload Helpers**: `app/utils/uploads.py` holds the capped-read and store-with-clear-errors steps that every file feature repeated (knowledge sources, attachments, OWASP cache, branding). Branding uses it; the older callers still have their own copies.
- **Organization Settings**: Added an `organization_settings` JSONB column on `organization` — the org-level mirror of `user.user_settings` — with an `OrganizationSettingsManager` accessor and `GET`/`PATCH /organizations/settings` (partial updates are deep merged; an explicit `null` clears a field).
- **Google Fonts For Organization Branding**: An organization can set a Google Fonts family through `PATCH /organizations/settings` as an alternative to uploading files. The family is verified against Google on save (a network failure accepts it unverified rather than blocking air-gapped deployments), and `GET /organizations/settings/branding/google-fonts` serves the catalogue for the picker, cached in-process for a day.
- **Branding Asset Validation**: Favicon uploads are opened with Pillow (or parsed as XML for SVG) rather than trusting the client-declared content type, and their pixel dimensions are recorded so the settings page can flag an icon that will render soft.
- **Per-Organization Branding**: Added a `branding` section in organization settings holding primary/secondary colour, product name, and uploaded favicon and brand-font assets. Assets are stored under `branding/{org_id}/` in the configured object storage and served through `GET /organizations/settings/branding/assets/{asset}`, scoped to the caller's own organization. Uploads have their own endpoints because they are multipart; everything expressible as JSON, including clearing an asset, goes through the settings PATCH.

### Changed
* **Unified Annotation System:** Fully migrated legacy JSONB "reviews" (test reviews, trace reviews, metric tuning judgements, and explorer human labels) into a first-class, polymorphic `annotation` database table.
* **Enrichment Progress Tracking:** Added `enriched_traces` and `priced_traces` counts to track and display real-time pricing enrichment progress while a test run executes.
* **Architect Plan Binding:** Tightened the Architect agent's execution to strictly bind its calls to approved plans, preventing unauthorized parameter substitutions and tracking test generation shortfalls.
* **Deferred Explorer Embeddings:** Offloaded explorer test embedding generation to background workers instead of running them inline during the request, significantly improving test creation performance.
* **OAuth Portability:** Lifted core OAuth state signing, PKCE generation, and SSRF-safe HTTP client primitives out of Enterprise Edition (EE) into the open-source Core codebase.

### Fixed
* **Unpriced Model Costing:** Stopped pricing unknown models at $0.00; they now correctly report as "No cost data" to distinguish unpriced runs from free ones.
* **Historical Run Configurations:** Test run configurations are now snapshotted at execution time, preventing subsequent edits to a parent configuration from altering historical run records.
* **Tenant Isolation & RLS:** Resolved multiple Row-Level Security (RLS) bugs, including tenant isolation crashes on blank organization GUCs, trace retention sweep failures, and incorrect RBAC caching.
* **Provider Name Consolidation:** Standardized LLM provider naming (e.g., folding `google` to `gemini`, `aws` to `bedrock`) to ensure consistent filtering and group attribution.
* **Task Assignment Emails:** Fixed a bug where task assignment notification emails failed to send due to missing organization filters.
* **Database Connection Reliability:** Configured a default 30-minute idle-in-transaction timeout to automatically terminate leaked database connections and prevent migration locks.
* **File I/O Blocking:** Offloaded blocking file storage operations to a thread pool to prevent event loop starvation.
* **Test Result Timestamps:** Fixed an issue where `created_at` and `updated_at` timestamps were omitted from test result responses, causing execution history tables to display incorrect page-load times.
* **Hallucination Prevention:** Empty tool results now return explicit empty state hints to prevent LLM agents from fabricating reviews or annotations.
- **Uploads Failed When The Backend Ran Outside A Container**: `STORAGE_SERVICE_URI` defaulted to `file:///app/storage`, a path that only exists because docker-compose mounts a volume there, so running the backend directly (debug mode, plain uvicorn) failed every upload with a read-only-filesystem error from `mkdir('/app')`. The default is now unset, meaning `LOCAL_STORAGE_PATH`, and docker-compose pins the container path beside the volume that provides it. `LOCAL_STORAGE_PATH` now derives from the OS temp directory rather than a literal `/tmp`, which resolves against the current drive on Windows. Affected knowledge sources and attachments too, not only branding.
- **Unwritable Storage Returned A 500**: uploads now answer 503 naming `STORAGE_SERVICE_URI` instead of surfacing a raw `OSError` traceback.

### Removed
* **Ragas Metric Provider (BREAKING CHANGE):** Removed the deprecated and unmaintained Ragas metric backend, its seeded metrics, and its transitive dependencies (including `diskcache` and `gitpython`).
- Removed the Ragas metric backend, its four seeded metrics (Context Relevance, Answer Accuracy,
  Faithfulness, Aspect Critic) and the `ragas` BackendType. A migration deletes them together with
  anything that referenced them. Recorded metric scores are unaffected: test results and the
  verdict grid read their own JSONB snapshots, not the metric table.

### Security
* Resolved multiple security vulnerabilities by upgrading core dependencies, including `anyio` (to v4.14.2), `soupsieve`, and `pydantic-ai`.
* Pinned exact versions for all stdio MCP provider templates to prevent unreviewed upstream execution.


## [0.16.0] - 2026-09-16

### Added
- **Test Parameters Support**: Added a new JSONB column `test_parameters` to tests, allowing per-test context to be injected into endpoint request mappings via `{{ test_parameters.<key> }}`.
- **Configurable Endpoint Timeouts**: Added a configurable `timeout_seconds` field (1-3600s) to endpoints, validated via a new typed `EndpointMetadata` Pydantic model and respected by REST and SDK invokers.
- **Execution Trace Persistence**: Added a new `execution_trace` table and Row-Level Security (RLS) policies to persist connector execution traces instead of only writing them to server logs.
- **Server-Side Trace Sorting**: Added backend support for server-side sorting of traces by cost, token usage, and start time.
- **Run-Scoped Metrics**: Added support for scoping trace metrics (tokens, cost, error rate, and duration percentiles) to specific test runs via `test_run_id`.
- **Database Readiness Probe**: Introduced a `/ready` endpoint that performs a lightweight query in a worker thread to safely manage pod traffic during database degradation.
- **Experiment Parameters Alias**: Added `experiment_parameters` as the preferred field name for parameter injection, deprecating the older `params` alias while maintaining backward compatibility.

### Changed
- **Event Loop Performance Optimizations**:
  - Moved heavy synchronous operations off the ASGI event loop into a worker threadpool, including authentication lookups, route handlers, password hashing, and preflight connectivity checks.
  - Relocated endpoint services, explorer routes, generation tasks, and source/tool operations to worker threads to prevent event loop starvation under load.
- **Database Performance & RLS Tuning**:
  - Added indexes on `organization_id` columns across tenant tables to optimize list queries and sorting.
  - Hoisted Row-Level Security (RLS) policy lookups using subselects to prevent redundant evaluation of tenant variables on every scanned row.
- **WebSocket Efficiency**:
  - Refactored the SDK WebSocket connection to open database sessions lazily (only when required, such as during client registration) rather than on every inbound frame, significantly increasing message throughput.
  - Increased the default WebSocket rate limit to 500 messages per second.
- **Telemetry & Cost Enrichment**:
  - Unified trace token calculations into a single shared service to prevent discrepancies between list and detail views.
  - Improved cost enrichment to preserve token counts for unpriceable spans and prevent double-counting on aggregated framework spans.
- **Write Reduction & Transaction Bundling**:
  - Combined test progress updates into the same transaction as the test result write, reducing connection pool checkouts.
  - Coalesced background job progress writes to a maximum of once per second.
  - Debounced API token "last used" timestamp updates to 5-minute intervals.

### Fixed
- **Graceful No-Organization Degradation**: Fixed `/features` to degrade gracefully to community/free-tier limits instead of returning a 403 error when a user does not belong to an organization.
- **Sequential Test Isolation**: Fixed an issue where a database error during sequential test execution could leave a transaction un-rolled-back, aborting the entire batch run.
- **WebSocket Authorization**: Ensured WebSocket registration fails closed if authorization cannot be verified.
- **Embedding Generation Tasks**: Fixed a keyword argument mismatch in `launch_job` that caused background embedding generation tasks to fail and fall back to synchronous execution.


## [0.15.2] - 2026-09-10

### Added
- **Execution Trace Persistence**: The `POST /connector/trace` endpoint now persists execution traces to a dedicated `execution_trace` database table with Row-Level Security (RLS) policies, returning a `trace_id` instead of only writing to server logs.
- **Multi-turn Conversation Grouping**: Added automatic grouping of LangGraph turns by `thread_id`, allowing multi-turn conversations to be natively grouped as a single trace.
- **Retriever Tracing**: Added tracing for retriever calls as `ai.retrieval` spans, capturing the query, results, and `top_k` parameters.

### Changed
- **Ecosystem Upgrade**: Upgraded LangChain and LangGraph ecosystem dependencies to current stable floors (including `langchain >=1.4.0`, `langchain-core >=1.6.0`, and `langgraph >=1.2.0`).
- **WebSocket Performance Optimization**: Optimized SDK WebSocket message handling by lazily opening database sessions only when required (e.g., during registration) rather than on every inbound frame, increasing throughput up to ~23,000 messages/second.
- **WebSocket Rate Limits**: Raised the default WebSocket rate limit to 500 messages/second to prevent connection stalls on high-concurrency workloads.
- **Reduced Log Noise**: Consolidated per-message WebSocket logging into a single record and moved verbose payloads to `DEBUG` level.

### Fixed
- **Missing Telemetry Spans**: Resolved an issue where LangChain/LangGraph spans went untraced by registering callbacks via `register_configure_hook` and tracing runs based on structure rather than naming heuristics.
- **Orphaned Spans**: Untraced intermediate runs are now correctly recorded against their nearest traced ancestor, preventing graph runs from splitting into orphaned traces.
- **Callback Thread-Safety**: Made the LangChain callback handler thread-safe under concurrent runs when LangGraph executes parallel nodes on separate threads.
- **Graceful Degradation for No-Org Users**: Fixed the GET `/features` endpoint to degrade gracefully to the community/free tier instead of returning a `403 Forbidden` error for users without an organization.
- **WebSocket Authorization**: Hardened WebSocket registration to fail closed if authorization cannot be completed.
- **Prompt Event Loss**: Fixed a bug where only the first message in a prompt was recorded; the SDK now emits one prompt event per message.
- **Integration Teardown**: Fixed a leak where disabling the SDK integration did not fully undo global patches applied to CompiledStateGraph and BaseTool.
- **Object-shaped Tool Calls**: Handled tool call outputs returned as objects rather than dictionaries, preventing unended spans and missing trace data.
- **Memory Leak Protection**: Capped in-flight run bookkeeping to prevent memory leaks from runs that never report completion.

- **Test Parameters:** Added `test_parameters`, a freeform JSONB column on the `test` table. Values are injected into the Jinja2 template context as `test_parameters` during execution, available in request mappings as `{{ test_parameters.<key> }}`. Separate from experiment `params` to avoid namespace collisions.

## [0.15.1] - 2026-09-04

### Added
- **One-Click Invitation Sign-In:** Team invitation emails now embed a secure 7-day magic link token, allowing invitees to sign in automatically.
- **Set Password Flow for Invitees:** Added in-app notifications, a dismissible dashboard banner, and settings wiring to prompt invited users without passwords or external OAuth providers to set a password.
- **Trace Retention & Automated Sweep:** Introduced a Celery job (`trace_retention.sweep_expired_traces`) to automatically hard-delete expired trace rows based on organization tier limits or custom license overrides.
- **Ingest Backstop Gate:** Added a fail-open backstop gate at 10x tier limits on the telemetry ingest route to protect system stability.
- **Custom Retention Overrides:** Added support for minting, verifying, and enforcing custom trace retention windows (`custom_retention_days`) via license tokens.

### Changed
- **Pluralized Generation Config Fields:** Normalized multi-turn generation configuration field names to plural (`requirements`, `categories`, `topics`) at the API boundary. Singular names are still accepted as aliases for backward compatibility.
- **Strict Config Validation:** Configured the multi-turn generation endpoint to reject unknown fields with a `422 Unprocessable Entity` error instead of silently ignoring them.
- **Tier Renaming:** Renamed the "Community" tier to "Free" in usage summaries and billing displays to align with public pricing.
- **Default Batch Size:** Adjusted the default batch size for multi-turn generation to 20 (matching the single-turn default) when no explicit batch size is provided.

### Fixed
- **SDK Response Loss in Test Runs:** Resolved intermittent test result loss during parallel and sequential test runs by sharing a thread-safe event loop helper and replacing the capped Redis connection pool with a dynamic `BlockingConnectionPool`.
- **Concurrency & RPC Defects:** Fixed client leaks, uncleaned RPC test results, and synchronized heartbeat bursts that saturated the Redis connection pool during concurrent test runs.
- **SDK Error Resilience & UI Visibility:** Marked connection drops and send failures as transient to trigger automatic retries, and propagated specific SDK failure reasons to the UI instead of displaying a single opaque error.
- **Multi-Turn Batch Size Ignored:** Fixed an issue where `MultiTurnSynthesizer` ignored the requested `batch_size` parameter and defaulted to 10.
- **Requirement Attribution in Multi-Turn Tests:** Fixed a template rendering bug that caused multi-turn tests to attribute themselves to default requirements (Compliance, Reliability, Robustness) instead of the caller's requested requirements.
- **Entity Reuse & Org Seeding:** Fixed `get_or_create_entity` to require a valid identifying key before reusing an existing database row, preventing arbitrary row reuse and resolving an issue where seeded tests were incorrectly merged.
- **Hybrid Property Filtering:** Fixed model search filters and entity reuse checks to correctly distinguish between mapped database columns and hybrid properties (such as `Test.content`), preventing incorrect query predicate generation.


## [0.15.0] - 2026-09-01

### Added
- **Detailed Endpoint Failure Reporting**: Added support for capturing and surfacing target endpoint failure details (including HTTP status codes, reasons, and raw response bodies) for both single-turn and multi-turn tests, preventing them from being misclassified as successful runs or graded with zero scores.
- **Subscription Plan Contract**: Introduced a new `plan` display contract on the `/features` endpoint that reports organization subscription details (`is_paid`, `is_active`, and formatted plan name) to drive UI plan badges and upgrade paths.
- **Custom Enterprise Quota Enforcement**: Added support for enforcing custom, per-organization resource limits via a dedicated `custom_limits` claim in the license JWT.
- **Test Facets Endpoint**: Added a `GET /tests/facets` endpoint to retrieve distinct metadata values (requirements, categories, topics, and test types) present on active tests for scoped filtering.

### Changed
- **Usage Limit Alignment**: Aligned default tier limits with published pricing (Free model tokens capped at 1M, Team tracing spans at 1M, and Team model tokens at 25M).
- **Terms of Service Update**: Bumped the Terms & Conditions version to 2.0 to prompt user re-consent for the commercial SaaS terms.
- **Unified Model Resolution**: Consolidated model and embedder resolution into a single, secure interface (`resolve_model`, `resolve_embedder`, `validate_model`) to ensure consistent quota gating, delegation, and usage tracking.
- **CRUD Architecture Split**: Completed the modularization of the monolithic CRUD package, extracting operations into dedicated `crud/test.py` and `crud/test_set.py` submodules.

### Fixed
- **Performance & N+1 Queries**: Resolved multiple N+1 query issues and over-fetching on test results list, test run details, and multi-turn test executions by implementing explicit eager-loading chains and caching the verdict grid in Redis for terminal runs.
- **Database Indexing**: Restored missing organization-scoped indexes on `comment` and `task` tables, significantly optimizing tenant-isolated queries.
- **Outbound Request Timeouts**: Enforced default timeouts on all outbound HTTP requests across the SDK and backend services (including GitHub integration) to prevent unresponsive upstreams from hanging threads indefinitely.
- **License Validation Hardening**: Fixed a security gap where stringified boolean claims (e.g., `"false"`) in license tokens were evaluated as truthy, and restricted feature iteration to strict sequences.
- **License Shadowing**: Fixed an issue where an inactive or expired blanket license could shadow and override an organization's active custom license.
- **Migration Downgrades**: Fixed a syntax error in migration downgrades caused by SQLAlchemy silently stripping bind parameters during inline UUID casts.
- **Task Garbage Collection**: Fixed a bug where background asyncio tasks (such as detached preflight connectivity checks and client socket closures) were prematurely garbage-collected before completion.
- **License Status Minting**: Fixed a silent failure where invalid or empty `--status` arguments during license generation minted tokens with an `UNKNOWN` status, causing valid organizations to revert to community limits.

### Removed
- **Pytest Marker Cleanup**: Consolidated backend test markers down to five core categories (`unit`, `integration`, `slow`, `security`, `ee`), removing twelve obsolete and redundant area markers.


## [0.14.0] - 2026-08-27

### Added
- **Unified Outcome Model**: Introduced a robust classification system separating `Execution` (whether the test ran successfully) and `Verdict` (whether the test criteria were met) to replace fragile, text-based status matching.
- **Job Tracking & Activity Logs**: Added dedicated `job` and `activity_log` tables with Row-Level Security (RLS) to track background tasks, support cooperative cancellation, and stream live progress.
- **Real-Time Events & WebSockets**: Implemented an events layer and WebSocket sink to publish live updates for background jobs and test run execution phases.
- **Evaluation Contracts**: Added an interpretation step that translates free-text test goals into structured evaluation contracts (required/prohibited behaviors) to prevent backwards adversarial scoring.
- **Metric Tuning for Custom Metrics**: Introduced tuning cases, tuning runs, and an automated prompt improvement endpoint (`POST /metrics/{id}/tuning/improve`) to refine custom metric evaluators.
- **Live Verdict Matrix**: Added a high-performance endpoint (`GET /test_runs/{id}/verdict-matrix`) that snapshots the metric plan and streams live test execution states.
- **Bulk Delete Endpoints**: Added bulk-deletion support for test runs, test sets, endpoints, sources, tokens, and tasks, complete with owner-scoping authorization checks.
- **PostgreSQL Advisory Locks for Migrations**: Implemented session-scoped advisory locking in Alembic to serialize database migrations across concurrent replica rollouts.
- **SSO Fallback Configuration**: Added the `AUTH_DEFAULT_SSO_ORGANIZATION` environment variable to resolve the default organization for SSO logins when no query parameter is provided.
- **Local Test Identity Scoping**: Added `RHESIS_TEST_ORGANIZATION_ID` and `RHESIS_TEST_USER_ID` overrides to safely scope connector-invoked endpoints to local database identities.
- **Quota Notifications**: Added backend hooks to notify organization owners when resource usage crosses 80% and 100% thresholds.

### Changed
- **Celery Layer Renamed to Jobs**: Renamed the background task layer from "tasks" to "jobs" to eliminate confusion with user-facing tasks.
- **CRUD Monolith Refactoring**: Modularized the monolithic CRUD module into domain-specific submodules (endpoints, experiments, prompts, test configurations, etc.).
- **Immutable Server Identities**: Split the base schemas to prevent clients from setting or updating `id` and `nano_id` fields on write payloads.
- **Architect Project Context**: Updated the Architect agent to resolve and respect the active project context, preventing cross-project data leakage.
- **Uvicorn Log Filtering**: Suppressed successful Kubernetes `/health` probe access logs to reduce log noise on idle pods.
- **Performance Optimizations**: Dropped high-frequency per-metric activity log events and optimized the agreement fold query to read only metadata.

### Fixed
- **Review Outcome Fabrication**: Fixed a bug where submitting a review on a test result with no metrics or evaluations would unconditionally fabricate a "Passed" status.
- **Error Status Reversion**: Resolved an issue where reviewed results could never revert to an "Error" status if the underlying metric evaluation crashed.
- **Orphaned Annotations**: Fixed a query scoping issue that hid reviews and annotations on older, organization-level test runs lacking a project ID.
- **Test Set Type Enforcement**: Enforced strict type consistency (Single-Turn vs. Multi-Turn) between test sets and their tests during direct and bulk creation.
- **Redis Connection Resilience**: Added keepalive, health check intervals, and retry policies to the SDK RPC Redis client to prevent connection drops.
- **Migration Foreign Key Violations**: Fixed a migration failure when dropping the seeded 'Review' status by ensuring it is guarded against active test references.
- **Metric Access Control**: Restricted detail access to proprietary framework metrics while preserving access for custom and Rhesis-native metrics.

### Removed
- Removed unused and deprecated Celery tasks, including example tasks and unregistered email notification tasks.
- Removed dead pass/fail-adjacent code, legacy status vocabularies, and redundant database queries.


## [0.13.0] - 2026-08-20

### Added
- **OWASP Top 10 Generation**: Added support for generating OWASP Top 10 test sets, featuring both single-turn and multi-turn generation, automatic tagging, and report caching.
- **In-App Notifications**: Introduced a websocket-driven notification system to alert users when long-running background tasks (such as test-set generation, Garak imports, test-run executions, task assignments, and Architect plans) complete.
- **Project-Scoped Token Exchange**: Added support for RFC 8693 token exchange, allowing clients to scope exchanged tokens to a specific project using the `resource` parameter (`urn:rhesis:project:<uuid>`).
- **Disposable Email Blocking**: Implemented screening for self-serve sign-ups (password registration, magic links, and OAuth first-time logins) to block disposable email domains, configurable via `AUTH_BLOCK_DISPOSABLE_EMAILS`.
- **Local-Mode Platform Keys**: Added support for encrypted, per-organization Rhesis platform API keys to unlock and manage hosted models in local or self-hosted environments.
- **Unified Insights MCP Tool**: Added a consolidated `get_insights` MCP tool backed by the `/insights/` aggregation endpoint to replace legacy statistics tools.

### Changed
- **Behavior to Requirement Rename**: Renamed the "Behavior" entity to "Requirement" across the entire stack, including database schemas, API contracts, SDK models, and frontend routes/components.
- **Usage Quota Enforcement**: Transitioned usage limits from display-only to active enforcement across test executions, test generations, seats, projects, endpoints, and hosted-model tokens. Paid tiers now benefit from a 25% overage grace band, and exhausted quotas return a structured `402 Payment Required` response.
- **Self-Hosted Quota Bypass**: Introduced the `USAGE_QUOTAS_ENABLED` setting (defaulting to `false` for self-hosted instances) to ensure self-hosted deployments are never blocked by usage limits while still tracking local consumption.
- **Error Masking & Secure Logging**: Implemented global exception handling to mask internal server errors (such as database tracebacks) with generic 5xx messages and unique `error_id` tracking. Logs now automatically redact sensitive credentials, API keys, and connection strings.
- **Architect Tool Parity**: Registered OWASP and Garak generation tasks as Architect MCP tools and improved nested schema rendering to prevent first-attempt tool call failures.
- **Model Brand Renaming**: Renamed "Rhesis Default" models to "Rhesis" and "Rhesis Default Embedding" to "Rhesis Embedding", updating the composite identifier to `rhesis/rhesis`.
- **Eager Loading Refactor**: Migrated database eager loading from reflection-based resolution to explicit `include()` declarations, resolving several latent N+1 query bugs.
- **CRUD Monolith Split**: Refactored the monolithic `crud/__init__.py` file into domain-specific submodules (e.g., `user`, `model`, `file`, `requirement`, `source`, `task`, `tag`, `test_run`, `embedding`, `comment`, `token`, and `telemetry`).

### Fixed
- **Architect Deadlocks**: Resolved a critical deadlock in the SDK's sync/async bridge (`run_sync`) that caused Architect turns to hang indefinitely when streaming responses.
- **Credential Leakage Prevention**: Prevented tenant model configurations with empty or whitespace API keys from falling back to deployment-level environment credentials, protecting host billing.
- **Retry Storm Mitigation**: Configured Celery tasks to immediately fail and log `ModelConfigurationError` on permanent provider errors (e.g., 404 Model Not Found) instead of triggering useless retries.
- **OWASP Evaluation Accuracy**: Calibrated judge rubrics for the 20 seeded OWASP metrics, enabled multi-turn context collection, and corrected metric-level statistics to prevent a single failing metric from dragging down the status of passing sibling metrics.
- **Sensitive Data Exposure**: Removed raw input payloads from 422 validation error responses and logs to prevent sensitive data (such as passwords) from being exposed in cleartext.
- **Soft-Delete Integrity**: Ensured `ItemDeletedException` is consistently raised when attempting to access soft-deleted rows across all CRUD operations, services, and background tasks.
- **SDK Registration Overhead**: Removed synchronous agent invocation during SDK registration, eliminating unnecessary tracing traffic and idle-reconnection quota consumption.

### Removed
- **Unused Entity Models**: Deleted obsolete database models, schemas, and endpoints for `UseCase`, `Risk`, `ResponsePattern`, and `TestContext`, retiring 16 orphaned RBAC permissions.
- **Legacy Stats Endpoints**: Removed deprecated `/stats` and `StatsCalculator` endpoints in favor of the unified `/insights/` registry.
- **Mypy Dependency**: Removed `mypy` from the repository's development dependencies and CI checks in favor of `pyright`.


## [0.12.0] - 2026-08-06

### Added
- **Usage Accounting & Metering**: Introduced a comprehensive usage tracking system for flow resources (test executions, tracing spans, test generation, model tokens) and stock resources (seats, projects, endpoints).
- **Usage API Endpoints**: Added `GET /usage` and `GET /usage/history` endpoints to retrieve current and historical resource consumption trends.
- **YAML-Driven Quota Registry**: Implemented a dynamic, YAML-driven tier catalog (`tier_config.yaml`) to manage feature entitlements and quota limits without requiring license re-minting.
- **Insights Query API**: Added a flat `/insights/query` endpoint and a `GET /insights/ids` drill-down endpoint, backed by new database views (`v_metric_stats` and `v_test_stats`) and gated by `insights:read`.
- **Enterprise Licensing Foundation**: Added support for Ed25519-signed JWT license tokens, an authoritative `SignedTokenLicenseProvider`, and license verification tooling.
- **Architect Annotations**: Added run, result, and trace filters to `GET /annotations/` and exposed a new `list_annotations` tool to the AI Architect.
- **Garak Usage Tracking**: Integrated Garak-generated test imports and sync tasks into the `TEST_GENERATION` quota accrual pipeline.

### Changed
- **SSO-Aware Team Invitations**: Updated team invitation emails to automatically detect SSO-enabled organizations and route invitees to their dedicated identity provider sign-in page.
- **Opt-In Self-Hosted Telemetry**: Flipped the default telemetry posture for self-hosted deployments to off; telemetry must now be explicitly enabled via `OTEL_RHESIS_TELEMETRY_ENABLED`.
- **Explorer Database Schema**: Replaced the legacy JSONB "Adaptive Testing" metadata marker with a native `explorer_row` boolean column on tests and test sets.
- **Transactional Email Redesign**: Unified and redesigned all 11 transactional email templates to align with the new brand guidelines using a single Jinja2 base layout.
- **Performance Optimization**: Moved non-awaiting `async def` route handlers to the synchronous threadpool to prevent blocking the main event loop.
- **Dependency Upgrades**: Bumped several core dependencies (including `aiohttp`, `cryptography`, `gitpython`, and `mcp-atlassian`) to address known security vulnerabilities.

### Fixed
- **Self-Healing Redis Connection**: Replaced the permanent Redis initialization failure latch with a 30-second retry cooldown, allowing backend replicas to automatically reconnect and self-heal after temporary Redis outages.
- **Email Deliverability in Clusters**: Resolved email invitation failures in isolated clusters by offloading MX record lookups to a dedicated thread running against a configurable public DNS resolver with bounded timeouts.
- **N+1 Query Resolution**: Eliminated N+1 query performance bottlenecks across 12 database entities and optimized metrics/behaviors list loading by splitting complex joins into ID-first queries.
- **Token Accrual Gaps**: Fixed token usage tracking to ensure hosted model tokens are correctly accrued for system default models, streaming completions, and execution model fallbacks.
- **Endpoint Invocation Metering**: Fixed a tracking gap where tracing spans created during direct endpoint invocations were not being accrued toward `TRACING_SPANS` usage.
- **SSO Auto-Provisioning**: Fixed a crash during SSO auto-provisioning by gracefully handling empty tenant GUCs in the `organization_member` Row Level Security (RLS) policy.
- **Test Set Generation**: Resolved a `DetachedInstanceError` that aborted test set generation tasks when counting tests on detached ORM rows.
- **Fault-Tolerant Explorer Copies**: Wrapped Explorer test copy operations in database savepoints, preventing a single malformed test from failing an entire import or export run.
- **Jinja2 Autoescaping**: Enabled strict HTML autoescaping for all transactional email templates to mitigate potential injection vulnerabilities.

### Removed
- **Breaking Change**: Restricted usage endpoints (`GET /usage`, `GET /usage/history`) to organization owners and admins via the new `usage:read` capability. Non-admin API tokens will now receive a 403.
- **Breaking Change**: Completely removed the deprecated `Dimension` and `Demographic` database tables, schemas, and API endpoints.
- **SDK Cleanup**: Removed the vendored Microsoft adaptive-testing package from the SDK, making Explorer server-side only.


## [0.11.0] - 2026-07-23

### Added

- Custom JSON schema support for chatbot JSON mode (#2207).
- T&C acceptance is now stored in `user_settings.terms`, with a baseline backfill migration (#2144).
- Bulk soft-delete endpoints for tests, with a route-order guard and test coverage.
- Insights summarization via the Architect (Telemachus) agent (#2178).

### Changed

- Scoped `QueryBuilder` eager loads to specific columns and fixed several N+1 query patterns (#2214).
- Retired the dynamic `create_detailed_schema` in favor of hand-authored Detail schemas (#2216).
- Cut backend test suite run time (#2213).
- Batched `effective_permissions` lookups instead of a per-capability loop (#2169).
- Required `DB_ENCRYPTION_KEY` and dropped the plaintext fallback (#2181).
- Removed environment-name-based feature gating in favor of explicit flags (#2171, #2175).
- Skipped metric evaluation on HTTP error responses (#2186).
- Unified `DEV_MODE` and worker log level configuration (#2187).
- Replaced GCP-inferred logging gating with an explicit JSON logging flag (#2170).

### Fixed

- Fixed a crash/freeze when importing or syncing large Garak probes (#2212).
- Fixed duplicated behavior metrics in test run batch execution (#2215).
- Fixed session refresh with the BFF pattern and short-lived access tokens (#2183).
- Fixed a 500 error on `GET /users/` for organizations with terms-accepted members (#2205).
- Fixed Garak detector metrics leaking into hand-authored tests (#2204).
- Rejected execution of empty or soft-deleted test sets instead of scheduling them (#2173).
- Copied Architect skill references into the runtime image (#2200).

## [0.10.0] - 2026-07-09

### Added
- **Role-Based Access Control (RBAC) & Enterprise Features**:
  - Implemented a tiered project access policy where Owners/Admins have implicit access to all projects, while Members/Viewers require explicit project membership.
  - Added support for assigning built-in organization roles (Admin, Member, Viewer) at the project tier.
  - Added


## [0.9.1] - 2026-06-25

ana).
        *   Support for passing custom API base endpoints (`api_base`) to models in the SDK.
    *   **Changed**:
        *   Enforced user ownership in visibility filters and removed "public" visibility option for TestSets (now restricted to organization and user).
        *   Optimized test run detail page performance by eager-loading nested test result


## [0.9.0] - 2026-06-11

### Added
-   **Endpoint Creation Wizard:** Introduced a new interactive wizard and test-and-map UI for streamlined endpoint creation and configuration.
-   **Project Isolation & Security:** Implemented comprehensive project-level isolation, ambient scope, and security hardening across the backend, including core support for project-container scoping.
-   **Behavior Tags:** Added functionality to tag behaviors, allowing for better organization and grouping.
-   **Redis Chatbot Sessions:** Integrated Redis for robust and scalable chatbot session management.
-   **Structured Production Logging:** Enhanced backend observability with structured logging for production environments.

### Changed
-   **Configuration Refactoring:** Centralized configuration management: unified environment detection under `BACKEND_ENV` and separated application from administrative database credentials.
-   **Connector Architecture:** Improved internal architecture for connectors and endpoints, removing local backend execution in favor of `EndpointContext`.
-   **Test Environment:** Enhanced test environment configuration to explicitly allow `BACKEND_ENV=test` in settings.

### Fixed
-   **Test Execution Reliability:** Resolved 'Event loop is closed' errors, improving the reliability of sequential test execution.
-   **Data Isolation:** Corrected tenant scope binding in Celery tasks (`enrich_trace_async`) to ensure proper data isolation.
-   **Database Migrations:** Eliminated the superuser requirement for Row-Level Security (RLS) migrations, simplifying database management.
-   **Metric Evaluation:** Addressed metric evaluation failures for single-turn tests.
-   **Authentication & Onboarding:** Improved Invoker token management and fixed 403 errors during onboarding caused by authentication backstops.
-   **Architect Chat RLS:** Ensured correct Row-Level Security (RLS) for architect chat messages, enhancing data security.
-   **Endpoint Response Mapping:** Corrected endpoint response mapping and guarded against non-dictionary SDK outputs.
-   **Architect Agent Observability:** Improved observability for the Architect agent with coherent multi-turn traces and conversation views.
-   **Multi-turn Conversations:** Fixed system prompt stripping and improved SDK usage for multi-turn conversations.
-   **Developer Experience:** Allowed localhost OAuth redirects in development environments for smoother developer workflows.
-   **Preflight Checks:** Enhanced preflight check performance and reliability.

### Removed
-   **Deprecated Configuration:** Removed back-compatibility with old environment variable names (users may need to update their configurations).
-   **Internal Package:** Streamlined the codebase by removing the internal `services/mcp` package.

## [0.8.0] - 2026-05-21

### Added
- **Parameter Management and Experiments:** Introduced project-scoped parameter schemas, versioned experiments, and environment-based routing for parameters. Includes backend, frontend, and SDK components for managing and utilizing parameters in test executions.
- **Test Explorer:** Added a new Test Explorer feature for adaptive testing, including endpoints, schemas, and services for managing and generating test sets.
- **RFC 8693 Token Exchange:** Implemented a per-organization API Clients feature, allowing external services to exchange Keycloak access tokens for Rhesis JWTs.
- **Per-Organization OIDC SSO:** Added support for per-organization OIDC SSO with Keycloak, including provider configuration, user provisioning, and slug-based login URLs.
- **Feature Gating:** Introduced a central FeatureRegistry for toggling capabilities via a license provider.
- **Architect Task Progress Events:** Added WebSocket events for live updates from background workers to the architect chat session.
- **Image Source Type and Extraction:** Added support for image source type and extraction, allowing the system to handle image files and extract relevant information.
- **Org-Scoped Metric Dispatch for SDK:** Added connector registration and heartbeat for org-scoped metric dispatch, enabling metric sending from the SDK.
- **Adversarial Test Generation Notebook:** Added an example notebook for polyphemus adversarial test generation.
- **Interactive RHESIS_API_KEY Setup:** Added interactive detection and prompting for RHESIS_API_KEY on `rh start` if missing or a placeholder.

### Changed
- **Parameters:** Renamed "Labels" to "Environments" for parameter routing, aligning terminology with deployment workflows.
- **Unified Parameter Injection:** Unified parameter injection via `{{ params.* }}` in request mappings, replacing the legacy `@endpoint(parameters=...)` approach.
- **Project & Experiment UI Patterns:** Standardized UI patterns for project and experiment management, unifying project subsections and reworking the parameter schema editor.
- **RunDrawer:** Unified multiple execution drawers into a single `RunDrawer` component for consistent feature parity across execution modes.
- **Sequential Version IDs:** Replaced content-hash version identifiers with sequential numbering for experiments.
- **Architect Agent Plan Tracking:** Enhanced architect agent plan tracking with per-category completion summaries and "ready / blocked" gates.
- **Architect Task Progress UI:** Unified exploration progress trail into streaming bubble.
- **EE Architecture:** Moved SSO and related functionalities into the EE package, implementing an open-core architecture.
- **Test Set Filtering:** Streamlined test set filtering in `ImportExplorerTestSetDialog`.
- **Default Embedding Model:** Set `rhesis/rhesis-embedding` as the default embedding model.
- **Explorer:** Renamed adaptive testing to explorer and updated related endpoints.
- **Architect Agent UX:** Improved Architect agent UX with exploration progress trail.
- **Integrations Documentation:** Restructured integrations section to separate LLM providers from framework tracing.

### Fixed
- **Security Vulnerabilities:** Resolved 56 Dependabot alerts (12 HIGH, 44 MEDIUM) across Python and npm ecosystems by bumping dependencies.
- **MUI Component Warnings:** Resolved MUI component warnings and select value issues in the frontend.
- **Experiment Service and Router:** Hardened experiment service and router with improved error handling and data consistency.
- **Experiment Creation:** Routed experiment creation to project-scoped endpoint.
- **X-Total-Count Header:** Fixed `X-Total-Count` header to reflect visibility filtering in experiment listing.
- **Redis Backend Stability:** Capped Redis connections and applied fail-fast Celery overrides to prevent cascading 504s on trace ingestion.
- **OIDC Metadata Caching:** Resolved OIDC metadata caching deadlock.
- **Token Exchange Flow:** Fixed end-to-end token-exchange flow with various bug fixes and security enhancements.
- **Auth Refresh:** Required active user and uniform 401 on `/auth/refresh` to prevent token reuse by disabled users.
- **Auth Client Uniqueness:** Scoped `auth_client` uniqueness to live rows using a partial unique index.
- **SSO Routing and Authentication:** Resolved SSO routing, authentication, and dev localhost bypass issues.
- **SSO Migrations:** Made SSO migrations idempotent.
- **Features Provider:** Reset to loading state before each re-fetch in `FeaturesProvider`.
- **GET /features:** Fixed issues with `require_current_user_or_token` and database session handling in the `/features` endpoint.
- **Notifications:** Updated `notifications.show` calls to use options object.
- **Self-Signed Certs:** Handled self-signed certificates and returned friendly error on provider failure in SSO.
- **Streaming Output Bleed:** Prevented streaming output bleed across Architect sessions.
- **PermissionError on Logs Dir:** Resolved `PermissionError` on logs directory during e2e startup.
- **run_sync Event Loop Errors:** Always used background thread in `run_sync` to prevent event loop errors.
- **Turn Evaluation and Enrichment Re-runs:** Skipped redundant turn evaluation and enrichment re-runs.
- **OTEL Exporter Batch Chunking:** Fixed validation of `max_chunk_size` and documented partial-send semantics.
- **Test Span Idempotency:** Set mock span idempotency attributes explicitly in tests.
- **Test Searchable Text:** Resolved test searchable text when prompt not loaded.
- **Embedding API:** Fixed empty test searchable text breaking embedding API.
- **Generate Stream in Explorer:** Switched the explorer suggestion streaming path to use the provider-safe streaming API.
- **File Storage Migrations:** Made file storage migrations idempotent.
- **Rate Limit:** Corrected `get_real_ip` index for `X-Forwarded-For`.
- **Embedding Model Migration:** Only selected id column in embedding model migration to avoid missing dimension column.
- **Embedding_None TypeError:** Fixed embedding_None TypeError by deriving persisted dimension from vector length.
- **Architect Agent UX:** Fixed Architect agent UX improvements and exploration progress trail.
- **Architect Needs Confirmation:** Derived architect needs_confirmation from per-turn block state.
- **Ghost Empty Bubbles:** Prevented ghost empty bubbles after multi-iteration resumed turn.
- **Plan Requirements:** Required mappings in plan, prohibited mid-execution save_plan.
- **Architect Task Progress:** Fixed Architect task progress and added tests.
- **SSO TLS Pinning:** Fixed SSO TLS pinning, redirect context, slug dedup.
- **Alembic:** Rebased SSO migrations onto embedding table revision.
- **SQLAlchemy:** Avoided Organization ORM in metric_sync during old migrations.

### Removed
- **Legacy Parameter Injection:** Removed the legacy `@endpoint(parameters=...)` kwarg-merging approach for parameter injection.
- **Dead ExplorerClient Methods:** Removed dead `ExplorerClient` methods (`validateTree`, `getTreeStats`, path-based `getTopic`) and `TreeValidation` / `TreeStats` types.
- **Unused Code:** Removed dead code and clarified audit-hash docs.
- **TaskProgressList Component:** Removed TaskProgressList component and taskProgressToToolStreams adapter.


## [0.7.1] - 2026-05-07

### Added
- Added `ARCHITECT_TASK_PROGRESS` WebSocket event type for live updates from background workers to the architect chat session, enhancing the Architect agent UX.
- Added a new POST `/endpoints/{endpoint_id}/explore` route backed by a Celery task (`run_exploration_task`) to trigger Penelope exploration via BackendEndpointTarget, enabling external MCP clients to initiate explorations.
- Added Rhesis Agent Skill, allowing external AI interfaces like Claude Code and Cursor to drive the Rhesis platform through the `/mcp` endpoint.
- Added support for `npx skills add rhesis-ai/rhesis` for universal agent installation.
- Added adaptive testing tree endpoints and schemas, providing functionalities to create, import, export, list, and delete adaptive test sets.

### Changed
- **Architect Agent UX:** Implemented significant UX improvements for the Architect agent, including plan progress tracking, enhanced history rendering, and typo-tolerant entity resolution.
- **Explorer:** Renamed adaptive testing to explorer and updated related endpoints, schemas, services, and UI components.
- **Frontend:** Unified exploration progress trail into the streaming bubble, collapsing and hiding the trail after task completion.
- **SDK:** Taught the Architect agent a typo-tolerant entity resolution ladder for improved user experience.
- **MCP Tools:** Updated MCP tool definitions in `mcp_tools.yaml` with new tools (`list_sources`, `explore_endpoint`) and updated descriptions for existing tools (`get_test_result`, `get_test_result_stats`, `generate_test_set`).
- **Embedding Model:** Set `rhesis/rhesis-embedding` as the default embedding model across the codebase.
- **Dependencies:** Split backend dependencies into core and `[all]` extras to slim down the migrate image and decouple Polyphemus from the heavy ML stack.
- **Docker:** Unified backend and worker Dockerfile stages for improved efficiency.

### Fixed
- **Explorer:** Fixed the `delete_explorer_test_set` function to return the response payload, preventing response serialization issues.
- **Architect Agent:** Prevented streaming output bleed across Architect sessions by unsubscribing from the previous session's channel and guarding `ARCHITECT_THINKING` with the session ID.
- **Architect Agent:** Restored the "Done." marker and showed the "Executing" label during task execution in the frontend.
- **Architect Agent:** Fixed the issue where the Accept/Change confirmation UI was leaking onto turns where no tool had actually been blocked.
- **Embeddings:** Fixed empty `searchable_text` during embedding creation by deferring text generation to post-commit.
- **Embeddings:** Skipped embedding queue if the text was unchanged on update.
- **Docker:** Aligned the Docker layout with monorepo uv paths.
- **Garak:** Added index-based corrective backfill for encoding probe notes to address `DecodeMatch` failures.
- **Plan Widget:** Fixed the issue where the plan widget was not being dismissed correctly.
- **Empty Bubbles:** Prevented ghost empty bubbles after multi-iteration resumed turns in the frontend.
- **Save Plan:** Required mappings in the plan and prohibited `save_plan` during the Creating Phase.
- **Embedding Jobs:** Fixed the issue where embedding jobs were not being skipped when the embeddable had no `user_id`.
- **Tests:** Aligned test compose with backend container paths.
- **PermissionError:** Resolved `PermissionError` on logs dir during e2e startup by pre-creating and chowning the `logs/` directory in the backend Dockerfile.


## [0.7.0] - 2026-04-23

### Added
- Introduced Rhesis Architect, an AI agent designed to enhance test suite design and execution capabilities.
- Implemented flexible model selection and execution support, allowing for broader integration of diverse models.
- Added adaptive testing embeddings and diversity-aware suggestions to improve the relevance and quality of test generation.
- Enabled setting default model IDs in user settings during local initialization.
- Enhanced telemetry reliability by adding retry mechanisms with exponential backoff to data exporters.

### Changed
- Temporarily disabled the default embedding model selection feature.

### Fixed
- Resolved issues with model connection endpoint passthrough.
- Corrected synchronization of topic relationships following foreign key updates.
- Improved pipeline reliability and addressed issues with Garak probe-coupled detectors.
- Fixed an issue preventing email notifications from being sent upon test generation completion.
- Updated the exchange rate API URL and enhanced fallback caching logic for improved data retrieval.
- Addressed UUID conversion errors.

### Security
- Patched several vulnerable dependencies identified by security audits.

## [0.6.11] - 2026-04-09

### Added
- Implemented core embedding generation services and tasks for generating and storing vector embeddings, with deduplication and stale embedding cleanup.
- Added automatic source chunking service to persist chunks to the database, with soft-delete and re-chunking support.
- Introduced a lightweight `rhesis-telemetry` package for telemetry foundation.
- Added an AsyncService base class for async/sync task orchestration.
- Implemented a built-in "echo" use case that returns the user's input verbatim without invoking the LLM or consuming any rate-limit quota.
- Added a cancel test run endpoint to revoke Celery tasks and set the status to Cancelled.
- Added mid-flight cancellation via asyncio watchdog.
- Added adaptive testing settings endpoints to manage default endpoint and metric assignments.
- Added "Tests without topic" option in AdaptiveTestingDetail for adaptive testing.
- Added Chunk entity and CRUD operations.
- Added user feedback functionality for adaptive testing suggestion generation.
- Added streaming for suggestion generation and evaluation in adaptive testing.
- Added export functionality for adaptive test sets to create regular test sets.

### Changed
- Replaced chord fan-out with async batch execution engine for test execution.
- Switched Celery worker from prefork to threads pool.
- Enhanced adaptive testing components and UI elements.
- Improved adaptive testing suggestions and metrics.
- Optimized batch execution performance.
- Improved adaptive testing suggestion prompt and generation.
- Improved adaptive testing settings flow and test feedback.
- Streamlined adaptive testing suggestion generation and removed unused functions.
- Enhanced suggestion prompt structure and clarity for adaptive testing.
- Updated default sort order for test retrieval from ascending to descending in adaptive testing.
- Refactored adaptive testing detail and suggestions dialog components.

### Fixed
- Fixed circular import.
- Fixed build metric configs before session closes.
- Fixed concurrent embedding insertion race condition.
- Fixed entity_id to send to Celery to always be a JSON-serializable string.
- Fixed deletion strategy and chunk ownership in chunking service.
- Fixed DB transaction issue in auto_chunk_source.
- Fixed chunk update when source.content is empty.
- Fixed build metric configs before session closes.
- Fixed bugs in batch engine and invoker layer.
- Fixed negative duration on failed test runs.
- Fixed raw HTML parsing in markdown.
- Fixed telemetry tasks binding to redis celery app.
- Fixed telemetry ingestion error logging.
- Fixed file import issues: XLSX/CSV parsing, Turn Config support, test-type mismatch warning.
- Fixed tests that need the status_id parameter.
- Fixed auth manager mock target to `_token_session.post`.
- Fixed misleading default=dict from nullable metadata columns.
- Fixed unique index for active chunks and remove server default.
- Fixed organization deletion of embeddings referencing status before status deletion.
- Fixed imports.
- Fixed thread-safety race in `_get_file_logger`.
- Fixed missing `status_id` migration in embedding table.
- Fixed reference when backfilling `status_id`.
- Fixed tests for Source entity, add tests for Trace and Chunk.
- Fixed all_cancelled falsy check in batch execution.
- Fixed broken tests in invoker layer.
- Fixed RPC close bug and eliminated per-invocation object construction.

### Removed
- Removed misleading "(SIGTERM)" in cancel_test_run docstring.
- Removed duplicate backend rhesis dependency in favor of transitive rhesis[telemetry] via the SDK.


## [0.6.10] - 2026-03-26

### Added
- Added trace metrics evaluation system with Celery tasks for per-turn and per-conversation metric evaluation, including configurable debounce for conversation-level evaluation.
- Added trace review system with human review overrides for traces, turns, and individual metrics, including overall status recalculation.
- Added SQL-level trace metrics aggregation (`get_trace_metrics_aggregated`) replacing Python-side processing for improved query performance.
- Added Trace scope to MetricScope lookup type, enabling metrics to target traces.
- Added `trace_metrics_status_id` column on Trace model for evaluation status tracking.
- Added `trace_reviews` JSONB column on Trace model for storing human review data.
- Added task and comment endpoints for traces via the telemetry router.
- Added trace metrics cache service for caching project metric configurations.
- Added `project.attributes` JSONB column for storing project-level trace metric assignments.

### Changed
- Consolidated review target constants into a `ReviewTarget(str, Enum)` for type safety across test result and trace review systems.
- Consolidated `MetricScope` enum definition, removing duplication between app schemas and task constants.
- Replaced hardcoded entity type strings with `EntityType` enum constants.
- Replaced `datetime.utcnow()` with `datetime.now(timezone.utc)` across trace review and telemetry code.
- Sanitized API error messages in telemetry endpoints to prevent internal details from leaking to clients.
- Refined Celery retry strategy to only retry on transient errors (IOError, ConnectionError, SoftTimeLimitExceeded).
- Added soft and hard time limits to trace evaluation Celery tasks.
- Extracted shared `_prepare_evaluation` helper to reduce duplication in evaluation tasks.
- Decoupled trace enrichment from evaluation into separate services.

### Fixed
- Fixed `recalculate_overall_status` to correctly account for turn overrides in overall pass/fail determination.
- Fixed `rollback_initial_data` to nullify `trace_metrics_status_id` before deleting Status rows, preventing FK constraint violations.
- Fixed multi-turn trace metric filtering to correctly scope metrics.
- Fixed default evaluation model resolution for trace metrics.
- Corrected docstring mismatch for worker cache TTL value.

## [0.6.9] - 2026-03-23

### Added
- Added the ability to delete adaptive testing test sets.
- Added a stats API for test runs and test results, accessible via the SDK.
- Exposed test execution context (test_id, test_run_id, test_configuration_id) in request mapping templates.
- Added an "overwrite" parameter for adaptive testing output generation and evaluation, allowing users to regenerate outputs/evaluations for existing tests.
- Implemented NIST-aligned password hardening with zxcvbn strength scoring, context-specific word blocking, and HaveIBeenPwned breach checks. Minimum password length raised to 12 characters.
- Added an attachments column to the tests grid, displaying the number of attached files.
- Added dedicated documentation pages for importing test sets from CSV/Excel/JSON/JSONL files and from the Garak LLM vulnerability scanner.
- Added a public `format_conversation` API to the metrics module for formatting conversation history.
- Added SendGrid API key and email template ID variables to the service secrets configuration.
- Added evaluate endpoint and UI for adaptive testing.
- Added a GET /test_runs/{id}/metrics endpoint that returns the distinct metric names actually evaluated in a test run.
- Added a public POST /feedback backend endpoint (no auth required).

### Changed
- Improved backend performance by replacing Python-side aggregation with SQL queries, adding database views and indexes, and reducing redundant work per request.
- Refactored metric evaluation process using a strategy pattern for improved flexibility and maintainability.
- Centralized enum constants and fixed migration syntax for test result statuses.
- Updated Celery worker configuration to improve concurrency settings.
- Refactored MetricEvaluator and utility functions for improved configuration handling.
- Moved feedback and polyphemus emails to the backend EmailService.
- Made `format_conversation` public and handle tool-call-only assistant messages.
- Updated password policy UI and error handling to align with new backend policy.
- Replaced ToxicCommentModel with PerspectiveToxicity for do-not-answer and toxicity detection.
- Updated the adaptive testing evaluation process to utilize the MetricEvaluator class.
- Improved format_conversation: public API and tool-call-only message support.
- Refactored metric configuration handling in evaluator.
- Transitioned to strategy pattern for metric evaluation.

### Fixed
- Fixed test run stats display by using `metadata.total_test_runs` for empty-state check.
- Fixed `result_distribution` to count actual test results instead of execution status.
- Fixed "no runs yet" flicker on test-runs page.
- Fixed the issue where calculating the pass rate for a test run relied on `first()` returning the correct `Status` record.
- Fixed welcome email not being sent on email/password and magic link sign-up.
- Fixed metadata rendering in multi-turn metric evaluation.
- Fixed the filter layout on the metrics overview page.
- Fixed counts including soft-deleted records.
- Fixed MCP auth to use the system default model.
- Fixed onboarding StaleDataError caused by RLS session variable loss after db.commit().
- Fixed tests grid random reordering with stable secondary sort.
- Fixed a bug where advanced filters showed metrics from all linked behaviors, not just those evaluated in the current test run.
- Fixed a bug where selecting a metric produced 0 results because the name from behavior_metric_association did not match the JSONB key used at evaluation time.
- Fixed a bug where the format_number filter was never registered, causing a Jinja2 FilterError on every render.
- Fixed a bug where the backend `SessionMiddleware` was still referencing `AUTH0_SECRET_KEY`.
- Fixed a bug where the test_run_id metadata was not being added to TasksAndCommentsWrapper in TestResultDrawer.
- Fixed a bug where the ToxicCommentModel was not being substituted with PerspectiveToxicity in the SDK.
- Fixed a bug where the test_run_id metadata was not being added to TasksAndCommentsWrapper in TestResultDrawer.
- Fixed a bug where the Notion integration link was pointing to the external integrations page.
- Fixed a bug where the backend `SessionMiddleware` was still referencing `AUTH0_SECRET_KEY`.
- Fixed a bug where the test_run_id metadata was not being added to TasksAndCommentsWrapper in TestResultDrawer.

### Removed
- Removed Assignee and Owner from Test Run Configuration.
- Removed obsolete test_metric.py script.
- Removed temporary debug tooling for onboarding emails.

### Security
- Implemented dedicated SESSION_SECRET_KEY to adhere to the cryptographic key separation principle.
- Prevented fallback session secret in production.
- Hardened password policy with NIST-aligned guidelines.
- Updated vulnerable dependencies, including `next`, `PyJWT`, `pyasn1`, `orjson`, `tornado`, `langgraph`, and `mcp-atlassian`.


## [0.6.8] - 2026-03-12

### Added
- Added multi-target review annotations for test runs (turns, metrics, test results). Reviews can now override test metrics and turns, updating the test result status.
- Added @mention support in review comments, allowing users to mention metrics and turns.
- Added dynamic probe generation for garak LLM vulnerability scanner, enabling runtime prompt generation based on metadata.
- Added per-turn metadata, context, and tool_calls to conversation evaluation, enhancing conversational metrics.
- Added pagination, search, and filters to the projects list for improved project management.
- Added scheduled Day 1, Day 2, and Day 3 onboarding emails to guide new users.
- Added `@metric` decorator and connector protocol for SDK-side metric evaluation, enabling client-side metric execution.
- Added JSON logging support with `python-json-logger` for structured log analysis.
- Added configurable message size limit, idle timeout, and rate limiting to the WebSocket connector for enhanced security.

### Changed
- Renamed the default Penelope goal metric from `penelope_goal_evaluation` to `goal_achievement` for better alignment with the SDK.
- Refactored review override logic into a dedicated service module for improved maintainability.
- Refactored backend to use standard Python logging configuration instead of a custom logger.
- Upgraded garak LLM vulnerability scanner to v0.14.0 with Python 3.12 support.
- Made SDK model generation async-first for improved performance.
- Improved metric selection dialog with auto-focus search, comprehensive metric fetching, and consistent chip display.
- Converted RhesisLLM and VertexAILLM to async-first models with aiohttp integration.
- Updated TestRunHeader, TestsList, and overview tab to use effective status reflecting review overrides.
- Updated the WebSocket connector to decouple the endpoint from project/environment binding, enhancing flexibility.
- Renamed the Penelope documentation section to "Conversation Simulation" for clarity.

### Fixed
- Fixed an issue where test set execute button was disabled for manually created test sets.
- Fixed auto-configure to preserve mappings when LLM correction omits them.
- Fixed an issue where turns without criteria were not displaying pass/fail labels.
- Fixed a bug where the backend was not guarding against None in `_compute_review_state`.
- Fixed an issue where body styles were not restored on unmount during resize drag.
- Fixed an issue where the LLM correction call could overwrite valid mappings from the initial analysis.
- Fixed an issue where tests env vars were overwritten with .env values during the import chain.
- Fixed a bug in Python 3.12 where `str(Enum)` formatting produced unexpected output in tool descriptions.
- Fixed a bug where `renderMentionText` could not access the theme.
- Fixed an issue where the email scheduling was not working correctly.
- Fixed a bug where `add_message()` was storing the caller's dict by reference.
- Fixed an issue where duplicate project names were not disambiguated.
- Fixed an issue where metric scope filter was not working correctly.
- Fixed an issue where the logger configuration was being called multiple times.
- Fixed an issue where the logger was not set during application lifespan.
- Fixed an issue where the frontend was using null for ProjectsQueryParams.$filter type.
- Fixed an issue where the frontend was using string-sliced keys for context list items.
- Fixed an issue where the frontend was using invalid tool_calls data in deepeval test.
- Fixed an issue where the frontend was using emoji linter violation for penelope icon.

### Security
- Resolved 21 Dependabot security vulnerabilities by upgrading dependencies and adding npm overrides.
- Upgraded `langgraph-checkpoint` to 4.x to address CVE-2026-27794 (pickle deserialization RCE).


## [0.6.7] - 2026-03-05

### Added
- Added multi-file attachment support for tests, traces, and playground.
- Added file upload and removal functionality to the frontend for tests.
- Added file format filters and trace file linking for endpoint invocations.
- Added file upload support to the `/chat` endpoint.
- Added file attachment UI to Playground chat.
- Added file download functionality to `FileAttachmentList` and `MessageBubble`.
- Added file attachment support to multi-turn tests in Penelope.
- Added file attachment support to SDK entities.
- Added JSON and Excel file upload support to the Playground.
- Added metadata and context as collapsible sections in the Test Run detail view.
- Added trace drawer and file sections to the Test Run detail view.
- Added required field validation to the metric creation form.
- Added Azure AI Studio and Azure OpenAI provider support.
- Added optional parameters for `api_base` and `api_version` to LiteLLM and its derived classes.

### Changed
- Renamed file data field from `content_base64` to `data` for consistency.
- Moved the file attachment button inside the text input in Playground chat.
- Enhanced the Test Run detail view with improved UI and information display.
- Updated Node.js version to 24 in CI configurations and Dockerfiles.
- Updated SDK to use `exclude_none=True` in `BaseEntity.push()`

### Fixed
- Fixed an issue where `test_set_type_id` was missing when creating test sets from the manual writer.
- Fixed manual test writer test set association and navigation issues.
- Fixed focus loss in metric evaluation steps TextFields.
- Fixed an issue where lazy-load failures occurred in mixin relationship properties after deletion.
- Fixed an issue where raw db.query() was used in update_test_set_attributes.
- Fixed the file migration to rebase on the litellm provider migration.
- Fixed TypeScript errors in model providers and test creation.
- Fixed an issue where Jinja file filters returned JSON strings instead of Python objects.
- Fixed a test key mismatch in output_providers and results.
- Fixed an issue where `polyphemus_access` could be null in user settings.
- Fixed an issue where the websocket tests hung due to an incorrect message size limit.
- Fixed metric test data factories to include required `score_type` fields.
- Fixed an issue where the Markdown component crashed when endpoint responses contained JSON objects.
- Fixed an issue where `test_type_id` was overwritten on test update.
- Fixed an issue where `test_set_id` was present in the TestBase schema.
- Handled optional `prompt_id` in test components.

### Removed
- Removed the `[DEBUG]` prefix from API error logs.


## [0.6.6] - 2026-03-02

### Added
- Added explicit `min_turns` parameter for early stop control in tests.
- Added `min_turns` and `max_turns` support to import/export and synthesizer features.
- Added test association methods (`add_tests()`, `remove_tests()`) to the SDK's `TestSet` class for bulk test linking.
- Added client-side pagination to the metrics grid in the frontend.

### Changed
- Replaced the maximum turns input in the frontend with a turn configuration range slider, allowing users to set both `min_turns` and `max_turns`.
- Standardized naming: `max_iterations` has been renamed to `max_turns` across the backend, SDK, and documentation to reflect the actual semantics of conversation turns.
- Updated the frontend to use an 80% default for `min_turns` in the test detail slider, matching the backend/Penelope default when `min_turns` is not explicitly set.
- Improved turn budget awareness and deepening strategies in Penelope, ensuring every turn contributes substantive testing value.
- Refactored Penelope's orchestration to simplify the codebase and improve evaluator voice.

### Fixed
- Fixed an issue where the goal judge was creating spurious turn count criteria, leading to incorrect test failures.
- Fixed premature stopping issues in Penelope by decoupling goal-impossible conditions from `min_turns` and clarifying turn budget.
- Fixed a bug where metric updates could overwrite existing data with null values.
- Fixed focus loss and stale save button issues in the metric editor in the frontend.
- Fixed an issue where conversational metrics were not receiving the `conversation_history`, causing errors.
- Fixed metrics page pagination to show all backend type tabs, even with a large number of metrics.
- Fixed an issue where the conversational judge was incorrectly counting turns.
- Fixed an issue preventing early stopping before reaching `max_turns`.
- Fixed an issue where the push() method was discarding the backend response, leaving metric.id as None after creation.
- Fixed max-turns stop reason detection to check for "maximum turns" instead of the stale "max iterations" string.

### Removed
- Removed unnecessary indirection layers in Penelope's orchestration, simplifying the codebase.


## [0.6.5] - 2026-02-26

### Added
- Added core Polyphemus integration, including service delegation tokens, access control system with request/grant workflow, database migrations, Polyphemus-aware model resolution, and email notification template for access requests.
- Added frontend support for Polyphemus model access including access request modal and API route, model card UI states, Polyphemus provider icon and logo, and user settings interface with `is_verified` field.
- Added conversation-based tracing across SDK, backend, and frontend, linking multi-turn conversation interactions under a shared `trace_id` using a `conversation_id` field. This enables tracing entire conversations as a single logical unit.
- Added turn labels on edges and slider marks in graph view for conversation traces.
- Added a refresh button to trace filters.
- Added a full view button to the graph timeline.
- Added per-turn conversation I/O and first-turn trace linking to reconstruct multi-turn conversations from span data.
- Added resizable width to trace detail drawer.

### Changed
- Aligned backend defaults with SDK by using `rhesis/rhesis-default` instead of `vertex_ai/gemini-2.0-flash` for generation and evaluation models. Deployments can still override via `DEFAULT_GENERATION_MODEL` and `DEFAULT_EVALUATION_MODEL` environment variables.
- Improved traces UI with clickable responses and filter cleanup.
- Improved conversation detection and time formatting in traces UI.
- Improved traces UI with clickable responses and filter cleanup.
- Updated auth tests for PyJWT migration.
- Updated organization test to expect Polyphemus model creation.
- Replaced process-local conversation linking caches with a `ConversationLinkingCache` class backed by synchronous Redis (db 3), falling back to in-memory when Redis is unavailable.
- Generalized edge handle routing by direction in the trace graph view.

### Fixed
- Fixed OAuth callback URL host header poisoning. Rewrote `get_callback_url()` to never derive the callback URL from the untrusted HTTP Host header.
- Fixed Polyphemus configuration and clarified AI model configuration and default values.
- Fixed ConversationalJudge missing `id` attribute.
- Fixed security dependency vulnerabilities by updating dependencies like `cryptography`, `pillow`, `fastmcp`, `langchain-core`, `virtualenv`, and `mammoth`. Migrated from `python-jose` to `PyJWT`.
- Fixed fragile password redaction that broke when `SQLALCHEMY_DB_PASS` was unset.
- Fixed test config generation to use system default model.
- Fixed infinite loop in notification-dependent `useEffect` hooks.
- Fixed deduplication of traces by `trace_id` in list endpoint.
- Fixed bidirectional edges sharing connection points in trace graph view.
- Fixed missing `test_set_type` on creation and enforced type-matching assignment.
- Fixed the issue where the system default model was not being used for test config generation.
- Fixed the issue where the `ConversationalJudge` was missing the `id` attribute.
- Fixed the issue where the test set type was not being inferred correctly from imports.
- Fixed the issue where the `FROM_EMAIL` environment variable was being used for access review emails.
- Fixed the issue where the response model was not being restored on the settings endpoint.
- Fixed the issue where the token and comment tests were failing.
- Fixed the issue where the test config generation was not using the system default model.
- Fixed the issue where the test set type was not being added to the adaptive testing service and test data.

### Removed
- Removed `python-jose` dependency from worker and polyphemus.

### Security
- Addressed subgroup attack due to missing validation for SECT Curves by updating `cryptography` to >= 46.0.5 (CVE-2026-26007).
- Addressed out-of-bounds write on PSD images and write buffer overflow on BCn encoding by adding `pillow` >= 12.1.1 (CVE-2026-25990, CVE-2025-48379).
- Addressed DNS rebinding protection not enabled by default by updating `mcp` to >= 1.23.0 (CVE-2025-66416).
- Addressed RCE in "json" mode of JsonPlusSerializer by adding `langgraph-checkpoint` >= 3.0.0 (CVE-2025-64439).
- Replaced `python-jose[cryptography]` with `PyJWT>=2.10.0`, eliminating the transitive `ecdsa` dependency which has an unpatched Minerva timing attack vulnerability (CVE-2024-23342).
- Addressed DoS in Schema.load(many) by adding `marshmallow` >= 3.26.2 (CVE-2025-68480).
- Addressed TOCTOU vulnerabilities in directory creation by adding `virtualenv` >= 20.36.1 (CVE-2026-22702).
- Addressed directory traversal vulnerability by adding `mammoth` >= 1.11.0 (CVE-2025-11849).
- Addressed SSRF via image_url token counting by updating `langchain-core` to >= 1.2.11 (CVE-2026-26013).
- Redacted request/response body from Polyphemus provider logs to prevent leaking conversation content and PII.
- Redacted database and redis credentials from logs.


## [0.6.4] - 2026-02-18

### Added
- **Auto-Configure Endpoint Service:** Added AI-powered auto-configuration that analyzes reference material (curl commands, API docs) and generates Rhesis request/response mappings.
- **Test Explorer Feature:** Introduced a new "Test Explorer" page and layout for exploring test sets configured for adaptive testing.
- **Adaptive Testing API Endpoints and Service:** Re-added adaptive testing router with endpoints for listing adaptive test sets, fetching full tree, tests-only, and topics-only views.
- **Create Topic Endpoint and UI Button:** Added POST /adaptive_testing/{id}/topics endpoint that delegates to create_topic_node. Wire up an "Add Topic" dialog in the frontend tree panel so users can create topics from the UI.
- **Create Test Endpoint and UI:** Added POST /{id}/tests endpoint, create_test_node service, AddTestDialog frontend component.
- **Update Test Endpoint and Edit Dialog:** Added update_test_node service, PUT /{id}/tests/{test_id} endpoint, and EditTestDialog frontend component.
- **Delete Test Endpoint and Confirmation Dialog:** Added delete_test_node service, DELETE endpoint, and frontend delete button with confirmation dialog.
- **Update Topic Endpoint with Rename Support:** Added PUT /adaptive_testing/{id}/topics/{path} endpoint that renames a topic's current level name and cascades to all children and tests.
- **Create Adaptive Test Set Endpoint and UI:** Added endpoints and UI for creating adaptive test sets.
- **Generate Outputs Backend:** Added generate_outputs_for_tests service to invoke endpoint per test, and a POST generate-outputs route and request/response schemas.
- **Generate Outputs UI:** Added Generate outputs dialog with endpoint picker and submit flow.
- **Metric Selection Functionality:** Introduced metric selection functionality in AdaptiveTestingDetail component.

### Changed
- **Unified Model Environment Variables:** Consolidated model environment variables to a unified format (provider/model_name).
- **Standardized Terminology:** Consistently use 'language model' instead of 'llm model' and 'embedding model' instead of 'llm embedding model'.
- **Adaptive Testing:** Enhanced adaptive testing features with improved topic handling, test tree ID management, and validation methods.
- **Adaptive Testing:** Implemented drag-and-drop functionality to move tests between topics in the Test Explorer.
- **Adaptive Testing:** Implemented full CRUD operations for tests and topics in the Test Explorer.
- **Adaptive Testing:** Enhanced TestTree and generator integration with BaseLLM and LLMGenerator classes.
- **Adaptive Testing:** Updated TestTree to include topic markers in test sets.
- **Adaptive Testing:**  Enhanced output generation with concurrent endpoint invocations using asyncio.
- **Adaptive Testing:**  Migrated from requests to httpx for async support in RestEndpointInvoker.
- **Adaptive Testing:**  Use per-task db sessions in generate_outputs_for_tests.
- **Adaptive Testing:**  Allow adding test without topic.

### Fixed
- **Multi-Turn Metrics Evaluation:** Fixed issue where additional three-tier metrics were not evaluated during live multi-turn test execution.
- **Auto-Configure:** Resolved UnmappedClassError in tests and addressed PR review comments, including schema updates, SSRF protection, and auth token substitution.
- **Endpoint Creation:** Auto-assign active status on endpoint creation.
- **Duplicate Endpoint Naming:** Fixed duplicate endpoint naming to increment correctly (Copy) → (Copy 2) → (Copy 3).
- **Infinite Loop in useFormChangeDetection:** Removed initialData object reference from useEffect deps to prevent re-render loop.
- **Null Endpoint Statuses:** Set null endpoint statuses to active.
- **Test Explorer:** Filter tests by exact topic match only.
- **Adaptive Testing:** Fixed get_all_parents returning strings instead of TopicNodes.
- **Adaptive Testing:** Ensure InputLabel shrinks for topic selection in AdaptiveTestingDetail component.

### Removed
- **Test Explorer Feature:** Removed the original Test Explorer feature, replaced by the Adaptive Testing section.
- **Adaptive Testing:** Removed adaptive testing router, schemas, and service.
- **Adaptive Testing:** Removed profanity dependency from adaptive testing.


## [0.6.3] - 2026-02-12

### Added
- Added split-view playground and test creation from conversations, including endpoints, service layer, and frontend drawer with LLM-extracted pre-filled fields for both single-turn and multi-turn tests. (#1321)
- Added file import for test sets with multi-step API (analyze, parse, preview, confirm), supporting CSV, JSON, JSONL, and Excel formats with column mapping and user-friendly error handling. (#1319)
- Added server-side filtering to test sets grid with column filters for name, type, creator, and tags.
- Added rescore, last_run, and metric management to TestSet in SDK. (#1316)
- Added user-configurable embedding model settings, including a new API endpoint, user preferences, and utility functions. (#1297)
- Added output providers and re-scoring pipeline, including a rescore API endpoint and service. (#1311)
- Added last-run endpoint for retrieving the most recent completed test run summary. (#1311)
- Added native authentication system to replace Auth0, including email verification, password reset, and magic link. (#1283)
- Added multi-dimension embedding storage system with dedicated Embedding table and pgvector support. (#1237)
- Added development environment with hot reload support. (#1269)

### Changed
- Replaced Auth0 with native authentication system. (#1283)
- Replaced the default generation model from vertex_ai/gemini-2.0-flash to rhesis/default. (#1279)
- Enhanced test execution with mode and metrics parameters in SDK. (#1316)
- Enhanced embedding table with multi-dimension support and full-text search. (#1237)
- Improved error messages for model configuration and worker issues. (#1279)
- Improved Docker build resilience with apt-get retry logic. (#1277)
- Refactored authentication migrations to be idempotent and comprehensive. (#1283)
- Refactored SDK to use flat schema for batch generation and repack to nested. (#1315)
- Unified magic link as sign-in and sign-up flow. (#1283)
- Updated Docker images and tmpfs configurations in integration tests.
- Updated integration test configurations to use new ports for PostgreSQL and Redis.

### Fixed
- Enforced newline-separated steps in synthesizer instructions.
- Restored copy button on assistant messages.
- Passed test set type through file import flow.
- Added session ownership, thread safety, and limits to file import.
- Eliminated mapping UI flicker on auto-advance during file import.
- Aligned tests with bulk_create_tests return type.
- Handled optional dimension and demographic in create_prompt.
- Resolved pytest warnings in SDK test suite. (#1316)
- Addressed code review issues in execution pipeline. (#1316)
- Corrected mirror.gcr.io image paths for postgres and redis. (#1277)
- Fixed table name and query in migration email script. (#1283)
- Fixed open redirect via exact domain validation in authentication. (#1283)
- Fixed bulk test creation performance for large garak imports. (#1272)
- Fixed the issue where re-score retries were silently falling back to live execution. (#1316)
- Fixed the issue of raising AttributeError when TestRuns.pull returns None. (#1316)
- Fixed the issue of parameter shadowing in rescore_test_run. (#1316)
- Fixed the issue of deprecated datetime.utcnow() with datetime.now(timezone.utc) in output providers. (#1316)
- Fixed the issue of reusing shared APIClient in _resolve_metrics instead of per-call instantiation. (#1316)
- Fixed the issue of using valid UUIDs for TestResultOutput construction. (#1316)
- Fixed the issue of importing statements and mock patch paths. (#1297)
- Fixed the issue of alembic downgrade migration. (#1310)
- Fixed the issue of multiple head revisions in alembic migration files. (#1237)
- Fixed the issue of using server_default and add nano_id unique index. (#1237)
- Fixed the issue of uselist=True to embeddings relationships. (#1237)
- Fixed the issue of adding Embedding EntityType to migration. (#1237)
- Fixed the issue of BetterTransformer optimization and upgrade to CUDA base image. (#1279)
- Fixed the issue of uv.lock to include optimum package dependencies. (#1279)
- Fixed the issue of validating generation model and improve error messages for test config and MCP. (#1279)
- Fixed the issue of including actual error details in API error responses. (#1279)
- Fixed the issue of preventing rh delete from removing manually created containers. (#1279)
- Fixed the issue of clearing validation warnings when models are no longer defaults. (#1279)
- Fixed the issue of updating assertion to match detailed error messages. (#1279)
- Fixed the issue of adding default uvicorn start for docker/integration tests. (#1273)
- Fixed the issue of moving test-set associations outside the loop to fix O(n²) behavior. (#1272)
- Fixed the issue of caching Status and TypeLookup entities during bulk operations. (#1272)

### Removed
- Removed Auth0 dependency. (#1283)
- Removed embedding dimensions from user settings. (#1297)
- Removed local-style backend test workflow file.


## [0.6.2] - 2026-02-05

### Added
- Added a Playground for interactive endpoint chat via WebSocket, accessible under the Testing section. This includes:
    - Real-time WebSocket communication for conversational endpoint testing.
    - Chat message handling (CHAT_MESSAGE, CHAT_RESPONSE, CHAT_ERROR).
    - `usePlaygroundChat` hook for managing chat state and conversation IDs.
    - TraceDrawer integration for viewing endpoint response traces.
    - Trace linking from assistant message bubbles to trace details.
    - A "Playground" button on the endpoint detail page to pre-select the endpoint in the Playground.
    - Markdown rendering in playground chat bubbles.
    - Copy button to playground message bubbles.
- Added Jira ticket creation from tasks via MCP integration.
- Added display of creation dates for tests and test sets in the UI.
- Added `./rh dev` command for local development setup, including commands for starting and managing backend, frontend, chatbot, docs, worker, and polyphemus services.
- Added `lm-format-enforcer` as a new provider.

### Changed
- Increased SDK function timeout from 30s to 120s (configurable via `SDK_FUNCTION_TIMEOUT` env var).
- Increased SDK connector ping interval/timeout defaults (60s/30s) with `RHESIS_PING_INTERVAL` and `RHESIS_PING_TIMEOUT` env vars.
- Standardized `session_id` as the canonical name for conversation tracking in the chat handler.
- Enhanced WebSocket retry mechanism for robustness, including increased reconnect attempts, a max reconnect delay cap, a manual reconnect method, and page visibility detection for reconnecting.
- Made Jira space selection optional at tool creation.
- Enforced required metadata for GitHub and Jira tool connections.
- Improved local development commands and help output for `./rh dev`.

### Fixed
- Fixed Redis URL configuration to check `BROKER_URL` first for consistency.
- Reduced Redis reconnection log noise by using DEBUG level.
- Fixed WebSocket ping timeouts by running synchronous endpoint functions in a thread pool.
- Fixed context variable propagation to worker threads for trace linking.
- Fixed connector test isolation issues.
- Fixed soft delete filtering in connector services by using QueryBuilder.
- Fixed issue where only sessionId was reset when switching endpoints in the Playground; now all state is cleared.
- Fixed client method to create-ticket-from-task service.
- Fixed issue where users could not execute test configs from other users within the same organization.
- Updated chat handler tests to use `session_id`.

### Removed
- Removed unused `mcp_connect` file.

### Security
- Upgraded protobuf to >=6.33.5 (fixes CVE-2026-0994: JSON recursion depth bypass).
- Upgraded python-multipart to >=0.0.22 (fixes CVE-2026-24486: arbitrary file write).


## [0.6.1] - 2026-01-29

### Added

- Integrated Garak LLM vulnerability scanner for automated security testing. Features include GarakDetectorMetric for evaluating responses using Garak detectors, GarakProbeService for enumerating probes with taxonomy mapping, import UI with probe selection, test set to metric association table, and 12 built-in detector metrics (MitigationBypass, Continuation, Toxicity, etc.). Supports multi-strategy dynamic prompt extraction for comprehensive probe coverage. (#1190)
- Added two-level Redis caching (memory L1 + Redis L2) for Garak probe enumeration with background pre-warming on startup for instant API responses. Includes graceful degradation when Redis is unavailable. (#1202)
- Implemented 3-level metrics hierarchy for test execution. Execution-time metrics now override test set and behavior metrics, with MetricsSource enum (behavior, test_set, execution_time) for tracking. Added RerunTestRunDrawer component for re-running tests with metric source selection. (#1206)
- Added separate MCP Jira and Confluence provider integrations with stdio transport support, replacing the combined Atlassian provider. Each provider has dedicated credential fields for URL, username/email, and API token. (#1197)
- Added MCP GitHub repository retrieval with repository scope configuration, URL import tab for direct links, and provider-agnostic support for importing resources from URLs. (#1148)
- Added MCP observability with ObservableMCPAgent featuring OpenTelemetry tracing, dynamic agent selection based on RhesisClient availability, and @endpoint decorator support for MCP service functions. Includes DisabledClient pattern for environments without observability credentials. (#1102)
- Added context and expected response fields to test run detail view, displaying context array as bullet points and expected response in the test result overview tab. (#1201)
- Added Model entity with provider auto-resolution (accepts provider name string instead of UUID), user settings management for default models, and get_model_instance() for converting to BaseLLM. Includes ModelRead schema to exclude sensitive API keys from responses. (#1132)

### Changed

- Refactored metrics context validation to SDK. Metrics requiring context now return visible failure results with unified error messages instead of being silently skipped. (#1200)
- Upgraded FastAPI and Starlette to latest versions. (#1175)
- Upgraded security-related dependencies to address vulnerabilities. (#1174)
- Refactored telemetry infrastructure for improved observability. (#1125)

### Fixed

- Fixed migration CardinalityViolation error by using IN instead of = for multi-row subquery in type_lookup table queries. (#1207)
- Added Rust build dependencies to Dockerfile.dev for garak's base2048 dependency compilation. (#1198)
- Optimized Docker image by using CPU-only PyTorch, removing ~2.8GB of CUDA/nvidia packages. Image size reduced from 3.38GB to 2.60GB with Garak support. (#1196)
- Fixed connector disabled state handling with RHESIS_CONNECTOR_DISABLE environment variable support. Backend and chatbot now default to DisabledClient when project_id is not set. (#1168)
- Separated API client from observability client to fix initialization issues. RhesisClient.from_environment() now gracefully falls back to DisabledClient when credentials are missing. (#1155)
- Fixed backend test cleanup by combining all database operations into a single transaction and adding proper asyncio.CancelledError handling in ConnectionManager. (#1142)
- Updated langchain-core to 1.2.5 and urllib3 to 2.6.3 to address security vulnerabilities. (#1160)
- Updated aiohttp to fix compatibility issues. (#1164)
- Updated various packages to fix issues. (#1162)

### Removed

- Removed legacy document upload system in favor of source-based architecture. Updated tests to use file instead of deprecated document parameters. (#1169)



## [0.6.0] - 2026-01-15

### Added
- Added comprehensive OpenTelemetry integration for enhanced observability, including traces, filtering, and visualization in the UI.
- Added Chatbot Intent Recognition feature.
- Added Github MCP Provider.

### Changed
- Improved MCP connection stability and added multi-transport support.
- Integrated test execution into the organization onboarding process.
- Improved Dockerfile.dev for faster builds with better layer caching and dependency installation.

### Fixed
- Resolved Cloud Run deployment issues related to port configuration, image caching, and UV detection.


## [0.5.4] - 2025-12-18

### Added
- Added a new Polyphemus provider with schema support. This allows users to connect to and interact with Polyphemus data sources, leveraging schema information for improved data handling and validation. (#1046)


## [0.5.3] - 2025-12-11

### Added
- Added unique constraint to `nano_id` columns in the database.
- Added endpoint test functionality for connection testing.
- Added multi-turn test support in manual test writer.

### Fixed
- Fixed MCP authentication errors and improved related UX.
- Improved MCP error handling and reporting.
- Separated execution status from test results in notification emails.

### Changed
- Improved MCP usability.


## [0.5.2] - 2025-12-08

### Changed

- fix(dashboard): remove invalid fields from activities response (#1017)
- fix: remove permission restrictions from entity routes (#1015)
- Add Test Connection Tool (#971)



## [0.5.1] - 2025-12-04

### Added
- Modernized dashboard with MUI X charts and activity timeline.
- Added support for OpenRouter provider.
- Added "Is Verified" field to user profiles.

### Changed
- Increased exporter timeout from 10 to 30 seconds.
- Optimized Dockerfile build and added uv link mode for faster development.

### Fixed
- Fixed connector output mapping to properly support message fields.
- Fixed issues with backend execution RPC and improved UI.
- Fixed metric creation to support both SDK and frontend approaches with proper field handling.


## [0.5.0] - 2025-11-27

### Added
- Added Tool Source Type to allow specifying the origin of tools.
- Added bidirectional SDK connector with intelligent auto-mapping for seamless integration.
- Added in-place test execution without worker infrastructure for faster testing.
- Added database persistence for onboarding progress.

### Changed
- Implemented multi-turn conversation preview and improved generation flow for better user experience.
- Implemented comprehensive multi-turn test support, including creation, listing, and execution.
- Improved synthesizers for enhanced performance and functionality.
- Refactored Base Entity for improved code structure and maintainability.
- Updated MCP Tool Database for enhanced data management.
- Implemented Tool Configuration Frontend for easier tool management.
- Updated test generation endpoint for multi-turn tests.
- Updated Models List for Providers.

### Fixed
- Fixed template rendering issues.
- Fixed multi-turn test generation response format.
- Fixed migration backend tests.
- Fixed MCP Tool arguments.
- Fixed logging and error messages in routes/services for improved debugging.
- Fixed Docker Compose configuration for production readiness.
- Fixed multi-turn test creation and listing issues.
- Fixed incorrect columns in test set download.
- Fixed test failures and improved schema design.
- Fixed SDK tests.
- Fixed generate test config endpoint.
- Fixed telemetry deployment issues.
- Fixed: Remove Logout Button In Local.


## [0.4.3] - 2025-11-17

### Added
- Implemented centralized conversation tracking for multi-turn conversations. This allows for improved context management and more seamless user experiences in conversational flows. (#856)


## [0.4.2] - 2025-11-13

### Added
- Added support for multi-turn tests, including configuration validation, max turns slider (1-50 range), and test type detection.
- Added 5 Rhesis conversational metrics with database migration.
- Added 6 conversational metrics to initial data.
- Added tags and comments infrastructure for sources.
- Added scenarios feature.
- Added generic MCP (Model Control Plane) integration endpoints, including user model configuration and a general query endpoint.
- Added `metric_scope` field to support single-turn/multi-turn test applicability.
- Added a procedure to delete user and organization data.
- Added local development setup with Docker Compose and enhanced command-line interface.
- Added environment-based URL configuration.

### Changed
- Refactored test executors using the Strategy Pattern.
- Refactored local initialization functions and updated API token.
- Refactored MCP service to use `MCPAgent`'s `Union[str, BaseLLM]` support.
- Refactored MCP prompts to Jinja2 templates.
- Implemented settings caching and auto-persistence.
- Simplified multi-turn test executor to preserve Penelope trace as-is.
- Updated email sender name format for SendGrid SMTP.

### Fixed
- Improved multi-turn test metrics serialization and frontend display.
- Resolved Penelope dependency path issues in Docker builds.
- Restored backward compatibility imports in `test_execution.py`.
- Resolved remaining test failures.
- Resolved dataclass serialization error with documents.
- Ensured context headers are forwarded and added secure auth token field.
- Fixed welcome email recipient by adding configurable regex patterns for exclusions.
- Sanitized auth tokens and headers in logs.
- Fixed an issue where `user_id` was not being passed to `crud.get_endpoint` in `BackendEndpointTarget`.

### Removed
- Removed `Mixed` test set type.


## [0.4.1] - 2025-10-30

### Added
- Added SDK metrics sync utility and migration to synchronize metrics data with the SDK.
- Added iteration context support to test generation, allowing for more context-aware test creation.
- Added telemetry instrumentation with detailed documentation and security measures using OpenTelemetry.
- Added Alembic migration for merging telemetry and Rhesis models.
- Added source ID tracking to tests generated from documents.
- Added Error status for test results without metrics.
- Added founder welcome email for new user sign-ups.
- Added optional test set name parameter for test generation.
- Added default Rhesis model to all existing organizations and set it as default for new users.
- Added `is_protected` field to Model schema to prevent editing/deletion of system models.
- Added cascade-aware restoration service for soft-deleted entities.
- Added API key authentication with user-based rate limiting.
- Added Insurance Chatbot endpoint to initial data load.
- Added execution errors display to email notifications.
- Added source-specific statuses to migration.
- Added global 404 and 410 error handling with restore functionality.
- Added API to return HTTP 410 for soft-deleted entities.

### Changed
- Improved metric evaluation concurrency with retry and timeout handling.
- Improved welcome email template.
- Improved AI-based test generation with enhanced UI and backend support.
- Improved test configuration generation with project context and database integration.
- Enhanced user activity tracking with telemetry integration.
- Enhanced task operations with telemetry tracking.
- Replaced document uploads with `source_ids` in test generation.
- Renamed provider types 'together' to 'together_ai' and 'meta' to 'meta_llama'.
- Refactored metrics adapter to use SDK MetricFactory directly and simplify the integration.
- Refactored sources to replace `include` parameter with dedicated endpoint for content.
- Updated Rhesis model naming and descriptions.
- Updated supported file types for source extraction.
- Updated email notifications to display accurate execution time.
- Updated /generate/content endpoint to Vertex AI.
- Updated test configuration generation to clarify behavior selection.
- Updated Source schema to match model structure.
- Updated user settings update logic in database migrations.
- Updated telemetry instrumentation with metadata sanitization.
- Updated ScoreEvaluator to use passing_categories instead of reference_score.
- Updated prepare_metric_configs to accept Metric models.
- Updated evaluator to accept Metric models directly, eliminating conversion layer.
- Updated user and organization ID handling in analytics tables.
- Updated telemetry middleware to clean up whitespace.
- Updated database credentials in documentation.
- Updated migration order to follow main branch migrations.
- Updated SDK to support both plain and OpenAI-wrapped JSON schemas.
- Updated Rhesis model as default for users without configured defaults.
- Updated Rhesis SVG logo for default model icon.
- Updated source_ids from UUID list to SourceData objects.
- Updated source_metadata to remove uploader and timestamp duplication.

### Fixed
- Fixed line length and unused variable linting issues.
- Fixed Docker cache from staling migration files.
- Fixed type lookup descriptions.
- Fixed path collision with alembic package.
- Fixed whitespace in telemetry middleware.
- Fixed config generator to accept user defined model.
- Fixed OAuth session persistence in local development.
- Fixed failing tests and refactored to use fixtures over mocks.
- Fixed tasks referencing statuses during rollback_initial_data.
- Fixed custom title not overriding filename in source upload.
- Fixed auth function.
- Fixed endpoint project reference to match renamed project.
- Fixed critical bugs in endpoint processing and chatbot deployment.
- Fixed email test results inconsistency.
- Fixed pydantic v2 deprecation warning.
- Fixed use of proper db session in recycle endpoints.
- Fixed missing comments relationship to User model.
- Fixed duplicate source_id column from test table.
- Fixed tasks referencing statuses during rollback_initial_data.
- Fixed handle tasks referencing statuses during rollback_initial_data.
- Fixed handle categorical metrics in SDK adapter and legacy tests.
- Fixed security vulnerabilities in metric test functions.
- Fixed security vulnerabilities in recycle endpoints.
- Fixed security vulnerability where password was not redacted from SMTP config logs.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where auth_type was not set if auth_token was not successfully loaded.
- Fixed security vulnerability where normalized email attribute was not used instead of deprecated email.
- Fixed security vulnerability where protected model updates were not allowed when values didn't change.
- Fixed security vulnerability where protected system models were not prevented from being edited.
- Fixed security vulnerability where protected system models were not prevented from being deleted.
- Fixed security vulnerability where organization filtering was not enforced in metric test functions.
- Fixed security vulnerability where OAuth session was not persisted in local development.
- Fixed security vulnerability where organization_id query parameters were not removed from recycle endpoints.
- Fixed security vulnerability where


## [0.4.0] - 2025-10-16

### Added
- Added support for user-defined LLM provider generation and execution.
- Added metric-specific model configuration.
- Added user settings API endpoints for managing models.
- Added API endpoints for test review manipulation.
- Added a sample size parameter to test configurations.
- Added recycle bin management endpoints for soft-deleted items.
- Added leave organization feature.
- Added support for re-inviting users who left organizations.
- Added individual test stats endpoint.
- Added document upload, extract, and content endpoints.
- Added uploader name to source metadata.
- Added SourceType enum to source schema and initial data.
- Added test connection button to model dialog.
- Implemented encryption for sensitive data in Model and Token tables, and Endpoint model authentication fields.

### Changed
- Refactored source handling to be completely dynamic using a handler factory pattern.
- Refactored storage to implement hybrid cloud/local storage lookup.
- Refactored model connection test to a dedicated service and model router.
- Centralized user settings with a manager class and renamed `llm` to `models`.
- Enhanced test configuration generation and schema.
- Updated CRUD utilities for soft deletion.
- Enhanced QueryBuilder with soft delete methods.
- Updated DocumentHandler for persistent storage.
- Renamed 'google' provider to 'gemini' for consistency.
- Separated dev and staging databases.

### Fixed
- Corrected test count calculation in execution summary.
- Corrected deepeval context relevancy class name.
- Resolved DB scope issue in `execute_single_test` exception handler.
- Resolved JSON serialization error with dedicated model fetcher.
- Resolved soft delete filtering and test issues.
- Resolved ValueError in document upload endpoint.
- Resolved upload endpoint authentication and database session issues.
- Improved DocumentHandler validation and MIME type support.
- Fixed GCS initialization by removing JSON corruption.
- Fixed handling of base64-encoded service account keys.
- Fixed unicode filenames in content disposition header.
- Ensured consistent whitespace stripping in endpoint validators.
- Properly handled null endpoint values in test connection schema.
- Properly persisted user settings with UUID serialization.
- Implemented soft delete to resolve 500 error on user removal.
- Enabled tags, tasks, and comments for test results.
- Fixed organization filtering and accurate token count.
- Properly filtered soft-deleted records in raw queries with `.first()`.

### Removed
- Removed frontend comment functionality from sources.
- Removed editor settings from user settings.
- Removed obsolete comment about deprecated functions.
- Removed SDK configuration and added model parameter for test generation.


## [0.3.0] - 2025-10-02

### Added
- Added support for persistent file storage using a new `StorageService` for multi-environment file handling.
- Added a new API endpoint for generating test configurations.
- Added `Source` entity type support to the comments system, including model and schema updates.
- Added versioning information for both backend and frontend components.
- Added a demo route with Auth0 login_hint integration.

### Changed
- Refactored the database session management to use `get_tenant_db_session` for improved Row-Level Security (RLS) and tenant context handling.
- Refactored all routes to use proper database sessions and tenant context.
- Refactored CRUD functions to include tenant context support.
- Updated document endpoints for persistent storage.
- Optimized the `with_count_header` decorator for better performance and compatibility with different dependency patterns.
- Improved DocumentHandler validation and MIME type support.
- Updated the Source model and schema with comments support.
- Updated assign_tag and remove_tag to require organization_id and user_id.
- Updated test set service to regenerate attributes on test set update.
- Enhanced mixin structure for comment and task relationships.
- Streamlined task retrieval and comment counting.
- Implemented task management features and email notifications.

### Fixed
- Fixed critical cross-tenant data access vulnerabilities by implementing query-level organization filtering middleware.
- Fixed numerous CRUD and StatsCalculator vulnerabilities related to organization filtering.
- Fixed missing `organization_id` and `user_id` parameters in various CRUD operations, tasks, and API endpoints.
- Fixed transaction management issues and improved CRUD utilities.
- Fixed 'Not authenticated' error in auth/callback route.
- Fixed Pydantic schema field shadowing and enum serialization warnings.
- Fixed UUID validation issues in organization filtering.
- Fixed CORS staging restrictions.
- Fixed test failures with RLS and status fixtures.
- Fixed API key generation to return the actual token value.
- Fixed issues with initial data loading and organization filter warnings.
- Fixed chord callback failures due to missing tenant context.
- Fixed model relationships for comments.
- Fixed organization filtering warnings in test set execution.
- Corrected delete_organization CRUD function and router.

### Removed
- Removed manual transaction management in backend methods.
- Removed legacy `set_tenant` functions and unused query helpers.
- Removed verbose debug logging statements.


## [0.2.4] - 2025-09-18

### Added
- Added task management functionality, including task creation, assignment, status tracking, and comment count.
- Added document sources to test set attributes.
- Added `test_metadata` column for document source tracking in test sets.
- Added metadata field to `TestSetBulkCreate` schema.
- Added support for tags, prompt templates, response patterns, sources, and statuses in backend testing.
- Added Alembic SQL Template System for database migrations.
- Added task statuses and priorities to the database.
- Added task assignment email notifications.
- Integrated DocumentSynthesizer for document-based test generation and auto-selected it in the task system.
- Added migration script for merging task and metadata revisions.

### Changed
- Refactored task model and management logic.
- Updated backend to use SDK Document dataclass.
- Optimized test patterns and fixed websockets deprecation warnings.
- Refactored database exceptions for CRUD routes.
- Refactored all routes to use improved database session handling.
- Enhanced task management with comment count and completion tracking.
- Updated backend schema to accept arrays in `test_metadata` instead of strings.
- Updated backend to use LLM service and promptsynth accepting models.
- Auto-populated `creator_id` in task creation and updated `TaskCreate` schema.
- Implemented organization-level validation for task assignments.

### Fixed
- Fixed model selection logic.
- Fixed route behavior for metric, model, and organization.
- Fixed comment and token frontend interface compatibility with the backend.
- Fixed bulk test set metadata format in API docs.
- Fixed an issue where the documents parameter was not properly passed to the task system.
- Fixed Python package version conflicts.

### Removed
- Removed unnecessary column alterations in the task model migration script.
- Removed metrics from the backend (moved to SDK).


## [0.2.3] - 2025-09-04

### Added
- Added a new endpoint to retrieve test run statistics, providing insights into test execution data.
- Implemented comment support with CRUD operations and API endpoints, including emoji reactions.
- Added `?include=metrics` query parameter to the behaviors endpoint to include related metrics.
- Added `created_at` and `updated_at` fields to relevant entities for tracking purposes.

### Changed
- Refactored common utilities for statistics calculation, improving code maintainability.
- Updated environment variable handling for improved local development and deployment flexibility.
- Replaced `response_format` argument with `schema` in content generation functionality for clarity.
- Migrated linting process to `uvx` for improved performance and consistency.
- Updated Docker configuration and scripts for streamlined deployment.

### Fixed
- Fixed an issue causing slow loading times on the metrics confirmation page during creation.
- Made the `name` field optional when editing metrics.
- Resolved an issue preventing migrations from running when a revision already exists.
- Fixed macOS IPv6 localhost connection issues.
- Removed user-level permission check from the test run download endpoint.
- Corrected routes formatting for improved API consistency.


## [0.2.2] - 2025-08-22

### Added
- Added Redis authentication for enhanced security.
- Added a new endpoint for document content extraction (`/documents/generate`).
- Added document support to the `/test-sets/generate` endpoint.
- Added unit tests for backend components, in particular routes.
- Introduce CI/CD pipeline for testing, including codecov integration.

### Changed
- Updated Docker configuration and requirements.
- Refactored Docker Compose and environment configuration for improved maintainability.
- Improved migration and startup scripts for Docker backend.
- Updated backend dependencies for markitdown migration to include docx, pptx, and xlsx formats.
- Reduced the default Gunicorn timeout from 5 minutes to 1 minute.
- Standardized backend routes for UUID validation and foreign key error handling.
- Improved consistency for demographic routers.
- Updated dimension entity in models and routing.
- Improved database configuration for testing.
- Updated `start.sh` to use `uv run` for Uvicorn.

### Fixed
- Fixed Dockerfile to handle new SDK relative path.
- Corrected SDK path in backend `pyproject.toml`.
- Fixed foreign key violation errors.
- Fixed field label naming issue.
- Adjusted handling of UUIDs for topic routes.
- Fixed syntax error in document generation endpoint.
- Fixed issue where PDF extraction was causing 503 errors by increasing Gunicorn timeout.


## [0.2.1] - 2025-08-08

### Added
- Added support for filtering test sets related to runs.
- Added the ability to upload documents via the `/documents/upload` endpoint.
- Added optional `documents` argument to the `/generate/tests` endpoint, allowing test generation based on provided documents.
- Added response model and improved documentation for the `/documents/upload` endpoint.
- Added router support for test result statistics.
- Added new schema definition for test results.
- Added "last login" functionality to user login.

### Changed
- Improved Document validation error messages.
- Refactored the stats module to accommodate specifics of test results.
- Refactored `test_results.py` to `test_result.py` for naming consistency and modularized the code.
- Improved terminology consistency in document handling.
- Updated contributing guides with PR update and creation functionalities, and macOS specificities.

### Fixed
- Fixed an issue where `None` documents were not handled correctly in the `/generate/tests` endpoint.
- Fixed missing imports and migrated Document validator to Pydantic v2.
- Fixed a GUID import path issue in Alembic migrations.
- Fixed an issue ensuring all authenticated users via Auth0 have their `auth0_id` field populated.
- Fixed Unix socket path.

### Removed
- Removed the standalone stats module.


## [0.2.0] - 2025-07-25

### Added
- Introduced an email-based notification system for test run completion.
- Implemented sequential test execution functionality.
- Added configuration options (execution mode) to test sets.
- Added a download button to test runs for downloading results.
- Introduced the "Invite Team Member" step in the user onboarding process.
- Implemented rate limiting (10 invites/hour) and max team size (10) for team invitations.
- Added start-up scripts for convenience.
- Enabled Gemini as a backend for Rhesis metrics.
- Added debugging script for metrics.

### Changed
- Improved team invitation security and validation, including email uniqueness checks and proper email validation.
- Enhanced error handling and duplicate detection for team invitations, providing better UX with specific validation messages.
- Refactored the task orchestration and results collection processes.
- Moved worker infrastructure to Redis for improved performance and scalability.
- Adjusted score computation to use raw scores instead of normalized scores.
- Updated documentation for OData filtering.
- Updated backend documentation.
- JWT expiration now guarantees backend session expiration.
- Logout and session expirations now redirect to the home page.
- Improved UUID handling for test bulk creation.
- Adjusted email notification header.

### Fixed
- Fixed validation issues in OData filtering.
- Fixed issues with test set execution.
- Fixed test set download functionality.
- Fixed missing expected response in reliability prompts.
- Fixed the score result for binary and categorical metrics.
- Fixed WebSocket implementation.
- Fixed issue with Google Mirascope provider.
- Fixed handling of tokens with no expiration.
- Fixed backend handling of null values for GUIDs and UUIDs.
- Fixed test set execution via test run list.
- Fixed output mapping for test execution.
- Fixed status calculation.
- Fixed multiple logging entries.
- Fixed issue where objects would expire during after commit.


## [0.1.0] - 2025-05-15

### Added
- Initial release of the backend API
- Core database models and schemas
- Authentication system with JWT
- Basic CRUD operations for main entities
- API documentation with Swagger/OpenAPI
- Integration with PostgreSQL database
- Error handling middleware
- Logging configuration

### Note
- This component is part of the repository-wide v0.1.0 release
- After this initial release, the backend will follow its own versioning lifecycle with backend-vX.Y.Z tags

[Unreleased]: https://github.com/rhesis-ai/rhesis/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/rhesis-ai/rhesis/releases/tag/v0.1.0
