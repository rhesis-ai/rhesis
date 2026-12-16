# Build or change an agent with Rhesis

Use this path when the developer has an agent's code in the repo and asks you to test it, fix
it, or prove a change helped. You read the code, change it and restart it. Rhesis plays the
users, judges the conversations, records what the agent changed in the world, and tells a real
improvement from noise. You tell the developer the plan in the chat and start; they read the
result. Rhesis asks them only before a run that could cost more than 1 USD.

Every step names the MCP tool and its `rhesis` command. Both give the same answer, so use the
command when you have no MCP tools. Add `--json` to a command to get the tool's JSON. A tool
with no command of its own, such as `create_metric`, runs as `rhesis tool create_metric --args
'<json>'`. It passes the stored session for you. `rhesis tool` alone lists the tools, and
`rhesis tool <name> --describe` prints what a tool takes.

## Secrets

- Never print, cat, grep, source or copy a `.env` file or any key, never print the environment
  (`env`, `printenv`), and never paste a key into a command.
  `rhesis connect` writes the agent's key; check the result with `rhesis check`, not by reading
  the file.
- Never read API keys or tokens out of a database, and never create one yourself. If something
  needs a key you do not have, tell the developer what is missing.

## Talk in the agent's terms

Say flows, conversations, checks and tools. Never ask the developer to know test sets,
endpoints, metrics or targets. Never show ids in prose. The links you give are the `url` in a
run summary (the run's page) and in a comparison (the two runs side by side).

## The cycle

1. **First use in this repo.** Run `rhesis init --show`. If `configured` is true, use it and
   do not ask. If false, ask one question, cloud or local, and end your turn: never pick for
   the developer. Remember the answer with `rhesis init --cloud` or `rhesis init --local`.
   Recommend cloud as the quicker start. When not signed in, run `rhesis login` yourself rather
   than asking the developer to. What each choice needs, and sign-in, are in `dev-first-run.md`.
2. **Start the session.** `start_session(request, repo)` or `rhesis session start "<request>"`.
   `repo` is `{"name": top folder name, "remote_url": git remote get-url origin}`. Pass
   `session_id` on every later tool call. The CLI remembers it. If `instance.model_ready` is
   false, give the developer the fix from `instance.problems` before you plan a run.
3. **Read the code.** Entry points, system prompt, tools, sub-agents, and what the agent writes
   (databases, files, outside APIs). Log it with `log_session(kind="read", data={"files":
   [{"path", "why"}], "summary"})` or `rhesis session log --kind read --file "app/agent.py=entry
   point" --summary "..."`. How to turn code into checks: `dev-reading-code.md`.
4. **Plan and tell the developer.** In three lines say what the agent does, then the plan: the
   riskiest flow, the checks with their pass rules, about eight conversations (a comparison
   needs at least 6 tests that both runs played) and the probes. Record it with
   `update_session(plan)` or `rhesis session update --plan-file plan.json`, then go on: there
   is no approval step. If the developer asked to see the plan first, wait for them.
5. **Create the checks and scenarios** with `session_id`:
   - Requirements: `create_requirement`. Metrics: `create_metric` with a target, linked with
     `add_requirement_to_metric`. Prefer a rule (no model, same verdict every time) on a tool
     call or an effect; use a judge for what only reading the conversation can decide. See
     `metric-targets.md`.
   - Scenarios: `create_test_set_bulk`. Multi-turn tests (`test_configuration.goal`,
     `instructions`, `restrictions`, `max_turns`) are conversations Penelope plays. Each test's
     `requirement` names a requirement, so its linked metrics judge it.
   - Probes: functions in the agent's code that read the state it changes. See
     `dev-instrument.md`. An effect rule checks every key the probe returns, so return only
     the numbers it limits, or add a `where` on `ai.effect.key` to the target.
   - Then send the plan again with the ids you created (`requirement_ids`, `metric_ids`,
     `test_set_ids`), so the session records them.
6. **Connect.** Look for an existing `@endpoint` first (`grep -rn "@endpoint"`); if there is
   none, add it to the agent's entry function (`dev-instrument.md`). Never write your own test
   script or harness to call the agent, and never use `execute_test_set` for it: `run_agent`
   plays, judges and records every conversation in this session, and only its runs can be
   compared. If `run_agent` says the function is registered in another environment, start the
   agent with this checkout's `RHESIS_ENVIRONMENT` rather than going around it. Call
   `connect_agent` and run the `command` it returns in the agent's folder, or run
   `rhesis connect`. It writes the agent's key to its `.env`, so the key never passes through
   you, and sets this checkout's `RHESIS_ENVIRONMENT` (`dev-instrument.md`). Start the agent
   with that file loaded and do not change the value. Start it once, in its
   own background process with its output going to a file (`nohup uv run python app.py >
   agent.log 2>&1 &`), never in the same shell command as `rhesis check` or `rhesis run`: a
   shell tool waits for the agent's output, which never ends, and the command times out.
   Read `agent.log` when you need the agent's own errors.
   For an agent not written in Python, follow `dev-instrument.md`, "Agents not written in
   Python". It needs both the bridge and its own OpenTelemetry export.
7. **Check.** `check_agent(function)` or `rhesis check --function <name>`. Do what each
   problem's `fix` says, then check again. Run nothing until `state` is `connected` and
   `instance.model_ready` is true.
8. **Price, then run small.** `run_agent(test_set_id, function, repeats=1, dry_run=true)` or
   `rhesis run --test-set <id> --function <name> --repeats 1 --dry-run`. Tell the developer the
   cost and minutes, then run without `dry_run` (`rhesis run ... --wait` waits for you). A run
   whose estimate could pass 1 USD answers `large_run_needs_confirmation`: tell the developer
   the conversations, cost and time, ask, and end your turn. Only after their yes, call again
   with `confirm_large_run=true` (`--confirm-large-run`). Never send it on your own.
9. **Wait and read.** Poll `get_run_summary(test_run_id)` (`rhesis summary <run_id> --wait`)
   until `status` is not `progress` or `queued`. Tell the developer the `verdict` line, the
   worst checks and the link. A warning `agent_steps_missing` means only the endpoint was
   traced: fix the instrumentation before you read failures or compare.
10. **Read the evidence.** `list_failure_groups(test_run_id)` (`rhesis failures <run_id>`)
    groups failures by cause, with `where` in the code. Read one or two samples with
    `get_trace_compact(trace_id, project_id, focus_span_id)` (`rhesis trace <trace_id> --span
    <span_id>`). Numbers like `[6]` in a judge's reason are the span numbers in that text.
    If the evidence shows the test is wrong rather than the agent (conversations error, the
    function returns nothing, a check judges the wrong turn or field), fix the test first.
    Then run the unchanged agent again with `repeats=3`: that run is the baseline. From there
    on, keep the test set and checks as they are, or the comparison means nothing.
11. **Change the code.** Fix the cause, restart the agent, and log it:
    `log_session(kind="change", data={"files", "summary"})` or
    `rhesis session log --kind change --file app/tools.py --summary "..."`. Add the commit
    (`sha`, `--sha`) when there is one.
12. **Re-run with repeats.** Same test set and checks, `repeats=3`.
13. **Compare.** `compare_runs(test_run_id)` (`rhesis compare <run_id>`). `baseline` defaults
    to `auto`: a merged run on main if one exists, else this session's previous run on other
    code. Read the verdict as below. Compare each run once. Every call stores a comparison.
14. **Report.** The verdict in plain words, what changed, flipped conversations, effects, and
    the comparison's link. Ask whether to keep or discard what the session made:
    `update_session(status="kept")` or `"discarded"` (`rhesis session update --status kept`).
    Discard only when the developer says so.

## Reading a verdict

- `better` or `worse`: the change moved the pass rate by more than `noise`, the band a change
  that did nothing stays inside 95% of the time. Say "from 70% to 97%, outside the noise of
  plus or minus 6 points".
- `not_distinguishable`: the difference could be noise. Say so; do not call it a win.
  `runs_needed` says what would settle it: more repeats, or, when fewer than 6 tests changed
  at all, more tests (more repeats cannot settle that).
- `too_few_tests`: fewer than 6 tests matched, so no change could show. It is not proof either
  way: never report the fix as proven. Add tests, run the old code and the new code again, and
  compare those two runs.
- `seconds_per_conversation` has no verdict: time moves with a busy machine. Report it as
  before and after. The agent's cost has a verdict; mention it, do not lead with it.

## Stop rules

- Stop and ask on `large_run_needs_confirmation`. Never send `confirm_large_run` without the
  developer's yes.
- Stop after a `better` verdict on the checks the developer cares about with no `worse`.
- After `not_distinguishable`, follow `runs_needed` once. If still not distinguishable, report
  that.
- After three changes with no `better`, stop and report what you tried.
- Never compare runs with different test sets or checks.
