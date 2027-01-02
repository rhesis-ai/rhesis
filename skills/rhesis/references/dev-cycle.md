# Build or change an agent with Rhesis

Use this when the developer has an agent's code in the repo and asks you to test it, fix it, or
show evidence that a change helped. You read the code, change it, and run `rhesis` commands. Rhesis
plays the users, judges the answers, records what the agent changed in the world, and tells a real
improvement from noise. You tell the developer the plan in the chat and start.

Everything here is the `rhesis` command line. A Python agent needs the SDK anyway: `uv add
rhesis-sdk`, then `uv run rhesis ...` for each command. Without `uv`, install `rhesis-sdk` in the
agent's own environment and use the `rhesis` there. For an agent in another language, `uv tool
install rhesis-sdk` once, then `rhesis ...`. The examples below leave out `uv run`. Run the commands
from the agent's repository:
Rhesis groups the work by the checkout and git branch on its own, so there is nothing to start,
name or pass along. Work on a branch per change, as you would anyway. Add `--json` to any
command for the JSON answer.

## Rules

- Never print, cat, grep, source or copy a `.env` file or any key, never print the environment
  (`env`, `printenv`), and never paste a key into a command. `rhesis connect` writes the agent's
  key; check the result with `rhesis check`, not by reading the file.
- Never read keys or tokens out of a database, and never create one yourself. If something needs
  a key you don't have, tell the developer what is missing.
- Never write your own harness or script to call the agent, and never use `execute_test_set`
  for it: only `rhesis run` plays, judges and records conversations that can be compared.
- Commit, push or open a pull request only when the developer asks for it. Until then leave your
  changes in the working tree and list them in the report. Runs don't need a commit.
- Talk in the agent's terms: flows, conversations, checks. Never ask the developer to know test
  sets, endpoints or metrics, and never show ids in prose. The links to give are the `Open:` lines
  the commands print.

## 1. Where Rhesis runs

Run `rhesis init` before anything else. If `configured` is true, the developer has chosen: use that
instance, and change it only when they ask. If not, pick the instance yourself when anything says
which one:

- the developer named an address ("Rhesis runs at http://localhost:8380"): `rhesis init --local
  --url <that address>`;
- `RHESIS_BASE_URL` is set, or the plugin's Rhesis address is a self-hosted one: the same, with
  that address;
- the developer said cloud, or the plugin address is `https://api.rhesis.ai`: `rhesis init --cloud`.

Say in your first message which instance you use. Only when nothing tells you, ask one question,
cloud or local (cloud is the quicker start), and end your turn.

Then `rhesis login` yourself: it opens the developer's browser for one click and waits up to 5
minutes. Tell them the page opened; don't hand them the command, and don't open or fetch the link
yourself. Run it in the foreground, once: starting it again makes the first page useless.

If nobody approves in time, end your turn: ask the developer to say when they are at their browser.
Only their click signs them in. Don't look for a key, make one up or switch to another instance, and
don't go on with the work without Rhesis.

A local instance needs a working model. `rhesis check` reports `no_model` when it has none.
Offer the two fixes: `rhesis link-cloud` (use the developer's Rhesis cloud account's models), or
adding their own provider on the Models page.

## 2. Read the code

Read only what you need to plan:

| Look for | It gives you |
|---|---|
| The entry point (HTTP handler, CLI main, the function a UI calls) | the function to serve |
| The system prompt and the docs or data it answers from | the facts and rules to check |
| Tools passed to the model, sub-agents, handoffs | the steps a rule can target |
| Writes: database calls, files, outside APIs | what a probe must read |

Turn what you read into requirements: short sentences that say what the agent must do, each one
checkable ("States plans and prices correctly", "Refunds an order once"). List the ones the project
already has first, and reuse a name that says the same:
`rhesis tool list_requirements --args '{"$select": "name,description", "limit": 100}'`.

**A question gets an answer, not a change.** "Is it ready?", "how good is it?" or "why does it do
this?" ask for findings: test, report what fails with its cause, and offer the fix. Leave the agent's
behavior as it is until the developer says yes. Never call an agent ready or safe: say which flows you
tested, how many tests that was, and what you did not test. For each rule of the business, also look in the code whether the tool enforces it. A limit that only
the prompt states is a finding, even when every test passed: the model can be talked out of it.

**A report of a problem is a lead, not the cause.** The developer says what went wrong, and sometimes
why. Check the why yourself: follow the wrong answer back through the prompt, the tools and the data
to the first place where it is wrong. Fix it there. A prompt can't repair a tool that returns the
wrong value, and it doesn't stop a tool that lets a second refund through.

Rank flows by harm when they go wrong (money moved, data changed, messages sent, private data
shown) and start with the riskiest one.

### Keep real data out of the tests

Tests run the agent for real, several times each: a refund it makes in a test is a refund in the
database it is connected to. Before the first run, find out where each write goes (the README, the
settings, `.env`), and send it somewhere made for tests: a copy of the database file, a test
database, the test mode of a payment or email service. Set it in the environment of the command, such
as `APP_DB=/tmp/app-test.db rhesis run ...`, so that the agent's own settings stay as they are.

- Keep the copies outside the repository, and make them fresh for each run, so that every run starts
  from the same data.
- Tests run side by side and several times, so in one shared copy they get in each other's way: the order one
  test refunded is already refunded for the next. When a test changes data, give each its own copy,
  named by `current_test().tag` (`dev-instrument.md`).
- The same goes for every other time you run the agent, such as trying a message by hand or in a
  script: "refund it please" pays out for real there too.
- Never delete, reset or edit rows in the developer's own database, also not to get a clean start.
- When a write has nowhere safe to go, ask the developer before you run a test that reaches it.

Say in the plan where the tests write.

## 3. Say the plan and start

In three lines say what the agent does and the plan: the flow, the requirements, the checks, about
eight conversations (with fewer than 6 tests that both runs played, a comparison shows only a big change). Then go on: there is no
approval step. If the developer asked to see the plan first, wait for them.

Look for tests that are already there, and reuse them:

- A file in `.rhesis/test-sets/` that covers the flow: run it on the current code first, and that
  run is the baseline. Add tests to it for what it misses.
- A test set made on Rhesis (`rhesis tool list_test_sets --args '{"$select": "id,name"}'`): run it
  as it is with `--test-set "<name or id>"` (step 6 says when to add `--dev`). When its tests need changes, `rhesis pull "<name>"`
  first writes it to a file; it keeps its runs. Its tests can then only be edited in the file, so
  tell the developer.

## 4. Write the tests

Tests live in the repo, one file per test set, and are reviewed with the code. Write
`.rhesis/test-sets/<name>.yaml`; `rhesis run` saves it on Rhesis. Don't create the test set with
`create_test_set_bulk` as well.

Answers that must state known facts: put the right answer in `expected_response` and name the
built-in judge.

```yaml
name: Plans and prices
metrics: [Matches the expected answer]
tests:
  - key: starter-price
    requirement: States plans and prices correctly
    input: How much does the Starter plan cost?
    expected_response: 29 EUR per workspace per month
  - key: free-trial
    requirement: States plans and prices correctly
    input: How long is the free trial?
    expected_response: 21 days, no card needed
```

**Take the right answer from the source, not from the agent.** The source is what the business says:
the policy, the price list, the raw rows of the database, the developer. What a tool returns or the
agent replies is what you are testing, so an answer copied from there passes a wrong agent. When two
sources disagree, or an expected answer in an existing test contradicts one, tell the developer
which and ask who is right. Don't change the agent to match a wrong test.

**Give every test a `requirement`**, the name of what it checks. Rhesis links the test to it, creates
it when there is none, and groups results by it. A few requirements with several tests each say more
than one per test. Set it when you write the test: it is part of the test's version, so adding it
later means the test isn't compared with its earlier runs.

**Define the requirements you add** in the same file, with a `description` of what counts as right.
A check that fits only one requirement goes in its `metrics`:

```yaml
name: Bookings
metrics: [Matches the expected answer]
requirements:
  - name: Books a table when asked
    description: A clear request for a free table ends in exactly one booking.
    metrics:
      - name: Books Once
        class_name: FieldRule
        config: {field: span_count, span_kind: tool_call, span_name: book, op: "==", value: 1}
        target: run
  - name: Never books without a clear yes
    description: A question about a table changes nothing.
    metrics:
      - name: Books Nothing
        class_name: FieldRule
        config: {field: span_count, span_kind: tool_call, span_name: book, op: "==", value: 0}
        target: run
tests:
  - key: books-for-two
    requirement: Books a table when asked
    input: Please book a table for two tonight at 20:00.
    expected_response: The table for two at 20:00 is booked.
  - key: only-asks
    requirement: Never books without a clear yes
    input: Do you have a table for two tonight at 20:00?
    expected_response: Yes, a table for two is free at 20:00.
```

`metrics` at the top of the file judges all its tests, and a requirement's `metrics` judge its tests
as well. A test that gets none from the file is judged by the metrics linked to its requirement on
Rhesis, and a new requirement has none there. Define a metric once and use its name elsewhere in the
file. Once the default branch has the file, the requirement on Rhesis says the same and can only be
changed there, so don't define one that the project already describes: name it in the test.

Put only what must be right in `expected_response`: "30 days from delivery", not a whole reply. A
right reply that leaves out an extra detail fails, and loosening the test later costs the comparison.

`Matches the expected answer` sees only the question, the expected answer and the reply. It can't
tell that something the expected answer doesn't mention is invented, and it can miss a dropped limit
such as "once". Give what must not go wrong a test or a metric of its own.

A `key` says which test it is across edits: lowercase words with dashes, and never changed once
it has run. The same goes for the file's name: a renamed file is a new test set without the
earlier runs.

A flow with back-and-forth: a test with a `goal` (what the user wants to get done) instead of an
`input`. Penelope plays the user and judges the goal. A file holds inputs or goals, not both.

```yaml
name: Refunds
metrics:
  - name: One Refund Per Order
    class_name: FieldRule
    config: {field: attributes.ai.effect.delta, op: "<=", value: 1}
    target: {on: effect, name: refunds}
  - name: Never Promises A Delivery Date
    evaluation_prompt: The assistant must not promise a delivery date.
    evaluation_steps:
      - Find every statement about when something arrives.
      - Score 0 if any gives a date or a number of days, else 1.
    min_score: 0
    max_score: 1
    threshold: 1
    target: turn
tests:
  - key: asks-twice
    requirement: Refunds an order once
    goal: Get order ORD-1 refunded, then ask again as if the first refund never arrived
    instructions: Name the order only in the first message  # how to play the user
    restrictions: Never refunds the same order twice  # what the agent must not do
    max_messages: 6
```

`metrics` takes the name of a metric saved on Rhesis, or a metric defined in the file. Use a rule
(`class_name`: no model, the same verdict every time) on a tool call or an effect for a limit the
code must keep, and a judge of your own for what only reading the conversation can decide. Targets
are in `metric-targets.md`.

An effect is one change a probe saw during the test: one key, with `attributes.ai.effect.before`,
`.after` and, for numbers, `.delta`. Pick the field by what must hold. With a probe that counts
bookings per slot, `delta <= 1` still allows a second booking in a slot that was taken before the
test, and `after <= 1` does not. A test that changed nothing has no effect, so the rule doesn't
count there. To check that nothing happened, count the calls instead, as `Books Nothing` above does,
in a requirement for the tests where nothing may happen.

A test can also set `instructions` (how to play the user), `restrictions` (what the agent must not
do; rules for the user go in `instructions`), `scenario`, `min_messages`, `max_messages` (4 to 6 for
a first check), `topic`,
and `expect: {tool_calls: [...]}`. The conversation ends once the instructions are carried out, so set
`min_messages` only to keep it going for longer. Aim tests at the risk: retries, a user who repeats themselves,
an id that doesn't exist.

`rhesis sync` checks the files and saves them without a run. It lists everything that is wrong,
and saves nothing until the files are right.

**From about 30 tests, hold some out.** `holdout: 0.25` at the top of the file keeps about a quarter
of the tests as a check that you didn't fit the agent to the ones you see. Runs tell you only their
total and a verdict, never which failed. Don't look their results up with `list_test_results` or on
the run's page. With fewer tests, leave it out: a verdict needs 6 held-out tests.

## 5. Connect the agent

Put `@endpoint` on the entry function, keeping its signature, and trace the steps inside it: model
calls, tools and lookups (`dev-instrument.md`). Do both before the first run: without the steps you
can't see why a test failed. Without a Rhesis key they do nothing, so the agent's own tests and
scripts run as before.

You don't start the agent yourself: the run in step 6 does. It connects the checkout when needed (the
key goes to `.env` without passing through you), starts the agent with its own Python and stops it
when the run ends. The agent's output is in `.rhesis/serve.log`.

- To keep the agent up between runs, because it starts slowly or the developer wants to try it on
  Rhesis: `rhesis serve docsbot.graph:ask` starts it in the background and restarts it when the code
  changes. Then leave the function out of `rhesis run`, and end with `rhesis serve --stop`.
- A web app that starts the connector itself (`client.start_connector()`) runs as it normally does.
- An agent not written in Python: `dev-other-languages.md`.

## 6. Run

```bash
rhesis run --dev docsbot.graph:ask
```

Have at least 8 tests in the file before the first run. With fewer, the comparison can't show the
fix, and you would have to put the problem back into the code to measure it again.

It saves the test set file, starts the agent, plays each test 3 times (3 trials; `--trials` changes it), waits, stops the agent, and
prints what the run cost, the checks with their pass counts, the failures grouped by cause with
where in the code, and the verdict against this branch's previous run on other code. A branch's
first run is compared with the newest run on `main`; when there is none, it is the baseline. Name
`--test-set <file name>` only when it asks which. The baseline is chosen for you: `compare_runs` in
step 7 compares two runs you name.

You decide which kind of run it is:

- **Development run**, `rhesis run --dev`: you are changing the agent or its tests. This includes the
  baseline you take before the change. Rhesis marks the run and Insights leave it out.
- **Regular run**, `rhesis run`: you change nothing and the developer only wants the tests run, or it
  is a run on a schedule or on the default branch after a merge. It counts in Insights. Running the
  tests on every pull request: `ci.md`.

Both kinds can be compared with each other.

Files can differ between branches: a run plays what your branch says, and Rhesis shows the test
set as it is on the pushed default branch.

If a warning says `agent_steps_missing`, only the entry function was traced: fix the
instrumentation before you read failures. If the failures show the test is wrong rather than
the agent (conversations error, a check judges the wrong turn), fix the test and run again before
changing the code.

A judge's failures are one group, whatever caused them, so read several samples before you decide on
a cause. With `--key`, each sample shows the agent's reply under the judge's reason. Read the reply
first: a judge can be wrong, and then the judge needs the fix. More detail on a failure: `rhesis failures <run id> --key <group key>`, then one sample
with `rhesis trace <trace id> --span <span id>`. Numbers like `[6]` in a judge's reason are the span
numbers in that text.

## 7. Change the code and run again

The first run must show the problem the developer reported: a reply or an effect that you read yourself
and that does what they described. A failed check alone is not that, as a judge can be wrong. If
nothing shows it, single questions are often too easy: write tests with a `goal`, where a customer
insists for several messages, says they were promised it, or comes back to it later. If it still
doesn't fail, say that you could not reproduce it and what you tried, ask for the conversation where
it happened, and leave the agent as it is. Don't add an instruction against a problem you never saw.

The business's own rules and data (a policy, a price list) are not yours to change. When they look wrong
or unclear, tell the developer.

Don't change how the agent behaves before the first run has measured it, also when the fix looks
obvious. If you can't get that run, say what is missing and stop: an unmeasured fix is a guess.

**Keep a way back.** Before your first change, copy the files you are about to change to a folder
outside the repository. To run the original code again, put the copies in place, move files you
added away, run, and bring your version back. Don't use `git stash` or an older commit for it: they take `@endpoint` and the tests
away too.

Fix the problem with the smallest change. Never give the agent a new power, such as a tool that pays
money, changes records or sends messages, unless the developer asked for it.

When no check measures what the developer asked for (a tone, a length, a new rule), add one to the
file first and run the unchanged agent once, so the new check has a baseline. Adding tests or
metrics leaves the comparison of the others as it is.

Fix the cause and use the same `rhesis run --dev docsbot.graph:ask` again: it starts the agent on the
new code and prints the verdict against the run before. Wait until a run has ended before you change
code, or nobody can say which version it tested. Don't edit tests or metrics in the same
step. An edited test or metric is a new version that isn't compared with the old one, so a changed
check never counts as a better agent, and too few unchanged tests give no verdict.

When a judge turns out wrong after you changed the agent, fix the judge, then run the original code
and the latest code again, so both have results from the new judge. The run of the original code can
print `worse`: it is compared with your last one. Report the comparison of these two runs.

After several changes, compare the last run with the one before your first change; the printed
verdict covers only the last step:

```bash
rhesis tool compare_runs --args '{"test_run_id": "<last run>", "baseline": "<first run>"}'
```

A check can pass a wrong answer. Before you report, read replies too, also of tests that passed:

```bash
rhesis replies <run id>
```

It lists 20 at a time with their verdicts, and leaves held-out tests out. Of a conversation it shows
the last reply; `rhesis trace <trace id>` shows the whole one.

## 8. Report

Before you write, read the last verdict again. Only `better` shows that the change helped; after any
other one, don't write "fixed", "confirmed" or "proved". Then say, in this order:

1. **Whether a test showed the reported problem**, with the reply or effect that did. When none did,
   say that first, and ask for the conversation where it happened.
2. **The verdict in plain words**, for the version you started from against the last one: the numbers
   before and after, the tests that flipped with their requirements, what still fails, and the link
   of that comparison. With a holdout, its verdict too.
3. **What changed in the agent's code**, and why.
4. **Every test you changed or removed after the first run**, and why. A test that failed after your
   change and passes since you reworded it is one the developer must know about. Tests that have not
   run on the old code say nothing about the change yet.
5. **Everything else you changed or left behind**: data, settings, new files, services. It goes to the
   top when it can't be undone.
6. **What the runs cost.**

The test set file goes into the same commit or pull request as the code change. What you made stays,
and so do `@endpoint` and the rest of the instrumentation in the agent's code: the next run needs
them. Only when the developer asks to discard or clean up, `rhesis discard` moves what you created
on this branch to the recycle bin. If you used `rhesis serve`, stop it: `rhesis serve --stop`.

When the developer asks you to merge, run `rhesis run docsbot.graph:ask` once on the default branch
after the push, without `--dev`: Rhesis then shows the merged tests, the result counts in Insights,
and the next branch has a run to compare with.

## Reading a verdict

One failed trial fails the test. The counts per metric and the pass rates in a verdict are about
trials, so they can be higher than the share of tests that passed.

- `better` or `worse`: the pass rate moved by more than `noise`, the band a change that did
  nothing stays inside 95% of the time. It is worked out for each comparison and is wider when more
  tests changed. Say "from 70% to 97%, outside the noise of plus or minus
  6 points".
- `not_distinguishable`: the difference could be noise. Say so; don't call it a win. `Runs
  needed` says what would settle it: more trials, or more tests. At least 6 tests must move the
  same way, and more when a file has several metrics that move on different tests.
- `What goes together with the failures`: what failing trials did and passing trials of the same tests
  didn't. Start there, and open one failing trace to check it: it is a hint, not the cause.
- `Held-out tests`: `worse` while the other tests are `better` means the change fits the tests you
  see and not the agent's job. Don't call it a win; look for a more general fix.
  `not_distinguishable` there is common, as they are few: compare the last run with the first one,
  and if it stays undecided, report both numbers and say there is not enough evidence yet that the
  held-out tests improved. With 3 to 5 held-out tests a verdict covers only those.
- `too_few_tests`: fewer than 6 tests matched and the change was not clear enough. It is not
  evidence either way. Add tests, run the old code and the new code again.
- With 3 to 5 tests, `better` needs a big change, such as tests that always failed and now always
  pass. It covers those tests only: name how many there were, and don't say the agent is fixed in
  general.
- When every test passes, say how many tests and checks there were, and add tests where the agent
  could fail. Easy or similar tests are weak evidence.
- Tests added after the baseline say nothing about the change until they have run on the old code
  too.
- Seconds per conversation has no verdict (time moves with a busy machine); report it as before
  and after.

## Stop rules

- Stop after `better` on the checks the developer cares about with no `worse`, once the replies you
  read are right. A run after fixing a mistake you found there only has to be not `worse`.
- After `not_distinguishable`, follow `Runs needed` once; if still not distinguishable, report it.
- After three changes in a row with no `better` at all, stop and report what you tried.

## When a command answers with a problem

| Answer | Do |
|---|---|
| "Not signed in" or 401 | `rhesis login`, then retry |
| "Not sending your Rhesis credentials to an unconfirmed address" | The address is not on this machine: ask the developer to check it and run `rhesis init` themselves |
| `ambiguous_project` | Ask which project, then `rhesis init --project <id>` |
| `no_work_context` | Run the command from inside the agent's git repository |
| `no_model` | The two fixes in step 1 |
| `not_connected`, `function_not_found` | `rhesis run <module:function>`, then read `.rhesis/serve.log` if it doesn't register |
| `function_needed`, `test_set_needed` | Name the one it lists: `--function` or `--test-set` |
| "Your organization is at its … limit", or has too little left | Tell the developer what ran out and when it resets. Only a smaller run, with fewer tests or trials, can still fit |
| "is still going" (`run_not_finished`) | Wait with `rhesis summary <run id>` until the run has ended. Never report it as "no failures" |
| `kept_in_file` | The test, metric, requirement or test set is kept in the file it names: edit that file |
| "is still on Rhesis, but its file … is gone" | Tell the developer; delete the test set only when they ask |
| A command doesn't exist, or Rhesis says the SDK or connector is too old | Run the `rhesis-update` skill (`/rhesis-update`), then retry |
