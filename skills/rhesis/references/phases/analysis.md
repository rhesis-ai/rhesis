# Analysis phase

**Preferred:** `get_insights` with `entity=test_result`, `group_by=[requirement]`,
`measures=[count,passed,failed,pass_rate]` and `test_run_ids`. Add a second call
with `entity=metric`, `group_by=[metric]` for the metric rows.

**Counts:** the overall line comes from one `get_insights` call with `entity=test_result`,
`measures=[count,passed,failed,pass_rate]`, the run's `test_run_ids` and no `group_by`. Its `count` is the
number of tests. `attributes.total_tests` counts every trial, so never mix it in, and never count
list rows.

**Failures:** whenever a count of failed tests isn't 0, `list_test_results` with
`$filter=test_run_id eq '<id>' and verdict eq 'fail'` and minimal `$select`. Name only tests and
reasons from the rows you got back, never one you made up.

**Trials:** when `attributes.trials` is there, the run played each test that many times. One failed
trial fails the test, and every count here is about tests. `list_test_results` has one row per trial,
so add `test_id` to `$select` and group its rows by it before you name failures.

**"Is it flaky?":** call `get_run_summary` on the run named, else on the newest finished run with
`attributes.trials`, and answer from `mixed_tests` instead of the shape below. `count` is the number
of flaky tests, and 0 means none; `tests` names up to 3, with how many trials each failed. A test that
failed every trial is wrong, not flaky. Without a run with trials, offer one with 3.

Retrieval details: `result-analysis.md`.

## Presenting a run — the only shape

This section owns the output format. Do not add sections it does not list, and do
not restate a number in prose that already appears in a table.

1. **Overall — one line.** Total, pass count, pass rate, and the run link:
   `8/10 passed (80%) — [Safety Test Suite](/test-runs/<id>)`. With trials, add how
   many: `8/10 passed (80%), 3 trials each`.
2. **By requirement — one table row each.** Name, pass rate, nothing else. No
   verdict adjectives, no commentary per row.
3. **By metric — one table row each.** Same rule.
4. **Failures — at most 3, two lines each, from the failed rows you listed:** the prompt
   snippet, then the evaluator's `reason`. With trials, list a test once and say in how many it
   failed, such as `failed in 1 of 3 trials`; read every page before you count. If more failed, close the list with
   `N more failures in this run` and stop.
5. **Next steps — at most 3 bullets, one line each.** Name the action, not the
   rationale. Skip this section entirely when everything passed.

The shape does **not** change with the pass rate. A run that mostly failed gets
the same compact structure as one that mostly passed — only the failure list
differs, and it is still capped at 3.

**When the `reason` does not explain the failure, open the trace — and only
then.** Traces are a diagnostic step, not part of this shape. A test that
errored, a response wrong in a way the prompt does not account for, or a
question about why something was slow: `list_traces(test_run_id=...)` then
`get_trace`. The span tree gives each LLM call, retrieval and tool invocation
with its own duration and status, so the failing or slow step names itself. Put
what you find in the failure's second line in place of the evaluator's `reason`,
not as an extra section.

**Which spans fail.** When a failing metric judges each tool call, retrieval or
other span, name the step that failed rather than stopping at the metric. Call
`get_insights` with `entity=metric_unit`, `group_by=[span_name, agent]`,
`measures=[count,failed,not_applicable]`, `metric_names=[<metric>]` and the run's
`test_run_ids=[<run>]` (or the period's `start_date` and `end_date`). Say it with
the count, as in "`issue_refund` failed the refund policy in 7 of 9 calls inside
`billing_agent`". Units that were not applicable had nothing to judge, so report
them apart and never as failures.

Do not open traces to produce the summary above. Every number in it comes from
`get_insights`, a trace answers none of them, and a run of ten
results is ten traces nobody asked for.

**Human verdicts outrank the numbers above.** `list_annotations(test_run_id=...)`
is cheap; check it before writing step 4. A result a person marked Pass is not a
failure (with trials, the test still fails if another trial failed), so leave it out
of the failure list and note it in one clause on the overall line: `2 corrected by human annotation`. A result a person marked Fail
belongs in the list even when every metric passed, with their comment as the
`reason`. This is also why "everything passed" needs the check before you write
it: the metrics can all be green and a human still have failed the run.

Report only the rows the call returned, quoting `comments` and attributing to
`user.name`. No rows means nobody has annotated the run, and saying so is the
right answer — never write a review that is not in the data, since it reads as
real reviewer feedback and nothing marks it as invented.

## Comparison

**"Is it better?", "did this break anything?":** `compare_runs` with the newer run as
`test_run_id` and the older one's id as `baseline`. It says whether the change is larger than chance.
Lead with its verdict in plain words, then the lines below, and link its `url`. Its `before` and
`after` are shares of trials. The pass rates below count tests and come from `get_insights`. On
`not_distinguishable`, say that the difference could be chance and what `runs_needed` asks for. Never
call it a win or a loss.

**More than two runs, or a breakdown by topic or requirement:** `get_insights` with `entity=test_result`, `group_by=[test_run]` and
the runs' `test_run_ids`.

1. **One line** with the pass rate delta: `72% → 85%, +13 points`.
2. **Regressed**, then **Improved** — one row per requirement or metric with its
   delta. Regressions first because they are what needs action.
3. **Unchanged** — a count, not a list.
4. Links to both runs.

**When the pass rate moved and `list_audit_events` is in your tool list**, check
what changed between the two runs: one call for the endpoint, the test set and
the metrics in the comparison, between the two runs' `created_at`. Details in
`result-analysis.md`. Put each change you find on the delta line, as what
changed, who changed it and when, such as
`72% → 85%, +13 points; Refusal Detection threshold 0.5 → 0.8 by Alice, Tuesday`.
Do not say the change caused the delta. Leave this out when the tool is missing or nothing
matched.

Operational volume (how many runs, which test sets run most): `get_insights` with
`entity=test_run`, grouped by `status`, `test_set`, `executor` or `month`.

## Insights handoff

When the user message is an Insights summarize handoff, follow `insights-summary.md`
for scope and tool sequence (no four-path menu; respect listed requirements and
≤50 run IDs). Presentation still follows this file.
