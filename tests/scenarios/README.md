# Release scenarios

End-to-end user journeys run against a real dev stack before a release. The browser drives the
frontend, the worker runs tests against a stub agent, judges score them, and each scenario checks
its own outcome. The `apps/frontend/tests/e2e` suite stays the per-PR page check; this suite is the
release check that replaces clicking through the app by hand.

The `release-scenarios` skill (`.agents/skills/release-scenarios/SKILL.md`) runs it on a release
branch and writes up the results. This file covers the mechanics.

## Run it

From the checkout you want to test (a worktree from `./rh worktree` has its own ports):

```bash
./rh dev init && ./rh dev up                # once per checkout
./rh dev backend    # each in its own terminal, or ./rh dev tmux
./rh dev worker
./rh dev frontend
(cd apps/backend && uv sync --extra all --extra ee)   # once: the licence step needs the ee extra
(cd apps/frontend && npm ci)                          # once: Playwright comes from the frontend

./rh scenarios                      # core tier; seeds the stack on the first run
./rh scenarios --tier full          # core plus the real-model scenarios
./rh scenarios --tier full-only     # only the real-model scenarios, after a core run
./rh scenarios --only T1,R2         # just these ids (in the chosen tier)
./rh scenarios --seed               # seed again first (safe to repeat)
./rh scenarios --from upgrade       # start from the last release's data instead (see below)
./rh scenarios --install            # only check a new user's ./rh start (see below)
```

The first `./rh scenarios` in a checkout writes a block of settings at the end of
`apps/backend/.env` and stops. Restart the backend and worker, then run it again. Delete the lines
between the two `# ./rh scenarios settings` markers to go back to your own settings. The block sends
the backend's mail to the suite's mail catcher (so no scenario mails anyone), turns on usage quotas
(R10), and turns off the outside password breach check and rate limits (a run signs up more
accounts than they allow in an hour). It also holds a licence key pair made for this checkout, which
the seed signs an enterprise licence with. The pair only works on this local stack.

`./rh scenarios` checks the backend and frontend answer, starts the helpers (mock judge, support
stub, mail catcher, mock identity provider, code runner, connector app, and in the full tier the
travel agent), seeds when needed, runs Playwright one scenario at a time and prints a pass/fail
summary with the outcome file, video and trace of each failure. It stops the helpers when it ends.
It seeds again by itself when the database was reset since the last seed. All ports come from
`scripts/rh/ports.sh`, so two worktrees can run the suite at once. A helper that already answers its
health check is reused; anything else on its port stops the run.

| Tier        | Needs                                                                                                                                                                    | Takes            |
| ----------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------ | ---------------- |
| `core`      | the dev stack; judges run on the mock judge, endpoints are the stub                                                                                                      | about 25 minutes |
| `full-only` | the stack's real model in `apps/backend/.env` (`DEFAULT_*_MODEL` and its key), and `GEMINI_API_KEY` there for the travel agent (Vertex credentials alone don't start it) | about 20 minutes |
| `full`      | both of the above, in one run                                                                                                                                            | about 45 minutes |

The real-model scenarios (Penelope conversations, generation, the Architect, the travel agent)
make a few hundred calls on a small, cheap model.

## Upgrade and install

`--from upgrade` checks the migrations on real data. It asks before it
empties this checkout's database (`--yes` skips the question), then starts the last release (the release tool's last `v*` tag) from its GHCR backend and worker images, and
seeds it through its own API with `seed/previous.py`. Then it runs this checkout's migrations and
stops if one fails (output in `out/logs/upgrade-migrate.log`). It starts this checkout's backend and
worker itself and checks that the release's data reads back as it was: tests (what each asks and
expects), a run's answers and verdicts, a file, an annotation, a report, and an Explorer session with
its outputs and labels, which must also still run. It also runs a Multi-Turn set on the release and
annotates its first turn, then checks its turns, status and turn annotation. If something doesn't
read back, the scenarios still run and the run fails at the end. `seed.py` adds
the rest of the seed, then the tier runs. Stop your own backend and worker first and leave the frontend running. It needs Docker
Desktop, because the release's containers reach the helpers on `host.docker.internal` and on Linux
the helpers listen only on 127.0.0.1.

`--install` runs what the Quick Start CI runs. It copies this checkout without its gitignored
files, runs `./rh start` there on the last release's images and `./rh check`, then removes it all.
It uses its own compose project and free ports, so your own Quick Start is left alone. It needs no
dev stack.

## Output

Each run writes `tests/scenarios/out/<run>/` (gitignored):

- `<id>.json` holds the status, the facts the scenario recorded, user-visible errors and the first
  assertion that failed.
- `<id>/` holds `video.webm`, `trace.zip` (open it with `npx playwright show-trace <file>` from
  `apps/frontend`), screenshots and `api.jsonl` with every API call the scenario made.
- `_report.json` is Playwright's report.

Helper logs are in `out/logs/`, the seed's ids in `out/state/seed.json`.

`tools/compare.py out/<old> out/<new>` diffs two runs scenario by scenario, for example the last
release's run against this one, and labels each `same`, `differs`, `fixed` or `broke`.

## Scenarios

`@core` scenarios are deterministic. The stub's replies decide every rule metric, and the mock judge
plays the simulated user of their Multi-Turn tests, so they assert exact verdicts. `@full` scenarios
use the real model and assert only shape (counts within limits, a verdict present, the asked kind of
test), never text.

| Id  | Tier | What it checks                                                                                                                                                                                                                                                                                                                  |
| --- | ---- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| T1  | core | Manual Test Writer: a Single-Turn test with an expected response; tool calls added on the test page; read back through the API and the page                                                                                                                                                                                     |
| T2  | core | Manual Test Writer: a Multi-Turn test with a goal, instructions, minimum and maximum turns                                                                                                                                                                                                                                      |
| T3  | core | Edit the expected response and tool calls on the test page; nothing dropped                                                                                                                                                                                                                                                     |
| T4  | core | Bulk-create Single-Turn and Multi-Turn sets through the API and the SDK; a set of both types is refused                                                                                                                                                                                                                         |
| T5  | core | CSV import of Single-Turn tests, Multi-Turn tests, and a file with a row of the other type, which is refused. A downloaded set imports back with the same tests                                                                                                                                                                 |
| T6  | full | Generate Single-Turn and Multi-Turn tests from a prompt and from a source                                                                                                                                                                                                                                                       |
| T7  | full | Generate an OWASP set; import a Garak probe                                                                                                                                                                                                                                                                                     |
| T8  | core | Explorer: import a set, get outputs and evaluate for one topic, label a test, run the session (its tests, not its topics) and export it                                                                                                                                                                                         |
| T9  | full | Playground: send three messages, save the conversation as a Multi-Turn test and one message as a Single-Turn test; a suggested requirement is one the project has                                                                                                                                                               |
| T10 | core | Assign tests to a set: a selection of both types is not allowed, and a Multi-Turn test is not offered a Single-Turn set                                                                                                                                                                                                         |
| T11 | core | Search tests by text (API and list)                                                                                                                                                                                                                                                                                             |
| T12 | core | Delete a test that has results; the results stay                                                                                                                                                                                                                                                                                |
| R1  | core | Run a Single-Turn set on REST from the drawer with three rule metrics and a judge                                                                                                                                                                                                                                               |
| R2  | full | Run a Multi-Turn set with Penelope; each conversation within its turn limit with a Goal Achievement verdict                                                                                                                                                                                                                     |
| R3  | core | Run on WebSocket and on the SDK connector (the echo connector app)                                                                                                                                                                                                                                                              |
| R4  | core | Run a batch of two sets                                                                                                                                                                                                                                                                                                         |
| R5  | core | Run with two metrics picked in the drawer; only those run                                                                                                                                                                                                                                                                       |
| R6  | core | A set's own metric takes the place of its requirement's                                                                                                                                                                                                                                                                         |
| R7  | core | Preflight fails a model that doesn't exist and warns about an output mapping that finds nothing; warns about a metric that can't be judged on the endpoint, in the API and the drawer; counts the tests without an expected response for a judge that names it; and says a conversation metric is left out of a Single-Turn set |
| R8  | core | Schedules: create, edit, refuse too often, pause, resume, skip, run now, and let one fire                                                                                                                                                                                                                                       |
| R9  | core | Cancel a run in flight                                                                                                                                                                                                                                                                                                          |
| R10 | core | Near the usage cap: each test counts once (not its judge calls), a run past the cap gets a 402, the usage page shows the count                                                                                                                                                                                                  |
| R11 | full | Run on a real agent over the SDK connector (the travel agent)                                                                                                                                                                                                                                                                   |
| R12 | core | Run three Multi-Turn tests at once: each keeps to its own conversation, two reach their goal and one runs out of turns                                                                                                                                                                                                          |
| A1  | core | Result view of a Single-Turn test: tabs, checks and one score per metric                                                                                                                                                                                                                                                        |
| A2  | core | Run grid status filter and pagination                                                                                                                                                                                                                                                                                           |
| A3  | core | Compare two runs of a set                                                                                                                                                                                                                                                                                                       |
| A4  | core | Override a verdict in the drawer and annotate from the grid                                                                                                                                                                                                                                                                     |
| A5  | core | Insights filters and grouping by category and topic                                                                                                                                                                                                                                                                             |
| A5b | core | Insights split into Single-Turn and Multi-Turn tests                                                                                                                                                                                                                                                                            |
| A6  | core | Export results to CSV                                                                                                                                                                                                                                                                                                           |
| A7  | core | The endpoint report panel                                                                                                                                                                                                                                                                                                       |
| A8  | core | Re-score a run with another metric: a new run, the old one unchanged                                                                                                                                                                                                                                                            |
| A9  | core | A saved report's numbers                                                                                                                                                                                                                                                                                                        |
| A10 | core | 320 failed tests and over 100 runs: Insights counts them all, and its link lists every failed test                                                                                                                                                                                                                              |
| X1  | core | Create a rule metric and a judge metric with targets and preview                                                                                                                                                                                                                                                                |
| X2  | core | Attach metrics to a requirement and a set                                                                                                                                                                                                                                                                                       |
| X3  | full | Improve a metric from annotated tuning cases                                                                                                                                                                                                                                                                                    |
| X4  | full | Generate a metric from a prompt                                                                                                                                                                                                                                                                                                 |
| X5  | core | Create a judge with `@Expected response` in the app: it is stored as `{{ expected.response }}`, listed first, and runs only on the test that has one; an unknown name is refused                                                                                                                                                |
| X6  | core | Write a metric in Python in the app, try it, save it and run it; its code can read no files                                                                                                                                                                                                                                     |
| P1  | core | Stub and OTLP traces arrive and are scored by project trace metrics                                                                                                                                                                                                                                                             |
| P2  | core | Trace list filters                                                                                                                                                                                                                                                                                                              |
| P3  | core | Re-score production traces in place                                                                                                                                                                                                                                                                                             |
| P4  | core | Trace view: results on the turn and the spans                                                                                                                                                                                                                                                                                   |
| G1  | full | The Architect builds and runs a test set from a short PRD                                                                                                                                                                                                                                                                       |
| G2  | full | The Architect adds Multi-Turn tests to an existing set                                                                                                                                                                                                                                                                          |
| G3  | core | MCP: create sets, run, read results and insights                                                                                                                                                                                                                                                                                |
| G4  | core | MCP schedule tools: create, pause, run now                                                                                                                                                                                                                                                                                      |
| G6  | core | SDK: pull a set, edit, push, export CSV                                                                                                                                                                                                                                                                                         |
| G7  | core | `rhesis migrate` copies a project and verifies                                                                                                                                                                                                                                                                                  |
| G8  | core | `rhesis run` with a saved project and a test set pulled into a file: it starts a local agent, tests it and stops it, and says the fixed agent is better                                                                                                                                                                         |
| U1  | core | A viewer can't edit tests or schedules, a member can (RBAC, magic-link sign-in)                                                                                                                                                                                                                                                 |
| U2  | core | The audit log records test, set, schedule and run changes                                                                                                                                                                                                                                                                       |
| U3  | core | Deleting an org with runs and schedules (the operator procedure) removes all its rows and keeps every other org's                                                                                                                                                                                                               |
| U4  | core | Sign in, switch project, land on the Architect                                                                                                                                                                                                                                                                                  |
| U5  | core | A connector app registers on this SDK; the PyPI release registers or is told which version to install                                                                                                                                                                                                                           |
| U6  | core | A member in no project leaves the organization, the owner removes another, and the owner can leave only when alone                                                                                                                                                                                                              |
| U7  | core | A custom role made on the Roles tab allows what it grants and nothing else; lowering it takes the access away                                                                                                                                                                                                                   |
| U8  | core | Delete a test set on its page and restore it, with its tests and run                                                                                                                                                                                                                                                            |
| S1  | core | Add a model provider on the models page; Connect waits for a passing connection test; a wrong endpoint fails the test                                                                                                                                                                                                           |
| S2  | core | Test an unsaved and a saved endpoint, and from the endpoint page                                                                                                                                                                                                                                                                |
| S3  | full | Auto-configure an endpoint from its URL; the mapping it finds answers                                                                                                                                                                                                                                                           |
| S4  | core | Create an API token on the tokens page, use it, refresh it (the old one stops working), delete it                                                                                                                                                                                                                               |
| S5  | core | Invite a member from the team page; they sign in from the mail; making them a viewer stops their writes                                                                                                                                                                                                                         |
| S6  | core | Create a project in the wizard, switch to it; its sets stay out of other projects                                                                                                                                                                                                                                               |
| S7  | core | Organization settings: the product name saves from the Branding tab, a partial update keeps the rest, a bad colour is refused                                                                                                                                                                                                   |
| S8  | core | A new user signs in from the mail and sets up an organization and project in onboarding                                                                                                                                                                                                                                         |
| W1  | core | Upload a knowledge source on the knowledge page; its text is extracted and shown                                                                                                                                                                                                                                                |
| W2  | full | Generate questions from a file uploaded as a source (T6 uses a typed source)                                                                                                                                                                                                                                                    |
| W3  | core | Attach a picture on the test page, download it, delete it; a text file is refused                                                                                                                                                                                                                                               |
| W4  | core | Create a task on the tasks page and assign it (the assignee gets a mail), comment, complete it                                                                                                                                                                                                                                  |
| W5  | core | The annotations page as a review queue: an open annotation is listed as open until it is resolved                                                                                                                                                                                                                               |
| W6  | core | Create a report in the drawer, publish it, export the PDF, copy it as a new draft                                                                                                                                                                                                                                               |
| W7  | core | Create an experiment and version its parameters: the same values make no new version                                                                                                                                                                                                                                            |
| W8  | core | The dashboard opens the insights with a pass rate                                                                                                                                                                                                                                                                               |
| I1  | core | A tool connection that can't be reached fails its test and can't be saved                                                                                                                                                                                                                                                       |
| I2  | core | An API client trades an identity provider token for API access; read scope can't write; rotating and disabling cut it off                                                                                                                                                                                                       |
| I3  | core | A finished run mails its owner; a schedule mails when set to "always" and not when set to "never"                                                                                                                                                                                                                               |
| I4  | core | Sign in with a link from the mail; the link works once                                                                                                                                                                                                                                                                          |
| I5  | core | Sign up with a password, verify the address from the mail, sign in; a wrong password is refused; reset it from the mail                                                                                                                                                                                                         |
| I6  | core | Set up SSO on the SSO tab with the mock identity provider; a member signs in through it, an unknown address doesn't                                                                                                                                                                                                             |
| I7  | core | `rhesis login` is allowed in the browser; signing the app out on the API tokens page ends it                                                                                                                                                                                                                                    |
| I8  | core | `rhesis login` finishes when the person signs in with a mailed link, and through SSO asking for another account                                                                                                                                                                                                                 |

Ids follow the original scenario list. R11 is R3's real-agent half, split out so R3 stays
deterministic. Not carried over:

- A tool connection that works. The REST tools need https with a certificate the backend trusts,
  and the MCP tools fetch their server with `npx` or `uvx` and check it with a real model; neither
  has a scenario yet. Tools have no OAuth sign-in to mock. I1 checks the failure path.
- The report summary and the insights summary need a real model and have no scenario yet.
- G5 (Claude Code with the Rhesis skill builds a test set) needs a signed-in Claude Code and spends
  that account's quota.
- A2 has no sort check: the run grid has no sortable column. G7 copies into a second project,
  since the dev stack is one instance.

## Known bugs

A scenario that finds a product bug keeps asserting the right behaviour, so it fails until the bug
is fixed. It carries a `bug` annotation, which the summary prints under the failure.

## Seed

`seed/seed.py` builds a fresh install through the API: projects "Scenario Main" and "Scenario
Second", a connector key, an enterprise licence for RBAC, the audit log and OTLP ingest, the mock
judge as the evaluation model, three stub endpoints, four metrics, test sets TS1-TS3 and the variant sets
UT1, UT2, UT6 and UT10, then finished runs, a saved report and production traffic. Generation and
Penelope keep the stack's default model, except while a core scenario plays its conversations.

## Add a scenario

1. Pick the area's spec in `scenarios/` and the next free id.
2. `test('<id> <what a user does>', { tag: '@core' }, async ({ sc }) => { ... })`. Use `@full`
   only when a real model is involved.
3. Drive the UI with the helpers in `helpers/` (add one when a step is reused), and set up data
   through `sc.must(...)` / `sc.api(...)`.
4. Assert the outcome with `expect.soft(sc.fact('<name>', value))...`. The fact goes into the
   outcome file for `compare.py`, and a soft assertion lets the scenario record the rest before it
   fails. Use plain `expect` when later steps can't run without the value.
5. Name what you create with `named(...)`, so a scenario can run again on the same stack.
6. Add the row to the table above.
