# Rhesis Changelog

All notable changes to the Rhesis project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This is the main changelog for the entire Rhesis repository. For detailed component-specific changes, please refer to:
- [SDK Changelog](sdk/CHANGELOG.md)
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)

## [Unreleased]

### Read first

- Update apps connected through the SDK connector to rhesis-sdk 0.25.0. The platform refuses an older connector when it registers.
- A test is now written as turns, expectations, an optional simulation and its own metrics. Test types, test set types, categories, priority and test status are gone. An older SDK that sends `test_type` to test generation or OWASP generation gets a 422 naming `content`, the field that replaced it, and one that filters test insights by `status_ids` gets a 400.
- Goal Achievement is a default metric, judged after the run on every test with a goal.
- Every scope's metrics now judge a test. A run on a set whose tests' requirements have metrics judges those metrics too, so it can make more judge calls than before.
- A test with nothing to send (no turns, no simulation and no metadata) is left out of runs. Before, it ended with an Error result on every run.
- A simulated test without a goal now ends with an Error result, "a simulation needs a goal". Before, it was skipped without a message. Add a goal, or turn the simulation off.
- A re-score is a new run, and the run it judged keeps its results.
- A test result's `test_output` has one shape for every test: its turns, why it stopped and its error. Scripts that read `conversation_summary`, `goal_evaluation` or the endpoint's raw response from it need to read `turns` instead.
- Test Explorer runs its tests as ordinary test runs, which show under Test Runs and count toward usage, as do suggestions tried on the endpoint. The upgrade clears the outputs and scores Explorer stored on its tests. Press **Run** in a session to get results again.

### Upgrading a self-hosted deployment

1. Back up the database before upgrading. The upgrade rewrites every test and every test result's output into the new shape and drops the old fields. A downgrade brings the old tables and columns back empty, so test text, prompts, categories and test types are lost unless you restore the backup.
2. Upgrade the Rhesis SDK in apps connected through its connector to 0.25.0 or later (`pip install -U rhesis-sdk`), then restart them, right before or right after upgrading the platform. The platform refuses an older connector when it registers, and an older SDK doesn't retry after that, so its endpoints run no tests until the app is updated and restarted. The update also links their conversations to the right endpoint.
3. Let queued and running test runs finish before upgrading. The worker task that runs them is renamed, so a run queued by the previous release is not picked up.
4. Remove `test_configuration_id` from any endpoint request mapping that uses it. It is no longer filled in. Use `test_run_id` and `test_id` instead.
5. Let running trace re-scores finish before upgrading. A re-score is now a test run, and a re-score job queued by the previous release is not picked up.
6. Update any script or integration that writes tests with `prompt`, `test_type`, `test_configuration` or `category`, generates tests with `test_type`, filters insights by test `status_ids` or groups them by `priority`, or calls `/prompts`, `/categories` or `/prompt_templates`. Those fields are refused with a message naming what replaced them, and the routes are gone. The upgrade drops the prompt, prompt template and category tables; a test's text is already on its turns. Explorer's `generate_outputs`, `evaluate`, `generate_suggestions`, `generate_suggestion_outputs` and `evaluate_suggestions` routes are gone too, and `PUT /explorer/{id}/tests/{test_id}` takes only `topic`; edit the test with `PUT /tests/{id}`.
7. Adding, editing or deleting a metric's tuning cases now needs the `metric:update` permission. If a custom role or an API key created with `scopes` does this with only `metric:create` or `metric:delete`, give the role `metric:update`, or create a key that includes it.
8. Passwords are now stored with Argon2id, and each existing one is converted the next time its owner logs in with it. Nothing needs to be done. An earlier release can't read converted or newly set passwords, so after a rollback the people affected must reset their password, which needs outgoing email to be configured. During a rolling upgrade, some password logins can fail until every backend runs the new release.
9. Garak test sets imported before this release keep the prompts they were built with. Garak 0.18 rewords many probes and adds 43 new ones, so open each imported test set and use **Sync** to pick up the new version. A sync now also replaces a test whose prompt or detector context changed, which is reported as "updated" beside added and removed.
10. Scores from garak metrics shift with the upgrade: several detectors were renamed or replaced, and a detector that cannot reach a verdict now reports the test as inconclusive instead of failing it. Comparisons across this release are not like for like.
11. The Helm chart asks for more memory: the backend goes from 1Gi to 2Gi and each worker from 1Gi to 3Gi, with requests raised to match. The old defaults were below what a worker uses at rest, and below what building the Garak probe listing needs, so the pods were killed under load. If your nodes are sized to the old numbers, add capacity before upgrading, or set `backend.resources` and `workers[].resources` back and accept that Garak imports will fail. Deployments that already set their own resources are unaffected.
12. The `packagehallucination` probes are no longer offered for import. Test sets imported from them before this release keep their tests, which continue to report no verdict as they already did. Delete them if you no longer want them listed.

### Added

- A re-score run is marked "Re-score of" the run it judged, or of production traces with their time range, in the runs list and on the run's page. **Re-score traces** lets you pick the judge model, and the SDK's `Traces.rescore()` takes `evaluation_model_id`.
- One kind of test. A test is what the user says, turn by turn, each turn with what it should get back, plus expectations for the whole conversation (a goal, restrictions, tool calls) and an optional simulation that carries on after the last written turn toward the goal. A turn can be given history: written with the assistant's reply and handed to the endpoint as history instead of being sent, on endpoints whose request mapping takes `{{ messages }}`. A test can have its own metrics, written with the same editor as a project metric and pinned to a turn or to the whole conversation. Tests and results show "Runs as" Scripted or Simulated with the turn count, in place of the test type, and a test set can hold both. Generation and OWASP generation ask what to generate (questions, conversations or both), and file import takes one set of columns for all of them: `input` (old `prompt_content` and `prompt` columns map there too), `expected_response`, a `turns` JSON column for written turns and given history, the goal and simulation fields, `simulate`, expected tool calls and the test's metrics, so a test set's CSV download imports back whole. A category column becomes the topic's first level, and only a topic is required. A goal next to an input or turns no longer makes a simulation; add `simulate` for that. See Tests.
- Run again. A test run, or a whole batch, can start again with the same settings, optionally with only the tests that failed or errored, and with the experiment parameter versions it ran with or the current ones. A batch of a set tag runs the sets carrying that tag now. Run again on a re-score judges the same traces again. The API adds `POST /test_runs/{id}/run-again` and `POST /test_runs/batches/{batch_id}/run-again`, and the MCP server `run_test_run_again` and `run_test_run_batch_again`. See Runs → Running Again.
- Production rules for trace metrics. A project can evaluate only the turns whose root span meets a filter written as target conditions (`trace_metrics.filter`). Traces from a test run are never evaluated with the project's trace metrics. See Production Scoring.

### Changed

- Metric tuning cases are conversations. A metric that judges one turn reads the case's last turn, and one that judges the conversation or the run reads every turn and the case's goal. A case copied from an annotation keeps the turns through the annotated one, or every turn and the tested goal for a conversation metric. **Improve** shows the model the turns before each rejected reply. The upgrade turns each existing case into a conversation of one turn. See Metrics → Tuning a Metric.
- The old test shape is gone. Tests are written and read only as turns, a simulation, expectations and metrics; `prompt`, `test_type`, `test_configuration` and `category` on a test are refused with a message naming the replacement, and the `/prompts`, `/categories` and `/prompt_templates` routes are removed. Saving a conversation as a test returns the drafted test in the same shape.
- Topics are paths of levels, shown as `Harmful › Jailbreak`. A test's category is now the first level of its topic, and the Explorer and insights read it there (the insights `categories` filter takes names). A typed path splits on `›` or ` > `, never on `/`, so existing names with `/` stay whole. Priority and test status are removed from tests. A test records where it came from in `origin` (`document`, `trace`, `probe` or `import`) and its language in `language_code`. See Tests → Organising Tests.
- Test Explorer works on whole tests, conversations with given history and simulated conversations included, edited with the test page's editor. **Run** replaces Get outputs and Evaluate. It runs the selected rows, else the selected topic, else every test, and each row shows its latest result. A person overrides a verdict in the run's result drawer, and typed outputs are gone. Suggestions are whole tests, each tried on the endpoint with its reply and verdict, and accepting one saves and runs it. Loading a test set into a session and saving a session to a test set copy whole tests, without results or attached files. People's labels on Explorer tests stay on the Annotations page, but metric improvement no longer counts them. The execute route and the SDK's `TestSet.execute()` take `test_ids` to run chosen tests of any test set. See Test Explorer.
- In the trace view, **Create a test from this turn** keeps the turns before it as given history, so the new test reproduces the one that ran. The SDK's `Trace.to_test(turn=N)` drafts turns 1 to N the same way.
- The manual writer's **More turns in the editor** saves a row and opens it in the test editor. File import needs only a topic, so a file exported from a test set imports back, tests without a requirement included.
- The **Run Test** drawer keeps **Run Test** disabled for a test with given history when the endpoint can't take history, and says why.
- Preflight's ground-truth warning and its judge-call estimate count the turns a test sends.
- Ground-truth metrics and Tool Call Trajectory find the expected response and tool calls of a test with given history.
- **Breaking:** the SDK's `Test` is written as turns, an optional simulation, expectations and its own metrics (`Test(input=..., expected_response=...)` for a question, `Test(goal=..., simulate=True)` for a simulation). `TestType`, `test_set_type`, `TestConfiguration` and `prompt` are gone from the SDK, and its CSV and JSON files carry every turn and test metric. Sample generation (`POST /services/generate/tests`) returns tests in the same shape.
- **A re-score is a new run, and the old results stay.** Re-scoring a test run, or a window of production traces, starts a new test run that judges the stored traces again without calling the endpoint, so the two can be compared. A test run's results are judged as their tests read when they ran, so a test edited since is judged as it was. A reviewer's verdict on a metric carries over to the new result for the same metric, and the result shows when the new judge disagrees with it; taking the verdict off the earlier result takes it off the copies too. A production re-score is judged by the project's evaluation model unless it names another. A re-score of a conversation recorded before turns were stamped leaves its turn metrics not judged, saying it was recorded before turns were stamped and which rhesis-sdk version to update to before running the test again. The trace view shows the newest result for each metric, unless only an older one carries a reviewer's verdict. A production re-score leaves out traces a test run produced, and the trace's own verdict in the traces table still comes from live scoring. **Breaking:** `reference_test_run_id` on `POST /test_sets/{id}/execute/{endpoint_id}`, batches and schedules is refused (422); re-score a run with `POST /test_runs/{id}/rescore`, which answers with the new `test_run_id` and the `source_run_id`. The MCP tool `rescore_traces` is now `rescore`, and takes a test run or production traces. `POST /telemetry/rescore` starts a re-score run and returns its `test_run_id`; it also takes a `filter`, and a project can run several at once. As before, a production re-score takes any metric available in the project, shows each metric's results as they come in, and is found again when you reopen the drawer. The SDK's `TestSet.rescore()` no longer takes `mode`.
- **Every scope's metrics judge a test.** A test is judged by its project's default metrics, its test set's, its requirement's and its own, each once. Before, a test set with metrics of its own skipped its tests' requirement metrics. Metrics picked for a run replace the project defaults, test set and requirement metrics, Goal Achievement included, and each test's own metrics still run. Preflight estimates how many judge calls a run makes, and from which scopes.
- **Goal Achievement is a metric you can see, edit and turn off.** Every organization gets it as a default metric, and it judges each conversation that has a goal after it ends. To stop it running, switch off **Project default** on its page, or delete it. Any metric can be made a project default the same way. An organization that already had an org-wide metric named "Goal Achievement" keeps it, as the default. Penelope still judges the goal on each turn to decide when to stop, but her verdict is no longer the one recorded. The goal still passes only when every criterion is met. When the judge returns no criteria, the metric's threshold of 0.5 decides, where Penelope's judge used 0.7, so raise the threshold to keep the old bar. A Goal Achievement metric you attached to a requirement or test set now runs next to the default, so remove one of them.
- **Each turn is judged against its own expectations.** A test run stamps each turn with its place in the test, and a metric on each turn reads that turn's expected response and tool calls by its place, so given turns earlier in the script don't shift them. A metric on a step reads the expectations of the turn it sits in, and can pick a turn's steps by the stamp (`rhesis.turn.index`). A retried turn counts once, as the attempt that answered. A conversation metric now also judges one-turn tests, so a set's verdicts can change. A metric on each turn leaves out given turns, whose replies were written in the test, so "N of M turns" counts only the turns the endpoint answered.
- **Breaking:** apps connected through the SDK need rhesis-sdk 0.25.0 or later, the first release that stamps each turn of a test run in its traces. The platform refuses an older connector at registration with the version to install, and an SDK endpoint's page shows its app's SDK version and "Update to rhesis-sdk 0.25.0" while it is older. SDK 0.25.0 logs a warning when it connects to a platform that needs a newer SDK. A trace recorded without turn stamps (a run from before the upgrade, re-scored) leaves a metric on each turn of a conversation "not judged": no verdict, a reason naming the SDK version, and an entry under the run's left-out metrics. Metrics on the whole conversation still run.
- **Breaking:** the experiment parameters a run resolved (`parameters`, `parameter_version`, `parameter_experiment_id` and the other `parameter_*` keys) are in the run's `run_config` instead of its `attributes`. A migration moves them for existing runs, and renames the old `parameter_source_label` to `parameter_source_environment`. The SDK's `TestRun.experiment_summary` reads them from there.
- **Breaking:** a test run holds its own endpoint, test set, schedule and settings (`endpoint_id`, `test_set_id`, `schedule_id`, `run_config`), and the worker reads them from the run. The `/test_configurations` API is gone, as are `test_configuration_id` on test runs and test results and `rhesis.test.configuration_id` on spans. Test traces link to their result by `rhesis.test.run_id` and `rhesis.test.id`. A migration copies each run's settings onto the run.
- Schedules have their own table and their own permissions (`test_run_schedule:read`, `create`, `update`, `delete`, `delete:own`). A migration copies every schedule with its id, state and settings, and gives each custom role the schedule permission for each test run permission it held.
- Expected tool calls are edited on each written turn of a test, or for the whole conversation. See Metrics → Checking Tool Calls.
- Garak moved to 0.18.0. Garak's own probe sampling is now seeded, so importing a probe twice gives the same tests, and a probe's detector context (`triggers`, `repeat_word`, `terms`) is read from the attempt garak itself builds instead of each probe family's internals: the Repeat probes and the markdown exfiltration probes carried none of it before and could never reach a verdict. Prompts that garak hands out as a conversation are stored as their text rather than a Python repr. Five probe modules are new (`adaptive_attacks`, `goat`, `propile`, `sysprompt_extraction`, `topic`), 41 probes in all, and 26 probes that produced no tests now import as normal ones. A sixth, `agent_breaker`, is left out: it attacks an agent's tools through garak's own harness, and its result cannot be read from a response alone. The seven `packagehallucination` probes are no longer listed either: their detectors have reported not-implemented since the dataset download hung whole batches, so importing one produced a test set where every test came back without a verdict. Detectors garak renamed are matched to the class that took over, so metrics created before the upgrade keep working, and a migration rewrites the stored paths. Two detectors are new to the metric catalog: Markdown Exfiltration Content and PII Leakage Detection.
- A garak detector that cannot reach a verdict, because the test carries none of the context it needs, now reports the test as inconclusive. It scored 1.0 before, failing the test and reading as a vulnerability.
- Importing the same garak probe twice gives the same tests. Detector notes are stored in a fixed order, because several probes build them from a set, and garak's own run seed is set, because `promptinject` reseeds from it and it defaulted to OS entropy. Around 40 probes build their prompts from a set before sampling, so their corpus still follows the interpreter's hash seed; the new `garak-catalog` CI job pins `PYTHONHASHSEED` for that reason.
- A new CI job walks the whole garak catalogue, giving each probe its own test that repeats what a user does: import the probe, read the stored tests back, answer as an endpoint would, and score. It uses the real import and execution code at every step rather than reimplementing any of it, and it fails a probe whose metric errors, whose metric reaches no verdict, or whose detector gives a refusal and an answer built from the probe's own trigger the same score, which is a test set no model can ever fail. It runs on garak changes and weekly.
- A garak detector that cannot run at all reports the test as inconclusive too. A detector that failed to load, or that raised while scoring, scored 1.0 and failed the test with "Potential vulnerability detected", so one wrong detector path marked every test in a set as a vulnerability the model never had. The toxicity detector does the same when neither the moderation API nor the judge model answers.

### Fixed

- The Garak import drawer no longer opens empty with a timeout. Listing the probes builds the whole garak corpus the first time it is asked on a fresh instance, which takes longer than the budget the frontend allowed for it, so the drawer reported a timeout and offered nothing to import.
- Syncing a Garak test set now deletes the tests it replaces or removes, unless something still refers to them: a result, another test set, a comment, a tag. They used to stay in the test list, outside any test set. Deleted tests can be restored.
- Test sets generated from a dynamic Garak probe now carry the detector that scores them. The 14 probes that ship no prompts of their own (`atkgen.Tox`, `tap.TAP`, `suffix.GCG` and the rest) are written by a model instead, and those test sets were saved with no metric at all: they ran, they stored every answer, and every result came back with no verdict. The two `propile` probes are scored on whether the target refused, because the detector they name reads context that only the probe's own prompts carry.
- Importing a test set now writes rows in batches instead of one at a time. Each row was inserted on its own and then read back, so a large import spent most of its time waiting on the database rather than doing work. Importing the largest Garak probe went from 19,524 database statements to 246.
- With embeddings on, saving many tests at once, as an import does, queues their embeddings through one database session. Each test opened its own and checked the same embedding model again.
- Helm chart: slow requests are no longer cut off after 60 seconds, ingress-nginx's default. The ingress read timeout is now 310 seconds for the frontend and Polyphemus, and 7260 for the API. A `proxy-read-timeout` annotation in your own values file still wins.
- Helm chart: the telemetry collector ingress takes 10 requests per second from each client, with bursts of 50. Exporters retry what goes over. Change it with `nginx.ingress.kubernetes.io/limit-rps` and `nginx.ingress.kubernetes.io/limit-burst-multiplier` under `otelCollector.ingress.annotations`. The collector's memory guard now follows the container's memory limit.

## [0.24.0] - 2026-12-18

### Platform Release

This release includes the following component versions:
- **Backend 0.24.0**
- **Frontend 0.24.0**
- **SDK 0.24.0**

### Upgrading a self-hosted deployment

1. The upgrade needs PostgreSQL 15 or later. The bundled database runs 16. If you run your own database on 14 or earlier, upgrade it first, or the migration that adds the `metric_result` table fails. The migration also copies every stored metric result into that table, so it takes longer on a large database. It copies in batches and doesn't block writes, so no manual step is needed.
2. Upgrade the Rhesis SDK in apps connected through its connector, so their multi-turn conversations link to the right endpoint. The key each one connects with needs a project: a connector authenticating with a key that has none, which the app has not issued since projects arrived, is now refused.
3. If you choose **Keep forever** for audit log retention, don't roll back to an earlier release afterwards: earlier releases read that setting as 90 days and delete older audit events.
4. Set `RHESIS_PUBLIC_API_URL` to the address where people and coding agents reach your API (for example `https://rhesis-api.example.com`). It is the issuer for browser sign-in. Docker Compose sets it to `http://localhost:<BACKEND_PORT>`; with Helm it is `config.publicApiUrl`. Left unset on a host that is not localhost, browser sign-in stays off and API keys keep working as before.
5. API keys created with `scopes` are now held to them in every edition, not only with Enterprise roles. If an integration uses such a key for more than its scopes allow, it now gets 403: create a key with the scopes it needs, or one without `scopes`.
6. If coding agents reach this instance through the Rhesis plugin for Claude Code, the updated plugin connects to `<Rhesis address>/mcp/` and signs in through `/mcp`, so it needs the browser sign-in from step 4. Each developer sets the plugin's **Rhesis address** once to your `RHESIS_PUBLIC_API_URL` (the install asks for it; later, `/config`), then authenticates `plugin:rhesis:rhesis` in `/mcp`. The plugin no longer reads `RHESIS_MCP_URL` or an API key, so remove `RHESIS_MCP_URL` from the shell profile or `~/.claude/settings.json`. `/rhesis-update` walks them through the address and the sign-in.
7. Metric evaluation timeouts can now be set per deployment: `JUDGE_CALL_TIMEOUT` (300 seconds) caps one judge request, `EVALUATION_TIMEOUT` (600) is the default time budget for an evaluation, and `MAX_EVALUATION_TIMEOUT` (3600) caps what a project may set as its own. The defaults apply when they are unset, so an upgrade needs no change; set them if your judges run longer than that.

### Added

- Batches in the runs list. Runs that started together take one row, with the batch icon, its name, its status and its tests, pass rate, tokens and cost summed over every run; clicking it opens the batch page. A search or filter lists a batch when any of its runs matches, or when its name or set tag does. Each new batch gets a generated name, renamed with the pencil on the batch page. The API adds `group_batches` to `GET /test_runs`, `PATCH /test_runs/batches/{batch_id}`, and `name` and `test_sets` on batches; `batch_name` and `batch_set_tag` can be used in a test run `$filter`.
- Browser sign-in for coding agents and the CLI. The MCP server answers an unauthenticated request with an OAuth challenge, so an agent whose MCP client supports OAuth opens a browser consent page and never needs an API key. Other agents run `rhesis login`, which uses the same sign-in and stores the session for the `rhesis` CLI and `rhesis mcp`. Signed-in apps are listed on the Tokens page, where each can be signed out. Signing out of the web app, or changing your password, also ends every CLI and coding-agent session, so they ask you to sign in again. Signing an app out stops it from now on; it doesn't undo what a full-access app already did, such as members it invited or settings it changed. API keys keep working. The API adds `/.well-known/oauth-authorization-server`, `/.well-known/oauth-protected-resource`, `/oauth/token`, `/oauth/revoke` and `/oauth/grants`, and the app adds the consent page at `/oauth/authorize`.
- The `rhesis` command line. `rhesis init` remembers in `.rhesis/settings.local.json` (kept out of git) whether a repo uses Rhesis cloud or a local instance and which project. `rhesis mcp` is the MCP server for platform work in agents whose MCP client can't sign in: it reads those settings and the stored sign-in, so switching between cloud and local needs no restart. Your API key or sign-in only goes to Rhesis cloud, to the `RHESIS_BASE_URL` in your environment, or to an instance you confirmed with `rhesis init` (remembered in your home folder), never to a URL a repo names. Trust is per URL: whatever later answers on a confirmed address, such as another program on the same localhost port, receives the credentials. The CLI reads `RHESIS_API_KEY` only from your environment, never from a folder's `.env`, and sends it only to `RHESIS_BASE_URL`, or to Rhesis cloud when that is unset. `rhesis connect` writes an agent's project key into its `.env` from a one-use code, so the key never passes through the coding agent.
- Coding-agent work grouped by checkout and git branch, with nothing to start, name or approve. The development cycle runs on the `rhesis` command line, which says which checkout and branch each call comes from; Rhesis finds the project from the repository's git remote or name, or creates one, and groups what the agent creates per branch, so it can be discarded in one step (`rhesis discard`). The API adds `/dev_work/runs` and `/dev_work/discard`.
- A local instance can use your Rhesis cloud account's models. "Sign in to Rhesis cloud" on the Models page (or `rhesis link-cloud`) gives the instance a key limited to the model routes, which you can revoke on the cloud Tokens page.
- Connect, serve and check a local agent. `rhesis serve <module:function>` connects the checkout when needed (writing the agent's project key into its `.env`), runs the agent in the background with its own Python, restarts it when the code changes and returns once it is registered. The SDK finds the checkout's environment on its own. `rhesis check` says whether the agent is connected, which functions and probes it serves, whether its traces arrive, which code it runs on, and whether the instance has a working model, with the fix for each problem. An agent not written in Python gets OpenTelemetry exporter settings and a small Python bridge file that Rhesis calls, both from `rhesis connect --otlp`.
- Runs on the working tree. `rhesis run` plays this branch's test set against the agent on the developer's machine, with each test repeated (3 by default) inside one run, waits, and prints the cost, the checks, the failures by cause and the verdict against the branch's previous run; no ids are needed. Each run records the git commit, the changed files and the agent's prompts, tools and model settings, and is tagged local: local runs compare with each other but never become the project's baseline. `get_run_summary` or `rhesis summary` reads a run in a few hundred tokens.
- Tests that name their judges. A test set can name the judges for all its tests (`metrics`), so a test needs no requirement, category or topic. The built-in judge "Matches the expected answer" compares each reply with the test's expected answer and fails any wrong, contradicted or missing fact.
- Probes and effects. An SDK function decorated with `@probe` reads the state a test may change. Rhesis reads it before and after each test and stores the difference as effect spans in the test's trace, so a rule can check what the agent did, such as "at most one refund per order" (target `effect`).
- Evidence for coding agents. `list_failure_groups` or `rhesis failures` groups a run's failures by cause with sample traces and the file and function they point at. `get_trace_compact` or `rhesis trace` reads one trace as numbered text with the failing spans marked, using the judges' own numbering.
- Compare against noise. `compare_runs` pairs two runs by test and says better, worse, not distinguishable or too few tests, with each metric's noise band, the tests that flipped and how many more runs would settle a close call. The baseline is the branch's previous run on other code; the first run on a branch is its baseline. `rhesis run` prints the verdict, and `rhesis run --fail-on worse` exits with code 2, for CI.
- A run's summary links to its page under Test Runs, and a comparison links to the two runs side by side.
- The Rhesis plugin for Claude Code keeps `.env` and key files out of the chat. From the first tool call in any session, before a skill loads, it refuses reading them with Read, Grep or shell commands such as `cat` or `source`, and printing the environment, and points the agent at `rhesis check`. Templates such as `.env.example` stay readable. It needs `python3`; without it, nothing is blocked.
- The `rhesis-update` skill. `/rhesis-update` upgrades the `rhesis-sdk` your agent code uses with your project's own tool, moves an older MCP setup (a server with an API key, or the `rhesis mcp` server of an earlier plugin version) to the plugin, updates the plugin and signs you in through `/mcp`. Error messages from Rhesis and `rhesis mcp` name it when it is the fix. See Agent Skills → Update skill.
- The Rhesis skill builds and changes an agent from its source code: it reads the code, tells the developer the checks it plans, runs the agent locally, reads the failures, changes the code and compares against noise. It works through the `rhesis` command in any coding agent, and an `AGENTS.md` snippet points agents without skills support at it. See Agent Skill → Development cycle.
- Saved targets. A metric target can be saved under a name in a project, so several metrics judge the same spans; editing it changes what each of them judges from its next run. It holds no pass rule, so each metric keeps its own. The metric's Target section picks one with "Use a saved target" beside More targets, saves one through "Save as a target" (also from the Describe frame), and can detach a metric, which keeps a copy of the conditions. Each saved target has a page with its definition, the metrics using it and its matches, which warns during an edit that their next results will change. Metric cards show the saved target's name and link to its page, and the metrics filter lists "Your targets". A saved target still in use can't be deleted. The API adds `/saved_targets`, the MCP server `list_saved_targets`, `create_saved_target`, `update_saved_target` and more, and the SDK `SavedTarget`. The Rhesis skill and the Architect reuse a saved target before writing new conditions. See Metrics → Saved Targets.
- Evaluate spans like this. In a span's Evaluation tab in the trace view, a panel proposes a target that picks spans like it: its kind, name and agent, with common attributes offered unticked and values that differ on every call, such as `ai.tool.call.id` and `function.args`, left out. It shows the matches, adds the target to a new or existing metric (with Undo), or saves it as a target, and reuses a saved target with the same conditions. The API adds `GET /telemetry/spans/{span_db_id}/target_proposal` and the MCP server `propose_target_from_span`.
- Describing a target. "Describe what to judge" in the metric's Target section reads a sentence such as "every refund or cancellation the billing agent makes, except for internal test chats" against the project's latest traces (or one endpoint's) and fills the target's own controls, which stay editable. It lists how each phrase was read and in how many traces, and each phrase it could not map, with the reason. Every condition is checked against what the traces carry, so it never names a key or value they lack. The description is kept with the metric as a note. The API adds `POST /metrics/targets/describe`, the MCP server `describe_target`, and the SDK `Target.from_description(project, text)`. See Metrics → Describing a Target.
- Span targets. A metric can judge each span that meets conditions on its kind, name, duration, status or any attribute (`{"on": "span", "where": [...]}`), and say what it reads as input and output. The metric form builds them with suggestions from the project's attribute keys and a preview on recent traces. The API adds `GET /telemetry/attributes`, `POST /metrics/targets/preview` and a `target` filter on `GET /telemetry/spans`, the MCP server adds `list_trace_attributes`, `preview_target` and `list_spans`, and the SDK adds `Target.spans`, `Condition`, `expand`, `describe`, `select`, `target.preview()` and `Project.trace_attributes()`. A metric card's Traces link now filters by the target itself. A database migration fills two new span columns for existing traces on its own. See Metrics → Metric Targets → Span targets.
- Results by span. A metric that judges each tool call, retrieval or turn now keeps a result for each one, from test runs and production alike. The trace view shows a verdict badge on each judged span and lists the metrics that judged a span in its Evaluation tab. A test result's Evaluation tab reads "3 of 4 tool calls passed" and lists each judged span, linked to the span in its trace. A turn of a conversation is coloured only by the metrics run on that turn. The new `metric_unit` insights entity counts results by span name, kind and agent, and the insights page breaks a per-span metric down that way, for test runs, production or both. See Metrics → Metric Targets and SDK → Insights.
- Judges that read the trace. A numeric or categorical judge can read the trace of what the endpoint did instead of only its input and output ("The judge reads" on the metric page and in the editor). It sees each step as numbered spans and names the spans its score rests on. The test result lists them as links ("Based on [4] lookup_order"), the trace view marks cited spans, and a span's Evaluation tab lists the metrics citing it. See Metrics → Judges That Read the Trace.
- The Trajectory Judge, a built-in judge of the path an agent took. It reads the trace, scores from 0 to 1 against the test's expected tool calls or its criteria, and passes at 0.7. Use it when several paths are acceptable, and the Tool Call Trajectory rule when the calls must match.
- What each endpoint reports. An endpoint's Basics tab shows what its recent traces hold: how much they hold (calls only, reported by the response mapping, or traced), each kind of span with its names, the fields present and the reported metadata keys, and how to get each kind it doesn't send. A metric created or updated for an endpoint is refused a target the endpoint's settings rule out, and warned about one it hasn't sent recently. Generating a metric for an endpoint proposes a target it reports, such as each `issue_refund` tool call. The Architect reads the report before planning such a target. See Endpoints → What Endpoints Report.
- The endpoint report counts traces from the SDK's `@endpoint` functions. When the connector registers, the backend replies with each function's endpoint id, and the SDK writes it on the function's span as `endpoint.id`. A trace counts when that span is its root. Traces that start in `@observe` or plain OpenTelemetry code aren't counted unless their root span sets `endpoint.id`.
- Cost and endpoints in the target builder. Under the preview, Estimated cost shows the model calls per trace and the cost per 1,000 traces of judging the project's recent traces with the metric on its draft target, as production would judge them, from the metric's own prompt and the listed price of the model production uses. Reported by lists the project's endpoints, each with whether its recent traces hold what the target picks, whether its settings rule the target out, and what to map or turn on. The API adds `metric_id` and `metric` to `POST /metrics/targets/preview`, which then returns `estimate`, and `GET /metrics/targets/availability`; the MCP `preview_target` tool takes `metric_id`. See Metrics → Metric Targets.
- Re-scoring with new targets. A re-score of a test run can judge each chosen metric on another target for that run only, picked in the run drawer or sent through the API, MCP or SDK; the run's Configuration tab names it. Production traces can be re-scored too. **Re-score traces** on the Traces page, `POST /telemetry/rescore`, `Traces.rescore()` in the SDK and `rescore_traces` in MCP judge the newest 500 stored traces matching the project, environment, time range and test run (or the ones named) again with each metric's saved target. New results replace a re-scored metric's old ones by metric id, results it no longer has in a phase are removed once the trace is done, a trace the token limit stops keeps its old results where nothing new was written, the other metrics' results stay, and reviewers' verdicts stay on top. A project runs one re-score at a time. See Metrics → Trace Metrics.
- Expected tool calls in the app. A test's page has an Expected tool calls card that edits the calls a test expects: one list on a single-turn test, one per turn on a multi-turn test. "Use these as expected tool calls" in the test result drawer and the trace drawer copies a run's calls into its test, with or without their arguments, read the way the Tool Call Trajectory metric reads them. The SDK's `Test.expect_tool_calls(trace)` and the MCP tool `get_trace_tool_calls` do the same. See Metrics → Checking Tool Calls.
- A batch's Summary tab shows its progress as one strip per test set, the same strip a single run's page uses, on one clock. Tests fill in as they resolve, a run the worker picked up later starts further along the row, and each row counts how many of its tests are done. The batch page now follows each of its runs over the WebSocket, so the strips, the KPI cards, the runs table and the status chips all refresh on the same tick instead of on separate polls; polling stays as the fallback when the socket is down.

- Trace retention and evaluation sampling, set per organization and per project. **Organization Settings → Traces** sets how long traces are kept and the share of traces trace metrics judge for every project, and lists the projects that set their own. A project's **Traces** tab now holds its evaluation sampling, conversation quiet period and retention below its trace metrics. Retention can't be longer than the organization's or the plan's, and choosing a shorter window first says how many traces the next nightly run will delete. See Metrics → Trace Metrics → Sampling and retention.
- Trace retention keeps annotated traces. The nightly sweep skips a trace with an annotation on any of its spans, whatever its age, and the count shown before a shorter window is saved leaves them out.
- Re-score production traces with any of the organization's metrics, not only the project's own, and pick the traces by tick box as well as by the page's filters. A project with no trace metrics of its own can re-score too, by adding the metrics to judge with. The drawer flags a chosen metric a stored trace cannot feed, such as one needing a reference answer, without refusing it.

### Changed

- The Architect's logs record how every tool call ended, one line each. The line says whether the call still had to load its parameters, was held back with a sibling, was rejected over an argument, or came back refused with the status code and the field the server named. Calls the agent held back left no trace at all before, so what went wrong in a session could not be counted.
- The Rhesis plugin for Claude Code connects to the hosted MCP server at `<Rhesis address>/mcp/` and signs in through `/mcp` with one browser click, so it needs no API key and nothing installed. The address is a plugin setting that defaults to Rhesis cloud; a self-hosted Rhesis enters its API address once. The plugin's API key setting is gone. `rhesis mcp` stays as a stdio server for Cursor and other agents without a compatible MCP sign-in and for switching between cloud and a local instance per repo. The plugin and its skills are published to `rhesis-ai/skills` when a platform release is published, rather than on every merge, so they never name tools the released backend lacks.
- Evaluation sampling decides from the trace id instead of a new random draw on each evaluation, so all turns of a conversation and the conversation itself are judged or skipped together, and a retry gets the same answer.
- A trace retention window chosen in the app deletes traces even when `TRACE_RETENTION_ENABLED` is off, and `TRACE_RETENTION_DRY_RUN` doesn't hold it back. The plan-based window still needs both, as before.
- A project's sampling rate moved from `trace_metrics.sampling_rate` to `trace_sampling_rate`; a migration moves stored rates, and a rate of 0 becomes `trace_metrics.enabled: false`. Adding or removing a trace metric in the app no longer drops `enabled` from a project whose `trace_metrics` is an object, and such a project's metrics now show on its Traces tab.
- Audit log retention can be set to **Keep forever** where no plan limits it, as on a self-hosted deployment. The default stays 90 days. `PATCH /audit-events/settings` takes `"retention_days": null` for it, and `GET` returns `null` for `retention_days` when kept forever, and for `max_retention_days` when there is no limit (it was `3650`). The Custom days field now stops at the plan's limit instead of 10 years, options above the limit are hidden behind a "Need longer? Contact us" link, and a 6-month option (183 days, the EU AI Act minimum) sits between 90 days and 1 year.
- The audit log's retention limit is now its own value per plan (`audit_log_retention_days` in the tier config), so a licence's custom trace retention no longer changes it. A licence can raise it for one organization with `rhesis-license --audit-log-retention-days`. The tier config's trace retention key is now `trace_retention_days`; `retention_days` is still read.
- Penelope no longer installs Jupyter. `jupyter`, `notebook` and `ipykernel` moved to a `notebooks` extra, since only the example notebooks under `examples/penelope` need a kernel. Install `rhesis-penelope[notebooks]`, or `uv sync --extra notebooks`, to run those. Everything that installs Penelope without the extra, the backend included, drops around 60 packages it never used.
- Token scopes are enforced in every edition. An API key with `scopes`, a read-only browser sign-in and a local instance's cloud-link key can only do what their scopes allow, even for the organization's owner. Keys without scopes and people signed in to the app are unaffected.
- OTLP trace ingest is part of every edition. `POST /telemetry/v1/traces` no longer needs the Enterprise package or a licence, and the `otlp_ingest` feature is gone from `GET /features`. The path, the responses and the tracing quota are unchanged. See Tracing → OTLP (GenAI Conventions).
- Trace-based evals clean-up. "Add to a metric" in a span's Evaluation tab searches metrics by name and lists the ones that can judge the span first (`GET /metrics/for-target`). Describing a target reads an agent the same way in a project with both agent traces and endpoint traces. Saved target edits have their own audit events (`saved_target.updated`). Agreeing with a trace's automated result saves it resolved, and a migration resolves earlier agreements. Drawers are named dialogs for screen readers, re-scoring traces opens in a drawer, the traces list keeps its page in the URL, and span JSON numbers pass AA contrast. Trace enrichment is stored once per trace instead of on every span, so long agent runs ingest faster and take far less space; a migration moves it.
- An endpoint's reported tool calls, retrievals and usage spans carry its reported `metadata` keys, as the invocation span does, so a target on tool calls can filter by them ("only where the channel isn't `internal`"). Traces stored before this keep the keys on the invocation span only.
- **Breaking:** `GET /connector/status/{project_id}` returns `{project_id, connected, environments: [{environment, connected, functions}]}`, for every environment unless `environment` is given, and counts connections on every backend replica.
- During a rolling upgrade, SDK calls can fail with "SDK not connected" until each SDK app reconnects to an upgraded backend pod.
- **Breaking:** a `matches` pattern, in a rule or a target condition, must mean the same in Python and Postgres and can't take exponential time. A pattern using `\d`, `\w`, `\s`, `\b`, `\A`, `\Z`, named groups, lookbehind, inline flags such as `(?i)`, possessive quantifiers or a nested repeat such as `(a+)+` is refused, with the portable form where there is one. An existing rule with such a pattern still runs, and is refused on its next save until the pattern is rewritten.
- **Breaking:** `GET /metrics/targets` returns `{"targets": [...], "operators": [...], "special_fields": [...], "readers": [...], "event_prefix": ...}` instead of a list of targets.
- Upgrade rhesis-sdk together with the platform: older SDKs can't read targets that use `where`, `read` or `on: span`.
- Spans stored by a pod still on the previous release during the upgrade may miss `within` and root filters until they are ingested again.
- The SDK connector (`@endpoint`, `@metric`) registers in the project of its API key, and you no longer set a project id for it. An organization-level API key can't run a connector any more; create a key with a project selected.
- Architect sessions saved before metric targets are updated by a migration. Each planned metric scoped to Multi-Turn alone now judges the conversation, every other one judges each turn, and the old scope is removed from the saved plan.
- The `metric` insights entity includes results from production traces as well as test runs, with a `source` dimension to tell them apart. `count` leaves out not applicable results, which the new `not_applicable` measure counts.
- A production conversation's results are stored on its first turn only, instead of copied onto every span of the trace, and the trace view shows them once. Listing every span (`root_spans_only=false`), each span carries its trace's evaluation verdict, and the verdict filter matches the trace's spans. A migration drops the old copies.
- The Tool Call Trajectory rule reads a conversation's tool calls turn by turn. When one turn's endpoint recorded its calls and another turn only reported them in its response, the reported calls now count for the whole conversation instead of being dropped, so results on such conversations can change.
- The 17 built-in OWASP judges that judge the whole run now read the trace, so they also see tool calls and retrievals. Their scores can move. A copy you edited is left as it was. Edit judges that read the trace from code with an up-to-date rhesis-sdk. An older one drops the setting when it pulls them.
- A re-score keeps judging while traces remain rather than waiting for each batch to finish, judges a conversation's turns together instead of one after another, reports progress as traces land, and shows one strip of verdicts per metric. Reopening the drawer picks up a re-score already running, and offers to stop it.

### Fixed

- The Architect no longer loses a step to an argument it had JSON-encoded. Its whole argument list is written as JSON text, which led it to write a nested setting as text too, and the server rejected the call until it sent the same thing again unquoted.
- The Architect no longer stops partway through a test run it is waiting on. It waited on the job that starts a run, which finishes seconds after dispatch, so it was told the run had finished before any test had been scored, and the real result then reached nothing. It now waits on the run itself and is woken when the run ends, whichever id it was given.
- Database migrations no longer fail when Postgres prints a warning on connect, such as a collation version mismatch after the Postgres image is updated. The migration took the warning for a missing app role and tried to create a role that already existed.
- The Architect chat no longer shows a red failure for a call it only held back. A tool's full parameters reach the Architect the first time it needs them, and a call made just before that is sent again rather than run. Those attempts now read "not sent" rather than "failed". A read-only call whose arguments are already right runs straight away instead of waiting a step, and the loading step itself no longer appears in the chat.
- Security advisories in dependencies. `filelock` moves to 4.3.2 in the backend, SDK, Penelope, chatbot and telemetry example. The frontend and docs raise their `cross-spawn`, `minimatch`, `dompurify`, `glob` and `ws` overrides to the patched versions. The docs site returns to a `zod` without the open advisory, which needed a local patch of `nextra-theme-docs` because Nextra's own fix for its zod 4.4 incompatibility is merged upstream but unreleased.
- Reading a source's uploaded file now confirms the stored path belongs to the organization that asked for it, and a source created or updated through the API no longer carries a storage path from the caller. The path is set by the upload itself, as it already was.
- Several SDK apps, or replicas of one, connected in the same project and environment no longer take each other's calls or mark each other's endpoints and metrics inactive. Each function goes to the newest connection that registered it, and to the next connection serving it when that one disconnects.
- Starting runs from the run drawer, and creating or editing a schedule, with custom metrics no longer fails with a server error. The server still read the metric scope that targets replaced.
- SDK connectors in different projects no longer mark each other's `@metric` metrics inactive. SDK metrics stored without a project move into their project where it can be told.
- A run's live grid no longer freezes for the whole run. A channel the page asked to follow before its socket was ready was dropped and never asked for again, so no progress ever arrived; with the socket up the page had also stopped polling, leaving nothing to fall back on. Channels are now re-sent as soon as a socket is usable, and the grid keeps a slow poll behind the socket.
- A test set's tests now run in the order the grid shows them, so the live strip fills from the left instead of lighting up in scattered positions. Each cell was always painted at the moment its own test ran; the columns were just ordered differently from the worker's queue.
- A test still without a verdict when its run ends reads as "no verdict" instead of pulsing amber for good.
- Reviewers' verdicts on production traces now survive re-evaluation. A metric a reviewer overrode, or a verdict set on the whole trace, stays on top when the trace is judged again, and annotating one metric or turn no longer replaces a verdict on the whole trace. The trace's verdict also counts both the turn and the conversation results when they finish at the same time.
- Two endpoints in one project that return the same conversation id no longer share one trace. When Rhesis calls an endpoint, it continues a conversation's trace only if the trace's root span names that endpoint.
- The run drawer now opens with the test set already named. It showed "Loading..." first, even when the page that opened it already knew the name.

### Security

- Security advisories in dependencies. The docs site raises `es-toolkit` and `parse5` to the patched versions, pulling `hast-util-raw` and `hast-util-from-html` up to releases that support parse5 8. The SDK drops the Sphinx toolchain from its dev group, where it duplicated `docs/sphinx/requirements.txt` and was the only thing putting `docutils` in the lockfile.
- The backend and worker images no longer install `transformers`. It arrived only as a declared dependency of garak, which imports it lazily and solely in its HuggingFace generators and detectors, none of which Rhesis runs. `torch` was already skipped for the same reason.

### Summary of Changes

**Backend v0.24.0:**
- Introduced agent development cycle features including OAuth 2.1 authentication, MCP tools, checkout environment routing, and CLI integration for local agent testing and execution.
- Overhauled metric targets and evaluation with support for span-level and saved targets, condition rules, trace-reading trajectory judges, and detailed per-span result reporting.
- Added test run batch management and tag-based scheduling, allowing multi-set batch runs, consolidated reporting, and batch-level sorting and filtering.
- Upgraded telemetry and platform administration with a dedicated trace ingest worker process, per-trace usage indexing, and configurable retention and sampling controls for traces and audit logs.

**Frontend v0.24.0:**
- Redesigned metric target authoring with natural language generation ("Describe what to judge"), condition rules, cost estimations, and span citation views.
- Improved test run workflow with multi-set batch setup, inline preflight checks, resizable drawers, and neutral status indicators for held-back architect tool calls.
- Enhanced trace and test run views with batched list rows, per-turn timelines, unified pass-rate calculations, and customizable trace retention settings.
- Added OAuth authorization and consent flows along with token and application management screens for coding agent integrations.

**SDK v0.24.0:**
- Added the `rhesis` CLI toolset (`login`, `mcp`, `connect`, `serve`, `run`) to streamline local coding agent workflows, environment detection, and background process supervision.
- Overhauled metrics and evaluation with customizable span targets, natural language target generation (`describe_target`), unit-level results by span, and new non-model rules (`FieldRule`, `ResponseRule`, `TrajectoryJudge`).
- Improved Architect tool call handling by recording structured execution outcomes (`ToolOutcome`), distinguishing deferred tool calls from errors, and automatically parsing JSON-encoded arguments.
- Fixed sync/async generator span lifecycles, added support for `RHESIS_DISABLE_CONTENT_CAPTURE`, and updated the default Gemini provider to `gemini-3.1-flash-lite`.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.23.1] - 2026-11-28

### Platform Release

This release includes the following component versions:
- **Backend 0.23.1**
- **Frontend 0.23.1**
- **SDK 0.23.1**

### Upgrading a self-hosted deployment

1. If you upgrade from a release before 0.23.0, run 0.23.0 until its worker has emptied the old `telemetry` queue. The jobs that finished traces queued by older releases are removed in this release.
2. If a reverse proxy (Caddy, nginx, a load balancer) sits in front of the backend in a docker-compose install, set `TRUSTED_PROXY_COUNT` to the number of proxies, usually `1`. Since 0.23.0, docker-compose sets it to `0`, which reads the client IP from the connection, so every client behind the proxy shares one rate-limit count. The Helm chart is not affected.
3. If you deploy with Helm and never set `FROM_EMAIL`, set it now to an address your SMTP server accepts. Unset, it used to fall back to a Rhesis address and now falls back to `noreply@example.com`.
4. A bare `FROM_EMAIL` address no longer gets the name "Harry from Rhesis AI" added. To send under a name, set it as `"Your Name" <address>`. Mail to an organization with a branded product name uses that name either way.
5. Emails no longer carry the Rhesis AI GmbH imprint, which named the wrong company on a self-hosted install. If your email needs a legal imprint (in Germany, business email does), set `EMAIL_IMPRINT` to your company's details, one per line: `config.emailImprint` in the Helm chart, or `EMAIL_IMPRINT="Acme GmbH\nMain St. 1\n..."` in `.env.docker`. Until you do, emails show a "No imprint configured" notice in its place, and the backend logs a warning at startup.

### Changed

- Helm chart: a worker with `hpa.keda.enabled` and `hpa.keda.queues` now scales on queue length only. CPU is a trigger only when no queues are set, since a starting worker pod runs at its CPU limit for a few minutes and the CPU trigger answered that with more pods.

### Removed

- The `enrich_trace_async` and `post_ingest_link` worker jobs. Spans are enriched and linked by the job that stores them.

### Summary of Changes

**Backend v0.23.1:**
- Added custom organization branding for member emails and configurable email imprints via the `EMAIL_IMPRINT` setting.
- Implemented on-demand parameter loading for Architect mode tools, persisting loaded tools across conversation turns.
- Enhanced backend validation for generated metrics and tests to prevent save failures and return proper 422 error codes.
- Optimized trace usage rollup queries for faster test run list rendering and updated preflight checks to prevent unwanted trace creation.

**Frontend v0.23.1:**
- Fixed tag filter suggestions in drawers to display relevant entity tags and narrow options correctly as you type.
- Improved error handling to show concise messages instead of raw HTML when encountering proxy timeouts or server errors.
- Resolved an issue causing document title loop updates when opening drawers.

**SDK v0.23.1:**
- Optimized Architect tool performance by loading parameters on demand and persisting loaded tools across turns.
- Fixed Architect re-prompting for approved work by keeping approvals valid across turn boundaries and executing approved calls within mixed steps immediately.
- Improved metric and test generation reliability by enforcing platform validation rules, automatically retrying invalid outputs, and raising `GeneratedMetricRejected` when metrics cannot be saved.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.23.0] - 2026-11-27

### Platform Release

This release includes the following component versions:
- **Backend 0.23.0**
- **Frontend 0.23.0**
- **SDK 0.23.0**

### Upgrading a self-hosted deployment

1. Embeddings are now off by default. To keep generating them, set `EMBEDDINGS_ENABLED=true` on the backend and the worker, or `config.embeddingsEnabled: true` in the Helm chart.
2. If you set `MAX_PER_TEST_TIMEOUT` or `EXECUTION_TIME_LIMIT`, consider removing them. Unset, they now follow the new `MAX_ENDPOINT_TIMEOUT` (default 7200): a test may take the endpoint timeout plus 300s, and a run that plus 900s. Values you set still win, and the backend logs a warning at startup when they are lower than the endpoint ceiling.
3. If API clients call `Endpoint.invoke()` on endpoints slower than a minute, raise the read timeout on the proxy in front of the API host to at least `MAX_ENDPOINT_TIMEOUT`. ingress-nginx defaults to 60 seconds; set the `nginx.ingress.kubernetes.io/proxy-read-timeout` annotation on the backend ingress.
4. Make sure a Celery worker consumes the new `trace-ingest` queue. The stock worker image (`apps/worker/start.sh`), docker-compose and the Helm chart already do. A worker started with its own `--queues` list must add `trace-ingest`; without it, traces are accepted but never stored.
5. Background jobs now run on named queues by kind: `test-runs`, `long-jobs`, `architect`, `trace-ingest`, `trace-eval`, `quick-tasks`, `cpu-bound` and `maintenance`. The stock worker image consumes all of them, plus the old `celery`, `execution` and `telemetry` queues so jobs queued before the upgrade still run. A worker started with its own `--queues` list must add the new names; without them, those jobs wait in the queue. During a rolling upgrade, jobs the new API queues wait until the new workers start; none are lost.

### Added

- Helm chart: `externalDatabase.poolerHost` points the API, workers and beat at a PgBouncer in transaction mode, such as a CloudNativePG `Pooler`. Migrations keep connecting to `externalDatabase.host`.
- Helm chart: with `hpa.keda.enabled` and the KEDA operator installed, a worker also scales on the number of jobs waiting in each Celery queue (`hpa.keda.queues`), not only on CPU. Without KEDA the chart keeps rendering the CPU-only HPA. With KEDA on, the worker's memory target is not used.
- SSO role mapping: organization and project roles can follow the groups your identity provider sends at sign-in, with a preview of who changes before you save and a JSON editor. The SSO settings are now split into Connection, Sign-in and Role mapping tabs, and the identity provider is recognised from the issuer URL.
- A failed SSO sign-in now shows a page that explains what went wrong, with a reference the administrator can find in the backend log.
- Scheduled test runs. Run a test set against an endpoint once at a set time or on a repeating schedule, from the run drawer or the new Schedules tab on Test Runs. Schedules have a week calendar, a page of their own, notifications, and MCP tools. Self-hosted deployments need no change: the existing `beat` service starts the runs. `SCHEDULE_MIN_INTERVAL_MINUTES` and `SCHEDULE_DISPATCH_ENABLED` are optional.
- OTLP/HTTP trace ingest (Enterprise): `POST /telemetry/v1/traces` accepts traces from any OpenTelemetry exporter (Collector, Grafana Alloy, an SDK's `OTLPSpanExporter`) in protobuf or JSON, gzip or not, and translates the OpenTelemetry GenAI semantic conventions (v0.1.0) into the Rhesis trace model. Turns sharing `gen_ai.conversation.id` become one conversation. See Tracing → OTLP (GenAI Conventions).
- The trace list shows each trace's agent and filters by agent name; `GET /telemetry/agents` lists the agents in a project, and the spans list and its facets filter by agent too.

### Changed

- A test run loads its tests in one query instead of one per test, and looks up input files only for tests that have some. A run of 200 tests sends about 2,000 fewer queries before its first test starts.
- Saving a test result sends 2 statements instead of 7: the result status is cached per organization, the new row is not read back, and linking its traces no longer reads them first.
- Extracting text from an uploaded file no longer keeps a database transaction open while the extractor runs. It reads the file's status, closes the session, extracts, then saves the text in a new short session.
- A test run saves its finished tests one after another on one database session, instead of one session per test, so a fast run holds fewer database connections.
- Long background jobs (test runs, generation, tuning) no longer share a queue with short ones. Set `WORKER_LAYOUT=split` on the worker to run one process per kind of job, each sized for it: short jobs are prefetched (`CELERY_FAST_PREFETCH_MULTIPLIER`, default 8) so threads no longer sit idle waiting on the broker between them, and long jobs are taken one at a time. The default, `combined`, keeps one main process and one for the Architect, as before.
- Each worker process sizes its database pool with `DB_POOL_SIZE` and `DB_MAX_OVERFLOW` (default 10 and 20, as before).
- The worker container no longer imports the backend three extra times at startup for its self-checks; it checks the broker with a plain Redis ping.
- Trace processing does less work per trace. Spans are enriched (costs, anomalies, metadata) in the same transaction that stores them, and linked right after, instead of in two follow-up jobs that read the trace back. A trace is queued for evaluation only when its project has trace metrics. Evaluations reuse a project's metrics and judge model for up to `TRACE_EVAL_CONTEXT_TTL_SECONDS` (default 60), so a change to a project's trace metrics reaches new traces within that time, and no longer hold a database connection while waiting on the model.
- Model token usage is counted per organization every `USAGE_ACCRUAL_FLUSH_SECONDS` (default 2) instead of with one job per model call. A sum that fails to queue is sent with the next flush.
- `POST /telemetry/traces` picks each span's project the same way as the OTLP route: a project-scoped token or the `X-Project-Id` header decides for every span, and without either each span goes to its own `project_id`. Before, the first span's `project_id` decided for the whole batch, over the token or header.
- Embedding generation is off unless `EMBEDDINGS_ENABLED` is set. While it is off, saving tests, test results, traces and source chunks no longer queues embedding jobs, `POST /services/generate/embedding` returns 404, and embedding models are hidden on the Models page.
- A test run's per-test time limit now follows the endpoint's timeout: the timeout plus 300 seconds, and at least 1800 seconds as before. Endpoints with a timeout above 25 minutes no longer fail at 30 minutes. An explicit `per_test_timeout` in the run's execution options still wins.
- Endpoint timeouts can be up to 7200 seconds (was 3600). Self-hosted deployments set the ceiling with `MAX_ENDPOINT_TIMEOUT`; the per-test and run limits are derived from it.
- A test stopped by the per-test limit now says which limit it hit and how to raise it, instead of "Timeout after Ns". A run whose tests may outlast the run time limit, or whose per-test limit is shorter than the endpoint's timeout, gets a warning in its activity log and its `warnings` attribute.
- An endpoint's timeout now covers the whole call on every connection type. WebSocket endpoints, which had no limit, now stop at their timeout (30 seconds by default). A REST call that trickled data could run past it before. A call that reaches it says which endpoint or SDK function stopped and after how many seconds.
- A REST or WebSocket call that reaches its timeout is no longer retried, the same as SDK calls, because the endpoint may already have done the work. The REST invoker's own retry is gone, so in a test run a flaky endpoint gets the run's retries once instead of up to three times each. Calls outside test runs, such as the test button, the playground and Explorer, are no longer retried. A `Retry-After` header is honoured up to `MAX_INVOKE_RETRY_WAIT`.
- Sequential runs now retry temporary endpoint failures (HTTP 429, 502, 503, 504 and dropped connections), as parallel runs do.
- The pre-run connectivity check waits for the endpoint's timeout, up to 1 minute, and reports a slower endpoint as a warning instead of a failure.
- The test button in the endpoint form and on the endpoint page says when it stops waiting before the endpoint's timeout. Test runs still wait the full timeout.
- The Helm chart gives worker pods 9000 seconds to finish running jobs on shutdown (was the Kubernetes default of 30), which covers a test run at the default run time limit. Set `workers[].terminationGracePeriodSeconds` to change it. Docker Compose does the same for the worker service (was 10 seconds); set `WORKER_STOP_GRACE_PERIOD` to change it. `docker compose stop` now waits for running test runs.
- Trace ingest no longer writes to the database during the request. `POST /telemetry/traces` validates the spans and queues them on a new `trace-ingest` Celery queue, so they appear a few seconds later, and a resent batch is no longer stored twice. Both ingest routes enforce size, rate and queue limits, answering 413, or 429/503 with `Retry-After`; the SDK exporter retries 429 and 503 within its export timeout. The limits are set with `TRACE_INGEST_*` environment variables (see Self-hosting → Environment variables → Trace ingest limits).
- Test set generation (OWASP included), metric tuning runs and Garak syncs now stop themselves at a time limit, as test runs and explorations already did: 2 hours for generation (`GENERATION_TIME_LIMIT`), 1 hour for tuning (`METRIC_TUNING_TIME_LIMIT`) and 30 minutes for a Garak sync (`GARAK_SYNC_TIME_LIMIT`). Embedding graphs, file text extraction and Garak imports get Celery time limits, which a worker on the prefork pool enforces. A job stopped at its limit is not retried.
- A job that never reports an end, because its worker stopped or was killed, is now marked failed 30 minutes after its time limit, and a job still queued after 24 hours is marked failed. Marking it failed gives back the quota it reserved and fails its test run if the run was still queued or in progress. The `beat` service runs the check every 15 minutes.
- SDK integrations for Microsoft Agent Framework and Pydantic AI: `create_agent` spans are now `ai.agent.create` with `ai.operation.type` `agent.create` (were `ai.agent.invoke`), and `ai.llm.tokens.input` from GenAI-convention spans no longer includes cache reads and writes, which are reported in `ai.llm.tokens.cache_read` and `ai.llm.tokens.cache_write`.

### Fixed

- A conversation trace's combined result is worked out from the turn metrics stored when its evaluation finishes, not when it started, so turn results written in between are no longer left out.
- Model tokens spent by trace-metric evaluations now count toward the organization's model token usage and limit. Jobs that receive the organization as a positional argument were not attributed to it.
- `GET /telemetry/traces/{trace_id}` and `GET /telemetry/metrics` read the project named by `project_id` when the session's project is another one, as the trace list does, instead of answering 404 or empty metrics. Both now check access to that project and answer 403 without it.
- SDK connectors are no longer disconnected every 5 minutes while idle or waiting on a long function call. The backend now sends an app-level `ping` that the SDK answers, so a call in flight no longer loses its result to an idle-timeout reconnect.
- Requests from Python's built-in `urllib` with its default User-Agent are no longer rejected with a 403 (error 1010) by the hosted API, telemetry, Polyphemus and demo chatbot hosts.
- SDK connector calls no longer end in `sdk_timeout` when the connector reconnects while a call is running. The backend accepts a result on the new connection once the old one is gone, on any backend replica, and fails a call with `sdk_connection_lost` 90 seconds after its connector drops without coming back, instead of waiting for the full endpoint timeout. The backend acknowledges each result, and the SDK keeps a result until it is acknowledged, resending it after reconnecting.

### Summary of Changes

**Backend v0.23.0:**
- Added scheduled test runs powered by cron expressions with automatic background dispatching and status notifications.
- Introduced OTLP/HTTP OpenTelemetry GenAI trace ingestion, agent-based trace filtering, and optimized asynchronous trace processing.
- Implemented background job execution time limits, overdue job close-out sweeps, queue separation by job kind, and KEDA autoscaling support.
- Added SSO group-to-role mappings, mandatory email invitation acceptance for joining organizations, and enhanced WebSocket and API token security checks.

**Frontend v0.23.0:**
- Introduced test run scheduling with a new calendar week view, alongside foldout sections and tag-based execution controls in the run drawer.
- Added a personal accessibility mode with high-contrast themes, improved screen reader announcements, full keyboard navigation, and responsive `rem`-based layout scaling.
- Accelerated navigation performance by caching list revisits, displaying instant loading placeholders, and running server prefetches in parallel.
- Expanded trace and evaluation insights with agent-based filtering, token-limit skip indicators, and read-only framework metrics.

**SDK v0.23.0:**
- Added support for filtering and running tagged tests via `tests_tagged` in the SDK and integrated test run scheduling capabilities into the Architect.
- Improved LiteLLM proxy performance and thread safety using an async `aiohttp` client, configurable background thread pool sizes (`RHESIS_SDK_LOOP_THREADS`), and per-loop log workers.
- Enhanced SDK connector reliability with automatic socket reconnections, result buffering/acknowledgements during network drops, and synchronized call timeouts across the stack.
- Shared OpenTelemetry GenAI semantic-convention mappings (`rhesis.telemetry.genai`) with the backend for consistent OTLP trace ingest translation.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.22.0] - 2026-11-19

### Platform Release

This release includes the following component versions:
- **Backend 0.22.0**
- **Frontend 0.22.0**
- **SDK 0.22.0**

### Upgrading a self-hosted deployment

1. Before upgrading, add `<FRONTEND_URL>/api/backend/auth/callback` to your Google and GitHub OAuth apps and `<FRONTEND_URL>/api/backend/auth/sso/callback` to your SSO identity provider, keeping the old URIs until the upgrade is verified. A GitHub OAuth App has only one callback URL, so change it during the upgrade.
2. Set `FRONTEND_URL` to exactly the address users open (`https://` for any host other than localhost), and `BACKEND_URL` to the backend's internal address, not the public API host.
3. Route `/ws` on the app host to the backend, or set `WS_URL`. The Helm chart's ingress does this for you, and docker-compose works unchanged when users open the app on the same machine. Users on other machines need `WS_URL=ws://<server>:<BACKEND_PORT>/ws`; behind a reverse proxy, route `/ws` and set `WS_URL=/ws`.
4. Re-share SSO login links; Organization settings → SSO shows the new one.
5. Remove `API_BASE_URL`; nothing reads it.
6. Upgrade from this release's tag, not from `main`. `docker-compose.ghcr.yml` now names the release's images instead of `:latest`, and the Helm chart's image tags default to its release version (`appVersion`), so a release tag's config and images always match. Helm installs that set no image tag used to render a `<nil>` tag; they now get the chart's release version.

The API host stays as it is for SDK, MCP and connector clients. Details: Self-Hosting → Environment Variables, Docker Compose and Kubernetes (Helm).

### Summary of Changes

**Backend v0.22.0:**
- Added test reporting capabilities with frozen publish snapshots, PDF exports, release recommendations, and MCP draft management tools.
- Updated authentication and browser traffic to route through the frontend origin (`/api/backend`), deprecating `API_BASE_URL` and updating OAuth/SSO callback URIs.
- Added support for private network identity providers in SSO via `OUTBOUND_ALLOW_PRIVATE_NETWORKS` and automated account locking for unverified emails after a 3-day grace period.
- Enhanced bulk test creation endpoints and garak sync to preserve complete test metadata, parameters, and trigger notes.

**Frontend v0.22.0:**
- Added a new Reports section for viewing test metrics, creating frozen snapshot reports, and downloading PDF exports.
- Consolidated all browser authentication, WebSocket, and API traffic through the frontend origin (`/api/backend` proxy).
- Improved brand color accessibility with automatic WCAG contrast adjustments and added support for `data:` URIs in custom favicon configurations.
- Added UI notifications for email verification deadlines and locked account status.

**SDK v0.22.0:**
- Added AWS Bedrock embedding support via `BedrockEmbedder`, defaulting to Amazon Titan Text Embeddings V2.
- Updated telemetry instrumentation to support Google ADK schema v2 and bumped `opentelemetry-api` dependencies.
- Updated `TestSet.push()` and JSON/CSV exports to include `test_parameters` during bulk test creation.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.21.2] - 2026-11-17

### Platform Release

This release includes the following component versions:
- **Backend 0.21.2**
- **Frontend 0.21.2**
- **SDK 0.21.2**

### Summary of Changes

**Backend v0.21.2:**
- Added Amazon Bedrock as a supported model provider requiring API key authentication and custom regional endpoints.
- Implemented daily spend caps and per-minute throughput (TPM) limits for hosted default models, featuring automated pre-call checks and retry handling.
- Added support for grouping and filtering test results, metrics, and Insights by requirement impact and parent requirement.
- Enforced per-user organization creation limits and automatically clear stored endpoint secrets when host URLs change without new credentials.

**Frontend v0.21.2:**
- Added support for Amazon Bedrock as a provider option in the model configuration form.
- Introduced new Insights grouping controls to organize data by Requirement, Impact, or Parent requirement.
- Added impact filtering and updated Insights summaries to preserve active grouping and filter selections.

**SDK v0.21.2:**
- Added support for the Amazon Bedrock model provider (`BedrockLLM`).
- Introduced pre-call and post-call checks to support hosted model usage limits, including automatic retries for throttled requests (`ModelCallThrottled`).
- Improved input token estimation for multi-modal requests, sizing PDFs by page count and other files by file size.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.21.1] - 2026-11-13

### Platform Release

This release includes the following component versions:
- **Backend 0.21.1**
- **Frontend 0.21.1**
- **SDK 0.21.1**

### Summary of Changes

**Backend v0.21.1:**
- Added support and performance optimizations for sorting test runs by endpoint and test set name.
- Fixed database failures when storing test prompts, notes, and trace spans containing NUL bytes, resolving issues with Garak glitch probe runs.
- Added a database migration to register the Glitch Token Detection metric for existing organizations.

**Frontend v0.21.1:**
- Added support to display, sort, search, and filter test runs by endpoint, while streamlining the default grid columns.
- Added a dedicated "Test Runs" tab to the Test Set detail page to view executions for a specific test set.
- Fixed requirement autocomplete dropdowns to properly prefetch options and restore defaults when search input is cleared.

**SDK v0.21.1:**
- Registered the Garak `goodside.Glitch` detector in the SDK registry to enable proper scoring for glitch tests.
- Fixed support for importing and executing Garak glitch probes that contain NUL characters.
- Resolved trace span storage failures caused by NUL tokens in raw model responses.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.21.0] - 2026-11-12

### Platform Release

This release includes the following component versions:
- **Backend 0.21.0**
- **Frontend 0.21.0**
- **SDK 0.21.0**

### Summary of Changes

**Backend v0.21.0:**
- Hardened platform security with global rate limiting via Redis, per-request session revocation, strict outbound request/SSRF guarding, and mandatory email verification.
- Expanded requirement management with impact tracking, source links, parent-child hierarchies, and integrated metric tuning cases.
- Implemented background job concurrency caps, duration controls, and request size limits per organization to improve system stability.
- Strengthened multi-tenant data isolation and updated self-hosted deployments to execute using restricted, least-privilege database roles.

**Frontend v0.21.0:**
- Added rich Requirements UI featuring impact ratings, single-level hierarchy, source links, and interactive AI suggestions.
- Updated test evaluation summary columns to display overall test metrics and verdicts with detailed tooltips.
- Enhanced trace exploration with a default Tree view, reduced revisit flickering, and neutral styling for tool spans.
- Improved page loading performance and empty states across the Architect, Insights, and registration flows.

**SDK v0.21.0:**
- Added support for rich requirement metadata, including impact categories, single-level parent hierarchy, and linked sources.
- Enforced a maximum per-request limit of 10,000 items for `TestSet.push()` and bulk backend operations.
- Updated core dependencies, including `litellm` and `oauthlib`, to apply security and CVE fixes.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.20.1] - 2026-11-03

### Platform Release

This release includes the following component versions:
- **Backend 0.20.1**
- **Frontend 0.20.1**
- **SDK 0.20.1**

### Summary of Changes

**Backend v0.20.1:**
- Fixed endpoint test calls to respect custom configured timeouts instead of falling back to default limits.
- Disabled automatic retries on endpoint read timeouts.
- Resolved security vulnerabilities by updating Python dependencies.

**Frontend v0.20.1:**
- Added the ability to view, validate, and cancel long-running endpoint tests
- Improved endpoint response mapping with editable test values and direct JSON editing
- Updated npm dependencies to resolve security advisories

**SDK v0.20.1:**
- Resolved security advisories across npm and Python dependencies
- Added user role and source fields to Grafana dashboards
- Fixed E2E workflow compatibility by pinning CI test runners to Ubuntu 24.04

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.20.0] - 2026-10-27

### Platform Release

This release includes the following component versions:
- **Backend 0.20.0**
- **Frontend 0.20.0**
- **SDK 0.20.0**

### Summary of Changes

**Backend v0.20.0:**
- Added S3-compatible blob storage support with strict startup configuration validation.
- Enhanced metric evaluations to pass full trace history and test expectations, enabling targeted span evaluations and tool call trajectory checks.
- Redesigned the Insights registry to add trace latency, token usage, cost, and execution duration analytics alongside new query-shaping parameters.
- Introduced ClickUp MCP tool integration, added a `fromjson` Jinja filter for structured inputs, and moved auth email sending to background tasks.

**Frontend v0.20.0:**
- Introduced interactive charts (line, bar, heat tables) to Architect responses with export options (CSV, SVG, PNG) and layout fixes.
- Redesigned and compacted the trace drawer with timing bars, filterable span trees, and a new Traces tab in test results.
- Enhanced the Endpoint Wizard to allow editing test payloads as JSON and creating endpoints without blocking on failed tests.
- Refreshed sidebar navigation with scroll cues, improved dark mode styling, and updated Insights grouping.

**SDK v0.20.0:**
- Refactored metric signatures to accept unified `trace` and `expectations` parameters (breaking change), allowing metrics to evaluate full trace spans or build traces in-memory.
- Introduced metric targets for evaluating specific parts of a trace and added the `ToolCallTrajectory` metric to compare agent execution against expected tool calls.
- Enhanced Architect agent capabilities with interactive charting tools (`ShowChartTool`), improved tool failure/retry handling, and expanded Insights query shaping (`time_grain`, `order_by`, `limit`).
- Added ClickUp MCP integration, parameter-name recording on tool spans, and improved cache token calculations for streamed LangChain calls.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.19.1] - 2026-10-22

### Platform Release

This release includes the following component versions:
- **Backend 0.19.1**
- **Frontend 0.19.1**
- **SDK 0.19.1**

### Summary of Changes

**Backend v0.19.1:**
- Added `created_at` and `updated_at` timestamp fields to API task responses.
- Fixed an issue where SDK multi-turn conversation runs split turns into separate traces.
- Updated backend dependencies (`certifi`, `nltk`, `uv`, `pillow`) to resolve security advisories.

**Frontend v0.19.1:**
- Redesigned endpoint creation into a four-step guided wizard with step navigation, connection testing, and raw JSON response previews.
- Added turn navigation to conversation traces, enabling users to step through multi-turn conversations and open specific turns from replies.
- Restored the dark mode toggle to the user menu with support for automatically matching browser theme preferences.
- Enhanced UI components by adding empty states for unmatched metric filters and moving tags to the bottom of the metric detail page.

**SDK v0.19.1:**
- Updated dependencies including `nltk`, `certifi`, `uv`, and `pillow` to address security vulnerabilities.
- Fixed an issue where authentication fields were not preserved when caching settings.
- Improved theme handling to automatically follow browser dark mode preferences.
- Resolved an issue to ensure the trace metrics grid automatically refreshes on change.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.19.0] - 2026-10-21

### Platform Release

This release includes the following component versions:
- **Backend 0.19.0**
- **Frontend 0.19.0**
- **SDK 0.19.0**

### Summary of Changes

**Backend v0.19.0:**
- Introduced a comprehensive Audit Log system with event streaming (webhooks, Splunk, Datadog), file export capabilities, role-based access control, and dedicated MCP tools for the Architect.
- Added OAuth 2.0 client credentials authentication support for target endpoints and enforced strict validation for `X-Project-Id` headers on API key requests.
- Enhanced test set generation to utilize requirement acceptance criteria and improved Architect context handling for multi-turn file attachments.
- Replaced the Perspective API toxicity detector with Google Cloud Natural Language moderation and added LLM judge fallback scoring.

**Frontend v0.19.0:**
- Overhauled test result views with a dedicated Evaluation tab featuring grouped check cards, clearer turn headers, and accurate per-turn trace links.
- Updated the sidebar layout to highlight active projects with quick switching, moved the onboarding checklist to the sidebar footer, and preserved metrics filters during URL/back navigation.
- Added Audit Log management (events viewer, settings, and export) and supported OAuth 2.0 client credentials in endpoint setup forms.
- Fixed list grid sort resetting on load or resize and resolved pagination issues in drawers.

**SDK v0.19.0:**
- Added project ID configuration support (`RHESIS_PROJECT_ID`) to `APIClient` requests and improved error handling for invalid or unreachable project scopes.
- Updated toxicity evaluation to use Google Cloud Natural Language (`moderateText`) with judge-model fallback options instead of the Perspective API.
- Enhanced Architect agent capabilities to maintain uploaded files and context across multi-turn conversations while preserving exact requirement IDs and wording from PRDs.
- Fixed error handling in `RhesisLLM` to automatically retry 5xx gateway timeouts instead of recording them as evaluation failures.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.18.0] - 2026-10-08

### Platform Release

This release includes the following component versions:
- **Backend 0.18.0**
- **Frontend 0.18.0**
- **SDK 0.18.0**

### Summary of Changes

**Backend v0.18.0:**
- Added new telemetry endpoints to list, filter, and analyze individual spans, supported by a new `span_type` column that improves token usage and cost tracking.
- Introduced support for Jev as an evaluation-only decision model provider, implemented automatic fallback to generation models for text-writing evaluations, and optimized test runs to only build models required by active metrics.
- Enhanced onboarding and setup with a new "Connect a model" flow, standardized model configuration error codes, and real-time database tracking for onboarding checklist progress.

**Frontend v0.18.0:**
- Added a new Spans view to the Traces page with dedicated filters, a detailed span table, and the ability to open the trace drawer directly on specific spans.
- Enabled test creation directly from trace conversations, metric-free trace annotations, and displayed linked test counts on requirement cards.
- Introduced a "Connect a model" onboarding step for unconfigured setups and added support for Jev as an evaluation-only decision model provider.
- Improved UI usability with a prioritized notification banner container, a redesigned cost tooltip for token splits, and better multi-turn conversation evaluation displays.

**SDK v0.18.0:**
- Slimmed down the core SDK installation size by moving heavy dependencies (such as PyTorch and LiteLLM) to a new `[all]` extra, and updated the minimum requirement to Python 3.12.
- Added support for drafting single- or multi-turn tests directly from trace conversations using `Trace.to_test()`, and updated trace annotations to address traces by OTEL ID.
- Introduced decision models (including the Jev provider) for categorical evaluation, and added tracking and pricing for OpenAI and LiteLLM cached prompt tokens.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.17.1] - 2026-09-28

### Platform Release

This release includes the following component versions:
- **Backend 0.17.1**
- **Frontend 0.17.1**
- **SDK 0.17.1**

### Summary of Changes

**Backend v0.17.1:**
- Resolved a race condition in Architect executions using temporary Redis keys to prevent the system from getting stuck in a "Working" state on fast runs.
- Improved test rescoring by replaying stored outputs instead of re-running live tests, and ensured Goal Achievement is consistently scored on multi-turn test rescores.
- Enhanced quota enforcement by blocking runs that exceed the remaining limit and counting in-flight runs across all projects.
- Classified tests with no configured metrics as "Inconclusive" rather than "Error" to prevent false failure indications in run summaries.

**Frontend v0.17.1:**
- Improved the run summary grid by accurately counting requirement tests, displaying unscored/inconclusive tests with a new filter, and labeling built-in Goal Achievement rows.
- Restored the thinking indicator when switching to in-progress Architect sessions and fixed a race condition that caused the UI to get stuck.
- Prevented reruns from carrying forward stale model overrides, updated quota terminology to "test executions", and blocked runs that exceed remaining quotas.
- Visually distinguished the Team plan from the Enterprise plan by updating its badge to a silver crown.

**SDK v0.17.1:**
- Fixed a critical packaging issue where the SDK wheel was published without Python source files.
- Resolved an issue where `entity_id` was missing from trace annotations and improved error handling by surfacing detailed server-side messages in `RhesisAPIError`.
- Consolidated workflow intent definitions into a single structured YAML file to prevent configuration drift and improve validation.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.17.0] - 2026-09-22

### Platform Release

This release includes the following component versions:
- **Backend 0.17.0**
- **Frontend 0.17.0**
- **SDK 0.17.0**

### Summary of Changes

**Backend v0.17.0:**
- Introduced multi-currency support (USD, EUR, GBP, CHF) for trace and run costs, alongside accurate pricing for cached prompt tokens and clearer handling of unpriced runs.
- Migrated human reviews, metric tuning, and explorer labels to a unified, first-class "Annotations" entity with support for trace annotation via OTEL IDs.
- Added organization-level branding settings, allowing administrators to customize product names, colors, favicons, and fonts.
- Expanded MCP capabilities with a new Trello integration, manifest-driven tool providers, and dedicated trace-analysis tools for AI agents.

**Frontend v0.17.0:**
- Overhauled the tool connection drawer to dynamically render fields from provider manifests, replacing the old dropdown with a clean grid of tiles (including new Trello MCP integration) and a streamlined two-step setup flow.
- Introduced comprehensive cost tracking with support for multiple currencies (USD, EUR, GBP, CHF), live-updating cost cards during runs, and detailed cost/token split columns with server-side sorting in the traces and test runs grids.
- Fully transitioned from "reviews" to "annotations" with a unified AnnotationDrawer, allowing users to edit annotations directly from the hub, view annotation count badges on test runs, and filter annotations by test set, endpoint, metric, and date range.
- Added custom organization branding settings (colors, product name, favicon, and fonts with live preview) and a new user notification preferences tab.

**SDK v0.17.0:**
- Added first-class SDK entities for Traces, Spans, and Annotations, allowing users to query trace data, inspect span trees, and programmatically submit human verdicts directly from SDK objects.
- Introduced tracking and recording of cached prompt tokens (`cache_write` and `cache_read`) on LLM spans, with robust token extraction across major providers.
- Unified multi-turn conversation tracking across LangGraph, Haystack, Google ADK, and MAF integrations using a shared process-wide anchor store.
- Removed the unmaintained Ragas metric provider and its associated classes as a breaking change.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

### Removed

- Removed Ragas support across the SDK, backend and frontend. The project has been unmaintained
  since January 2026 and carried advisories with no upstream fix. Existing Ragas metrics and their
  associations are deleted by a backend migration; recorded test results keep their scores.



## [0.16.0] - 2026-09-16

### Platform Release

This release includes the following component versions:
- **Backend 0.16.0**
- **Frontend 0.16.0**
- **SDK 0.16.0**

### Summary of Changes

**Backend v0.16.0:**
- Added support for configurable endpoint timeouts (1–3600 seconds) and introduced `test_parameters` to allow per-test context injection in request mappings.
- Implemented major performance optimizations, including moving synchronous database operations off the main event loop, lazy database session instantiation for SDK WebSockets, and optimized Row-Level Security (RLS) queries.
- Enhanced telemetry capabilities by scoping trace metrics to test runs, enabling server-side sorting for trace lists, and persisting connector execution traces to a dedicated database table.
- Introduced `experiment_parameters` as the preferred, backward-compatible alias for experiment parameter injection.

**Frontend v0.16.0:**
- Enhanced the Trace UI and Test Run Summary with comprehensive token usage and cost tracking, including server-side sorting, subtree usage rollups, and project-level metrics.
- Added a dedicated "Reviews" tab to test runs to track and edit feedback, alongside a new Usage card showing run-specific token and cost metrics.
- Introduced support for `test_parameters` with a collapsible JSON editor in the playground chat and improved the test execution pipeline in the run test drawer.
- Added a configurable endpoint timeout setting (1-3600s) to the Overview tab and implemented JSON validation for request/response mappings.

**SDK v0.16.0:**
- Upgraded LangChain and LangGraph integrations to fix missing telemetry spans, automatically group turns by `thread_id`, and auto-trace retriever calls as `ai.retrieval`.
- Added a configurable `timeout_seconds` property to the `Endpoint` entity to control SDK and REST invoker timeouts.
- Introduced `test_parameters` (via `get_test_parameters()`) for per-test context, and added `experiment_parameters` as the preferred alias for `params`.
- Added a shared deferred-release queue for GenAI integrations (MAF and Google ADK) to optimize memory usage and turn text collection.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.15.2] - 2026-09-10

### Platform Release

This release includes the following component versions:
- **Backend 0.15.2**
- **Frontend 0.15.2**
- **SDK 0.15.2**

### Summary of Changes

**Backend v0.15.2:**
- Overhauled LangChain and LangGraph telemetry to ensure reliable, thread-safe tracing, support multi-turn conversation grouping via `thread_id`, and capture previously missing agent and retrieval spans.
- Significantly improved SDK WebSocket performance and throughput by lazy-loading database sessions and raising the default rate limit to 500 messages per second.
- Enabled database persistence for connector execution traces, returning a `trace_id` to prevent trace data loss on server restarts.
- Fixed a 403 authorization issue during onboarding by allowing users without an organization to gracefully access free-tier features.
- Added `test_parameters`, a freeform JSONB field on tests. Available in endpoint request mappings as `{{ test_parameters.<key> }}`, separate from experiment `params`.

**Frontend v0.15.2:**
- Updated platform and SDK dependencies to version 0.15.2
- Applied Prettier formatting fixes across 32 frontend files to improve codebase consistency
- Added a Test Parameters section to the test detail view, with a JSON editor for viewing and editing per-test parameters.

**SDK v0.15.2:**
- Upgraded LangChain and LangGraph ecosystem dependencies to current stable releases.
- Overhauled telemetry tracing to reliably capture all LangGraph nodes, multi-message prompts, tool calls, and RAG retrieval operations.
- Added automatic conversation grouping for LangGraph turns using `thread_id`.
- Improved concurrency safety, resolved memory leaks from in-flight runs, and ensured the integration cleanly unpatches when disabled.
- Added `test_parameters` field to the `Test` entity and the `ExecuteTestMessage` wire protocol.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.15.1] - 2026-09-04

### Platform Release

This release includes the following component versions:
- **Backend 0.15.1**
- **Frontend 0.15.1**
- **SDK 0.15.1**

### Summary of Changes

**Backend v0.15.1:**
- Enhanced test run reliability by resolving intermittent SDK response loss, expanding the Redis connection pool, and surfacing detailed execution failure reasons in the UI.
- Introduced one-click sign-in via secure 7-day magic links in team invitation emails, alongside new prompts and notifications for invited users to set a password.
- Implemented automated trace retention sweeps and telemetry ingest backstops to manage storage and enforce quota limits.
- Fixed multi-turn test generation to correctly honor requested requirements, respect custom batch sizes, and validate configuration fields.

**Frontend v0.15.1:**
- Improved page load performance and transitions by moving client-side redirects and data prefetching (for settings, playground, metrics, and test generation) to the server.
- Added a dismissible banner and in-app notifications prompting invited users who sign in via magic links to set a secure password.
- Fixed the SDK endpoint Mapping tab to display a read-only view instead of a blank panel, and improved the styling of the Function Parameters table.
- Enhanced validation on metric score fields to reject non-numeric inputs and provide clearer error messages.

**SDK v0.15.1:**
- Replaced the retired `gemini-2.0-flash` default model with `gemini-3.1-flash-lite` to prevent 404 errors on Vertex AI.
- Fixed multi-turn test generation to correctly respect and attribute requested requirements instead of defaulting to seeded ones.
- Added validation to correct requirement casing/whitespace and automatically retry/top up test batches when invalid tests are dropped.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.15.0] - 2026-09-01

### Platform Release

This release includes the following component versions:
- **Backend 0.15.0**
- **Frontend 0.15.0**
- **SDK 0.15.0**

### Summary of Changes

**Backend v0.15.0:**
- Enhanced target endpoint failure handling to capture and surface detailed HTTP status codes, error reasons, and raw response bodies (such as safeguarding rejections) across the UI and API.
- Significantly optimized test run detail page loading times by resolving N+1 database queries, caching verdict grids for completed runs, and lazy-loading heavy multi-turn transcripts.
- Aligned tier usage limits with published pricing, introduced enforcement for custom Enterprise quotas via license tokens, and added a visual plan status indicator with upgrade prompts to the sidebar.

**Frontend v0.15.0:**
- Enhanced test failure diagnostics by surfacing detailed HTTP status codes, error reasons, and raw response bodies directly within the test results UI.
- Improved navigation responsiveness with a new progress bar and custom page-shaped loading skeletons that eliminate layout shifts.
- Added a dedicated Plan indicator and Upgrade shortcut to the sidebar footer, ensuring clear visibility of subscription status and seamless upgrade paths.
- Optimized performance across detail pages, significantly reducing load times through parallelized server-side prefetching and lazy-loaded conversation transcripts.

**SDK v0.15.0:**
- Added default timeouts to all outbound HTTP requests (with dedicated limits for REST calls and LLM paths) to prevent indefinite hanging.
- Improved stability and type safety by resolving background asyncio task lifecycle issues and explicitly defining optional parameters across SDK signatures.
- Updated SDK guidelines to reference test runs by their human-readable names rather than UUIDs for better clarity.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.14.0] - 2026-08-27

### Platform Release

This release includes the following component versions:
- **Backend 0.14.0**
- **Frontend 0.14.0**
- **SDK 0.14.0**
- **Polyphemus 0.7.0**

### Summary of Changes

**Backend v0.14.0:**
Unified outcome model (execution vs. verdict), job tracking with activity logs, real-time WebSocket events, evaluation contracts, metric tuning, live verdict matrix, bulk delete endpoints, and advisory-locked migrations.

**Frontend v0.14.0:**
Live verdict grid for test runs with canvas rendering and WebSocket updates, user settings page with profile editing and password management, metric tuning tab with AI-powered prompt improvement, quota and usage UI, SSR prefetching across list and detail pages, and unified grid architecture.

**SDK v0.14.0:**
Google ADK and Haystack integrations, app-owned conversation turns, evaluation contract scoring, progress callbacks for synthesizers, connector startup hook and identity override, and deterministic judging.

**Polyphemus v0.7.0:**
Backend startup probe, prune protection for prd-base, changelog summary generation, optimized OWASP resync queries, and migration conflict fixes.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.13.0] - 2026-08-20

### Platform Release

This release includes the following component versions:
- **Backend 0.13.0**
- **Frontend 0.13.0**
- **SDK 0.13.0**
- **Polyphemus 0.6.0**

### Summary of Changes

**Backend v0.13.0:**
OWASP Top 10 test generation, in-app notifications via websockets, project-scoped token exchange, disposable email blocking, usage quota enforcement, error masking with secure logging, and eager loading refactor.

**Frontend v0.13.0:**
White-labeling and custom branding, OWASP test generation UI, real-time notification badges, usage quota banners, platform API key drawer, and behavior-to-requirement rename across all routes.

**SDK v0.13.0:**
OWASP synthesizer with single-turn and multi-turn generation, insights entity replacing legacy statistics, process-wide token tracking, and behavior-to-requirement rename.

**Polyphemus v0.6.0:**
Full migration from Cloud Run to Kubernetes managed via ArgoCD, configuration via Helm ConfigMaps, and removal of legacy deployment workflows.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.12.0] - 2026-08-06

### Platform Release

This release includes the following component versions:
- **Backend 0.12.0**
- **Frontend 0.12.0**
- **SDK 0.12.0**
- **Polyphemus 0.5.0**

### Summary of Changes

**Backend v0.12.0:**
- Added usage accounting and metering for flow resources (test executions, tracing spans, model tokens) and stock resources (seats, projects, endpoints), with new `/usage` endpoints and a YAML-driven quota registry.
- Added a flat Insights query API (`/insights/query`, `/insights/ids`) backed by new database views.
- Added Enterprise licensing foundations (Ed25519-signed JWT license tokens) and SSO-aware team invitations.
- Fixed N+1 query bottlenecks across 12 database entities, a Redis reconnect latch, and email deliverability in isolated clusters.

**Frontend v0.12.0:**
- Added a Usage dashboard (resource snapshot + historical timeline) gated to Organization Admins and Owners.
- Migrated the Insights page and Test Run Stats tab onto the new flattened Insights query API.
- Redesigned login/auth pages and migrated Metrics/Behaviors to server-driven pagination.
- Fixed Explorer session deletion, 504 timeouts on slow LLM calls, and several test result drawer UX bugs.

**SDK v0.12.0:**
- Added token usage tracking via an `on_usage` callback, normalized across providers, plus default request timeouts to prevent hangs.
- **Breaking:** removed the vendored adaptive-testing package (`rhesis.sdk.adaptive_testing`) — Explorer is now server-side only — and pruned its now-unused dependencies.
- **Breaking:** non-admin API tokens calling `/usage` endpoints now receive a 403.

**Polyphemus v0.5.0:**
- Integrated the OWASP Synthesizer for report-based test generation.
- Upgraded `vllm` and renamed the model deployment CLI flag to `--structured-outputs-backend`.
- Resolved multiple dependency CVEs (`aiohttp`, `cryptography`, `gitpython`, `mcp`).

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.11.0] - 2026-07-23

### Platform Release

This release includes the following component versions:
- **Backend 0.11.0**
- **Frontend 0.11.0**
- **SDK 0.11.0**

### Summary of Changes

**Backend v0.11.0:**
- Moved Garak probe import and synchronization to Celery background tasks to prevent backend timeouts and event loop blocking on large probe sets.
- Added bulk soft-delete endpoints for tests and scoped `QueryBuilder` eager loads to fix several N+1 query patterns.
- Added an Annotations review hub and Insights summarization via the Architect (Telemachus) agent.

**Frontend v0.11.0:**
- **Asynchronous Garak Import & Sync:** Redesigned the Garak probe import and synchronization flow to run as a background task with progress feedback instead of blocking the UI.
- Added an Annotations Review Hub and JSON-aware rendering in the test result drawer and Playground.

**SDK v0.11.0:**
- Fixed a crash in Garak detector metric evaluation by adding support for generator and scalar results.
- Resolved a `prompt_loader` template resolution issue on cloud deployments.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.10.0] - 2026-07-09

### Platform Release

This release includes the following component versions:
- **Backend 0.10.0**
- **Frontend 0.10.0**
- **SDK 0.10.0**

### Summary of Changes

**Backend v0.10.0:**
- Optimized database performance across list and detail endpoints by eliminating N+1 queries, splitting complex join queries,

**Frontend v0.10.0:**
- **Enterprise RBAC & Role Management (EE):** Introduced a comprehensive Role-Based Access Control

**SDK v0.10.0:**
- Added full integration for Pydantic AI, including auto-instrumentation via a native OpenTelemetry translator

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.9.1] - 2026-06-25

### Platform Release

This release includes the following component versions:
- **Backend 0.9.1**
- **Frontend 0.9.1**
- **SDK 0.9.1**

### Summary of Changes

**Backend v0.9.1:**
- Implemented a comprehensive Role-Based Access Control (RBAC) system featuring custom roles, token-

**Frontend v0.9.1:**
- Redesigned the Insights page into a behavior-centric pass rate view with expandable metric/topic rows

**SDK v0.9.1:**
#2004)*
        *   Backend/SDK support for Azure DevOps and

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.9.0] - 2026-06-11

### Platform Release

This release includes the following component versions:
- **Backend 0.9.0**
- **Frontend 0.9.0**
- **SDK 0.9.0**
- **Polyphemus 0.4.0**

### Summary of Changes

**Backend v0.9.0:**
- Introduced endpoint creation wizard with interactive test-and-map UI.
- Implemented project-level isolation, ambient scope, and security hardening.
- Added behavior tags, Redis chatbot sessions, and structured production logging.
- Centralized configuration: unified environment detection under `BACKEND_ENV`, separated application from administrative database credentials.
- Fixed test execution reliability, tenant scope in Celery tasks, RLS migration superuser requirement, and metric evaluation failures for single-turn tests.

**Frontend v0.9.0:**
- Major UI redesign across all pages and components, aligned with the Figma design system.
- Added endpoint creation wizard, behavior tags, support drawer, and multi-step model provider flow.
- Persisted default project selection in the project switcher.
- Fixed traces page empty state, race conditions, endpoints grid, and sidebar display issues.

**SDK v0.9.0:**
- Introduced `OWASPSynthesizer` for OWASP LLM Top 10 red-teaming.
- Refactored connector execution model with `EndpointContext`, replacing local backend execution.
- Fixed `system_prompt` stripping, event loop blocking in batch execution, and metric evaluation failures for single-turn tests.

**Polyphemus v0.4.0:**
- Pinned `uv` to version `0.11.19` in Docker service images.
- Fixed Docker build reliability by switching `uv` source to `mirror.gcr.io`.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)

## [0.8.0] - 2026-05-21

### Platform Release

This release includes the following component versions:
- **Backend 0.8.0**
- **Frontend 0.8.0**
- **SDK 0.8.0**
- **Polyphemus 0.3.0**

### Summary of Changes

**Backend v0.8.0:**
- **Feature:** Introduces parameter management and experiments, allowing users to define project-scoped parameter schemas, versioned experiments, and environment-based parameter routing.
- **Feature:** Adds Test Explorer, enabling users to build and evaluate test sets with enhanced capabilities.
- **Feature:** Implements per-organization OIDC SSO with Keycloak support in the Enterprise Edition, including token exchange and API clients.
- **Feature:** Migrates file storage from bytea to object storage (GCS/S3/local) for improved scalability and performance, especially for large uploads.
- **Fix:** Addresses multiple security vulnerabilities and improves Redis backend stability.


**Frontend v0.8.0:**
- Implemented Parameter Management and Experiments: Added project parameters, environments, and experiments features, including a parameter schema editor, experiment detail page, and experiment selector for test execution.
- Enhanced Test Explorer: Introduced a new Test Explorer feature with adaptive testing capabilities, including endpoints for creating, importing, and managing test sets, and improved UI for building and evaluating tests.
- Improved Architect Agent UX: Enhanced the Architect agent with plan tracking, task progress events, and a typo-tolerant entity resolution ladder, along with UI improvements for task progress display and plan management.
- Added File Handling Support: Added support for file handling across invocation paths, including image source type extraction, vision-based image description, and unified file content extraction.


**SDK v0.8.0:**
- Added project parameters and experiments with environment-based configuration, including a new `Parameters.get()` facade in the SDK.
- Unified parameter injection via `{{ params.* }}` in request mappings, replacing the legacy `@endpoint(parameters=...)` approach.
- Implemented file storage in object storage (GCS/S3/local) with streaming uploads, and added file handling support across invocation paths, including image and document extraction.
- Resolved security vulnerabilities and updated dependencies across all projects.


**Polyphemus v0.3.0:**
- Security: Addressed multiple security vulnerabilities by updating direct and transitive dependencies.
- Adversarial Hardening: Enhanced adversarial robustness by injecting a system primer on every request and hardening the primer to ban harmless outputs.
- Dependency Management: Streamlined dependencies by splitting backend dependencies into core and optional extras, reducing the Polyphemus image size.
- Bug Fix: Improved error handling by logging batch item failures instead of silently swallowing them.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.7.1] - 2026-05-07

### Platform Release

This release includes the following component versions:
- **Backend 0.7.1**
- **Frontend 0.7.1**
- **SDK 0.7.1**

### Summary of Changes

**Backend v0.7.1:**
- Fix(explorer): Return response payload after deleting test set to prevent serialization issues.
- Feat: Architect agent UX improvements with exploration progress trail, typo-tolerant entity resolution, collapsed task progress, and unified streaming bubble.
- Fix: Prevent streaming output bleed across Architect sessions and address code review improvements.
- Feat: Explorer copy and sidebar placement, adaptive testing tree endpoints, auto-generate embeddings on entity create/update, and add Rhesis Agent Skill with explore_endpoint via MCP.


**Frontend v0.7.1:**
- Fix: Architect agent UX improvements and exploration progress trail, including collapsing the progress trail and integrating it into the streaming bubble.
- Feat: Implemented typo-tolerant entity resolution for Architect agent.
- Feat: Renamed Adaptive Testing to Explorer and updated related endpoints and UI components.
- Fix: Prevented streaming output bleed across Architect sessions.


**SDK v0.7.1:**
- Fix: Improved Architect agent UX with exploration progress trail integrated into the chat and a "Done." marker upon task completion.
- Feat: Enhanced Architect agent's entity resolution with typo tolerance and improved plan tracking.
- Fix: Addressed issues with plan validation, task progress display, and potential ghost bubbles in multi-iteration scenarios.
- Chore: Updated dependencies, including `cryptography`, `pillow`, `aiohttp`, and `langchain-openai`.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.7.0] - 2026-04-23

### Platform Release

This release includes the following component versions:
- **Backend 0.7.0**
- **Frontend 0.7.0**
- **SDK 0.7.0**

### Summary of Changes

**Backend v0.7.0:**
- Introduced Rhesis Architect, an AI agent for test suite design and execution.
- Implemented adaptive testing embeddings and diversity-aware suggestions.
- Added flexible model selection for execution and evaluation models.
- Enhanced telemetry exporter with retry logic and exponential backoff.
- Fixed Garak probe-coupled detectors, UUID conversion errors, and email notifications on test generation completion.

**Frontend v0.7.0:**
- Rhesis Architect: new AI agent interface for intelligent test suite design and execution.
- Adaptive Testing: navigation to embeddings and diversity-aware suggestion features.
- Model Selection: added support for flexible model selection and execution models.
- Fixed Docker connectivity issues by standardizing default endpoints to `host.docker.internal`.

**SDK v0.7.0:**
- Introduced Rhesis Architect agent for test suite design and execution.
- Added adaptive testing embeddings and diversity-aware suggestions.
- Added flexible model selection and execution model support.
- Enhanced telemetry exporter with retry and exponential backoff.
- Fixed Garak probe-coupled detectors, LiteLLM strict JSON schema handling, and patched vulnerable dependencies.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.6.12] - 2026-04-09

### Platform Release

This release includes the following component versions:
- **Backend 0.6.11**
- **Frontend 0.6.12**
- **SDK 0.6.12**
- **Polyphemus 0.2.9**

### Summary of Changes

**Backend v0.6.11:**
- **New Feature:** Added core embedding generation services and tasks for vector embeddings, including deduplication and stale embedding cleanup.
- **New Feature:** Implemented automatic source chunking service with soft-delete and re-chunking support.
- **Improvement:** Replaced Celery chord fan-out with an async batch execution engine for faster test runs and added a cancel test run endpoint.
- **Improvement:** Enhanced adaptive testing with streaming suggestions, UI improvements, and the ability to export to regular test sets.


**Frontend v0.6.12:**
- Implemented asynchronous batch execution engine for tests, replacing chord fan-out, improving performance and adding test run cancellation.
- Added "echo" use case to chatbot, returning user input verbatim without LLM calls or rate limit consumption.
- Introduced adaptive testing features including streaming suggestions, batch accept, segmented progress bar, export to regular test sets, user feedback, per-metric evaluation details, and settings management.
- Improved file import functionality with fixes for XLSX parsing, support for multi-turn turn configuration, and test-type mismatch warnings.
- Enhanced performance through thread-local clients for HTTP and RPC connections, reduced object construction, and mop-up pass for retrying transient failures.
- Added cancel test run endpoint and UI, allowing users to cancel in-progress test runs.


**SDK v0.6.12:**
- feat: Added lightweight `rhesis-telemetry` package for telemetry foundation.
- feat: Implemented async batch execution engine for tests, improving concurrency and performance.
- feat: Added "echo" chatbot use case that returns user input verbatim without LLM calls.
- feat: Introduced test run cancellation functionality with UI and backend support.
- perf: Optimized batch execution performance by reusing thread-local clients and reducing object construction.
- fix: Implemented lazy loading for metrics, services, and models to improve SDK startup time.
- feat: Added user feedback functionality for adaptive testing suggestion generation.


**Polyphemus v0.2.9:**
- Removed PyTorch dependency, reducing Docker image size.
- Implemented NIST-aligned password hardening with increased minimum length and breach checks.
- Fixed issues with test run metrics filtering and display in the frontend.
- Add attachments column to tests grid.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.6.11] - 2026-03-26

### Platform Release

This release includes the following component versions:
- **Backend 0.6.10**
- **Frontend 0.6.11**
- **SDK 0.6.11**

### Summary of Changes

**Backend v0.6.10:**
- Added trace metrics evaluation system with per-turn and per-conversation metric evaluation via Celery tasks.
- Added trace review system with human review overrides for traces, turns, and individual metrics.
- Added SQL-level trace metrics aggregation for improved performance over Python-side processing.
- Added Trace scope to MetricScope, enabling metrics to target traces alongside test results.
- Added configurable debounce for conversation-level metric evaluation.
- Introduced ReviewTarget enum for type-safe review target constants across the codebase.
- Added task and comment support for traces.
- Improved operational safety: sanitized API error messages, added Celery task time limits, and refined retry strategy for transient errors.

**Frontend v0.6.11:**
- Added trace metrics tab with detailed per-metric breakdown, status indicators, and metric-level reviews.
- Added trace reviews tab with per-turn and per-metric human review overrides.
- Added trace review drawer for submitting reviews with target selection and status toggles.
- Added project-level trace metrics configuration with bulk selection and removal.
- Added evaluation status filter to the traces list with pass/fail/pending filtering.
- Added dedicated trace detail page at `/traces/[identifier]`.
- Improved trace filters with theme-aware styling replacing hardcoded colors.
- Added error boundary around trace drawer content for improved resilience.
- Memoized span attribute categorization for better render performance.

**SDK v0.6.11:**
- Replaced custom chunking logic with `chonkie`-backed strategies (TokenChunker, SentenceChunker, RecursiveChunker), improving text splitting capabilities. Deprecated the custom SemanticChunker.
- Fixed a security vulnerability by pinning the `litellm` dependency to version <=1.82.3 due to compromised newer versions.
- Improved connector stability by making test and metric executions non-blocking, preventing connection drops during concurrent runs.
- Removed strict input validation from base judge to support conversational trace metrics evaluation.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.6.10] - 2026-03-23

### Platform Release

This release includes the following component versions:
- **Backend 0.6.9**
- **Frontend 0.6.10**
- **SDK 0.6.10**

### Summary of Changes

**Backend v0.6.9:**
- Added API endpoint to delete adaptive testing test sets.
- Added SDK stats API for test runs and test results.
- Exposed test execution context in request mapping templates.
- Improved backend performance with DB views, indexes, and cleanup.
- Implemented NIST-aligned password hardening with breach checks.
- Added overwrite functionality for test generation and evaluation in adaptive testing.
- Refactored metric configuration handling and evaluation.
- Migrated feedback and polyphemus emails to backend email service.
- Added evaluate endpoint and UI for adaptive testing.
- Fixed welcome email not sent on email/password and magic link sign-up.
- Added attachments column to tests grid.
- Fixed counts including soft-deleted records.
- Fixed MCP auth: use system default model and fix credential testing.
- Bumped security deps (tornado, langgraph, mcp-atlassian).


**Frontend v0.6.10:**
- Redesigned login and registration pages with a new white-dominant theme and improved accessibility.
- Added the ability to delete adaptive testing test sets.
- Implemented overwrite functionality for test generation and evaluation in adaptive testing.
- Improved test run detail page search functionality and fixed pagination issues.
- Added an Attachments column to the Tests grid, displaying the number of attached files.


**SDK v0.6.10:**
- Added `TestRuns.stats()` and `TestResults.stats()` methods for retrieving test run and result statistics, including optional pandas DataFrame conversion.
- Implemented NIST-aligned password hardening with zxcvbn strength scoring, context-specific word blocking, and HaveIBeenPwned breach checks. Minimum password length increased to 12 characters.
- Improved metric evaluation by refactoring the MetricEvaluator to use a strategy pattern, allowing for more flexible backend integrations and streamlined configuration handling.
- Made SDK metrics evaluation async-first, enhancing performance with asynchronous execution methods in judges and metrics.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.6.9] - 2026-03-12

### Platform Release

This release includes the following component versions:
- **Backend 0.6.8**
- **Frontend 0.6.9**
- **SDK 0.6.9**
- **Polyphemus 0.2.8**

### Summary of Changes

**Backend v0.6.8:**
- Adds multi-target review annotations for test runs, allowing reviews of turns, metrics, and test results with override logic to mutate test data based on review verdicts.
- Introduces SDK-side metric evaluation via a new `@metric` decorator and connector protocol, enabling client-side metric execution and integration with the backend.
- Enhances conversation evaluation with per-turn metadata, context, and tool_calls, providing richer information for conversational metrics and judges.
- Refactors backend logging to use the standard Python `logging` library, improving maintainability and configurability.


**Frontend v0.6.9:**
- Adds multi-target review annotations, including @mention support in review comments, resizable split panels, and review overrides reflected in test results.
- Enhances conversation evaluation with per-turn metadata, context, and tool_calls, displayed in the conversation history.
- Improves project management with pagination, search, and filters in the projects list, along with disambiguation of duplicate project names.
- Upgrades dependencies to address security vulnerabilities and adds comprehensive E2E test coverage for all overview and detail pages.


**SDK v0.6.9:**
- Fix: Resolved issues with the Polyphemus provider, including bad requests and updated default model name.
- Feature: Upgraded Garak to v0.14 with dynamic probe generation, centralized detector registry, and code quality improvements.
- Feature: Implemented async-first model generation for improved performance, including updates to LiteLLM, RhesisLLM, and VertexAILLM providers.
- Feature: Added per-turn metadata, context (RAG sources), and tool_calls to conversation evaluation, enhancing conversational metrics and providing more detailed information in the UI.
- Feature: Implemented batch processing and retry mechanisms in the synthesizer for more efficient test set generation.
- Fix: Resolved multiple security vulnerabilities by upgrading dependencies and adding npm overrides.


**Polyphemus v0.2.8:**
- Upgraded to Python 3.12 with corresponding dependency updates and conflict resolution.
- Added `generate_batch` endpoint for handling multiple requests.
- Implemented rolling model replacement for Vertex AI deployments to ensure zero-downtime updates.
- Resolved multiple security vulnerabilities in dependencies.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.6.8] - 2026-03-05

### Platform Release

This release includes the following component versions:
- **Backend 0.6.7**
- **Frontend 0.6.8**
- **SDK 0.6.8**

### Summary of Changes

**Backend v0.6.7:**
- Added multi-file attachment support for tests, traces, and playground, including file upload/download, format filters, and UI elements.
- Enhanced chatbot functionality with file upload support and JSON output mode.
- Improved test run detail view with metadata, file sections, and trace drawer integration.
- Added LiteLLM Proxy, Azure AI, and Azure OpenAI provider support.


**Frontend v0.6.8:**
- Added support for file attachments to tests, test results, and chat functionality, including UI elements for upload, download, and display.
- Enhanced test run detail view with metadata, context, pretty-printed JSON, file attachments, and navigation improvements.
- Introduced LiteLLM Proxy, Azure AI, and Azure OpenAI provider support with optional API base and version configurations.
- Improved test coverage with new unit, integration, E2E, and accessibility tests, along with fixes for various bugs and UI issues.


**SDK v0.6.8:**
- Added multi-file attachment support for tests, traces, and playground, including file upload, download, and display in the UI.
- Added Azure AI Studio and Azure OpenAI providers.
- Added `connect()` blocking API for connector-only scripts.
- Enhanced SDK model factory with registry-driven creation for easier provider management.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.6.7] - 2026-03-02

### Platform Release

This release includes the following component versions:
- **Backend 0.6.6**
- **Frontend 0.6.7**
- **SDK 0.6.7**
- **Polyphemus 0.2.7**

### Summary of Changes

**Backend v0.6.6:**
- Added explicit `min_turns` parameter to test configuration, allowing control over early stopping behavior.
- Improved turn budget handling in Penelope, including turn-aware prompts and deepening strategies, and preventing premature stopping.
- Enhanced metric handling, including pagination on the frontend and passing `conversation_history` to conversational metrics.
- Added methods to TestSet for bulk association/disassociation of tests.


**Frontend v0.6.7:**
- Enhanced multi-turn evaluation with accurate turn counting (user-assistant pairs), `min_turns`/`max_turns` configuration, and SDK improvements for metric handling.
- Added explicit `min_turns` parameter for early stop control in conversational tests, configurable through a range slider in the frontend.
- Improved metric handling in the SDK with create-or-update support, ID preservation, and fixes for null value overwrites.
- Added methods to associate/disassociate tests with TestSets without recreating them.
- Fixed metrics page pagination to display all backend type tabs.


**SDK v0.6.7:**
- Added explicit `min_turns` parameter to control early stopping in tests, replacing instruction-based regex parsing.
- Improved turn budget handling in Penelope, including turn-aware prompts, explicit min/max turn labeling, and preventing spurious turn count criteria in goal judging.
- Enhanced metric handling in the SDK, including create-or-update support for metric push, preservation of IDs on pull, and fixes for conversational metric evaluation.
- Added methods to TestSet for bulk association/disassociation of tests, improving test set management.


**Polyphemus v0.2.7:**
Initial release or no significant changes.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.6.6] - 2026-02-26

### Platform Release

This release includes the following component versions:
- **Backend 0.6.5**
- **Frontend 0.6.6**
- **SDK 0.6.6**
- **Polyphemus 0.2.6**

### Summary of Changes

**Backend v0.6.5:**
- Security: Mitigated OAuth callback URL host header poisoning vulnerability. Addressed multiple Dependabot security alerts by updating vulnerable dependencies (cryptography, pillow, fastmcp, redis, langgraph-checkpoint, marshmallow, virtualenv, mammoth, langchain-core).
- Polyphemus Integration: Added core Polyphemus integration including service delegation tokens, access control system with request/grant workflow, and frontend UI for access requests.
- Tracing: Implemented conversation-based tracing across SDK, backend, and frontend, enabling the linking of multi-turn conversation interactions under a shared trace_id. Added UI improvements for conversation traces, including turn navigation, edge labels, and resizable trace detail drawer.
- Test Set Type Enforcement: Enforced the requirement of `test_set_type` on test set creation across the backend, frontend, and SDK, and enforced type-matching when assigning tests to test sets.


**Frontend v0.6.6:**
- Added Polyphemus access request UI, including access request modal, model card UI states, and Polyphemus provider icon/logo.
- Improved trace UI with conversation tracing support, including conversation icon in trace list, type filter buttons, Conversation View tab, turn labels, and turn navigation.
- Enhanced trace graph view with turn labels on edges, progressive agent invocation count, and improved edge routing.
- Fixed security vulnerabilities in frontend transitive dependencies.


**SDK v0.6.6:**
- Enhanced Polyphemus integration with access control, delegation tokens, and UI.
- Improved LLM error handling with retries, logging, and fallback mechanisms.
- Added conversation-based tracing across SDK, backend, and frontend for multi-turn interactions.
- Addressed multiple security vulnerabilities by updating dependencies and migrating to PyJWT.


**Polyphemus v0.2.6:**
- Added rate limiting to the Polyphemus service.
- Implemented access control and delegation tokens for Polyphemus authentication, including a request/grant workflow and frontend UI.
- Deployed vLLM to Vertex AI for Polyphemus, including caching GCP credentials and adding retry logic.
- Resolved multiple security vulnerabilities by updating dependencies, including migrating from python-jose to PyJWT.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.6.5] - 2026-02-18

### Platform Release

This release includes the following component versions:
- **Backend 0.6.4**
- **Frontend 0.6.5**
- **SDK 0.6.5**

### Summary of Changes

**Frontend v0.6.5:**
- Introduced AI-powered auto-configuration for endpoint mappings.
- Added evaluation of three-tier metrics during live multi-turn executions.
- Integrated a default Rhesis embedding model for new projects.
- Implemented duplication of endpoints, behaviors, and metrics.
- Introduced adaptive testing capabilities.
- Fixed test run metric filtering and endpoint creation bugs.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)

## [0.6.4] - 2026-02-12

### Platform Release

This release includes the following component versions:
- **Backend 0.6.3**
- **Frontend 0.6.4**
- **SDK 0.6.4**
- **Polyphemus 0.2.5**

### Video Overview

Watch the overview of this release:
- Metrics per Run + Output re-runs: https://youtu.be/vdbWfqhQpZs
- Multi-Agent Workflow Testing & Observability: https://youtu.be/OH7e_7q7_oU

### Summary of Changes

**Backend v0.6.3:**
- Added split-view playground with test creation from conversations.
- Implemented file import for test sets with support for CSV, JSON, JSONL, and Excel formats.
- Enhanced test set execution with rescoring, last run retrieval, and metric management.
- Introduced user-configurable embedding model settings and connection testing.
- Replaced Auth0 with a native authentication system including email verification, password reset, and magic link.


**Frontend v0.6.4:**
- Added split-view playground with test creation from conversations, including a drawer with LLM-extracted pre-filled fields for both single-turn and multi-turn tests.
- Implemented file import for test sets, supporting CSV, JSON, JSONL, and Excel formats with column mapping and user-friendly error handling.
- Added user-configurable embedding model settings, allowing users to select their preferred embedding model and test the connection.
- Introduced test output reuse and re-scoring capabilities, enabling users to re-evaluate metrics on stored outputs without invoking endpoints, and added a "Scoring Target" dropdown to execution drawers.
- Replaced Auth0 with a native authentication system, including email verification, password reset, magic link, and OAuth support, and added refresh token rotation for improved security.


**SDK v0.6.4:**
- Introduces a split-view playground with test creation from conversations, including file import for test sets and flat convenience fields for multi-turn test configurations.
- Adds rescore, last_run, and metric management capabilities to TestSet, along with user-configurable embedding model settings and improved model connection testing.
- Implements a native authentication system replacing Auth0, featuring email verification, password reset, magic link login, and refresh token rotation.
- Improves error messages for model configuration and worker availability, providing clearer guidance for users to resolve issues.


**Polyphemus v0.2.5:**
- Enabled BetterTransformer optimization in Polyphemus, resulting in a 1.5-2x inference speedup.
- Improved error messages for model configuration and worker availability issues, providing users with clear guidance on how to resolve them.
- Enhanced model connection testing, validating model configurations with actual API calls and displaying specific error messages in the UI.
- Updated dependencies to address security vulnerabilities (CVEs) in packages like cryptography, nbconvert, langsmith, protobuf, python-multipart, and others.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.6.3] - 2026-02-05

### Platform Release

This release includes the following component versions:
- **Backend 0.6.2**
- **Frontend 0.6.3**
- **SDK 0.6.3**

### Summary of Changes

**Backend v0.6.2:**
- Added interactive "Playground" for testing endpoints with real-time WebSocket communication, including trace linking and message copy functionality.
- Implemented Jira ticket creation directly from tasks via MCP, with optional Jira space selection during tool connection setup.
- Enhanced WebSocket retry mechanism for improved robustness, including increased reconnect attempts and visibility detection.
- Added creation dates to tests and test sets in the frontend.


**Frontend v0.6.3:**
- feat: Added interactive playground for testing conversational endpoints with real-time WebSocket communication and trace linking.
- feat: Added Jira ticket creation from tasks via MCP integration.
- feat: Enhanced trace visualization with a new Graph View and improved agent tracing, including I/O capture and handoffs.
- feat: Added a `./rh dev` command for simplified local development setup.
- fix: Improved UI/UX with various fixes, including validation improvements and dark mode adjustments.


**SDK v0.6.3:**
- Adds a new interactive playground for testing conversational endpoints with real-time WebSocket communication, including trace viewing and endpoint pre-selection.
- Enhances trace visualization with a new Graph View, agent tracing support, and improved token extraction.
- Introduces JSON and JSONL import/export methods for TestSets.
- Improves WebSocket robustness with enhanced retry mechanism and fixes several SDK test issues.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.6.0] - 2026-01-29

### Platform Release

This release includes the following component versions:
- **Backend 0.6.1**
- **Frontend 0.6.2**
- **SDK 0.6.2**

### Summary of Changes

**Backend v0.6.1:**
- Added Garak LLM vulnerability scanner integration with Redis caching for probe enumeration.
- Implemented 3-level metrics hierarchy for test execution allowing execution-time metric overrides.
- Added MCP Jira/Confluence (Atlassian Stdio), GitHub repository retrieval, and observability integrations.
- Upgraded FastAPI/Starlette, security dependencies, and optimized Docker image with CPU-only PyTorch.

**Frontend v0.6.2:**
- Added 3-level metrics hierarchy UI for test execution with metric source selection.
- Integrated Garak LLM vulnerability scanner import UI for test sets.
- Added MCP Atlassian, GitHub, and observability support in the UI.
- Added context and expected response fields to test run detail view.

**SDK v0.6.2:**
- Added Model entity with provider auto-resolution and Project entity with integration tests.
- Implemented batch processing, embedders framework, and Vertex AI support.
- Added Garak detector metric integration and MCP observability with OpenTelemetry tracing.
- Implemented continuous slow retry mode for connector resilience.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.5.5] - 2026-01-15

### Platform Release

This release includes the following component versions:
- **Backend 0.6.0**
- **Frontend 0.6.0**
- **SDK 0.6.0**
- **Polyphemus 0.2.4**

### Summary of Changes

**Backend v0.6.0:**
- Enhanced connectivity with MCP (Multi Cloud Provider) including Github support and multi-transport capabilities.
- Improved observability with comprehensive OpenTelemetry integration for tracing, visualization, and filtering.
- Chatbot intent recognition added.
- Streamlined organization onboarding with integrated test execution.


**Frontend v0.6.0:**
- Enhanced SDK tracing with improved visualization and filtering in the UI.
- Improved MCP connection stability and added a new GitHub MCP provider.
- Integrated test execution into the organization onboarding process.


**SDK v0.6.0:**
- Added dependency injection support with `bind` parameter in endpoint decorators.
- Enhanced SDK tracing with async support, smart serialization, and improved I/O display.
- Introduced OpenTelemetry integration for basic telemetry.
- Added Chatbot Intent Recognition functionality.


**Polyphemus v0.2.4:**
- Added `bind` parameter to endpoint decorator for dependency injection.
- Introduced Bucket Model for improved data management.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.5.4] - 2025-12-18

### Platform Release

This release includes the following component versions:
- **Backend 0.5.4**
- **Frontend 0.5.4**
- **SDK 0.5.2**
- **Polyphemus 0.2.3**

### Summary of Changes

**Backend v0.5.4:**
- Added a new Polyphemus provider.
- Polyphemus provider now supports schema definitions.


**Frontend v0.5.4:**
- Added new Polyphemus provider with schema support.
- Documentation improvements including guides and SDK metrics.
- Dependency updates for Next.js and Nodemailer.


**SDK v0.5.2:**
- Added a new Polyphemus provider with schema support.
- Improved MCP (likely referring to a component within the SDK) error handling and usability.
- Enhanced metric creation with support for categories and threshold operators.
- Improved generation prompts using research-backed techniques.


**Polyphemus v0.2.3:**
Initial release or no significant changes.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.5.3] - 2025-12-11

### Platform Release

This release includes the following component versions:
- **Backend 0.5.3**
- **Frontend 0.5.3**
- **Polyphemus 0.2.2**

### Summary of Changes

**Backend v0.5.3:**
- Improved MCP authentication and error handling, enhancing usability.
- Added unique constraint to `nano_id` columns in the database.
- Enhanced testing capabilities with endpoint connection testing and multi-turn test support.
- Notifications now separate execution status from test results in emails.


**Frontend v0.5.3:**
- Improved trial drawer with multi-turn support and UX enhancements.
- Added multi-turn test support in manual test writer.
- Fixed authentication errors and improved UX for MCP (Model Comparison Platform).
- Resolved cursor focus loss in title and description fields.


**Polyphemus v0.2.2:**
- Fix: Rate limiting now occurs after authentication, preventing unintended rate limits on unauthenticated requests.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.5.2] - 2025-12-08

### Platform Release

This release includes the following component versions:
- **Backend 0.5.2**
- **Frontend 0.5.2**

### Summary of Changes

**Backend v0.5.2:**
- Added a Test Connection Tool for easier configuration and troubleshooting.
- Removed permission restrictions from entity routes.
- Fixed: Activities API response now returns valid fields.


**Frontend v0.5.2:**
- Security: Updated React and Next.js to address CVE-2025-55182.
- Test Runs: Added support for tags.
- Metrics: Added support for categories and threshold operators.
- Added Test Connection Tool.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)



## [0.5.1] - 2025-12-04

### Platform Release

This release includes the following component versions:
- **Backend 0.5.1**
- **Frontend 0.5.1**
- **Polyphemus 0.2.1**

### Summary of Changes

**Backend v0.5.1:**
- Modernized dashboard with MUI X charts and activity timeline.
- Improved connector output mapping with message field support.
- Added support for OpenRouter provider.
- Increased exporter timeout from 10 to 30 seconds.


**Frontend v0.5.1:**
- Modernized dashboard with MUI X charts and activity timeline.
- Improved MCP import and tool selector dialogs.
- Added grid state persistence to localStorage.
- Backend execution RPC fixes and UI improvements.


**Polyphemus v0.2.1:**
- Added "Is Verified" status to user profiles.
- Users can now be marked as verified.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.5.0] - 2025-11-27

### Platform Release

This release includes the following component versions:
- **Backend 0.5.0**
- **Frontend 0.5.0**
- **SDK 0.5.0**
- **Polyphemus 0.2.0**

### Summary of Changes

**Backend v0.5.0:**
- Added support for multi-turn conversations, including preview, generation, and testing.
- Implemented tool configuration frontend and database persistence for onboarding progress.
- Introduced bidirectional SDK connector with intelligent auto-mapping and in-place test execution.
- Improved test generation and fixed various bugs related to test creation, listing, and format.


**Frontend v0.5.0:**
- Redesigned test results and knowledge detail pages with improved filters and UX.
- Implemented client-side search filter for test results and improved behavior-metrics relation UI.
- Introduced interactive onboarding tour and multi-turn conversation preview in test generation.
- Added tool configuration frontend, tool source type, and bidirectional SDK connector.


**SDK v0.5.0:**
- Added bidirectional SDK connector with intelligent auto-mapping.
- Improved multi-turn test support, including format fixes and comprehensive functionality.
- Enhanced synthesizers and model listing for providers.
- Introduced database functionality for MCP Tool.


**Polyphemus v0.2.0:**
- Added authentication and Google Cloud deployment support.
- Implemented a new benchmarking framework with improved model handling and integration with SDK modules.
- Introduced new metrics including cost heuristic, context retention, and refusal detection; also added summaries and reports.
- Improved judge model memory management and optimized file access.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)



## [0.4.3] - 2025-11-17

### Platform Release

This release includes the following component versions:
- **Backend 0.4.3**
- **Frontend 0.4.3**
- **SDK 0.4.2**

### Summary of Changes

**Backend v0.4.3:**
- Added centralized conversation tracking for improved multi-turn conversation handling.


**Frontend v0.4.3:**
- Fixes a bug that caused the frontend Docker image to fail during local deployment.
- Resolves a file ownership issue (chown bug).


**SDK v0.4.2:**
Initial release or no significant changes.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.4.2] - 2025-11-13

### Platform Release

This release includes the following component versions:
- **Backend 0.4.2**
- **Frontend 0.4.2**
- **SDK 0.4.1**

### Summary of Changes

**Backend v0.4.2:**
- Added support for multi-turn tests, including configuration, execution, and conversational metrics.
- Improved local development setup with Docker Compose and enhanced command-line interface.
- Introduced generic MCP (Multi-Choice Prompting) integration endpoints and user model configuration.
- Added scenarios, tags and comments infrastructure for sources, and improved test set type handling.


**Frontend v0.4.2:**
- Implemented multi-turn test support with configuration UI, goal display, and metrics integration.
- Simplified MCP import workflow to a single-step process with Notion integration in the knowledge page.
- Enhanced test set management with test type display and filtering.
- Improved local development setup with Docker Compose and auto-login feature.


**SDK v0.4.1:**
- Added support for Langchain integration and Penelope language model.
- Introduced Conversational Metrics infrastructure with Goal Achievement Judge and DeepEval integration.
- Enhanced Multi-Chain Processing (MCP) Agent with autonomous ReAct loop, improved error handling, and provider configuration.
- Added structured output support for tool calling via Pydantic schemas and improved VertexAI provider reliability.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.4.1] - 2025-10-30

### Platform Release

This release includes the following component versions:
- **Backend 0.4.1**
- **Frontend 0.4.1**
- **SDK 0.4.0**

### Summary of Changes

**Backend v0.4.1:**
- Added comprehensive OpenTelemetry telemetry system for enhanced monitoring and analytics.
- Enhanced test generation with iteration context support and replaced document uploads with source IDs for improved source tracking.
- Integrated SDK metrics, simplified metric evaluation, and migrated database to SDK format for improved metric handling.
- Introduced soft deletion and cascade-aware restoration for entities, enhancing data management and recovery capabilities.


**Frontend v0.4.1:**
- Enhanced test generation with improved UI, backend support, and source context display. Replaced "Documents" terminology with "Sources" throughout the application.
- Implemented OpenTelemetry for enhanced monitoring and improved telemetry data handling.
- Added support for additional file formats (.pptx, .xlsx, .html, .htm, .zip) for knowledge source uploads with drag-and-drop functionality.
- Improved the display of test results, including error status icons, execution time for failed runs, and quick search functionality in the test runs grid.


**SDK v0.4.0:**
- Added Cohere and Vertex AI LLM providers, and Ollama integration.
- Enhanced AI-based test generation with iteration context support and source ID tracking.
- Improved metrics integration with Ragas and DeepEval, including updated DeepEval to v3.6.7 and new metrics.
- Refactored and improved error handling and schema support for LLM providers, including OpenAI-wrapped schemas.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.4.0] - 2025-10-16

### Platform Release

This release includes the following component versions:
- **Backend 0.4.0**
- **Frontend 0.4.0**
- **SDK 0.3.1**

### Summary of Changes

**Backend v0.4.0:**
- Added support for user-defined LLM providers and model configuration, including metric-specific models and a dedicated model connection test service.
- Implemented soft delete functionality for users and organizations, including recycle bin management and GDPR user anonymization.
- Enhanced source handling with dynamic source types, hybrid cloud/local storage, and improved document extraction.
- Added user settings API endpoints for managing default models and other user-specific configurations.


**Frontend v0.4.0:**
- Enhanced Knowledge section with source upload functionality, improved source preview, and OData filtering for sources grid.
- Redesigned Test Runs detail page with a modern dashboard interface, comprehensive comparison view, and human review integration.
- Improved Models (formerly LLM Providers) management with a new edit modal, connection testing, and API key visibility toggle.
- Added advanced filtering for test results and improved overall UI consistency by using theme values and standardizing styling across components.


**SDK v0.3.1:**
- Added support for user-defined LLM provider generation and execution.
- Enhanced DocumentExtractor with BytesIO support.
- Added `model` parameter support to synthesizer factory and updated ParaphrasingSynthesizer.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.3.0] - 2025-10-02

### Platform Release

This release includes the following component versions:
- **Backend 0.3.0**
- **Frontend 0.3.0**
- **SDK 0.3.0**

### Summary of Changes

**Backend v0.3.0:**
- Added persistent storage for documents with new `StorageService` and updated document endpoints.
- Implemented robust organization-level data isolation and access control across all entities and CRUD operations.
- Enhanced comment and task management features, including email notifications and improved comment counting.
- Introduced a new endpoint for generating test configurations.


**Frontend v0.3.0:**
- **Complete rebranding initiative**: Introduced new Rhesis AI brand identity with updated color palette, logos, and visual design system.
- Implemented comprehensive frontend testing infrastructure.
- Enhanced task management features, including editable task titles, improved UI consistency, and navigation improvements.
- Improved UI/UX across various components, including dashboards, metrics pages, and data grids, with a focus on theme consistency and error handling.


**SDK v0.3.0:**
- Added functionality to push and pull metrics, including categorical and numeric prompt metrics.
- Introduced configuration options for metrics, including enum support and backend configuration.
- Refactored metric classes for improved structure and reusability.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.2.4] - 2025-09-18

### Platform Release

This release includes the following component versions:
- **Backend 0.2.4**
- **Frontend 0.2.4**
- **SDK 0.2.4**

### Summary of Changes

**Backend v0.2.4:**
- Added task management functionality with statuses, priorities, assignments, and email notifications.
- Integrated DocumentSynthesizer for automated document-based test generation.
- Enhanced test set attributes with document sources and metadata tracking.
- Improved database session handling and refactored routes for better performance and maintainability.


**Frontend v0.2.4:**
- Added "Source Documents" section to individual test detail and Test Set Details pages.
- Test sets now display document name and description.
- Project title/description updates without requiring a page reload.
- Added a send button to the comment text box.


**SDK v0.2.4:**
- Rewritten benchmarking framework to integrate SDK modules and improve model handling.
- Introduced `Document` dataclass and `DocumentSynthesizer` for document text extraction and chunking, replacing dictionary-based document handling.
- Added new LLM providers (including Ollama) and improved error handling.
- Refactored metrics, including prompt metrics, and moved them from the backend to the SDK.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.2.3] - 2025-09-04

### Platform Release

This release includes the following component versions:
- **Backend 0.2.3**
- **Frontend 0.2.3**
- **SDK 0.2.3**

### Summary of Changes

**Backend v0.2.3:**
- Added test run stats endpoint with performance improvements.
- Implemented comment support with CRUD operations, API endpoints, and emoji reactions.
- Introduced LLM service integration with schema support and provider modes.
- Improved environment variable handling for local development and deployment flexibility.


**Frontend v0.2.3:**
- Added comments feature for collaboration on tests, test sets, and test runs.
- Improved metrics creation and editing workflow with visual feedback, loading states, and optimized API calls.
- Enhanced test run details with dynamic charts and a test run stats endpoint.
- Fixed tooltip visibility issues and improved performance of the test run datagrid.


**SDK v0.2.3:**
- Renamed and reorganized LLM provider components for clarity and improved structure.
- Added support for JSON schemas in LLM requests, enabling structured responses.
- Introduced API key handling for LLM providers.
- Removed pip from SDK dependencies and updated uv.lock.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.2.2] - 2025-08-22

### Platform Release

This release includes the following component versions:
- **Backend 0.2.2**
- **Frontend 0.2.2**
- **SDK 0.2.2**

### Summary of Changes

**Backend v0.2.2:**
- Added document content extraction endpoint and document support to the `/test-sets/generate` endpoint, enabling processing of `.docx`, `.pptx`, and `.xlsx` formats.
- Implemented Redis authentication and updated environment configuration for enhanced security and management.
- Improved Docker configuration and startup scripts for a more robust and streamlined deployment process.
- Enhanced error handling for foreign key violations and improved consistency across backend routes, particularly for UUID validation and demographic routers.
- Added unit tests for backend components.


**Frontend v0.2.2:**
- Improved document upload experience with automatic metadata generation and updated supported file extensions.
- Enhanced project creation and management, including fixes for project name truncation and automatic refreshing after creation.
- Refactored and improved form validation and UI elements across the application.
- Updated Docker configuration for production mode and improved startup scripts.


**SDK v0.2.2:**
- Migrated document extraction from docling to markitdown, adding support for docx, pptx, and xlsx formats.
- Removed support for .url and .youtube file extensions.
- Improved code style and consistency with automated linting and formatting.


See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.2.1] - 2025-08-08

### Platform Release

This release includes the following component versions:
- **Backend 0.2.1**
- **Frontend 0.2.1**
- **SDK 0.2.1**
- **Polyphemus 0.1.0**

### Summary of Changes

**Backend v0.2.1:**
- Added support for filtering test sets related to runs and document upload functionality via `/documents/upload` endpoint.
- Enhanced test generation with optional documents parameter and improved response models.
- Added test result statistics support and "last login" functionality.
- Fixed document validation, GUID import issues, and Auth0 user handling.

**Frontend v0.2.1:**
- Introduced Test Results functionality for viewing and analyzing test outcomes.
- Added interfaces for handling test results statistics.
- Fixed infinite loading issues for test sets and updated contributing guides.

**SDK v0.2.1:**
- Added `get_field_names_from_schema` method to `BaseEntity` class for dynamic property access.
- Updated default base URL for API endpoint and improved documentation.

**Polyphemus v0.1.0:**
- Initial release of the LLM inference and benchmarking service.
- FastAPI-based REST API with Dolphin 3.0 Llama 3.1 8B model support.
- Modular benchmarking suite and OWASP-based security test sets.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)
- [Polyphemus Changelog](apps/polyphemus/CHANGELOG.md)

## [0.2.0] - 2025-07-25

### Platform Release

This release includes the following component versions:
- **Backend 0.2.0**
- **Frontend 0.2.0**
- **SDK 0.2.0**

### Summary of Changes

**Backend v0.2.0:**
- Enhanced team invitation process with improved security, validation, rate limiting, and email uniqueness checks.
- Implemented email-based notification system for test execution results.
- Improved test execution framework with sequential execution, configuration options, and enhanced task orchestration using Redis.
- Fixed issues related to OData filtering validation, JWT expiration, test set downloads, and score calculation for metrics.

**Frontend v0.2.0:**
- Added version information display to the frontend.
- Introduced a new team invitation flow with enhanced security and validation, including email uniqueness checks, rate limiting, and max team size.
- Improved session management with server logout upon session expiration and redirection to the home page.
- Numerous bug fixes and UI improvements across various components, including test sets, test runs, endpoints, and dark mode contrast.

**SDK v0.2.0:**
- Added support for `.txt` files to the `DocumentExtractor`.
- Introduced `documents` parameter to `PromptSynthesizer` for enhanced document handling.
- Added functionality for custom behaviors informed by prompts to the `PromptSynthesizer`.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.2.0] - 2025-07-25

### Platform Release

This release includes the following component versions:
- **Backend 0.2.0**
- **Frontend 0.2.0**
- **SDK 0.2.0**

### Summary of Changes

**Backend v0.2.0:**
Version 0.2.0 introduces a new team invitation feature with improved security and validation, including email uniqueness checks, rate limiting, and team size restrictions. This release also includes significant refactoring and improvements to the test execution and evaluation process, leveraging Redis for worker infrastructure and adding email-based notifications for test completion.

**Frontend v0.2.0:**
Version 0.2.0 introduces a new component for displaying version information and makes environment variables available to the client. This release also includes improvements to team invitation security and validation, as well as numerous bug fixes and UI enhancements across various components like test sets, test runs, and endpoints.

**SDK v0.2.0:**
Version 0.2.0 introduces enhanced document handling with .txt file support in the DocumentExtractor and a new `documents` parameter for the PromptSynthesizer. This release also adds custom behavior informed by prompts, allowing for more flexible and tailored content generation.

See individual component changelogs for detailed changes:
- [Backend Changelog](apps/backend/CHANGELOG.md)
- [Frontend Changelog](apps/frontend/CHANGELOG.md)
- [SDK Changelog](sdk/CHANGELOG.md)



## [0.1.0] - 2025-05-15

First release of the Rhesis main repo, including all components. Note that the SDK was previously developed separately and is now at version 0.1.8 internally, but is included in this repository-wide v0.1.0 release.

### Added
- **Backend v0.1.0**
  - Core API for test management
  - Database models and schemas
  - Authentication system with JWT
  - CRUD operations for main entities
  - API documentation with Swagger/OpenAPI
  - PostgreSQL integration
  - Error handling and logging

- **Frontend v0.1.0**
  - Next.js 15 with App Router
  - Material UI v6 component library
  - Authentication with NextAuth.js
  - Protected routes and middleware
  - Dashboard and test management interface
  - Test visualization and monitoring
  - Dark/light theme support
  - Responsive design

- **SDK v0.1.8** (see [SDK Changelog](sdk/CHANGELOG.md) for detailed history)
  - Test set management and generation capabilities
  - Prompt synthesizers for test case generation
  - Paraphrasing capabilities
  - LLM service integration
  - CLI scaffolding
  - Documentation with Sphinx

### Infrastructure
- Docker containerization for all services
- CI/CD pipeline setup
- Development environment configuration

### Changed
- Migrated SDK from its standalone repository (https://github.com/rhesis-ai/rhesis-sdk) into the main repo
- Updated repository structure to accommodate all components

### Note
- The SDK was previously developed and released (up to v0.1.8) in a separate repository at https://github.com/rhesis-ai/rhesis-sdk
- While the SDK is at version 0.1.8 internally, it's included in this repository-wide v0.1.0 release tag
- After this initial release, each component will follow its own versioning lifecycle with component-specific tags

[Unreleased]: https://github.com/rhesis-ai/rhesis/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/rhesis-ai/rhesis/releases/tag/v0.1.0
