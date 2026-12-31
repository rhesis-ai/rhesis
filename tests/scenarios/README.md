# Release scenarios

End-to-end user journeys run against a real dev stack before a release. The browser drives the
frontend, the worker runs tests against a stub agent, judges score them, and each scenario checks
its own outcome. The `apps/frontend/tests/e2e` suite stays the per-PR page check; this suite is the
release check that replaces clicking through the app by hand.

The `release-scenarios` skill (`.claude/skills/release-scenarios/SKILL.md`) runs it on a release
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
accounts than they allow in an hour).

`./rh scenarios` checks the backend and frontend answer, starts the helpers (mock judge, support
stub, mail catcher, mock identity provider, connector app, and in the full tier the travel agent),
seeds when needed, runs Playwright one
scenario at a time and prints a pass/fail summary with the outcome file, video and trace of each
failure. It stops the helpers when it ends. It seeds again by itself when the database was reset
since the last seed. All ports come from `scripts/rh/ports.sh`, so two worktrees can run the
suite at once. A helper that already answers its health check is reused; anything else on its
port stops the run.

| Tier | Needs | Takes |
|---|---|---|
| `core` | the dev stack and `RHESIS_LICENSE_PRIVATE_KEY` in `apps/backend/.env` (the seed issues an enterprise licence); judges run on the mock judge, endpoints are the stub | about 15 minutes |
| `full-only` | the stack's real model in `apps/backend/.env` (`DEFAULT_*_MODEL` and its key), and `GEMINI_API_KEY` there for the travel agent (Vertex credentials alone don't start it) | about 20 minutes |
| `full` | both of the above, in one run | about 35 minutes |

The real-model scenarios (Penelope conversations, generation, the Architect, the travel agent)
make a few hundred calls on a small, cheap model.

## Upgrade and install

`--from upgrade` checks the migrations on real data. It empties this checkout's database, starts
the last release (the release tool's last `v*` tag) from its GHCR backend and worker images, and
seeds it through its own API with `seed/previous.py`, in the test shape that release takes. Then it
runs this checkout's migrations and stops if one fails (output in `out/logs/upgrade-migrate.log`).
It starts this checkout's backend and worker itself and checks that the release's tests (what each
asks and expects), run verdicts, file, annotation and report read back whole, and that every
result's output has its turns and stop reason. Its Explorer session, with outputs, a metric's labels
and a person's label stored the old way, must read back as whole tests with no result, keep its
topics and the person's label, and get a result for every test when run. A tier other than core also runs a conversation set
on the release and annotates its first turn, then checks its turns, status and turn annotation. If they don't, the
scenarios still run and the run fails at the end. `seed.py` adds the rest of the seed, then the
tier runs. Stop your own backend and worker first and leave the frontend running. It needs Docker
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

`@core` scenarios are deterministic. The stub's replies decide every rule metric, so they assert
exact verdicts. `@full` scenarios use the real model and assert only shape (counts within limits,
a verdict present, the asked kind of test), never text.

| Id | Tier | What it checks |
|---|---|---|
| T1 | core | Manual Test Writer: a question with an expected response; tool calls added on the test page; read back through the API and the page. Export writes records with topic and requirement; "More turns in the editor" saves the row and opens its test page |
| T2 | core | Manual Test Writer: a simulation with a goal, instructions, minimum and maximum messages |
| T3 | core | Edit expected response and tool calls on the Evaluation tab; nothing dropped. The Run Test drawer marks a turn of earlier conversation and disables Run on an endpoint without `{{ messages }}`, and allows it on one with |
| T4 | core | Bulk-create tests with and without a simulation through the API and the SDK |
| T5 | core | CSV import of questions, goals, and both mixed. A downloaded set (a question, a test with history, a simulation) imports back with the same messages, goal and expected replies. In the import drawer an unknown column is named in the preview and left out, a column set to (skip) isn't imported, and a row with an input and a goal gets no simulation |
| T6 | full | Generate questions and conversations from a prompt and from a source |
| T7 | full | Generate an OWASP set; import a Garak probe |
| T8 | core | Explorer edits, runs and exports whole tests: a question, a test with history and a simulation. Picking a topic in the tree and pressing Run runs it with its subtopics |
| T8b | full | Explorer suggests questions and conversations like the session's and tries each; a suggestion without a simulation accepted with its Accept button is saved under the topic and runs |
| T8c | full | Explorer runs a simulation: the result has its messages and a Goal Achievement verdict |
| T9 | full | Playground: send three messages, save the conversation and the first two messages as tests; keeping message 1 as history saves it with its reply |
| T10 | core | A set holds tests with and without a simulation; the tests list assigns both |
| T11 | core | Search tests by text (API and list) |
| T12 | core | Delete a test that has results; the results stay |
| T13 | core | Attach a project metric to one test on its page: it judges that test only, also when the run picks its own metrics |
| T14 | core | A test of three messages with an expected response on the third: only that reply is compared |
| T15 | core | Write the reply of a turn on the test page ("You write it"): it is saved, kept from being sent, and handed to the endpoint as earlier conversation |
| R1 | core | Run questions on REST from the drawer with three rule metrics and a judge |
| R2 | full | Run conversations with Penelope; each within its message limit with a Goal Achievement verdict |
| R3 | core | Run on WebSocket and on the SDK connector (the echo connector app) |
| R4 | core | Run a batch of two sets |
| R5 | core | Run with two metrics picked in the drawer; only those run |
| R6 | core | A set's own metric and its requirement's metric both run |
| R7 | core | Preflight warns about a metric that can't be judged on the endpoint, in the API and the drawer; the ground-truth warning counts the messages a test sends |
| R8 | core | Schedules: create, edit, refuse too often, pause, resume, skip, run now, and let one fire |
| R9 | core | Cancel a run in flight |
| R10 | core | Near the usage cap: each test counts once (not its judge calls), a run past the cap gets a 402, the usage page shows the count |
| R11 | full | Run on a real agent over the SDK connector (the travel agent) |
| A1 | core | Result view for a test of one message and one of three: each message with its reply |
| A2 | core | Run grid status filter and pagination |
| A3 | core | Compare a run with its "Run again" |
| A4 | core | Override a verdict in the drawer and annotate from the grid |
| A5 | core | Insights filters and grouping by category and topic |
| A6 | core | Export results to CSV |
| A7 | core | The endpoint report panel |
| A8 | core | Re-score a run with another metric: a new run, the old one unchanged |
| A9 | core | A saved report's numbers |
| X1 | core | Create a rule metric and a judge metric with targets and preview |
| X2 | core | Attach metrics to a requirement and a set |
| X3 | full | Improve a metric from annotated tuning cases |
| X3b | full | Tune a conversation metric on a case of several messages and a goal |
| X4 | full | Generate a metric from a prompt |
| X5 | core | Create a judge with `@Expected response` in the app: it is stored as `{{ expected.response }}`, listed first, and runs only on the test that has one; an unknown name is refused |
| X6 | core | A judge that needs expected context: preflight warns, the run marks it "Checked nothing", and it judges a test that has some |
| P1 | core | Stub and OTLP traces arrive and are scored by project trace metrics |
| P2 | core | Trace list filters |
| P3 | core | Re-score production traces: a new run, the old rows kept |
| P4 | core | Trace view: results on the turn and the spans. On a result with earlier conversation, "Create a test from this message" on the last message drafts every message with the first kept as earlier conversation; that message has no create button |
| G1 | full | The Architect builds and runs a suite from a short PRD |
| G2 | full | The Architect adds conversations to an existing set |
| G3 | core | MCP: create sets, run, read results and insights |
| G4 | core | MCP schedule tools: create, pause, run now |
| G6 | core | SDK: pull a set, edit, push, export CSV |
| G7 | core | `./rh project-migrate` copies a project and verifies |
| U1 | core | A viewer can't edit tests or schedules, a member can (RBAC, magic-link sign-in) |
| U2 | core | The audit log records test, set, schedule and run changes |
| U3 | core | Deleting an org with runs and schedules (the operator procedure) removes all its rows and keeps every other org's |
| U4 | core | Sign in, switch project, land on the Architect |
| U5 | core | A connector app registers on this SDK; the PyPI release registers or is told which version to install |
| S1 | core | Add a model provider on the models page; Connect waits for a passing connection test; a wrong endpoint fails the test |
| S2 | core | Test an unsaved and a saved endpoint, and from the endpoint page |
| S3 | full | Auto-configure an endpoint from its URL; the mapping it finds answers |
| S4 | core | Create an API token on the tokens page, use it, refresh it (the old one stops working), delete it |
| S5 | core | Invite a member from the team page; they sign in from the mail; making them a viewer stops their writes |
| S6 | core | Create a project in the wizard, switch to it; its sets stay out of other projects |
| S7 | core | Organization settings: the product name saves from the Branding tab, a partial update keeps the rest, a bad colour is refused |
| S8 | core | A new user signs in from the mail and sets up an organization and project in onboarding |
| W1 | core | Upload a knowledge source on the knowledge page; its text is extracted and shown |
| W2 | full | Generate questions from a file uploaded as a source (T6 uses a typed source) |
| W3 | core | Attach a picture on the test page, download it, delete it; a text file is refused |
| W4 | core | Create a task on the tasks page and assign it (the assignee gets a mail), comment, complete it |
| W5 | core | The annotations page as a review queue: an open annotation is listed as open until it is resolved |
| W6 | core | Create a report in the drawer, publish it, export the PDF, copy it as a new draft |
| W7 | core | Create an experiment and version its parameters: the same values make no new version |
| W8 | core | The dashboard opens the insights with a pass rate |
| I1 | core | A tool connection that can't be reached fails its test and can't be saved |
| I2 | core | An API client trades an identity provider token for API access; read scope can't write; rotating and disabling cut it off |
| I3 | core | A finished run mails its owner; a schedule mails when set to "always" and not when set to "never" |
| I4 | core | Sign in with a link from the mail; the link works once |
| I5 | core | Sign up with a password, verify the address from the mail, sign in; a wrong password is refused |
| I6 | core | Set up SSO on the SSO tab with the mock identity provider; a member signs in through it, an unknown address doesn't |

Ids follow the original scenario list. R11 is R3's real-agent half, split out so R3 stays
deterministic. Not carried over:

- A tool connection that works. The REST tools need https with a certificate the backend trusts,
  and the MCP tools fetch their server with `npx` or `uvx` and check it with a real model; neither
  has a scenario yet. Tools have no OAuth sign-in to mock. I1 checks the failure path.
- The report summary and the insights summary need a real model and have no scenario yet.
- G5 (Claude Code with the Rhesis skill builds a suite) needs a signed-in Claude Code and spends
  that account's quota.
- Checks that only compared the old test shape with the new one, such as T10's refusal to mix
  kinds in a set, A5's test type and priority filters, P2's type counts, and the old SDK pushing
  old-shape sets.
- R7 records but doesn't assert the missing-model and bad-mapping checks: preflight passes both
  today. A2 has no sort check: the run grid has no sortable column. G7 copies into a second
  project, since the dev stack is one instance.

## Known bugs

A scenario that finds a product bug keeps asserting the right behaviour, so it fails until the bug
is fixed. It carries a `bug` annotation, which the summary prints under the failure.

## Seed

`seed/seed.py` builds a fresh install through the API: projects "Scenario Main" and "Scenario
Second", a connector key, an enterprise licence for RBAC, the audit log and OTLP ingest (signed
with the nonprod key from `apps/backend/.env`; nothing prints it), the mock judge as the
evaluation model, three stub endpoints, four metrics, test sets TS1-TS3 and the variant sets
UT1, UT2, UT4 and UT6, then finished runs, a saved report and production traffic. Generation and
Penelope keep the stack's default model.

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
