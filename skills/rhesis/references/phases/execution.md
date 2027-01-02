# Execution phase

Run tests only when the user explicitly asks.

- Use **`execute_test_set`** with `test_set_identifier` and `endpoint_id`
- Do NOT create test configurations or test runs manually
- One call per test set if multiple
- Wait for the run: call `await_task` with the returned `task_id`, or poll `get_job_status` when you
  don't have that tool. Say you'll report back only if you do wait. Then use `test_run_id` for results

After creation, offer: "Would you like me to run these against [endpoint name]?"

See `phases/analysis.md` for presenting results.

## Trials

An agent can answer the same question differently each time. `execution_options: {"trials": 3}`
plays every test 3 times in the same run; each time is a **trial**. The default is 1, the most is 10.

- Use 3 when the user wants to compare runs, asks whether the agent is reliable or consistent, or
  sees results change from run to run. Otherwise leave it at 1
- Say what it costs before you start: 20 tests with 3 trials are 60 test executions
- **One failed trial fails the test.** The test still counts once
- Use the same number of trials in two runs you want to compare, since more trials find more
  failures. If an earlier run had fewer, run that version again only if it still exists
- Don't start the same run several times instead: trials belong to one run and are read together
- Trials work the same in `execute_test_set_batch` and `schedule_test_set` (in `run_settings`). They
  can't be combined with `reference_test_run_id`, which doesn't call the endpoint

## Running later

When the user wants tests to run later or regularly ("every morning", "nightly", "before Friday's
release"), use **`schedule_test_set`** instead of `execute_test_set`.

- Confirm the timing in plain words and the time zone before creating it
- Prefer a preset-shaped cron (one time a day, on chosen weekdays, or monthly); runs can be at most
  once an hour
- After creating, tell the user the `repeats` text and the next run time from the response
- To check on a schedule, use `get_test_run_schedule`; analyze its runs like any other run
