# Build or change an agent with Rhesis

Use this when the developer has an agent's code in the repo and asks you to test it, fix it, or
prove a change helped. You read the code, change it, and run `rhesis` commands. Rhesis plays the
users, judges the answers, records what the agent changed in the world, and tells a real
improvement from noise. You tell the developer the plan in the chat and start.

Everything here is the `rhesis` command line. Install it once with `uv tool install rhesis-sdk`
(then run `rhesis ...`); without that, prefix each command with
`uvx --python 3.12 --from rhesis-sdk@latest`. Run the commands from the agent's repository:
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
- Talk in the agent's terms: flows, conversations, checks. Never ask the developer to know test
  sets, endpoints or metrics, and never show ids in prose. The links to give are the `Open:` lines
  the commands print.

## 1. Where Rhesis runs

Run `rhesis init`. If `configured` is true, use it. If not, pick the instance yourself
when anything says which one:

- the developer named an address ("Rhesis runs at http://localhost:8380"): `rhesis init --local
  --url <that address>`;
- `RHESIS_BASE_URL` is set, or the plugin's Rhesis address is a self-hosted one: the same, with
  that address;
- the developer said cloud, or the plugin address is `https://api.rhesis.ai`: `rhesis init --cloud`.

Say in your first message which instance you use. Only when nothing tells you, ask one question,
cloud or local (cloud is the quicker start), and end your turn.

Then `rhesis login` yourself: it opens the developer's browser for one click and waits up to 5
minutes. Tell them the page opened; don't hand them the command. `RHESIS_API_KEY` in the
environment also works and wins.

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

Rank flows by harm when they go wrong (money moved, data changed, messages sent, private data
shown) and start with the riskiest one.

## 3. Say the plan and start

In three lines say what the agent does and the plan: the flow, the checks, about eight
conversations (a comparison needs at least 6 tests both runs played). Then go on: there is no
approval step. If the developer asked to see the plan first, wait for them.

If this function already has a test set (`rhesis tool list_test_sets --args
'{"$select": "id,name"}'`), reuse it: run it on the current code first, and that run is the
baseline.

## 4. Create the checks and tests

Answers that must state known facts: put the right answer for each reply in `expect.replies`
and name the built-in judge for the set. No requirement or topic is needed:

```bash
rhesis tool create_test_set_bulk --args '{
  "name": "Plans and prices",
  "metrics": ["Matches the expected answer"],
  "tests": [
    {"messages": [{"role": "user", "content": "How much does the Starter plan cost?"}],
     "expect": {"replies": [{"response": "29 EUR per workspace per month"}]}},
    {"messages": [{"role": "user", "content": "How long is the free trial?"}],
     "expect": {"replies": [{"response": "21 days, no card needed"}]}}
  ]
}'
```

A rule (no model, the same verdict every time) on a tool call or an effect, for a limit the code
must keep. Create it, then name it in the set's `metrics`:

```bash
rhesis tool create_metric --args '{
  "name": "One Refund Per Order",
  "class_name": "FieldRule", "metric_type": "rule", "backend_type": "rhesis",
  "score_type": "numeric", "min_score": 0, "max_score": 1, "threshold": 1,
  "config": {"field": "attributes.ai.effect.delta", "op": "<=", "value": 1,
             "target": {"on": "effect", "name": "refunds"}}
}'
```

A judge of your own, for what only reading the conversation can decide. To compare with what a test
expects, name it in the prompt, such as `{{ expected.response }}` or `{{ expected.tool_calls }}`
(`metric-authoring.md`):

```bash
rhesis tool create_metric --args '{
  "name": "Never Promises A Delivery Date",
  "metric_type": "custom-prompt", "backend_type": "custom",
  "score_type": "numeric", "min_score": 0, "max_score": 1, "threshold": 1,
  "evaluation_prompt": "The assistant must not promise a delivery date.",
  "evaluation_steps": ["Find every statement about when something arrives.", "Score 0 if any gives a date or a number of days, else 1."],
  "reasoning": "Quote the statement that promises a date.",
  "config": {"target": {"on": "turn"}}
}'
```

For a flow with back-and-forth, write a simulated test: it carries a `simulation` instead of messages.
It takes a `goal` (what the agent should achieve), `restrictions`, `instructions` (how to play the
user) and `max_messages` (4 to 6 for a first check). Penelope plays the user, and the Goal
Achievement metric judges the goal. Aim tests at the risk: retries, a user who repeats
themselves, an id that doesn't exist.
`rhesis tool <name> --describe` shows everything a tool takes; targets are in
`metric-targets.md`.

## 5. Connect and serve the agent

Put `@endpoint` on the entry function, keeping its signature (`dev-instrument.md`), then:

```bash
rhesis serve docsbot.graph:ask
```

It connects the checkout when needed (the key goes to `.env` without passing through you),
starts the agent in the background with its own Python, restarts it when the code changes, and
returns once the function is registered. Its output is in `.rhesis/serve.log`. A web app that
starts the connector itself (`client.start_connector()`) runs as it normally does instead. An
agent not written in Python: `dev-other-languages.md`.

## 6. Run

```bash
rhesis run
```

It runs this branch's test set on the function the checkout serves, each test 3 times, waits, and
prints what the run cost, the checks with their pass counts, the failures grouped by cause with
where in the code, and the verdict against this branch's previous run. The first run says it is
the baseline. Name `--test-set <id>` or `--function <name>` only when it asks which.

If a warning says `agent_steps_missing`, only the entry function was traced: fix the
instrumentation before you read failures. If the failures show the test is wrong rather than
the agent (conversations error, a check judges the wrong turn), fix the test and run again before
changing the code.

More detail on a failure: `rhesis failures <run id> --key <group key>`, then one sample with
`rhesis trace <trace id> --span <span id>`. Numbers like `[6]` in a judge's reason are the span
numbers in that text.

## 7. Change the code and run again

Fix the cause. `rhesis serve` restarts the agent, so run `rhesis run` again: it prints the
verdict against the run before. Keep the test set and checks as they are, or the comparison
means nothing.

## 8. Report

The verdict in plain words, what changed in the code, the tests that flipped, what the runs cost,
and the comparison link. What you made stays, and so do `@endpoint` and the rest of the
instrumentation in the agent's code: the next run needs them. Only when the developer asks to
discard or clean up, `rhesis discard` moves what you created on this branch to the recycle bin. `rhesis serve
--stop` stops the agent.

## Reading a verdict

- `better` or `worse`: the pass rate moved by more than `noise`, the band a change that did
  nothing stays inside 95% of the time. Say "from 70% to 97%, outside the noise of plus or minus
  6 points".
- `not_distinguishable`: the difference could be noise. Say so; don't call it a win. `Runs
  needed` says what would settle it: more repeats, or more tests when fewer than 6 changed.
- `too_few_tests`: fewer than 6 tests matched, so no change could show. It is not proof either
  way. Add tests, run the old code and the new code again.
- Seconds per conversation has no verdict (time moves with a busy machine); report it as before
  and after.

## Stop rules

- Stop after `better` on the checks the developer cares about with no `worse`.
- After `not_distinguishable`, follow `Runs needed` once; if still not distinguishable, report it.
- After three changes with no `better`, stop and report what you tried.

## When a command answers with a problem

| Answer | Do |
|---|---|
| "Not signed in" or 401 | `rhesis login`, then retry |
| "Not sending your Rhesis credentials to an unconfirmed address" | The address is not on this machine: ask the developer to check it and run `rhesis init` themselves |
| `ambiguous_project` | Ask which project, then `rhesis init --project <id>` |
| `no_work_context` | Run the command from inside the agent's git repository |
| `no_model` | The two fixes in step 1 |
| `not_connected`, `function_not_found` | `rhesis serve <module:function>`, then read `.rhesis/serve.log` if it doesn't register |
| `function_needed`, `test_set_needed` | Name the one it lists: `--function` or `--test-set` |
| A command doesn't exist, or Rhesis says the SDK or connector is too old | Run the `rhesis-update` skill (`/rhesis-update`), then retry |
