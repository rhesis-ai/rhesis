# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- A run's results grid has a "Runs as" column (scripted or simulated, and how many turns the test sends) and filters for both. Insights filters by the same two, on the requirement view.
- **History the Endpoint Can't Take**: the **Run Test** drawer marks a test's given turns when the chosen endpoint's request mapping has no `{{ messages }}`, says the test would end in an error, and keeps **Run Test** disabled with that reason.
- **More Turns in the Editor**: each row of the manual writer has a **More turns in the editor** action that saves that row as a test and opens its page, where turns, given history and metrics are edited. When other rows are filled in, it asks first, since they aren't saved.
- **Project Default Switch**: a metric's page has a **Project default** switch, gated like the other metric edits, to make a metric run on every test of its project (or every project) or stop it.
- **Judge For Re-scored Traces**: **Re-score traces** has an **Evaluation Model** picker for the judge.
- **Re-scores Are Marked**: a re-score is marked as one: "Re-score of <run>" (linked) or "Re-score of production traces, from … to …" in the runs list, above the run's tabs and on its Configuration tab.
- **File Import Columns**: the file import drawer maps columns to topic, category, requirement, `input`, expected response, `turns` (JSON), expected tool calls (JSON), `simulate`, `goal`, `instructions`, `restrictions`, `scenario`, `min_turns`, `max_turns`, metrics (JSON), language code and metadata; Prompt Content is gone. Its help says only a topic is required, and that a goal next to an input or turns doesn't simulate unless `simulate` or a simulation field is set. The drawer has an accessible name.

### Changed

- Test generation no longer shows category chips, and the test set list and a set's details no longer show categories. Topics cover the same ground, since a category is a topic path's first level.
- **Tuning Cases Are Conversations**: the case drawer on a metric's Tuning tab has **Add an earlier turn** above the judged input and output, and a Goal field when the metric judges the whole conversation. The grid shows the last turn, labelled with its turn number when turns come before it.
- **Tests Without Prompts**: the app reads and writes tests only as turns, a simulation and expectations. Saving a conversation as a test sends `facet` and reads the drafted turns, simulation and expectations. Tests are searched and sorted by their content. The prompts and categories clients are removed.
- **One Test Editor**: A test's page has one Conversation section. Each turn has What the user says, its files, and Expected (response and tool calls) with Metrics on this turn; a turn marked Given history holds what the Assistant replied instead and isn't sent. Turns move up and down, and metrics pinned to a turn move with it. Whole conversation holds the goal, restrictions, tool calls anywhere in the conversation and metrics on the whole conversation, and a Simulation switch (needs a goal) sets how the simulated user behaves, the scenario and the turn limits. A test's own metrics use the same fields as a project metric. The old edit drawer, the type-specific cards and the create form are gone; the grid's edit action opens the test page.
- **Runs As, Not Test Type**: Tests, requirement tests and set tests show Runs as, Scripted or Simulated with the turn count, in place of the type column and filter. Test sets have no type, any tests can be added to any set, the run drawer shows the execution model only when a chosen set simulates, and the metric picker no longer hides metrics by test type. Every result reads as a conversation of Turn 1..N, with a per-turn annotate button and "Conversation ended after N turns", marks given turns, and show each turn's expected response under its reply. The comparison view pairs results by test and shows them side by side as conversations, as does the trial drawer, and the Evaluation tab lists each turn's expected response and context.
- **Writing and Saving Tests**: The manual writer has no type toggle: a row is a turn with its expected response, a goal with an optional simulation, or both, and a row that fails to save no longer stops the rest. Duplicating a test copies its whole shape. Save as test, from the playground and the trace view, keeps the chosen turns, sending earlier ones again or keeping them as given history. Generation and the OWASP form ask for Scripted, Simulated or Both tests, keep every written turn of a sample, and preview a sample by running it as a test, and file import has one set of columns.
- **Topics As Levels**: Topics read as levels, `Harmful › Jailbreak`, everywhere. The category, priority and status fields, columns and filters are gone from tests, and grouping by category uses the topic's first level. The test page shows and edits the test's language.
- **Re-scores Keep the Old Results**: re-scoring traces starts a new run instead of replacing the stored results, and the drawer links that run. On a page filtered by a test run, it re-scores that run by its tests' own metrics. **Everything** covers the project's production traces.
- **Run Again**: The run page and the batch page have Run again, with Only failed and errored tests and, for an experiment run, which parameter versions to use. Change settings opens the run drawer. Run again on a re-score judges the same traces again.
- **Carried Verdicts**: A re-score's result shows a reviewer's verdict carried from the earlier run, marked as carried, and says when the new judge disagrees with it.
- **Update To rhesis-sdk 0.25.0**: an SDK endpoint's connection panel shows its app's SDK version ("Not reported" for an SDK too old to say) and, while it is older than the platform registers, a warning naming the version to update to and the command to run.
- **Explorer Runs Whole Tests**: Test Explorer lists every test of a session, conversations and simulated tests included. The grid's columns are Test (what it asks first, a Scripted or Simulated chip, the turn count and a Given history mark), Reply and Result, and each topic in the tree shows the pass rate of the tests under it, subtopics included. One **Run** button replaces Get outputs and Evaluate. It starts a test run on the session's endpoint of the selected rows, else the selected topic with its subtopics, else every test. Those rows show as running, a banner links to the run, and the rows fill in when it ends. Runs show under Test Runs and count toward usage. Clicking a row opens the test in the test page's editor, with its topic; clicking a verdict opens the run's result drawer, where a person overrides it. Adding a test asks for its topic and first message, and the test runs once added. Typed outputs are gone. Suggestions are whole tests, each tried once on the endpoint (and counted as a test execution) and shown with its reply and verdict, or its conversation when opened; accepting one saves and runs it. Loading a test set and Save to Test Set copy whole tests and say how many attached files were left out.
- **Metric Improvement Without Explorer Labels**: Improve on a metric's tuning tab no longer counts labels from Test Explorer among the rejections it used.

### Fixed

- **Insights After a Failed Load**: when the results for an endpoint or filter can't be loaded, the page shows only the error instead of keeping the previous endpoint's numbers next to it.
- **Tuning Case Buttons Match Permissions**: "Add as tuning case" on a requirement's examples and the tuning option in the annotation drawer show for everyone who can edit metrics, like the metric's Tuning tab.
- **Errored Traces in a Re-score**: a metric's strip in the re-score drawer shows a trace it errored on, or found nothing to judge on, as an error or not applicable cell and counts it beside the judged ones. Such a trace used to look as if it were still waiting after the job had ended.
- **A Test From a Turn Keeps the Turns Before It**: in the trace view, **Create a test from this turn** drafts the turns up to that one, not that exchange alone. When the result's earlier turns were given history, the save drawer starts with them kept as given history, so the new test reproduces the one that ran. Given turns no longer show the button.
- **Manual Writer Export Imports Back**: **Export test cases** writes each row with its topic and requirement, the record shape file import reads, where it wrote the turns alone.
- **Given Turns In Results**: a result's conversation marks given turns with **Given history** and shows each written turn's expected response, also for results whose conversation was stored with them.
- **Test Metrics Under This Test**: a test's own metrics show under **This test** on a result's Evaluation tab, not under its requirement.
- **Current Wording**: the run drawer's metric source captions name every scope, and the run summary's built-in goal hint says it belongs to runs from before Goal Achievement became a metric.
- **Renamed Labels**: the OWASP form's "Test Configuration" section is "Tests to generate", and the Insights status filter reads **Result status**.

## [0.24.0] - 2026-12-18

### Added

- **Confluence in Tools**: Confluence shows in the provider grid on the Tools page and can be picked when importing Knowledge from a tool. (#2045)
- **monday.com in Tools**: monday.com shows in the provider grid on the Tools page, with an API token and an optional board ID, and can be picked when importing Knowledge from a tool. (#2044)
- **Insights by Run Tag**: the Insights filter has a Run Tag picker at the bottom. Picking one or more tags, such as a release, counts only the test runs carrying any of them, and the Test Runs list shows only those runs. Include experiment runs moves below the Test Runs list. The tags carry over to the failed tests a column links to.
- **Signed-In Apps**: the Tokens page lists the apps signed in with your account, such as the `rhesis` command line, with their access and last use. Signing one out stops it at once.
- **Browser Sign-In for Coding Agents**: `/oauth/authorize` is the consent page a coding agent or the `rhesis` CLI opens to sign in, naming the app and where it will send you back. A new user finishing onboarding returns to it, and so does someone signing in again after their session expired, so a CLI or MCP sign-in started then no longer hangs.
- **Sign in to Rhesis Cloud**: the Models page of an instance with no working platform key offers "Sign in to Rhesis cloud", which lets the instance use your cloud account's models. It shows an error when the sign-in address is refused.
- **Saved Targets**: "Use a saved target", beside More targets in the metric's Target section, makes the metric follow a target saved in the project. Its conditions show read-only with Edit target and Detach (which copies only the conditions), and the pass rule stays the metric's own. "Save as a target", also in the Describe frame, saves the current target through a drawer with a suggested name. Each saved target has a page with its definition, the metrics using it and its matches; editing it shows a banner naming the metrics whose next results will change. Metric cards on a saved target show its name and link to its page, and the metrics filter has "Your targets".
- **Evaluate Spans Like This**: a span's Evaluation tab in the trace view opens a panel proposing a target from the span, with per-call values left out, and its matches. "Add to a metric" puts the target on a new metric or replaces an existing metric's target, with Undo, and "Save as a target" saves it. When the proposed conditions match a saved target, that saved target is used instead of a copy.
- **Waiting for Quiet**: A conversation whose metrics wait for it to go quiet reads "Waiting for quiet · in 4 minutes" in the traces list's Evaluation column, instead of showing nothing until they run.
- **Conversation Quiet Period**: A project's Trace metrics section sets how long a conversation must be quiet before its conversation metrics run, in minutes. Empty keeps the deployment's default, 5 minutes unless changed.
- **Several Test Sets in the Run Drawer**: What to run offers Several test sets beside One test set and Sets with a tag, picking sets by hand so each becomes its own run. Sets carried over from the test sets list now arrive as chips that can be removed or added to, instead of a count that could not be changed, and the field says so when the selection is over the 50 runs a batch may start.
- **Trace context and usage on REST endpoints**: a REST or WebSocket endpoint's details have a "Send trace context" switch, so the service's own spans can join its traces, and the response mapping offers a `usage` row for token counts. Both are what the endpoint report's hints ask for when a target isn't possible.
- **Group Page**: Runs started together have a page with a summary, each run's results, the shared settings, and a comparison with an earlier group of the same tag or schedule, set by set. Starting a group from the run drawer opens it; the runs list and each run's page link to it.
- **Sets With Nothing to Run Are Left Out**: A test set carrying the tag that has no tests, or none carrying the tags picked in Only tests tagged, is left out of the group instead of refusing it. The run drawer names those sets before the run starts and the group's page names them afterwards. The group is refused only when no set has anything to run.
- **Schedule Sets With a Tag**: With Sets with a tag, the When section can create one schedule for the tag, which runs the sets carrying it at each run time. Schedule pages list its groups and show the tag.
- **Target Cost and Endpoints**: In the target builder, on a metric's page and in the new metric form, Estimated cost sits under the preview. It gives the model calls per trace, the cost per 1,000 traces and how they were worked out, or why there is no estimate or price. It is fetched apart from the preview, so typing the criteria doesn't rerun the match preview. Reported by lists the project's endpoints with whether each one's recent traces hold what the target picks, whether its settings rule it out, and how to get it, each linking to the endpoint.

- **Spans a Metric Judges**: A metric card says what the metric judges under its name, such as "on each tool call named `issue_refund`", with the target's icon. The words come from the API's `target_summary_short`. The target links to the Traces page's spans view filtered by the target itself, so the list shows exactly the spans the metric judges, including its agent and attribute conditions. A chip names the target and its metric, and removing it clears the target filter. Each target judged span by span has the icon the trace view gives that kind of span, so each tool call shows a wrench and each retrieval a magnifier. The spans list's filters include models and tools, kept in the URL.
- **Target Builder**: The Target card on a metric's page and the new metric form build any target. Start from a preset, or from Custom spans when the metric can take a span target. Under "Judge each span where", each condition row picks a Field from the project's attribute keys, grouped by span kind, an Operator, and a Value with suggestions from the most common values. The builder also sets Inside agent, what the metric reads as input and output, and when the metric passes. A summary box shows the target in words, and "Matches in recent traces" previews it on the last 50 traces, with counts, samples and a note when nothing matches. Warnings a save returns show in a notification, and on the Target card also as an alert. Metric cards show the full summary in their tooltip when the short one counts conditions.
- Re-scoring with new targets. With Reuse Outputs and Custom Metrics, each metric in the run drawer has a target select, limited to the targets it can take, that applies to that re-score only; a re-run keeps the earlier run's targets, names included. The run's Configuration tab names a metric judged on another target. The Traces page has a **Re-score traces** button, on the active project for members who can update its traces. It judges the newest listed production traces again with their metrics' saved targets, using the project, environment, time range and test run filters and naming any other filter it doesn't apply. It shows how many traces it covers (and of how many matching), their turns and conversations and the metrics, then the job's progress, and at the end how many traces were re-scored and how many could not be.
- **What This Endpoint Reports**: An endpoint's Basics tab shows what its recent traces hold: the tier, each kind of span with counts and names, the fields present, the reported metadata keys, and how to get each kind of span it doesn't send. The endpoint list's capture icons read the capabilities the backend works out.
- **Expected Tool Calls**: A test's page has an Expected tool calls card. It lists the calls in order and edits them: a name and JSON arguments per call, or any arguments, with buttons to reorder. A multi-turn test has a list per turn, up to its maximum turns, and a turn can have no expectation; a list for the whole conversation set through the API is shown and can be removed. "Use these as expected tool calls" in the test result drawer, and in the trace drawer of a test's trace, shows the trace's calls next to the test's and saves them, keeping or dropping their arguments. On a multi-turn test it says that saving removes the whole-conversation list.
- **Rules**: The metrics page creates a field rule or a response rule with a target. A rule's page states what it checks in plain words and edits its settings, cards and filters label it Rule, and a result whose data is missing shows as Not applicable with its reason. Duplicating a rule keeps it a rule. A response rule is hidden from multi-turn sets, like Exact Match, and an attribute rule using `contains` or `matches` keeps its value as text. Run comparison and test history leave not-applicable metrics out of their counts and show them as Not applicable.
- **Endpoint Call Spans**: The trace view labels REST and WebSocket invocation spans (`endpoint.invoke`) as Endpoint call.
- **Results by Span**: In the trace view, each span a metric judged shows a verdict badge in the tree and sequence views: pass, fail, inconclusive or not applicable, each with its own icon. A span's Evaluation tab lists the metrics that judged it under Judged on this span, with verdict, score, reason and a rule's measured value, and not applicable results listed apart.
- **Insights by Span**: The insights page has a By span section, read from the `metric_unit` entity. Pick a per-span or per-turn metric to see its units by span name, agent or span kind, worst pass rate first, with not applicable counted apart. A switch shows results from test runs, production or both. Test results follow the page's endpoint, runs and time range, and production results its time range.
- **Judged Spans in the Result Drawer**: A per-span or per-turn metric's row on a test result's Evaluation tab reads "3 of 4 tool calls passed" and opens to one row per judged span or turn, with its verdict, score or measured value, and reason. A failed metric opens on its own. Each span's name opens the trace on that span, and a note says when only the first 25 units were judged.
- **Insights by Run Tag**: The Insights filter has a Run Tag picker at the bottom. Picking one or more tags, such as a release, counts only the test runs carrying any of them, and the Test Runs list shows only those runs. Include experiment runs moves below the Test Runs list. The tags carry over to the failed tests a column links to.
- **Signed-In Apps**: The Tokens page lists the apps signed in with your account, such as the `rhesis` command line, with their access and last use. Signing one out stops it at once.
- **Sign in to Rhesis Cloud**: The Models page of an instance with no working platform key offers "Sign in to Rhesis cloud", which lets the instance use your cloud account's models. It shows an error when the sign-in address is refused.
- **Evaluate Spans Like This**: A span's Evaluation tab in the trace view opens a panel proposing a target from the span, with per-call values left out, and its matches. "Add to a metric" puts the target on a new metric or replaces an existing metric's target, with Undo, and "Save as a target" saves it. When the proposed conditions match a saved target, that saved target is used instead of a copy.
- **Trace context and usage on REST endpoints**: A REST or WebSocket endpoint's details have a "Send trace context" switch, so the service's own spans can join its traces, and the response mapping offers a `usage` row for token counts. Both are what the endpoint report's hints ask for when a target isn't possible.
- **Re-scoring with new targets**: With Reuse Outputs and Custom Metrics, each metric in the run drawer has a target select, limited to the targets it can take, that applies to that re-score only; a re-run keeps the earlier run's targets, names included. The run's Configuration tab names a metric judged on another target. The Traces page has a **Re-score traces** button, on the active project for members who can update its traces. It judges the newest listed production traces again with their metrics' saved targets, using the project, environment, time range and test run filters and naming any other filter it doesn't apply. It shows how many traces it covers (and of how many matching), their turns and conversations and the metrics, then the job's progress, and at the end how many traces were re-scored and how many could not be.
- **Project-level evaluation timeouts**: The project's Traces tab includes a Metric Evaluation setting where users can configure an evaluation timeout, see the deployment default and maximum, or clear the override to restore the default.

- **Verdict on the run comparison**: The comparison page opens with Rhesis's verdict on the run against the baseline: better, worse, no clear change or too few tests, the main metric before and after, whether the change is outside the noise band, and what would settle a close call.
- **Filter Tuning Cases by Outcome**: Pills above the cases on a metric's Tuning tab show all cases or only those rejected by the reviewer, with a metric error, unannotated, or accepted by the reviewer.

### Changed

- **Insights by span reads like Insights by requirement**: the By span tab opens with the pass rate across the spans in scope, then a card per span name, agent or span kind, each listing the metrics that judged it with their own rate. Metric is a breakdown there now rather than a picker that showed one metric at a time, so a card says both which span fails and which metric fails it. Results from, the choice between a test run's results and production's, moved into the filter drawer beside the other filters and applies on Apply.
- **Fewer requests**: the traces search waits 300 ms after typing and ignores one-letter terms. The run drawer's metric picker fetches its list once per open. A test's execution history reads results without their transcripts and looks up only runs the results don't embed. A live run page with the WebSocket connected reads the run's usage every 15 s while it runs and at once when it ends; without the socket it keeps polling every 3 s. The run's status keeps its 3 s poll.
- **Target Preview per Endpoint**: The target preview reads the endpoint with the most matching traces, or one picked under Traces from, or all endpoints. Inside agent suggests the agents that endpoint reports. Samples show their kind and No timing for reported spans, and traces without a match read as skipped. The preview and the cost estimate are one request, sent once the editor's options have loaded, and the estimate is blanked while it belongs to another target.

- **Metric Targets Replace Metric Scope**: The metric form, detail view, cards and filters show and set a metric's target, the part of the trace it looks at ("Target: Each turn", "The conversation", "Each tool call" and the rest, fetched from `GET /metrics/targets`), instead of its Single-Turn or Multi-Turn scope. A per-span target can be narrowed by name. The detail page shows the target in its own card, which stays editable on framework metrics, since the target says where a metric is applied rather than what it is. Editing offers only the targets the metric supports and keeps its other settings. Picking metrics for a single-turn test set leaves out those judging the conversation. The metrics list filter and its URL parameter are now `target`.
- When model tokens have a quota, the usage page says under their meter that tokens read from a prompt cache count at 10%.
- **Turn Colours From Per-Turn Checks**: A conversation's turns are coloured only by the metrics run on that turn, and a reviewer's turn verdict still wins (#3022). Conversation metrics and goal criteria no longer colour the turns they cite. In the summary at the end of the conversation, each links to its turns with "See turn N" instead.
- **Conversation Metrics Once**: In the trace view, a conversation's metrics show on its first turn only, not on every span of the trace.
- **Tests To Run**: Running only part of a test set folds away under the test sets, as **Tests to run**, reading **All tests** until tags are picked and naming them after. Running part of a set is a thing few runs do, and the field put a second kind of tag in front of everyone who opened the drawer. It opens by itself when a run arrives already filtered, and the sets a filter would leave out are still named beside the sets themselves.
- **No Flash On Run Against**: The section opened and then folded itself the moment the only endpoint arrived and got picked. It waits for the endpoints before deciding, so it opens only when there is a choice.
- **A Batch Run Says So On One Line**: The runs list marks a run that came from a batch or a schedule with a small linked icon after its name, in place of a second line that was cut to "In batch: Set…" at the widths the column gets.
- **Comparing Batches Picked By Hand**: A batch with no tag and no schedule is compared against earlier batches that ran every one of the same test sets, instead of having nothing to compare with. The comparison pairs runs by test set either way.
- **What Default Means**: A batch's Configuration names the model a default points at, rather than only "Default".
- **Fewer requests**: The traces search waits 300 ms after typing and ignores one-letter terms. The run drawer's metric picker fetches its list once per open. A test's execution history reads results without their transcripts and looks up only runs the results don't embed. A live run page with the WebSocket connected reads the run's usage every 15 s while it runs and at once when it ends; without the socket it keeps polling every 3 s. The run's status keeps its 3 s poll.
- **Cached Token Quota Accounting**: When model tokens have a quota, the usage page says under their meter that tokens read from a prompt cache count at 10%.
- **Agreement Shows Its Interval**: The Agreement tile on a metric's Tuning tab shows a 95% interval beside the count, and is green only when the low end of that interval is above 66%. 3 of 3 accepted reads 44% to 100% and stays amber, where it was green.
- **One Pass Rate for a Run**: Every view of a run's pass rate counts an errored test as failed, as the run page already did: the test runs list, a test set's runs, the schedules week view, batch pages, an experiment's runs, the report run picker and run comparisons. Cancelled and inconclusive tests stay out. A run with 6 passed and 4 errored tests shows 60% everywhere, where the runs list showed 100%.
- **Add to a Metric Searches**: The "Add to a metric" menu in a span's Evaluation tab has a search field and lists the metrics that can judge the span's kind first, instead of the first 50 by name.
- **Drawers Are Named Dialogs**: Every drawer built on the shared drawer is a dialog named by its title, so screen readers announce it on open. The trace and test result drawers, which show no title, are named "Trace" and "Test result".
- **Re-score in a Drawer**: Re-scoring traces opens a side drawer with Re-score as its save button, like the run drawer, instead of a modal.
- **Consistent Styling**: The segmented controls in the metric editor use the pill look of the grid toolbars. "Add condition" is an outlined section button, Re-score and "Use a saved target" use the tertiary toolbar style, and the annotate and remove-condition icons are primary blue, darker on hover. The saved target page's Details card uses the shared field spacing and read-only fields, and "Metrics using it" is a data grid.
- **Saved Targets Fit the Menu**: "Use a saved target" caps its width and cuts a long name or summary to one line, with the full text on hover. A long name in the metrics filter's "Your targets" is cut the same way.
- **Agree Is Resolved**: Agreeing with a trace's automated result saves the annotation already resolved, so it doesn't show among open annotations.
- **Traces Page in the URL**: The traces and spans lists keep their page in the URL, so Back returns to it.
- **Accessibility Pass on Trace Evals**: An empty field's label in dark mode passes AA on the field fill (4.76:1, was 4.43:1). A resolved annotation is no longer dimmed, which took its author, Resolved chip and Reopen button under AA. The annotation indicator is an image named by its tooltip, the trace view's buttons point only at the panel that is shown, and the units toggle under a metric is 24px tall.
- **JSON Numbers Pass AA**: Numbers in span JSON use a darker green in light mode (5:1 on the grey code surfaces, was 4.37:1).
- **Describe What to Judge**: Describe, with a magic wand, is the last choice of "What should this metric judge?". Choosing it shows a "Describe what to judge" panel: a one-line field, Traces from when the project has several endpoints, and Generate. Generating keeps Describe chosen and puts what it built in one frame, headed "Built from your description": Judges (the target), the step kind, Which one? (one or more names, as chips), the summary and Refine, all editable, with "Read as N phrases" and "Edit description" in the header and Check against recent traces under it. A metric with a note reopens in that frame; choosing another target leaves Describe and drops the note. The Target section's buttons (Generate, More targets, Refine, Add condition, Undo, Check against recent traces) share the segmented controls' 40px height, radius and type.
- **Metric Target and Judge Sections**: The metric editor's Target is its own section. "What should this metric judge?" is a segmented control (Each turn, The whole conversation, A step inside your agent; More targets adds The whole run and Custom spans). A step asks its kind, Tool call first, then which one, from the names in your recent traces. A grey summary says what the target picks and its pass rule once; Refine in its corner holds the conditions, the agent, what the metric reads and the pass rule, and Check against recent traces opens the matches, the estimate and Reported by, which are read only then. Condition rows share one grid with the column headings said once. "The judge reads" and "Result explanation" move to a Judge section.
- **Theme Contrast and Control Height**: The default primary, helper text and error colours pass WCAG AA on white, dark mode's filled primary uses dark text, and a selected toggle button uses a darker or lighter primary. Small text fields, selects, autocompletes and toggle buttons share one 40px height from the theme, which a screen can change with the `--rh-control-height` CSS variable, so small autocompletes are no longer 56px tall.
- **Trace Totals Cached**: The totals above the traces table are cached per project, run, environment and time range for a minute, and a relative range such as the last 7 days is keyed by its name, so returning to the page doesn't read them again.
- **What To Run, By When Not By How Many**: One test set and Several test sets are one control, **These test sets**, beside **Every set tagged…**. One or several was never a different kind of thing to run; what differs is when the list is decided, which is now what the control says.
- **Tests To Run**: running only part of a test set folds away under the test sets, as **Tests to run**, reading **All tests** until tags are picked and naming them after. Running part of a set is a thing few runs do, and the field put a second kind of tag in front of everyone who opened the drawer. It opens by itself when a run arrives already filtered, and the sets a filter would leave out are still named beside the sets themselves.
- **No Flash On Run Against**: the section opened and then folded itself the moment the only endpoint arrived and got picked. It waits for the endpoints before deciding, so it opens only when there is a choice.
- **A Batch Run Says So On One Line**: the runs list marks a run that came from a batch or a schedule with a small linked icon after its name, in place of a second line that was cut to "In batch: Set…" at the widths the column gets.
- **Comparing Batches Picked By Hand**: a batch with no tag and no schedule is compared against earlier batches that ran every one of the same test sets, instead of having nothing to compare with. The comparison pairs runs by test set either way.
- **What Default Means**: a batch's Configuration names the model a default points at, rather than only "Default".

- **A Batch Is Called a Batch**: The caption under a run's name reads "In batch:" rather than "In group:", and a run's banner says it is part of a batch with a View batch button, matching the Run batch button and the rest of the product.

### Fixed

- **Switching projects**: picking a project in the sidebar reloads the page even when another tab already made it the active project. Before, the page kept the old project and the switcher stayed open with its spinner.
- **Metric Target Builder**: Choosing "is any of" on a filled condition no longer crashes the editor. Switching Start from keeps the conditions that still apply and removes the rest, naming each and why, with an Undo. The confirmation step lists every condition. A target the preview refuses blocks Next, and the API's reason shows on the condition row it names, without the "API error: 422 - body:" prefix.
- **Metric Model**: The Evaluation Model and LLM Judge Model selects offer Default model, which puts a metric back on the default model.
- **Target Warnings**: A warning about an attribute key no recent span carries stays on the Target card after a reload. A rule's Attribute key suggests the keys the project's spans carry. A rule's page names its kind ("Field rule") instead of its class. The Traces target chip waits for its metric, so it doesn't flash the preset's label first.

- **Span Input and Timing**: A REST invocation span shows the turn's input and output, and a retrieval span its query and documents. A span the endpoint reported shows No timing instead of 0µs.
- **Not Applicable Results**: A test's Evaluation tab says Not applicable for such a result, where it said Not scored. A single-turn test's turn no longer reads as an error when a metric fails or is not applicable; only a failed endpoint call does. A rule's page no longer shows the raw target value while the target labels load.
- **Every Turn's Trace Metrics**: A production conversation's results read every turn, not only the first turn with results, so a metric that passed on turn 1 and failed on turn 3 now shows as failed.
- **Inconclusive Is Not a Fail**: A span whose metrics include an inconclusive result shows Inconclusive instead of Failed, and the pass count covers only the metrics that reached a verdict.
- **What a Run Will Judge**: With custom metrics, the run drawer says under each metric the chosen endpoint can't give anything to judge, and what to map. Preflight warnings show their issues open, one per line. A run's Configuration tab lists the metrics it left out and why.
- **Re-score Traces**: The dialog lists the project's trace metrics, all chosen to start with, and re-scores only the ones left chosen.

- **Result Drawer**: A unit or citation of a single-turn result without its own trace opens in the result's trace, at its span or at the root. The verdict rows come before the Judged against block, and run-time metrics are headed Metrics for this run. A per-unit check where nothing got a verdict says how many units matched, such as "40 tool calls, none could be judged". Use these as expected tool calls shows only on a trace with tool calls.
- **Single-Turn Tests**: The Conversation tab shows a single-turn test as one exchange, without turn numbers or "Conversation ended after 1 turn", and the trace view labels it Single-turn even when the endpoint returned a conversation id.
- **Annotate**: Annotating a metric or a turn pre-selects no verdict. The closed annotation drawer no longer stays in the page, so its title and fields don't repeat where a page mounts it twice.
- **Not Applicable and Reported**: The grid's Evaluation summary counts not-applicable metrics on their own, and reported spans read Reported, no timing.
- **Held-Back Tool Calls**: Architect tool calls held back by the agent now display with a neutral icon and "not sent" text instead of appearing in red as failures, and internal `load_tools` calls are excluded from the chat view.
- **Run Drawer Test Set Name**: The "What to run" field in the run drawer displays the test set name immediately from the caller-supplied state rather than showing "Loading..." while fetching.
- **Comparison Counts and Costs**: Improved and regressed test counts on the comparison page use the test verdict rule (crossing half of runs passing) to match run summary metrics, and USD costs are written with consistent decimal precision.
- **Run Against On A Re-run**: The section waited for an endpoint to be worked out, which a re-run and an experiment run never do because they are handed one. It sat folded on a blank line for as long as the drawer was open. It opens with the endpoint it was given.
- **Which Mode A Run Executed In**: A run, batch or schedule that did not name an execution mode read "Default", or nothing at all, though it had run in one. They name the mode, and say when it was the default rather than a choice.
- **Switching projects**: Picking a project in the sidebar reloads the page even when another tab already made it the active project. Before, the page kept the old project and the switcher stayed open with its spinner.
- **Buttons Named "Account" Show in Quick Start**: In Quick Start mode, a button whose label contains "account", such as the edit button of an Explorer topic named "Account deletion", is no longer hidden, and neither is an avatar button in a toolbar.
- **Run Warnings For Every Metric Source**: The run drawer warned that a metric can't be judged on the chosen endpoint only for custom metrics. It now warns for the test set's metrics and for its tests' requirement metrics too, naming each metric and the fix.
- **Not Applicable in the Result Column**: A test whose every metric was not applicable showed a pass or fail chip in a run's results. It reads Not applicable, in grey, with the reason in its tooltip.
- **Run Status Without Polling**: A running test run's page read the run every 3 seconds until it finished. With live updates on, it reads the run when it starts and when its last test is in, and polls every 30 seconds only as a fallback.
- **Preview After a Target Change**: Changing a target made the preview wait for Reported by to pick the endpoint again. It now keeps reading the endpoint picked last and reads again only if the pick changes.
- **Spans Named By What They Did**: The Spans view's Name column read `ai.tool.invoke` for every tool call. It now shows the tool, agent or model the span names, such as `issue_refund`, with the span name in its tooltip.
- **Target Warnings After a Reload**: A metric page opened directly, or reloaded, dropped the Target card's "No recent span carries ..." warning. The page now loads the metric with its warnings.
- **Run Against On A Re-run**: the section waited for an endpoint to be worked out, which a re-run and an experiment run never do because they are handed one. It sat folded on a blank line for as long as the drawer was open. It opens with the endpoint it was given.
- **Which Mode A Run Executed In**: a run, batch or schedule that did not name an execution mode read "Default", or nothing at all, though it had run in one. They name the mode, and say when it was the default rather than a choice.
- **A Batch With Nothing To Run**: The run drawer held the sets it would leave out but still offered Run, and the server refused the batch. Run is now held while every chosen set would be left out, the way it is held over the 50 runs a batch may start.
- **Tags On Several Test Sets**: "Only tests tagged" offered only the tags every chosen set carried. A set with nothing to run is left out of the batch and named first, so every tag any chosen set carries is offered.
- **One Test Set**: The test sets field read "1 test sets, so 1 test runs".
- **Comparing Batches**: A tag's first batch showed a "Compare with" control whose only entry was "None". It appears once there is an earlier batch of that tag or schedule.
- **The Batch Caption**: The runs list cut "In batch: Sets tagged nightly · 2 of 3" down to "In batch: Set…". The Name column has room for the caption it carries.

### Removed

- **Swagger Import Page**: The unfinished Import Swagger Endpoint page, which imported nothing, is removed, along with the unused endpoint tour that pointed at it.

## [0.23.1] - 2026-11-28

### Fixed

- **Filter Suggestions**: Resolved an issue in filter drawers (test set, test run, test, annotation, and report run picker) where typing text failed to filter tag suggestions.
- **Entity Tag Loading**: Improved tag filter suggestions to display relevant tags for the selected entity type (up to 100) and automatically refresh when drawers are opened.
- **Document Title Loop**: Fixed an infinite re-render loop affecting document titles when opening overlay drawers above list pages.
- **HTML Error Handling**: Gracefully handle proxy and CDN timeout HTML pages by replacing raw HTML content with clear, status-based error messages.

### Changed

- Standardized API error response parsing across file upload, download, and streaming operations.

## [0.23.0] - 2026-11-27

### Added

- **Run Sets With a Tag**: New Test Run can run every test set carrying a tag, each as its own run, and lists the sets the tag covers. Runs of several sets or experiments now start through one server request, which checks every set and the quota before any run starts.
- **Run Tagged Tests**: The run drawer's What to run section has an Only tests tagged field. Pick tags from the set's tests, with how many tests carry each, to run only those tests. Schedules keep the choice, re-runs start with it, and a run's Configuration tab and a schedule's run settings show it.
- **Scheduled Test Runs**: Added a dedicated Schedules tab under Test Runs featuring week calendar and list views, schedule management drawers, notification preferences, and test set schedule filtering.
- **Agent Trace Filtering**: Added support for viewing and filtering OpenTelemetry GenAI traces by agent name.
- **Personal Accessibility Mode**: Introduced a personal accessibility setting that elevates UI color contrast above WCAG 2.1 AA headroom standards and prompts confirmation for destructive actions.
- **Organization Invitation Page**: Added a dedicated landing page for accepting organization invitation links and joining organizations seamlessly.
- **SSO Group Mapping UI**: Added a preview and JSON editor for SSO group-to-role mappings, along with explicit sign-in refusal landing pages.
- **Session Expiry Warning**: Displays a dialog two minutes prior to session expiration offering to extend the current session or sign out.
- **Skipped Evaluation Status for Traces**: Highlights traces skipped due to organization token limits with a clear `Skipped` status badge and explanation on the evaluation view.

### Changed

- **Run Drawer Sections**: The run drawer groups its fields into What to run, Run against, Scoring, When and More options. A folded section shows its settings on one line. Reuse Outputs is now disabled wherever there is no earlier run to reuse; before, it could be picked and the run called the endpoint anyway. Scheduling moved from the save button's menu into the When section, and the footer says how many runs and tests a click starts.
- **Page Loading Experience**: Replaced full-page skeletons with immediate page headers, mirrored tabs/toolbars, and component-level loading placeholders.
- **Read-Only Framework Metrics**: Rendered framework metrics in a read-only state on metric detail pages with linked tab panels.
- **Feature-Gated Embedding Controls**: Automatically hides embedding model selections, creation tabs, and test set cluster views when backend embedding generation is disabled.
- **Typography and Layout Scaling**: Converted font sizes to `rem` units to cleanly honor browser text size preferences and scale layout components dynamically.

### Performance

- **Instant Cached Views**: Retains and displays cached rows, metrics, requirements, and trace lists when revisiting pages while fresh data loads in the background.
- **Parallelized Layout Prefetch**: Parallelized organization fetching and server prefetching alongside route permission checks.
- **On-Demand Tab Loading**: Deferred loading content for test set tabs until the tab is explicitly opened.
- **Slimmer List Requests**: Optimized payload sizes on requirements list views by fetching slim metric references without unused prompt definitions.

### Accessibility

- **Screen Reader Live Regions**: Added screen reader announcements for toast notifications, modal dialogs, real-time test run status updates, and Architect responses.
- **Keyboard Focus & Controls**: Added visible focus rings, keyboard selection for trace trees and data grid rows, and keyboard exit controls for code editors.
- **Responsive High-Zoom Reflow**: Improved high-zoom scaling and narrow-viewport layouts using a collapsible overlay navigation drawer and auto-wrapping action headers.
- **Accessible Charts & Verdict Strips**: Provided tabular data alternatives for rendered charts and distinct bar heights for verdict status indicators in accessible color mode.

### Fixed

- **API Tokens for Members**: Members can open the API page to manage their own tokens; it no longer requires an admin role.
- **Production Detail Error Views**: Rendered proper error pages for production server errors and access-denied conditions on detail pages.
- **CSV Export Safety**: Neutralized spreadsheet formula injection characters across exported CSV files.
- **Form Error Linking**: Connected form validation errors directly to input fields using `aria-invalid` and `aria-describedby` attributes, focusing the first invalid field on submission.

## [0.22.0] - 2026-11-19

### Breaking Changes

- **Same-Origin Authentication & Redirect URIs**: OAuth and SSO redirect callbacks now route through the frontend BFF proxy (`<FRONTEND_URL>/api/backend/auth/callback` and `<FRONTEND_URL>/api/backend/auth/sso/callback`). Identity provider configurations must be updated to use the frontend domain before upgrading.
- **Environment Variable Removal**: Removed `API_BASE_URL` from frontend configuration. WebSockets now default to `/ws` on the frontend host, and all API interactions are handled via the same-origin proxy.

### Added

- **Reports Section**: Added comprehensive Reports management, including setup workflows, draft summary views, requirement-level metrics, frozen snapshot publishing, PDF exports, and a new "Track" navigation section.
- **Inline Custom Favicon Support**: Supported `data:image/*` URIs for `BRAND_FAVICON_URL` to allow inline SVG favicons without hosting files externally.
- **AWS Bedrock Embeddings Support**: Added support for AWS Bedrock Titan Text Embeddings V2 in embedding provider selections.
- **Account Verification Status**: Added UI indicators and banners for the 3-day email verification grace period and locked account states.
- **Public `BACKEND_URL` Warning**: the frontend warns at startup when `BACKEND_URL` uses `https` or is the same address as `FRONTEND_URL`. Both usually mean the public API host, which hides each user's IP from the backend's sign-in rate limits and audit log. The Helm chart now defaults `config.backendUrl` to its backend Service, so self-hosters no longer set it.

### Changed

- **BFF Architecture Expansion**: Standardized sign-in, registration, magic links, password resets, and WebSockets to route entirely through the frontend origin proxy.
- **Brand Color Contrast**: Automatically adjusted custom `BRAND_PRIMARY_COLOR` values to meet WCAG contrast thresholds dynamically across both light and dark themes.
- **Backend Configuration Warning**: Added warnings when `BACKEND_URL` is detected as a public URL rather than an internal service route.
- **BREAKING: Browser Traffic Stays On The Frontend Origin**: sign-in, registration, password reset, email verification, magic links, quick start and Google, GitHub and SSO logins call the backend through the same-origin `/api/backend` proxy, like every other browser request. Nothing in the browser calls the API host any more, which makes identity-aware load balancers in front of the app work and removes browser CORS.
- **BREAKING: Same-Origin WebSocket**: the browser opens `/ws` on the frontend host, which the ingress or reverse proxy must route to the backend. The Helm chart's frontend ingress does this. `WS_URL` (a path or a `ws(s)://` URL) overrides it where nothing routes `/ws`; docker-compose and `./rh dev` set it to `ws://localhost:<BACKEND_PORT>/ws`, so a Compose install that users open from other machines needs `WS_URL=ws://<server>:<BACKEND_PORT>/ws`. Upgrade steps are under the backend's OAuth entry.
- **`API_BASE_URL` Removed**: the frontend no longer reads it. Leftover values are ignored, as is `config.apiBaseUrl` in Helm values, so remove them when convenient. The audit log's API example now uses `$RHESIS_BASE_URL`, the variable the SDK and the docs' examples use for the API address.
- **Client IP From The Nearest Proxy**: the browser IP passed to the backend, which sign-in rate limits and audit events use, is now the right-most `X-Forwarded-For` entry. Earlier entries and `X-Real-IP` can come from the client.
- **SSO Settings Show The Redirect URI**: next to the login URL, each with a copy button.

### Fixed

- **Onboarding API Errors**: Deferred organization-scoped feature and usage requests during onboarding until a valid organization session is available, preventing 403 errors.
- **Double Authentication Trigger**: Fixed React dev mode double-effect issues that caused single-use OAuth authorization codes and quick-start logins to execute twice.
- **Sign-out Redirect Handling**: Resolved an issue where sign-out URL flags were cleared before the session finished loading.
- **403 Errors Before Onboarding**: a new account's onboarding page no longer calls `/features`, `/usage`, `/services/exchange-rates`, `/users/settings` and `/ws/token`, which all answer 403 until the organization exists.
- **Quick Start Signed Back In After Sign-Out**: signing out now stays signed out on the page it lands on; visiting the app again still signs the local admin in. Quick start's local login and the `/auth/signin` code exchange also no longer run twice in development.

### Security

- **Unauthenticated Proxy Removal**: Removed the legacy `/api/[...path]` catch-all route to ensure all backend proxies strictly require authentication context.
- **Dependency Updates**: Upgraded Next.js to 16.4.6 to resolve security advisories.

## [0.21.2] - 2026-11-17

### Added

- **Amazon Bedrock Provider**: Added support for configuring Amazon Bedrock as a model provider in the model setup form, including custom endpoint configuration and API key authentication.
- **Enhanced Insights Grouping & Filtering**: Added a group-by selector (Requirement, Impact, Parent) and impact filtering to the Insights view, featuring impact indicators under requirements and grouped requirement chips.

### Fixed

- Fixed an issue where the Insights summary re-fetch did not carry over active grouping dimensions and impact filters.

## [0.21.1] - 2026-11-13

### Added

- Added **Endpoint** column, quick search, and drawer filter to the Test Runs grid.
- Added server-side sorting support for Test Runs by endpoint name and test set name.
- Added a **Test Runs** tab to the Test Set detail page to view all runs executed against a specific test set.

### Changed

- Streamlined the default view of the Test Runs grid by hiding the Experiment and Version columns (available via the column picker).

### Fixed

- Fixed requirement list prefetching in autocomplete dropdowns.
- Fixed issue where default options were not restored upon clearing the requirement search input.

## [0.21.0] - 2026-11-12

### Added

- **Rich Requirements UI**: Introduced an enhanced requirements management interface supporting impact levels, single-level hierarchy (parents), linked sources, annotation examples, and an in-drawer AI suggestion editor.
- **Metric Card Relation Counters**: Added requirement link indicators and custom metric tuning case counts with hover tooltips directly on metric cards.
- **Invite-Only Registration Notice**: Added an informative state to the registration screen when public registration is disabled on the instance.

### Changed

- **Comprehensive Test Evaluation Summaries**: Updated the Evaluation column in test results to summarize overall test status—showing total failed or missing metric verdicts and primary failure reasons in tooltips.
- **Trace Explorer Improvements**: Set the default view for test result traces to Tree view and cached loaded trace data when switching tabs to prevent reload spinners.
- **Entity Card Layouts**: Restructured entity cards (Requirements, Metrics, Models, Tools, and Projects) with standard slot layouts for context, facts, and relations.
- **Tool Span Visuals**: Updated tool execution spans in trace trees, sequence diagrams, and graph views to use subtler neutral tones instead of warning highlights.

### Fixed

- **Architect Screen Flashing**: Eliminated visual flashes on Architect page loads by streaming layout HTML immediately, rendering suggestion chips optimistically, and maintaining static focus borders.
- **Insights Empty States**: Enhanced empty state displays to explicitly name selected endpoints, provide direct switching options, and link directly to endpoints with results.
- **Trace Explorer Fetching & Retries**: Fixed trace explorer re-fetch behavior when switching tabs and added auto-retry logic for transient trace loading failures.
- **Safari Display Bug**: Prevented duplicate zoom calculations in Safari.
- **Organization Settings**: Hidden member removal actions for Organization Owners in team settings.
- **Span Event Keys**: Resolved duplicate React key warnings when rendering simultaneous span events.
- **Password-Change Authentication Fallback**: Added graceful fallback handling when session token exchange fails during password changes.

### Security

- **Post-Login Redirect Validation**: Enforced strict same-origin path validation on post-login redirect targets to prevent open redirects.
- **Content Security Policy**: Added baseline Content Security Policy (CSP) rules across the application.

## [0.20.1] - 2026-11-03

### Added

- Progress indicator and cancellation option for long-running endpoint tests (#3107).
- Support for editable test values within the Mapping tab (#3109).
- Ability to edit response mappings directly as raw JSON (#3109).

### Fixed

- Unblocked mapping workflow for slow API endpoints by passing proper timeouts and proxy budgets (#3109).
- Endpoint timeout validation and state cleanup when test calls encounter errors (#3107).
- UI formatting for endpoint JSON input fields (#3107).

### Security

- Updated npm dependencies to address security advisories (#3106).

## [0.20.0] - 2026-10-27

### Added

- **Architect Charts & Export**: Embedded interactive charts (bar, line, heat tables, radar) directly in Architect chat responses, featuring CSV/SVG/PNG data export, focused topic highlighting, and raw data modal views.
- **Enhanced Trace Visualizations**: Compact trace drawer layout with timing bars, tree filtering, span sequence views, and a dedicated **Traces** tab within test results.
- **Flexible Endpoint Wizard**: Editable JSON test request payloads during mapping steps and unblocked endpoint creation even if mapping tests fail.
- **Insights Formatting**: Formatting support for trace durations (milliseconds/minutes) and cost/currency dimensions across insight charts and heat tables.
- **Navigation Cues**: Dynamic scroll cues on the main navigation sidebar.

### Changed

- **Insights Integration**: Updated Insights view to align with redesigned registry metrics, grouping items by ID to support duplicate entity names (requirements, topics, categories).
- **Architect Tool Failure Visibility**: Simplified tool call summaries to show actionable error tooltips on hover and hide transient failures that were successfully recovered in subsequent retries.
- **Architect Chat Controls**: Replaced text buttons with streamlined icon actions for switching data views and exporting charts.

### Fixed

- **Architect Visual Layout**: Fixed overlapping axis labels, clipped chart boundaries, and input jumping/flashing on welcome screen hydration.
- **Dark Mode Navigation**: Separated background styling between the navigation bar and the Architect session sidebar in dark mode.
- **Tool Operation Timeouts**: Extended timeout thresholds for longer-running tool operations.
- **Unverified Entity Links**: Rendered Architect links as plain text if they lack verified entity IDs.

### Security

- Updated `next` to patch security vulnerabilities related to SVG image optimization, Server Actions DoS, and typed array caching (GHSA-2464-fhr4-w9xw, GHSA-673q-mjm6-r5xr, GHSA-p3m5-59mp-jv5r).

## [0.19.1] - 2026-10-22

### Added

- Turn navigation for conversation traces, allowing step-by-step browsing ("Turn n of N") and direct navigation to specific turns from replies (#3057).
- Redesigned endpoint creation into a four-step wizard with step navigation, endpoint type selection, documentation links, and raw JSON response previews (#3050).
- Display of captures directly within the endpoints grid (#3050).

### Changed

- Relocated the tags section to the bottom of the metric detail page (#3055).

### Fixed

- Added an empty state view when metric filters yield no results (#3058).
- Prevented stale trace reloads from overwriting drawer content during fast turn navigation (#3057).
- Preserved test step values across wizard steps and resolved dark mode styling issues in the endpoint wizard (#3050).

## [0.19.0] - 2026-10-21

### Added

- **Sidebar Project Switcher:** Added a dedicated active project box to the sidebar with quick options for project switching, project settings, and project creation.
- **Evaluation Tab & Check Cards:** Introduced a dedicated Evaluation tab that groups test results into structured check cards categorized by goals, restrictions, and metrics.
- **Audit Log UI:** Added an Audit Log view complete with an Events tab, event details drawer, capabilities settings, and export functionality.
- **Endpoint OAuth 2.0 Support:** Added support for OAuth 2.0 client credentials in endpoint forms, including configuration options for client authentication methods (Basic Auth header vs. request body).
- **Onboarding Enhancements:** Added optional job role and referral source questions to the onboarding flow and profile settings.
- **Test Runs Improvements:** Added a `Created` date column to the test runs list view.
- **Auto-open New Projects:** Automatically navigate to and highlight newly created projects immediately after creation.

### Changed

- **Sidebar & Onboarding Layout:** Moved the Getting Started checklist from a floating overlay into a compact sidebar footer widget with a popup drawer.
- **Test Result Visuals:** Redesigned turn headers, findings cards, and result headers in multi-turn test views for better readability.
- **Dark Mode Toggle:** Moved the Dark Mode switch into the sidebar footer card.
- **Runtime Deployment Config:** Refactored frontend environment variables to read deployment configurations at runtime rather than inlining them at build time.

### Fixed

- **Metrics Filters Navigation:** Preserved metrics page filters in the URL when using browser back/forward navigation.
- **Trace Navigation:** Ensured multi-turn conversation runs open each turn's specific trace and project root span instead of always linking to the first turn's trace.
- **Numbered Evaluation Steps:** Rendered plain numbered evaluation step lists as separate items instead of condensing them into a single step.
- **List Grid Sorting:** Prevented MUI DataGrid lists (e.g., Test Runs) from resetting or flipping sort order during initial load and column resizes.
- **Unscored Runs Display:** Clarified test runs that ended early due to target errors by displaying them as "not scored" rather than showing partial verdicts.
- **Assign Test Set Drawer:** Fixed server-side pagination, dark mode container background styling, and dangling network requests when closing the drawer.
- **Onboarding Hydration Mismatch:** Resolved React SSR hydration errors caused by reading client-side local storage during initial layout render.
- **Client IP Forwarding:** Fixed Server Components and NextAuth JWT refresh calls to properly forward the browser IP address to backend services.
- **Audit Log Context Crash:** Resolved a module resolution issue that caused duplicate React Query contexts and crashed the Audit Log tab.
- **Endpoint Project Scoping:** Fixed endpoint creation and updates to explicitly use the active project ID from the view rather than relying solely on active cookies.
- **User Selector Pickers:** Ensured user selection inputs load the complete list of available organization members.

## [0.18.0] - 2026-10-08

### Added

- **Spans View on Traces Page**: Introduced a new "Spans" view alongside the existing Traces view, featuring dedicated filters, facets, and URL state synchronization.
- **Jev Model Provider**: Added support for Jev as an evaluation-only decision model provider, complete with custom iconography and targeted visibility in metric editors.
- **Test Creation from Traces**: Enabled creating tests directly from trace conversations using a shared drawer interface.
- **Connect-a-Model Onboarding**: Added a "Connect a Model" setup step that guides users to configure a model when none are usable.
- **Span Details & Visuals**: Added a detailed breakdown of span types in the Traces tile info tooltip, and updated the span tree to use type-specific icons and colors.
- **Trace Drawer Deep-Linking**: Added the ability to open the trace drawer directly focused on a specific span.
- **Project ID Copying**: Added a copyable Project ID field to the project metadata card.
- **Linked Test Counts**: Displayed linked test counts directly on requirement cards.
- **Metric-Free Trace Annotations**: Enabled annotating traces without requiring metrics.

### Changed

- **Onboarding Checklist**: Improved onboarding progress tracking by syncing with real server-side data and stopping background refetches once complete.
- **Multi-Turn Evaluations**: Refactored multi-turn conversation displays to promote conversation-level findings to a top-level banner and add "Evaluated" chips to individual turns.
- **Token & Cost Tooltips**: Simplified cost cards to show total tokens, moving input/output token splits into an interactive tooltip. Customized cost tooltips across different screens.
- **Metric Selection**: Removed the "Trace" metric scope, allowing any metric to be selected as a project-level trace metric.
- **UI Layout Adjustments**: Moved the turn filter into a dedicated drawer.
- **Quick Start Mode**: Updated the sidebar plan row to display a "Quick Start" badge and rocket icon instead of the plan name during quick start.
- **Audit Log Provenance**: Configured the Next.js server to forward browser client headers (IP and channel) to the backend for improved request provenance.

### Fixed

- **Banner Stacking**: Prevented multiple notification banners (Quota, Verification, SetPassword) from stacking concurrently on signup.
- **Grid Sorting**: Fixed sorting behavior on default columns in list grids, allowing order flipping and resetting the page before refetching.
- **Getting Started Widget**: Fixed z-index issues to ensure the "Getting Started" widget remains below active drawers, and improved its collapse/expand persistence.
- **Turn Annotation Status**: Fixed issues where annotated turns were incorrectly displayed as unannotated, and ensured turns cited by failed criteria are correctly marked.
- **Trial Drawer Picker**: Updated the picker to display endpoints as "Project › endpoint" to accommodate streamlined endpoint names.
- **Test Result Navigation**: Fixed opening annotated test results directly from the Annotations tab.

## [0.17.1] - 2026-09-28

### Added

- Added an "Inconclusive" status filter to the run summary grid, which appears when inconclusive results are present.
- Added a "(Built-in)" label and explanatory tooltip to the Goal Achievement row in the run grid.
- Added UI warnings and gated the "Run" button to prevent starting test runs that exceed the remaining execution quota.

### Changed

- Renamed the requirement header "Total" column to "Tests" and added a tooltip explaining the pass criteria.
- Updated plan badges to display a silver crown for the Team plan, visually distinguishing it from the gold Enterprise crown.
- Updated quota and usage terminology across the UI from "test usage" to "test executions".
- Removed the confusing "blocks" subtitle from the verdicts card to simplify the layout.

### Fixed

- Fixed requirement header test counts to only count tests applicable to that specific requirement rather than the entire run.
- Fixed the run summary grid to display all tests, including showing a "No metrics configured" row for requirements without metrics.
- Fixed the "Failed" filter in the run summary to correctly match only "Fail" and "Error" statuses, excluding "Inconclusive" results.
- Fixed an issue where rerunning a test carried forward the original run's model override instead of falling back to current default settings.
- Restored the "thinking" indicator when switching to an in-progress Architect session, preventing the UI from appearing stuck.

## [0.17.0] - 2026-09-22

### Added

- **Multi-Currency Support:** Display costs in USD, EUR, GBP, or CHF. Added currency pickers for Organization defaults and Personal overrides, with converted costs and exchange rate age shown on hover.
- **Detailed Usage Columns:** Added detailed usage metrics (Tokens, Input/Output tokens, Cost, Input/Output cost, and Model) to both the Test Runs and Traces grids, complete with server-side sorting.
- **System Version Tracking:** Display application/system version information in test run configurations, endpoint mappings, and trace details.
- **Organization Branding Settings:** Added a Branding tab to Organization Settings to customize primary/secondary colors, product name, favicon, and brand fonts with a live preview editor.
- **User Notification Preferences:** Added a Notifications tab in User Settings to toggle email alerts for job completions and task assignments.
- **LLM Provider Filtering:** Added an LLM Provider checklist filter to the traces filter drawer.
- **Trello MCP Integration:** Added Trello as a supported tool provider.
- **Bulk Delete for Experiments:** Enabled checkbox selection and bulk deletion in the experiments grid.
- **Tags Column:** Added a tags column to the test run results table.
- **Live Usage Polling:** The test run usage card now polls and updates live as a run executes, stopping automatically when figures settle.
- **Organization Branding Settings**: Added a Branding tab to Organization Settings with primary/secondary colour (hex field plus a colour swatch), product name, favicon upload, and brand-font upload for the 300/400/700 weights.
- **Branding Asset Proxies**: Added `/brand-assets/[asset]` for the organization favicon, and taught `/brand-fonts/[...path]` to serve organization-uploaded fonts before falling back to `BRAND_FONT_BASE_URL`.
- **Google Fonts In Organization Branding**: The Branding tab offers a Google Fonts family (with an autocomplete over the live catalogue) alongside uploading font files, matching what `BRAND_FONT_FAMILY` already allowed at the deployment level.
- **Deployment Defaults Shown In Branding Settings**: An organization that has set no branding now sees what it inherits from the deployment's `BRAND_*` variables — colour swatches filled, product name and font family as placeholders, and the inherited favicon previewed — instead of empty fields and a "None" icon. The root layout passes the deployment branding (not the resolved branding) through `window.__ENV__`, since `BRAND_*` carries no `NEXT_PUBLIC_` prefix and cannot be read from a client bundle.
- **Branding Upload Guidance**: The Branding tab states the accepted formats and sizes for each asset, shows an uploaded favicon's dimensions, and warns when one is not square or is too small to stay sharp.

### Changed

- **Unified Annotations System:** Fully migrated the legacy "Reviews" framework to a robust, unified Annotations system. Features a shared `AnnotationsPanel`, unified `AnnotationDrawer`, tab badging, and advanced filtering (by test set, endpoint, metric, annotator, requirement, and date range).
- **Reworked Cost and Usage Cards:** Renamed "Usage" to "Cost" across the application. Cards now lead with cost, show "No cost data" with documentation links when unpriced (instead of a misleading $0.00), and hide when no traces exist.
- **Enhanced Run Comparison:** Compare cost, tokens, and models between two runs with colored delta indicators showing cost and token improvements.
- **Reworked Trace Summary Tiles:** Tiles now display richer information, including failed span counts, input/output token splits, and active models.
- **Tool Connection Drawer:** Redesigned the provider picker as a clean grid of tiles and dynamically render connection fields directly from provider manifests.
- **Project Detail Layout:** Split the "Advanced Configuration" tab into dedicated "Experiments" and "Traces" tabs.
- **Branding Resolution**: Branding now resolves per field as organization setting > `BRAND_*` env var > Rhesis default, so clearing a field in the settings form reveals the deployment default rather than resetting everything. The root layout resolves the organization once per request and shares it with `generateMetadata`.

### Fixed

- **Notification Toggles:** Prevented page reloads when toggling email notification preferences.
- **Layout Shifts:** Aligned spacing, field heights, and eliminated layout shifts on the project detail page.
- **Run Configuration Snapshots:** Ensured the test run Configuration tab displays the exact snapshot of the configuration used during the run, rather than live mutable data.
- **Playground Parameter Persistence:** Persisted playground test parameters in `localStorage` per endpoint to prevent loss on reload.
- **Security Updates:** Resolved multiple security vulnerabilities by upgrading npm dependencies.
- **UI Polish:** Fixed various UI bugs, including empty alert rendering, truncated headers, and incorrect rounding in run comparison deltas.
- **Font Env Vars Not Plumbed**: `BRAND_FONT_FAMILY` and `BRAND_FONT_BASE_URL` were documented but missing from the Helm ConfigMap, chart values and `docker-compose.yml`, so a deployment could not actually set them.

### Removed

- **Ragas Integration:** Removed Ragas integration from the frontend (use DeepEval or Rhesis instead).
- Removed the Ragas backend from metric icon handling now that the backend no longer serves it.

## [0.16.0] - 2026-09-16

### Added

- **Trace Cost & Token Metrics**:
  - Added token and cost status chips to the trace drawer header.
  - Introduced a "Usage" block in Span Details that displays rolled-up token and cost metrics for the selected span and its entire subtree.
  - Added "Tokens" and "Cost" columns to the traces list with support for server-side sorting.
  - Added project-level rollup tiles for total tokens and costs, positioned cleanly above the traces grid.
- **Test Run Enhancements**:
  - Added a dedicated "Reviews" tab to the test run details page, listing all reviews (author, timestamp, verdict, and comments) with support for deep-linking and interactive drawer editing.
  - Added a run-scoped "Usage" card to the test run summary, displaying total tokens and cost metrics for the run.
  - Restored run-scoped rollup metric tiles on the test run traces tab.
- **Test Parameters Support**:
  - Added a collapsible JSON editor (`TestParametersBlock`) to the playground chat and test configurations to support passing custom `test_parameters` for endpoint mappings.
- **Endpoint Timeout Configuration**:
  - Added a configurable `timeout_seconds` field to the endpoint creation wizard and edit flows, located on the Overview tab.

### Changed

- **Test Execution Pipeline**:
  - Refactored the run test drawer to route both single-turn and multi-turn executions through the backend test execution pipeline, ensuring consistent template rendering, parameter resolution, and mapping.
  - Removed the redundant project selector from the run test drawer, defaulting instead to the active session project.
- **UI & Styling Consistency**:
  - Standardized the test parameters block styling using shared button components (`SectionSaveCancelActions` and `SectionEditButton`).
- **Proxy Configuration**:
  - Added `/invoke` and `/execute` to the BFF proxy long-running suffixes to prevent 504 timeouts during long-running endpoint invocations.

### Fixed

- **Mapping Validation**:
  - Added client-side JSON validation for request and response mappings before saving endpoints, displaying specific parse errors while safely allowing Jinja block (`{% %}`) and expression (`{{ }}`) syntax.
- **Bug Fixes**:
  - Fixed alignment and indexing of test buttons in the Playground Chat after introducing the test parameters toggle.
  - Cleared stale parsed test parameters state upon encountering JSON parse errors.

## [0.15.2] - 2026-09-10

### Changed

- Updated platform and SDK dependencies to version 0.15.2.

### Fixed

- Resolved code formatting inconsistencies across 32 frontend files using Prettier.

### Added

- Added a Test Parameters section to the test detail view with a JSON editor (Monaco) for viewing and editing freeform per-test parameters.

## [0.15.1] - 2026-09-04

### Added

- Introduced a dismissible `SetPasswordBanner` and in-app notifications for invited users who sign in without a password, prompting them to set one in their security settings.
- Implemented server-side prefetching for several key views (Settings page, Manual Writer test dimensions, New Metric form models, Playground picker endpoints, and Test Generation models/sources) to improve initial page load performance.
- Added a centralized `CODE_FONT_SIZE` theme token to ensure consistent monospace font sizing across code editors, log viewers, and token displays.

### Changed

- Converted client-side redirect pages to Next.js Server Components for faster routing.
- Updated multi-turn test generation requests to use canonical plural configuration field names (`requirements`, `categories`, `topics`).
- Refactored metric score inputs to handle partial text states (e.g., negative signs, decimals) during editing, applying strict numeric validation only on submission.

### Fixed

- Fixed the Mapping tab for SDK endpoints to display a read-only view of request/response mappings instead of rendering a blank panel.
- Resolved a double-border styling issue on the SDK connection panel's Function Parameters table and restored its title above the empty state.
- Fixed the settings page to gracefully fall back and display the user's email if server-side prefetching fails.
- Fixed the settings page to automatically refresh and reflect changes after a successful password update.
- Improved validation feedback on metric score fields to clearly distinguish between "is required" and "must be a number" errors.
- Fixed a bug where repeated metric type parameters would overwrite instead of retaining the first value.
- Pinned the `@mui/material` dependency to prevent post-install patch failures and build crashes in the RSC server graph.

## [0.15.0] - 2026-09-01

### Added

- **Navigation Feedback & Skeletons**: Added a navigation progress bar and delayed (500ms) route-level loading skeletons to provide immediate visual feedback without flashing on fast loads.
- **Custom Loading Skeletons**: Introduced page-specific skeletons matching real layouts, including Card Directories (metrics, requirements, models, tools, projects), Insights Dashboard, Section Pages, and a Playground header spinner.
- **Sidebar Plan Indicator**: Added a dedicated Plan card in the sidebar footer displaying the organization's current tier, an active/inactive status badge, a custom Crown icon, and an upgrade link (gated on organization update permissions).
- **Detailed Endpoint Failure Views**: Unscorable or failed test runs now display a detailed banner on the Overview tab showing the HTTP status code, failure reason, and the target's raw response body.

### Changed

- **Performance Optimizations**:
  - Parallelized sub-resource SSR prefetches on detail pages (experiments, requirements, tasks, test runs, etc.) to eliminate sequential round-trips before first paint.
  - Optimized Test Run detail pages by lazy-loading conversation transcripts in the drawer and prefetching only active tab data.
  - Seeded the verdict matrix from SSR to allow the Summary tab to render immediately.
- **Centralized Session Guards**: Replaced scattered inline authentication checks and bespoke error alerts across SSR pages with a unified `requireSession()` helper routing through the shared `error.tsx` boundary.
- **Metric Tuning UI**: Locked the toolbar height to prevent the grid from shifting when runs start/finish, and updated review marks to render hollow when open and filled/stroked when decided.
- **Dark Mode Inputs**: Enhanced visual distinction for outlined input fields in dark mode by applying a subtle background fill.

### Fixed

- **Stale Closure in Reviews**: Fixed a bug in `TestsTableView` where confirming a review after a network delay could apply the action to a newly navigated test instead of the selected one.
- **Lapsed License UX**: Fixed a bug where organizations with lapsed paid licenses were locked out of upgrade prompts and billing links because the UI still treated them as active "enterprise" users.
- **Grid Flicker & Layout Shifts**: Resolved flex-column flickering on mount and premature "no-project" flashes by gating column measurements on the grid's ready state.
- **Misleading Metric Scores**: Stopped failed or unscored tests from reporting "0.0%" or "0 of 0 metrics passed," which falsely implied a calculated score of zero.
- **Conversation History Visibility**: Fixed an issue where multi-turn conversation tabs claimed "No conversation history available" if a target response was empty.
- **Dependency Stability**: Cleaned up React hook dependencies and stabilized inline arrays/fallbacks to prevent redundant component re-renders.

## [0.14.0] - 2026-08-27

### Added

- **Live Verdict Grid for Test Runs**: Rebuilt the Test Run Summary tab with a canvas-rendered live verdict grid driven by real-time WebSocket updates. Includes a three-mode density control (Numbers, Numbers + Shape, Detail) with keyboard navigation, per-test roll-up strips, and width-aware cell binning.
- **Redesigned KPI Cards**: Updated the Test Run KPI row with redesigned cards featuring a failures drill-down, elapsed run time, sparklines, and a persistent progress bar for completed runs.
- **Metric Tuning Tab**: Added a new "Tuning" tab for custom metrics to manage labelled test cases, run evaluations, and review results. Reviewers can accept or reject verdicts with comments.
- **AI-Powered Metric Improvement**: Introduced an "Improve" feature that uses LLMs to rewrite metric evaluation prompts based on reviewer rejections, complete with a side-by-side editable diff dialog before applying changes.
- **User Settings Page**: Created a new `/settings` page allowing users to edit their profile (name, picture) and manage/change their password via a secure drawer.
- **Quota & Usage UI**: Added comprehensive quota awareness features, including inline gates (`QuotaNotice`) for metered actions, a `QuotaBanner` for limit warnings, a detailed "Org usage" block with progress bars in the organization menu, and a dedicated Notifications Drawer for quota threshold alerts.
- **Custom Font Branding**: Introduced support for custom typography via `BRAND_FONT_FAMILY` and `BRAND_FONT_BASE_URL` environment variables, allowing self-hosted deployments to proxy and apply custom brand fonts.
- **Standardized Bulk Actions**: Rolled out unified bulk-select delete functionality across Test Sets, Test Runs, Endpoints, Sources, Tokens, and Tasks grids.
- **Evaluation Contracts UI**: Added support for multi-turn test evaluation contracts, displaying a per-behaviour breakdown (verdicts and evidence) and a read-only interpretation panel on the test detail page.
- **Health Endpoint**: Added a static `/api/health` route to handle liveness and readiness probes efficiently without triggering full page renders.

### Changed

- **Performance Optimization (SSR Prefetching)**: Migrated list and detail pages (including Tools, Models, Projects, Tokens, Architect, Explorer, Traces, Jobs, Tasks, and Metrics) to Server-Side Rendering (SSR) prefetching, significantly reducing initial page load times and eliminating skeleton layout flashes.
- **Unified Grid Architecture**: Consolidated all directory list grids under a single, highly performant `EntityGrid` component and a shared `useList` hook.
- **Active Project Deletion Guard**: Protected the currently active project from accidental deletion by disabling and dimming the trash icon in the projects list with an explanatory tooltip.
- **Metric Tuning UI Polish**: Replaced thumbs up/down review controls with clearer tick/cross icons, moved the toolbar directly above the grid, and renamed the section to "Improve this metric".
- **Tab Renaming**: Renamed the "Test Cases" tab to "Tests" across the application for consistency.

### Fixed

- **Dark Mode Visibility**: Improved the legibility of N/A and pending verdict cells, legend dots, and disabled rerun fields when using dark mode.
- **Live Status Polling**: Fixed a bug where the Test Run status pill remained frozen on "In Progress" after completion; it now polls dynamically until a terminal state is reached.
- **Project Deletion Flow**: Fixed the post-delete flow for projects to ensure the UI unmounts correctly, updates the active project context, and redirects to the project list without leaving empty shells.
- **Project Card Layout**: Aligned the project metadata card's edit and display layouts to prevent layout shifting, and ensured the card remains in edit mode if a save error occurs.
- **API Base URL Validation**: Removed the unsafe fallback to `localhost` when `API_BASE_URL` is unconfigured, throwing an immediate error to prevent misrouted authentication flows in production.
- **Brand Font Integration**: Ensured custom brand fonts are correctly applied to the sign-in and authentication pages.
- **OWASP Generation**: Gated the OWASP generate button to prevent submission on invalid input.
- **List Scrolling**: Fixed scrolling behavior on the load test set list.

## [0.13.0] - 2026-08-20

### Added

- **White-Labeling & Custom Branding**: Added support for configuring primary/secondary brand colors, custom favicon URLs, and product names at request time. Branding is dynamically applied across the application, including sign-in, sign-out, and onboarding screens.
- **OWASP Top 10 Test Generation**: Integrated OWASP Top 10 test set generation into the UI, featuring support for multi-turn test generation, OWASP category descriptions, and metric filtering.
- **In-App Notifications**: Introduced a real-time notification system. Users now see sidebar badges and highlighted grid rows for completed background jobs, including test-set generation, Garak imports/syncs, test-run executions, task assignments, and completed Architect plans.
- **Usage Quota Banners & Enforcement**: Added a global `QuotaBanner` that displays when resource utilization reaches 80%. The execution action in the run drawer now dynamically gates runs based on the organization's quota ceiling (limit plus overage tolerance) and gracefully handles 402 (Payment Required) responses.
- **Endpoint Connection Guidance**: The Architect welcome screen now guides users to connect an endpoint if none are configured for the active project, displaying helpful documentation cards and hiding prompt suggestion chips.
- **Platform API Key Drawer**: Moved the Rhesis platform API key configuration from an inline card to a dedicated drawer on the Models page, accessible via a new floating action button (FAB). Added support for overriding environment-sourced keys with organization-specific keys.
- **Dynamic Garak Model Selector**: Added a model selector for Garak generation, visible when dynamic probes are selected.

### Changed

- **"Behavior" to "Requirement" Rename**: Renamed the "Behavior" entity to "Requirement" across the entire user interface, including routes, components, hooks, and asset templates. Added automatic redirects from `/behaviors` to `/requirements`.
- **Unified Security Test Drawer**: Merged Garak imports and OWASP generation into a unified `SecurityTestDrawer` featuring a segmented source selector, detailed tool descriptions, and external documentation links.
- **Architect Empty State**: Simplified the Architect getting-started screen by centering the main input and styling help articles as cards at the bottom of the viewport.
- **Metric Filtering & Sorting**: Metrics in the grid are now sorted alphabetically by name. Filter pills and drawer options are now derived from complete reference data rather than paginated results, preventing missing options.
- **Granular Metric Outcome Filtering**: Replaced simple metric checkboxes in the test-run filter drawer with segmented controls, allowing users to filter test-run details by specific metric outcomes (All, Evaluated, Passed, Failed).

### Fixed

- **Immediate Grid Updates**: Fixed an issue where saving changes to an endpoint (such as toggling active status) did not immediately refresh the endpoints grid.
- **OWASP List Invalidation**: Fixed a bug where completed OWASP test sets would not appear in the test sets list until the page was manually reloaded.
- **Single-Turn Conversation Status**: Fixed a bug where single-turn conversation tabs incorrectly displayed a red "Failed" chip even when all metrics had passed.
- **Notification Accumulation**: Fixed notification badges and row highlights failing to accumulate or clearing prematurely while navigating.
- **Pre-flight Checks**: Pre-flight checks are now enabled by default, and the toggle correctly resets when the execution drawer is opened.
- **Test Run Error Tooltips**: Added informative hover tooltips to "Error" pills in test runs to explain the underlying cause of the failure (e.g., missing metrics or execution errors).
- **RBAC Role UI Gate**: Hidden role-assignment dropdowns in the invite and member drawers when the RBAC feature is not licensed for the organization.
- **Stale List Caching**: Set the stale time for entity lists (test sets, test runs, and tasks) to zero to ensure they refetch on mount, preventing empty-state flashes or missing rows after redirects.

### Removed

- Cleaned up the codebase by removing 38 unused component, hook, and action files, along with 19 unused dependencies.

## [0.12.0] - 2026-08-06

### Added

- **Usage Dashboard:** Introduced a dedicated, top-level Usage page (`/organizations/usage`) to track resource consumption.
  - **Resources Tab:** Displays a real-time snapshot of metered resources (e.g., test runs, tracing spans, model tokens) against plan limits for the current billing period.
  - **Timeline Tab:** Visualizes historical usage trends over 3, 6, or 12 months using interactive line charts powered by `@mui/x-charts`.
  - **Access Control:** Gated the Usage page behind a new `usage:read` capability, restricting access to Organization Admins and Owners.
- **Summarize FAB:** Added a "Summarize" Floating Action Button (FAB) on the test run detail page to quickly initiate a pre-seeded summary session in Architect.
- **Explorer Session Creator:** Added a "Creator" column featuring user avatars to the Explorer sessions grid.
- **Viewport Scaling:** Implemented a responsive viewport scaling ladder (using CSS zoom) for laptop-width screens (1024px to 1400px) and compacted sidebar spacing on shorter viewports to prevent layout cutoff.

### Changed

- **Login & Auth Pages:** Redesigned the authentication and login screens to align with the design system, including self-hosted Geist fonts and automatic browser color scheme detection.
- **Server-Driven Pagination:** Migrated the Metrics and Behaviors directories to server-driven pagination and initial-load prefetching, replacing full-page loading spinners with smoother inline progress indicators.
- **Playground Auto-Selection:** The Playground now automatically pre-selects the active endpoint if the organization has exactly one endpoint configured.
- **Performance Optimizations:** Seeded core bootstrap data (projects, settings, quick-start) directly into server-rendered props to eliminate duplicate client-side API fetches on page load.
- **Insights Integration:** Refactored the Insights page and Test Run Stats tab to query directly from the flattened `/insights/query` and batch endpoints, improving load times.

### Fixed

- **Explorer Session Deletion:** Aligned Explorer session deletion with other entity grids, adding single-row actions, bulk delete capabilities, and cascading deletion of associated tests.
- **Explorer Stability:** Resolved 504 gateway timeouts on slow LLM calls during Explorer suggestion pipelines and fixed a UI hang when streams stalled.
- **Onboarding Timeout:** Increased the BFF proxy timeout for initial data loading to prevent 504 errors during new organization signup.
- **Project Creation Gating:** Hidden "Create Project" actions and forms from users lacking the `project:create` capability, replacing them with appropriate administrator contact prompts.
- **Test Result Drawer UX:** Fixed several UI bugs in the test result drawer, including clipped mention suggestions, shifting input borders, and unexpected tab switching during conversation reviews.
- **Endpoint Project Field:** Made the project field read-only in the endpoint edit card to reflect that endpoints cannot be moved between projects.
- **Provider Picker:** Updated the provider picker to display "Azure AI Foundry" instead of the outdated "Azure AI Studio" name.
- **Security & Dependency Bumps:** Addressed multiple security vulnerabilities by upgrading `next`, `next-auth`, and transitive npm dependencies. Fixed Turbopack module-evaluation crashes by optimizing MUI imports.

### Removed

- Removed unused `BaseLineChart` and `BaseChartsGrid` components (recharts dependency).
- Cleaned up unused types, schemas, and dead fields across frontend components.

## [0.11.0] - 2026-07-23

### Added

- **Annotations Review Hub**: Introduced a new human review interface in the "Improve" section, featuring list views, search, filtering, resolution actions, and deep-linking to test results and traces.
- **JSON-Aware Rendering**: Added structured JSON rendering (`JsonPreview`) with Markdown fallbacks in the test result drawer (overview and conversation tabs) and the Playground.
- Insights summarization via the Architect (Telemachus) agent.
- App version is now shown in the support drawer.
- Time range and test run filters on the Insights page.
- Linked Tests on behaviors, and a fixed behavior filter list.

### Changed

- Removed the deprecated `@mui/lab` dependency.
- Decluttered Tests, Test Sets, and Define/Generate docs.

### Fixed

- Fixed grid loading/empty-state flicker.
- Allowed owners and admins to re-run test runs.
- Preserved evaluation step fields when adding a new step.
- Fixed drawer icons forced to body color.
- Fixed AND logic for multiple Tests drawer filters.
- Fixed search on the filtered Tests list.
- Fixed backend and E2E test failures introduced in v0.10.0.

## [0.10.0] - 2026-07-09

### Added

- **Role-Based Access Control (RBAC) UI (Enterprise Edition):**
  - Introduced a new **Roles** tab in Organization Settings to view built-in roles and manage custom roles.
  - Added a **Role Editor Drawer** featuring a graded permission model across four resource areas and four capability levels (None, View, Edit, Manage).
  - Added \*\*

## [0.9.1] - 2026-06-25

Changed / Redesigned\*_:
_ Redesigned Insights page as a behavior-centric pass rate view with behavior columns, scoped metrics/topics, and drill-down capabilities.
_ Redesigned `/tools` page to use a provider card grid and aligned the connection drawer with Figma designs.
_ Unified date and time formatting across the platform to use browser timezone with `

## [0.9.0] - 2026-06-11

### Added

- **Endpoint Creation Wizard:** Introduced a new interactive wizard for creating endpoints, including a test-and-map user interface.
- **Behavior Tags:** Added support for tagging behaviors, enabling better organization and grouping.
- **Project-Level Isolation:** Implemented project-level isolation, ambient scope, and security hardening for the project switcher.
- **Support Drawer:** A new support drawer has been added to the sidebar for easy access to help and resources.
- **Multi-step Model Provider Flow:** Converted model provider selection and connection flows into a multi-step drawer for an improved user experience.

### Changed

- **UI Redesign (major):** Comprehensive redesign aligned with the Figma design system, touching every major page — Experiments, Test Runs, Explorer, Playground, Project, Task, Tokens, and Organization settings — plus the run/invite/support drawers and entity grids on metric & behavior detail pages.
- Project switcher now persists the default project selection across sessions.
- Organization menu reorganized for improved navigation.
- Metrics and Models navigation items are now visible to all users.
- Test creation flow refactored and manual writer UI aligned with the new design.

### Fixed

- **Traces Page Issues:** Resolved incorrect empty state, race condition during project-scoped data fetches, incorrect project scope in TraceDrawer API calls, and hidden traces grid.
- **Endpoints Grid Hotfix:** Addressed a hotfix issue related to the endpoints grid.
- **Search Contrast:** Improved contrast for search elements for better readability.
- **Project Switcher Hotfix:** Applied a hotfix for the project switcher.
- **Sticky Action Bar:** Fixed the sticky behavior of the Action Bar.
- **Onboarding Project Fetch:** Prevented unnecessary project fetches during the onboarding process.
- **Sidebar Display:** Corrected sidebar alignment for project names and removed email from user information.
- **Backend URL Resolution:** Ensured `BACKEND_URL` is correctly resolved at runtime for `/api/auth-config`.
- **Knowledge Drawer:** Prevented the MCP tool selection from inadvertently closing the drawer.
- **Endpoint Mapping Tab:** Reverted a change that passed an auth token in the mapping tab test request, addressing a potential regression.

## [0.8.0] - 2026-05-21

### Added

- **Parameter Management and Experiments:** Introduced project-scoped parameter schemas, versioned experiments, and label routing (now Environments). Includes a project-level parameter schema editor, experiment detail page with typed forms, version history diffs, and latest-results aggregations.
- **Experiment Selection for Test Runs:** Added an experiment selector to execution drawers, allowing users to pin parameter values when running tests.
- **Server-Side Experiment Management:** Implemented server-side filters, search, and inline editing for experiments.
- **Experiment Chip in Test Run Comparison View:** Added a link to the experiment page in the Baseline Run and Current Run cards of the comparison view.
- **Multi-Version Experiment Selection:** Enabled selecting multiple versions from the same experiment in the picker dialog for test runs.
- **Parameters Tab on Experiment Detail:** Added a Parameters tab to the experiment detail page, reusing the ProjectParameters component.
- **Interactive RHESIS_API_KEY Setup:** Added interactive detection and prompting for RHESIS_API_KEY on `rh start` if missing or a placeholder.
- **File Handling Support:** Added support for image source type and extraction, allowing the system to handle image and document files as test inputs.
- **Test Explorer User Guide:** Added documentation for the Test Explorer feature, including an overview, workflow, and scenarios.
- **Architect Task Progress Events:** Added WebSocket events for live updates from background workers to the Architect chat session.
- **Architect Task Progress UI:** Added a task progress trail to the Architect chat UI, providing live updates on background tasks.
- **Adversarial Test Generation Notebook:** Added a Polyphemus adversarial test generation notebook example.

### Changed

- **Terminology Update:** Renamed "Labels" to "Environments" for parameter routing.
- **Parameter Injection:** Unified parameter injection via `{{ params.* }}` in request mappings, replacing the legacy `@endpoint(parameters=...)` approach.
- **Project UI Patterns:** Standardized project and experiment UI patterns.
- **Execution Drawers:** Unified multiple execution drawers into a single RunDrawer component.
- **Experiment Version IDs:** Replaced content-hash version identifiers with sequential numbering (v1, v2, v3).
- **Test Clusters Panel:** Improved the Test Clusters panel hover UX and unified tests list and clusters in a tabbed panel.
- **Architect Agent Plan Tracking:** Enhanced Architect agent plan tracking with progress summaries and improved mapping logic.
- **Architect Agent Entity Resolution:** Implemented a typo-tolerant entity resolution ladder for the Architect agent.
- **SSO Feature Gating:** Moved SSO into EE and added community boundary guard.
- **API Base URL Resolution:** Resolved the frontend API base URL at runtime instead of build time.
- **Default Embedding Model:** Set `rhesis/rhesis-embedding` as the default embedding model.
- **Quick Start Mode:** Resolved QUICK_START at runtime instead of build time.
- **Architect Task Progress Trail:** Unified exploration progress trail into streaming bubble.
- **Architect Needs Confirmation:** Derived architect needs_confirmation from per-turn block state.

### Fixed

- **Security Vulnerabilities:** Fixed security vulnerabilities across all projects by bumping dependencies.
- **MUI Component Warnings:** Resolved MUI component warnings and select value issues.
- **Turbopack CPU Bug:** Used webpack for the dev server to avoid a turbopack CPU bug.
- **Embedding Graph Poll Cancellation:** Restored embedding graph poll cancellation.
- **Vertex AI Credentials:** Passed Vertex AI credentials in-memory instead of using temporary files.
- **CNPG Service Account Name:** Fixed the CNPG service account name in Kubernetes deployments.
- **OOM Issues:** Fixed OOM issues in the backend and permission issues in the frontend.
- **DNS Resolution:** Resolved DNS issues inside the Kubernetes cluster.
- **OIDC Metadata Resolution:** Resolved OIDC metadata outside the JWKS cache lock.
- **Token Exchange Flow:** Wired end-to-end token-exchange flow.
- **Rate Limiting:** Added post-parse limiter for body-keyed throttles.
- **JTI Replay Protection:** Namespaced single-use JTI by issuer.
- **Security Hardening:** Applied security review hardening for API clients.
- **Refresh Token Security:** Required active user and uniform 401 on `/auth/refresh`.
- **Auth Client Uniqueness:** Scoped auth_client uniqueness to live rows.
- **Feature Gate Enforcement:** Enforced feature gate at runtime and required epoch on azp JWTs.
- **PermissionError on Logs Dir:** Resolved PermissionError on logs directory during e2e startup.
- **Event Loop Errors:** Always used background thread in `run_sync` to prevent event loop errors.
- **Streaming Output Bleed:** Prevented streaming output bleed across Architect sessions.
- **OTEL Exporter Batch Chunking:** Added batch chunking to OTEL exporter.
- **Architect Agent UX:** Architect agent UX improvements and exploration progress trail.
- **Architect Needs Confirmation:** Architect needs_confirmation derived from per-turn block state.
- **Ghost Empty Bubbles:** Prevented ghost empty bubbles after multi-iteration resumed turn.
- **Missing Mappings:** Required mappings in plan, prohibited mid-execution save_plan.
- **Rate Limit IP Address:** Corrected `get_real_ip` index for X-Forwarded-For.
- **EE Tests:** Ran EE tests correctly and fixed `/features` token auth.
- **ORM Data Migrations:** Used raw SQL in ORM-based migrations to avoid column mismatch.
- **TLS Pinning:** Fixed TLS pinning, redirect context, and slug dedup.
- **File Handling:** Addressed architectural layering and eliminated duplicate logic in file handling.
- **API Base URL:** Resolved frontend API base URL at runtime instead of build time.

### Removed

- **Legacy Parameter Approach:** Removed the legacy `@endpoint(parameters=...)` approach for parameter injection.
- **Dead ExplorerClient Methods:** Removed dead ExplorerClient methods (validateTree, getTreeStats, path-based getTopic) and TreeValidation / TreeStats types.
- **TaskProgressList Component:** Removed TaskProgressList component and taskProgressToToolStreams adapter.

## [0.7.1] - 2026-05-07

### Added

- Added live task progress updates to the Architect chat session, displayed inline within the message bubble.
- Added a typo-tolerant entity resolution ladder to the Architect agent, improving its ability to understand misspelled entity names.
- Added Explorer feature for managing and interacting with test sets.
- Added adaptive testing tree endpoints and schemas.

### Changed

- Unified the exploration progress trail into the streaming bubble, removing the separate task progress bubble.
- Improved Architect agent UX with exploration progress trail and other enhancements.
- Collapsed and hid the Architect task progress trail after completion, displaying a "Done." marker.
- Enhanced glossary definitions and examples for Trace, Connector, and Playground terms.
- Renamed adaptive testing to explorer and updated related endpoints.

### Fixed

- Fixed streaming output bleed across Architect sessions.
- Fixed an issue where the Accept/Change confirmation UI was incorrectly displayed.
- Fixed an issue where the plan widget would jump inconsistently during execution.
- Fixed an issue where ghost empty bubbles would appear after multi-iteration resumed turns.
- Fixed a validation error in E2E tests related to EndpointEnvironment.
- Fixed an issue where whitespace-only token names could be submitted.
- Only dismiss plan widget when plan is complete.
- Restore Done. marker and show Executing label during task.
- Prevent submission of whitespace-only token names.

### Removed

- Removed the TaskProgressList component and related types, as task progress is now integrated into the streaming bubble.
- Removed Next public Auth0 and app URL env configuration.

## [0.7.0] - 2026-04-23

### Added

- Rhesis Architect: introduced an AI agent for intelligent test suite design and execution.
- Adaptive Testing: enabled navigation to adaptive testing features, including embeddings and diversity-aware suggestions.
- Model Selection: added support for flexible model selection and execution models.

### Changed

- Disabled the `@mention` user interface.
- Updated the login page badge label.
- Temporarily disabled the default embedding model selection.

### Fixed

- Resolved frontend connectivity issues in Docker environments by standardizing default endpoints to `host.docker.internal`.

## [0.6.12] - 2026-04-09

### Added

- Added a built-in "echo" use case to the chatbot that returns the user's input verbatim without invoking the LLM or consuming any rate-limit quota.
- Added a POST `/test_runs/{id}/cancel` endpoint to cancel test runs.
- Added a "Cancel Test Run(s)" button to the frontend that appears when one or more queued/in-progress runs are selected.
- Added mid-flight cancellation via an asyncio watchdog that polls Celery's in-process revoke set.
- Added a mop-up pass to retry transient failures after the main batch execution in test runs.
- Added support for "Turn Config" / "turn_config" / "turns" / "num_turns" columns in file imports to configure multi-turn tests.
- Added batch accept functionality for adaptive test suggestions in the frontend.
- Added a segmented progress bar for the adaptive testing suggestions pipeline in the frontend.
- Added streaming capabilities for suggestion generation and evaluation in adaptive testing, allowing for real-time updates.
- Added export functionality for adaptive test sets to create regular test sets.
- Added user feedback functionality for suggestion generation in adaptive testing.
- Added per-metric evaluation details to the backend.
- Added score metrics tooltip to the frontend.
- Added adaptive test set settings read/update flows for managing default endpoint and metric assignments through dedicated API routes.
- Added a "Tests without topic" option in AdaptiveTestingDetail to filter and display tests that do not have an associated topic.

### Changed

- Replaced chord fan-out with an async batch execution engine for test runs, improving concurrency and resource utilization.
- Switched the Celery worker from prefork to threads pool to eliminate fork() and related native library crashes.
- Invokers, endpoint service, and metrics evaluators now have async support.
- Updated BaseLLM.warmup() and VertexAILLM.warmup() docstrings to remove fork-safety framing.
- Improved telemetry ingestion error logging with stage tracking, exc_info tracebacks, and worker availability logging.
- Adaptive testing now uses adaptive test set settings as the default source for endpoint and metric selection.
- Increased default per-test timeout from 300s to 1800s (30 min).
- Updated the default sort order in the test retrieval function for adaptive testing to descending.

### Fixed

- Fixed SIGTRAP/SIGKILL during concurrent Vertex AI tests by passing credentials directly.
- Fixed stuck Progress status on TestRun by catching Celery task_failure and task_revoked signals.
- Fixed bugs in the batch engine and invoker layer, including misplaced docstrings, thread-safety races, and incorrect error handling.
- Fixed negative duration on failed test runs in the frontend.
- Fixed raw HTML parsing in markdown to prevent React error #137.
- Fixed telemetry tasks to bind to the Redis Celery app.
- Fixed file import issues, including skipping blank leading rows, handling multi-sheet workbooks, and skipping empty rows.
- Fixed adaptive testing tests for evaluate and settings client.
- Fixed auth manager mock target in tests.
- Fixed RPC close bug and eliminated per-invocation object construction for performance improvements.

### Removed

- Removed the option to overwrite existing outputs in adaptive testing, defaulting to true for output generation.

## [0.6.11] - 2026-03-26

### Added

- Added trace metrics tab displaying per-metric evaluation results with status indicators, scores, and explanations.
- Added trace reviews tab with the ability to submit human review overrides for traces, individual turns, and specific metrics.
- Added trace review drawer for creating reviews with target type selection, pass/fail toggles, and comment validation.
- Added project-level trace metrics configuration page with bulk metric selection and removal via a data grid.
- Added evaluation status filter (Passed/Failed/Pending) to the traces list page.
- Added dedicated trace detail page at `/traces/[identifier]`.
- Added `hideFooter` prop to `BaseDataGrid` component.
- Added Trace scope option to metric forms and filters.
- Added `conversation_id` to `TraceQueryParams` interface.
- Added error boundary around trace drawer tab content for improved resilience.

### Changed

- Consolidated review target label maps into a shared `TRACE_REVIEW_TARGET_LABELS` constant.
- Tightened `MetricScopeValue` type by removing the `| string` escape hatch.
- Replaced hardcoded `color: 'white'` and `rgba()` values in TraceFilters with MUI theme tokens.
- Memoized span attribute categorization in SpanDetailsPanel using `useMemo`.
- Removed unused state and callbacks from TracesClientWrapper.
- Aligned trace metrics display style with test-run metrics layout.

### Fixed

- Fixed `useMemo` called conditionally after early return in SpanDetailsPanel, violating rules of hooks.
- Fixed TypeScript error: cast metric ID to UUID template literal for `getMetric` calls.
- Fixed status filter functionality and removed unused status column from traces table.
- Fixed span detail tab indices using string values for stability.
- Fixed missing trace metrics extraction in telemetry service.

## [0.6.10] - 2026-03-23

### Added

- Redesigned login and register pages with a white-dominant design, floating auth card, decorative SVG background, top nav bar, and hero copy.
- Added the ability to delete adaptive testing test sets.
- Added an "Attachments" column to the tests grid, displaying the number of file attachments for each test.
- Added overwrite functionality for test generation and evaluation in adaptive testing.
- Added bulk delete functionality for tests in the AdaptiveTestingDetail component.
- Added evaluate endpoint and UI for adaptive testing.
- Added suggestion generation and evaluation endpoints for adaptive testing.
- Added file attachments to conversation message bubbles in test runs.
- Added NIST-aligned password hardening with zxcvbn strength scoring, context-specific word blocking, and HaveIBeenPwned breach checks.
- Added E2E test coverage for playground, metrics CRUD, test run result actions, and onboarding.
- Added E2E test coverage across 16 new spec files.

### Changed

- Updated password policy to align with NIST guidelines, requiring a minimum password length of 12 characters and a minimum strength score.
- Improved error handling for rate-limit and registration errors.
- Updated vulnerable dependencies to address security alerts.
- Enhanced adaptive testing output generation and evaluation with overwrite options.
- Improved metric evaluation and scope filtering in adaptive testing.
- Centralized enum constants and fixed migration syntax.
- Refactored adaptive testing code for improved readability and consistency.
- Consolidated API calls and removed redundant fetches to optimize backend performance.
- Replaced complex SQLAlchemy queries with PostgreSQL views for improved performance.
- Reverted to the original single-row layout for the SearchAndFilterBar.

### Fixed

- Fixed a bug where advanced filters showed metrics from all linked behaviors instead of those evaluated in the current test run.
- Fixed a bug where selecting a metric in advanced filters produced 0 results due to a name mismatch.
- Fixed test run stats display, ensuring accurate reporting even with partial API responses.
- Fixed "no runs yet" flicker on the test-runs page.
- Fixed search functionality on the test run detail page.
- Fixed Garak dynamic import dialog auto-closing on completion.
- Fixed an issue where calculating the pass rate for a test run relied on `first()` returning the correct `Status` record.
- Fixed counts including soft-deleted records.
- Fixed MCP auth to use the system default model and corrected credential testing for HTTP providers.
- Fixed Notion integration link to the internal integrations page.
- Fixed tests grid random reordering with stable secondary sort.
- Fixed onboarding StaleDataError caused by RLS session variable loss after db.commit().
- Fixed broken filter layout on the metrics overview page.
- Fixed an issue where the TraceDrawer opened with the wrong turn selected in test runs.
- Fixed a Jinja2 rendering issue where `file_contents` was rendered as the string "None" instead of Python None.
- Fixed a potential TypeError in TestRunCharts data generators by adding defensive null checks.
- Fixed a potential ValueError in `get_test_run_metrics` by guarding the organization_id UUID conversion.
- Fixed a potential issue where the debounced sync effect in OnboardingContext could schedule a redundant DB write.
- Fixed a potential issue where the initialSelectedTestId deep-link page was overridden on mount.

### Removed

- Removed assignee and owner fields from the test run configuration.

## [0.6.9] - 2026-03-12

### Added

- Added multi-target review annotations for test runs (turns, metrics, test results).
- Added categorized @mention support in review comments for metrics and conversation turns.
- Added resizable split panel to the test list / detail view.
- Added configurable anchor prop to BaseDrawer.
- Added pagination, search, and filters to the projects list.
- Added per-turn metadata, context, and tool_calls to conversation evaluation.
- Added comprehensive E2E test coverage for all overview and detail pages.
- Added dynamic probe support to garak import.

### Changed

- Updated TestRunHeader pass rate, TestsList, and overview tab to reflect review overrides.
- Improved metric selection dialog with auto-focus, full metric fetching, and scope filtering.
- Renamed "Penelope" documentation section to "Conversation Simulation".
- Upgraded garak to v0.14 with dynamic probe generation and code quality fixes.
- Updated docker base image to python 3.12.
- Improved metric selection dialog and centralized metric scopes.

### Fixed

- Fixed MuiDrawer theme override scoping to prevent ToggleButton color overrides.
- Fixed issue where turns without criteria didn't show pass/fail labels.
- Fixed TypeScript errors in PlaygroundChat and client-auth tests.
- Fixed SelectMetricsDialog loading state reliability.
- Fixed TypeScript type errors in new test files.
- Fixed disambiguation of duplicate project names and metric scope filter.
- Fixed emoji linter violation for penelope icon.
- Fixed test set execute button being disabled for manually created test sets.
- Fixed 21 Dependabot security vulnerabilities.
- Fixed test set metadata after bulk test creation and use actual count for execute button.
- Fixed CI failures in e2e and a11y tests.
- Fixed remaining e2e test failures.
- Fixed endpoints heading and projects-crud click-through tests.
- Fixed op.execute() call and frontend prettier formatting.
- Fixed no-op migration.
- Fixed omission of Goal line in \_build_prompt when no dedicated goal exists.
- Fixed preservation of mappings when LLM correction omits them.
- Fixed use of double-brace syntax in placeholder examples.
- Fixed use of tool.value in generate_tool_description f-strings.
- Fixed use of sx theme callback in renderMentionText.
- Fixed guard against None in \_compute_review_state existing_ts.
- Fixed restoration of body styles on unmount during resize drag.
- Fixed deep-copy input dict in MessageHistoryManager.add_message.
- Fixed null from ProjectsQueryParams.$filter type.
- Fixed index-based React key for context list items.

### Removed

- Removed threatening attribution alert from review modal.
- Removed unused auth0-lock dependency.

### Refactor

- Renamed goal metric to `goal_achievement` to align with the SDK.
- Extracted review service layer and addressed DRY violations.
- Replaced magic strings with TestSetType constants.
- Replaced tool message keys with named constants.
- Addressed code review findings in garak services.

## [0.6.8] - 2026-03-05

### Added

- Added frontend E2E CRUD tests, unit tests, Firefox coverage, and accessibility tests.
- Added Playwright CRUD interaction specs for tokens, test sets, projects, and endpoints.
- Added TestSetsPage and TokensPage page objects for E2E tests.
- Added Firefox browser project to playwright.config.ts.
- Added unit tests for TokensClient, ProjectsClient, TestSetsClient.
- Installed jest-axe and added accessibility tests for common components.
- Added multi-file attachment support for tests, traces, and playground, including file upload/download/delete endpoints and UI components.
- Added file format filters and trace file linking for endpoint invocations.
- Added file upload support to the `/chat` endpoint.
- Added file attachment UI to Playground Chat.
- Added file download to FileAttachmentList and MessageBubble.
- Added file attachment support to multi-turn tests in Penelope.
- Added file attachment support to SDK entities.
- Added metadata and context as collapsible sections in test run detail view.
- Added "Go to Test" button linking to test detail page in test run detail view.
- Added trace drawer and file sections to test run detail view.
- Added required field validation to metric creation form.
- Added LiteLLM Proxy, Azure AI, and Azure OpenAI provider support.
- Added hook and component tests, expanding MSW infrastructure.
- Added API client integration tests for BaseApiClient, TestsClient, TestRunsClient, and EndpointsClient.
- Added page-level integration tests for grid components.
- Added detail-page integration tests.

### Changed

- Replaced test type magic strings with constants.
- Renamed file data field from `content_base64` to `data` for consistency.
- Moved file attachment button inside text input in Playground Chat.
- Enhanced test run detail view with metadata, context, and JSON content display.
- Updated Node.js version to 24 in CI configurations and Dockerfiles.
- Moved e2e tests to `tests/e2e/` and dropped coverage threshold.
- Updated `@icons-pack/react-simple-icons` to v13.12.0.
- Moved file position query to CRUD layer.

### Fixed

- Used correct TestResultStatus values in accessibility tests.
- Fixed CI failures in E2E and accessibility tests.
- Fixed remaining E2E test failures related to onboarding checklist, DataGrid aria-label matching, and endpoint navigation.
- Fixed test-sets E2E tests targeting MUI Select trigger.
- Created `.auth` directory before writing `storageState` to prevent auth setup failures.
- Included `test_set_type_id` when creating test sets from manual writer.
- Fixed manual test writer test set association and navigation.
- Resolved focus loss in metric evaluation steps TextFields.
- Rebased file migration on litellm provider migration.
- Used theme borderRadius and passed missing sessionToken.
- Added default for `user_id` in TestRunCreate schema.
- Resolved TypeScript errors in model providers and test creation.
- Addressed PR review feedback for file filters and upload positions.
- Handled optional `prompt_id` in test components.
- Handled null `polyphemus_access` in user settings.
- Patched `MAX_MESSAGE_SIZE` in websocket tests to prevent hang.
- Added required `score_type` fields to metric test data factories.
- Handled non-string content in MarkdownContent.
- Prevented input focus loss from inline component definitions.
- Resolved EndpointFormAutoConfigure test timeouts.
- Lowered branch coverage threshold to match CI measurement.
- Resolved TypeScript type errors in test fixtures.
- Handled invalid test run ID gracefully with `notFound()`.
- Used main content locator in POM `waitForContent` instead of grid.
- Updated `auth.setup.ts` `storageState` path to `tests/e2e/.auth/`.
- Simplified conditional checks for optional API key in models.
- Corrected formatting in ConnectionDialog for azure_ai provider.
- Handled lazy-load failures in mixin relationship properties.
- Used CRUD layer for test set attribute updates.
- Removed `[DEBUG]` prefix from API error logs.

### Removed

- Removed outdated `.nvmrc` file specifying Node.js version 20.19.5.

## [0.6.7] - 2026-03-02

### Added

- Added explicit `min_turns` parameter for early stop control in conversational evaluations.
- Added `add_tests()` and `remove_tests()` methods to the SDK `TestSet` for bulk test association.
- Added `min_turns` and `max_turns` support to test configuration import/export and synthesizer.
- Added client-side pagination to the metrics grid.

### Changed

- Replaced the single "max turns" input with a turn configuration range slider on the test detail page and dual number inputs in the manual test writer, allowing configuration of both `min_turns` and `max_turns`.
- Renamed `max_iterations` to `max_turns` throughout the codebase to better reflect the semantics of conversation turns.
- Updated the conversational judge to count turns as user-assistant pairs instead of individual messages.
- Improved early stopping behavior in conversational evaluations, preventing early termination before reaching 80% of `max_turns`.
- The `push()` method in the SDK now supports both creating (POST) and updating (PUT) metrics.
- Updated metrics page to paginate metrics fetch to show all backend type tabs.

### Fixed

- Fixed focus loss and stale save button in the metric editor.
- Fixed metric update overwriting with null values in the backend.
- Fixed an issue where conversational metrics were not receiving the `conversation_history` parameter during evaluation.
- Fixed an issue where the metrics page was not displaying all backend type tabs due to a fetch limit.
- Fixed an issue where the max-turns stop reason detection was using a stale "max iterations" string.

## [0.6.6] - 2026-02-26

### Added

- Added support for Polyphemus model access control, including an access request modal, API route, model card UI states, and a Polyphemus provider icon and logo.
- Added a conversation traces UI to surface multi-turn conversation traces. This includes a conversation icon in the trace list, type filter buttons, a Conversation View tab in the trace drawer, turn labels on root spans in the tree view, and turn navigation buttons in the graph view and sequence view.
- Added a refresh button to trace filters.
- Added a full view button to the graph timeline.
- Added per-turn conversation input/output attributes to trace spans, enabling the frontend to reconstruct multi-turn conversations from span data.
- Added a drag handle to the trace detail drawer, allowing users to resize the drawer width.

### Changed

- Improved the traces UI with clickable responses in Conversation View and cleaned up filters.
- Shortened the trace ID column in the list view and displayed the full trace ID in the span details panel.
- Stabilized `show`/`close` callbacks in `NotificationContext` to prevent infinite loops.
- Updated test set selection dialog to filter by `test_set_type_id` instead of `test_type_id`.
- Updated the trace list endpoint to deduplicate traces by `trace_id`, preventing duplicate entries for conversation traces.
- Replaced the separate `count_traces` call with a window function to improve performance.
- Improved conversation detection in `TestResultTab` and switched to `formatDistanceToNowStrict` for consistent time display in `TracesTable`.
- Moved turn navigation above time controls in the graph view.
- Turn labels are now displayed on edges in all modes of the graph view.
- The agent node count chips on the timeline now increment progressively.
- The conversation linking caches are now backed by Redis with an in-memory fallback, fixing multi-worker race conditions.

### Fixed

- Fixed critical, high, medium, and low severity security vulnerabilities in frontend transitive dependencies by adding overrides for various packages.
- Fixed an issue where the trace detail endpoint used the wrong span to resolve the conversation ID.
- Fixed an issue where first-turn traces for stateful endpoints were not linked to the conversation.
- Fixed an issue where the test set selection dialog was filtering by test type ID instead of test set type ID.
- Fixed an issue where test sets could be created without a test set type.
- Fixed an issue where tests could be assigned to test sets with mismatched types.

## [0.6.5] - 2026-02-18

### Added

- Introduced AI-powered auto-configuration for endpoint mappings, streamlining setup and integration.
- Added the capability to evaluate three-tier metrics during live multi-turn executions.
- Integrated a default Rhesis embedding model, simplifying initial configuration for new projects.
- Implemented options to duplicate existing endpoints, behaviors, and metrics.
- Introduced adaptive testing capabilities to improve the robustness and relevance of test runs.

### Changed

- Standardized terminology across the application for improved clarity and consistency.

### Fixed

- Resolved an issue with test run metric filtering that prevented accurate data display.
- Addressed several bugs affecting the creation of new endpoints.

## [0.6.4] - 2026-02-12

### Added

- **Split-View Playground and Test Creation:** Added a split-view chat panel in the playground and a drawer for creating tests directly from conversations, pre-filled with LLM-extracted fields for both single-turn and multi-turn tests. (#1321)
- **Test Output Reuse and Re-scoring:** Introduced the ability to re-score test runs using stored outputs, without re-executing the tests. Added a "Scoring Target" dropdown to execution drawers, allowing users to choose between fresh outputs and reusing existing ones. (#1311)
- **Test Set File Import:** Implemented a file import feature for test sets, supporting CSV, JSON, JSONL, and Excel formats with column mapping and LLM-based remapping. (#1319)
- **Custom Test Run Names:** Added an optional name field to test run creation flows. (#1318)
- **User-Configurable Embedding Models:** Enabled user-configurable embedding models with a new settings page, API endpoints, and SDK support. (#1297)
- **Server-Side Filtering for Test Sets Grid:** Added server-side filtering to the test sets grid, allowing users to filter by name, type, creator, and tags.
- **Native Authentication System:** Replaced Auth0 with a native authentication system, including email/password, Google OAuth, GitHub OAuth, magic link, and email verification. (#1283)
- **Change Detection to Editable Components:** Added change detection to various editable components in the frontend, such as ContactInformationForm, OrganizationDetailsForm, BehaviorDrawer, ProjectDrawer, TestExecutableField, and metric edit sections. (#1235)
- **Playwright E2E Smoke Tests:** Added Playwright E2E smoke tests covering auth setup, page-load baseline, sidebar navigation, and page-specific assertions. (#1299)

### Changed

- **WebSocket Connections:** Optimized WebSocket connections to be page-specific, reducing unnecessary connections on pages that don't use real-time features.
- **Test Connection in Edit Mode:** Enabled test connection functionality in edit mode using stored model credentials. (#1315)
- **Multi-Turn Test Configuration:** Allowed users to pass goal, instructions, restrictions, and scenario as top-level fields on Test, with automatic test_configuration building.
- **Authentication Flow:** Unified magic link as a sign-in and sign-up flow, automatically creating user accounts for unregistered emails.
- **Default Generation Model:** Changed the default generation model from vertex_ai/gemini-2.0-flash to rhesis/default. (#1279)
- **Refresh Token Rotation:** Implemented access/refresh token rotation for improved security. (#1283)
- **Docker Images:** Migrated Docker images from Docker Hub to mirror.gcr.io. (#1275)

### Fixed

- **Newline-Separated Steps in Synthesizer Instructions:** Enforced newline-separated steps in synthesizer instructions for multi-turn tests.
- **Copy Button on Assistant Messages:** Restored the copy-to-clipboard button on assistant message bubbles.
- **Test Set Type in File Import:** Ensured the correct test set type is passed through the file import flow.
- **Mapping UI Flicker:** Eliminated mapping UI flicker on auto-advance during file import.
- **Session Ownership and Thread Safety:** Added session ownership verification, thread safety, and limits to file import sessions.
- **Abort Control and A11y in Import Dialog:** Added AbortController, memoization, and a11y improvements to the file import dialog.
- **Error Messages:** Improved error messages for model configuration and worker availability issues. (#1279)
- **Model Connection Testing:** Implemented actual model connection testing with real validation. (#1279)
- **ESLint and TypeScript Errors:** Resolved all ESLint and TypeScript errors blocking CI. (#1298)
- **React/no-array-index-key Violations:** Resolved all react/no-array-index-key violations. (#1298)
- **Auth Security:** Hardened auth security across backend and frontend, including fixing open redirect vulnerabilities and improving email verification safety. (#1283)
- **Auth Migration:** Fixed auth migration issues, making it idempotent and comprehensive. (#1283)
- **Polyphemus BetterTransformer Optimization:** Enabled BetterTransformer optimization and upgraded to CUDA base image. (#1279)
- **Validation Warnings:** Cleared validation warnings when models are no longer defaults. (#1279)

### Removed

- **Auth0 Dependency:** Removed Auth0 as a dependency. (#1283)
- **Embedding Dimensions from User Settings:** Removed user-configurable embedding dimensions. (#1297)

### Security

- **Hardened Auth Security:** Addressed several security vulnerabilities in the authentication system, including open redirect, enumeration safety, and token handling. (#1283)

## [0.6.3] - 2026-02-05

### Added

- **Playground:** Added a new interactive playground for testing endpoints with real-time WebSocket communication. This includes a new `/playground` page under the Testing section, a chat interface with message handling, and integration with TraceDrawer for viewing endpoint response traces.
- **Jira Ticket Creation:** Implemented Jira ticket creation directly from tasks via MCP integration. Users can select a Jira project and create tickets with automatic field mapping.
- **WebSocket Infrastructure:** Implemented foundational WebSocket support for real-time communication between backend and frontend with comprehensive security measures.
- **Trace Visualization:** Added a graph view for trace visualization, allowing users to switch between Tree View, Sequence View, and Graph View tabs to visualize span hierarchies.
- **Agent Tracing:** Added framework-agnostic agent tracing support with `ai.agent.invoke` and `ai.agent.handoff` span types, including agent input/output capture and handoff detection.
- **Markdown Rendering:** Added markdown rendering to playground chat bubbles for assistant messages.
- **Playground Button:** Added a "Playground" button to the endpoint detail page, navigating to the playground with the endpoint pre-selected.
- **Copy Button:** Added a copy button to playground message bubbles for easy copying of chat messages.
- **LM Format Enforcer:** Added lm-format-enforcer as a new provider.
- **Creation Dates:** Display creation dates for tests and test sets in the UI.
- **./rh dev Command:** Added a `./rh dev` command for local development setup, including starting Postgres and Redis, generating `.env` files, and running database migrations.

### Changed

- **SDK Timeout:** Increased SDK function timeout from 30s to 120s (configurable via `SDK_FUNCTION_TIMEOUT` env var).
- **SDK Connector Ping:** Increased SDK connector ping interval/timeout defaults (60s/30s) with `RHESIS_PING_INTERVAL` and `RHESIS_PING_TIMEOUT` env vars.
- **Conversation Tracking:** Standardized `session_id` as the canonical name for conversation tracking.
- **WebSocket Retry:** Enhanced WebSocket retry mechanism for robustness, including increased max reconnect attempts, a max reconnect delay cap, and a manual reconnect method.
- **Trace Detail View:** Adjusted trace detail view split to 70:30, giving more space to the trace visualization.
- **MCP Provider Names:** Simplified MCP provider names in the selection dialog.
- **Jira Space Nomenclature:** Changed nomenclature from "Jira projects" to "Jira spaces".
- **Trace Visualization:** Renamed Markov View to Graph View for clarity and removed probability labels from edges.
- **Agent Icon:** Replaced agent icon with a brain icon for `ai.agent.invoke` spans.
- **Local Development Commands:** Reorganized commands under the `rh dev` subcommand for better clarity.

### Fixed

- **WebSocket Ping Timeout:** Fixed synchronous functions blocking the event loop, preventing WebSocket ping timeouts.
- **Trace ID Propagation:** Fixed trace ID propagation from SDK to frontend for trace linking.
- **Connector Test Isolation:** Resolved connector test isolation issues.
- **Endpoint Change Reset:** Fixed resetting the entire conversation state when the endpoint changes in the playground.
- **Redis URL Configuration:** Fixed Redis URL configuration to check `BROKER_URL` first for consistency.
- **Duplicate Breadcrumb Routes:** Fixed duplicate breadcrumb routes.
- **Chart Tooltip Visibility:** Fixed chart tooltip text visibility in dark mode.
- **Header Logo Navigation:** Fixed header logo navigation causing reload and redirect.
- **Dark Mode Flash:** Prevented dark mode flash on page load.
- **Test Set Type:** Fixed test set type default selection and validation display.
- **Client Method:** Added client method to create-ticket-from-task service.
- **Span Name Validation:** Updated span name validation test for agent domain.
- **Created Column:** Kept Created column next to Type in test and test-set tables.

### Removed

- **Trace Details Cost Display:** Removed cost display from trace details (will be re-added in a future release).

## [0.6.2] - 2026-01-29

### Added

- Implemented 3-level metrics hierarchy for test execution. Added Test Run Metrics section to ExecuteTestSetDrawer with metric source selection dropdown (behavior, test set, execution-time). Includes RerunTestRunDrawer component for re-running tests with options, scope filtering in SelectMetricsDialog, and MetricsSource display in test detail view. (#1206)
- Added Garak import UI for test sets with GarakImportDialog component for selecting and importing probes, 'Import from Garak' button in TestSetsGrid, sync button for garak-sourced test sets, and garak backend icon on metric cards. Features progress indicators, visual feedback, and probe-level selection within modules. (#1190)
- Added context and expected response fields to test run detail view. Context array displays as bullet points with "No context provided" fallback, and expected response shows in the Overview tab. (#1201)
- Split Atlassian MCP provider into separate Jira and Confluence providers with dedicated credential fields for URL, username/email, and API token. Values now stored in credentials only for proper edit mode persistence. (#1197)
- Added MCP GitHub repository scope configuration with repository scope display in tool cards and import dialog. Added URL import tab (Direct Link) for importing MCP resources from URLs with provider-agnostic support. (#1148)
- Added MCP observability support with dynamic agent selection based on RhesisClient availability. (#1102)

### Fixed

- Fixed tags not showing up without refresh on source page. (#1173)
- Fixed object responses handling in trial drawer. (#1156)
- Fixed endpoint connection type being changeable during edit mode - now properly prevented. (#1158)

### Removed

- Removed Documents feature from UI in favor of source-based architecture. (#1169)

## [0.6.1] - 2026-01-20

### Fixed

- **Endpoints:** Resolved an issue where JSON data in the Endpoint Detail editor was being double-stringified, preventing correct saving and display.

### Style

- **Endpoints:** Improved code formatting and readability in the EndpointDetail component.

## [0.6.0] - 2026-01-15

### Added

- Added comprehensive telemetry traces UI with filtering and visualization capabilities. (#1088)
- Added GitHub MCP provider. (#1078)

### Changed

- Improved MCP connection stability and reliability. (#1089)
- Enhanced SDK tracing with asynchronous support, smart serialization, and improved I/O display. (#1111)
- Integrated test execution into the organization onboarding process. (#1074)
- Improved frontend consistency across various sections. (#1074)

## [0.5.4] - 2025-12-18

### Added

- Added a new "Polyphemus" provider with schema support, enabling integration with Polyphemus data sources.

### Changed

- Updated documentation with comprehensive guides and improved SDK metrics documentation.

### Fixed

- Updated `next` dependency from 16.0.7 to 16.0.10.
- Updated `nodemailer` dependency from 6.10.1 to 7.0.11.

## [0.5.3] - 2025-12-11

### Added

- Added endpoint test functionality for connection testing.
- Added multi-turn test support in manual test writer.

### Changed

- Enhanced trial drawer with multi-turn support and UX improvements.
- Improved MCP usability with various UX enhancements.
- Improved tag styling and added loading state in test run modals.

### Fixed

- Fixed filter by tag functionality.
- Fixed MCP authentication errors and improved related UX.
- Fixed cursor focus loss in title and description fields.
- Fixed display of users instead of organizations in creator chart.
- Fixed issue where task/test assignee could not be unassigned.

## [0.5.2] - 2025-12-08

### Added

- Added support for tags to test runs, allowing for better organization and filtering.
- Added categories and threshold operator support for metrics, providing more granular control and analysis.
- Added a Test Connection Tool to simplify connection troubleshooting.

### Fixed

- Fixed a security vulnerability by updating React and Next.js to patch CVE-2025-55182.
- Fixed an issue where navigation context was not properly preserved during certain tasks.

## [0.5.1] - 2025-12-04

### Added

- Modernized dashboard with MUI X charts and activity timeline.
- Added grid state persistence to localStorage.
- Added support for OpenRouter provider.
- Improved MCP import and tool selector dialogs.

### Changed

- Reduced toolbar height for a more compact header.
- Updated Dockerfile to reference `eslint.config.mjs` instead of `.eslintrc.json`.
- Backend execution RPC fixes and UI improvements.

### Fixed

- Prevented external links from appearing in breadcrumbs.
- Fixed metric creation to support both SDK and frontend approaches with proper field handling.

### Dependencies

- Bumped `next-auth` dependency.

## [0.5.0] - 2025-11-27

### Added

- Implemented client-side search filter for test results.
- Added a new behaviors page with refactored metrics UI.
- Implemented multi-turn conversation preview in the test generation flow.
- Added support for Tool Source Type.
- Implemented Tool Configuration Frontend.
- Added bidirectional SDK connector with intelligent auto-mapping.
- Added in-place test execution without worker infrastructure.
- Added basic multi-turn test generation support.
- Implemented an interactive onboarding tour system.
- Added models list for providers.
- Added an account button.

### Changed

- Redesigned the test results page with improved filters and UX.
- Redesigned the knowledge detail page for consistency with the design system.
- Reorganized navigation with sections and external links.
- Improved behavior-metrics relation UI.
- Upgraded to Next.js 16 and MUI v7.

### Fixed

- Fixed tag wrapping and placeholder text in grids.
- Fixed issues in the Test Generation Stepper.
- Resolved button disable logic and step completion issues in onboarding.
- Corrected section name in source selector message.
- Fixed permission issues in docs and frontend docker images.
- Aligned Test Config Frontend with Backend API.
- Resolved test failures and improved schema design.
- Fixed Generate Test Config Endpoint.
- Fixed telemetry deployment issues.
- Updated Dockerfile to include 'local' environment in build and start conditions.

### Removed

- Removed the logout button in local environment.
- Removed `type-check` and linter from the frontend build process.
- Removed `ncdu` dependency.

## [0.4.3] - 2025-11-17

### Fixed

- Fixed a bug that caused the frontend Docker image to fail during local deployment.
- Fixed a file ownership issue (chown bug) that could prevent the application from running correctly.

## [0.4.2] - 2025-11-13

### Added

- Added single-step MCP import workflow.
- Added MCP integration for Notion import in the knowledge page.
- Added tags and comments columns to sources grid and source detail page.
- Added Test Set Type field to test sets, displayed in frontend views.
- Added metric scope functionality for single-turn and multi-turn metrics.
- Added local development setup with Docker Compose and auto-login feature.
- Added RocketLaunchIcon to LandingPage for Local Mode display.
- Added test type column and multi-turn goal display in test set detail grid.
- Added multi-turn test configuration UI, integrated into the test detail page.

### Changed

- Simplified MCP import workflow to a single-step process.
- Improved MCP import UX and fixed theme violations.
- Improved multi-turn test UI components and metrics display.
- Enhanced metrics tab with visual indicators and collapsible sections.
- Replaced metric scope multi-select with intuitive selectable chips.
- Updated tests grid to show test type and multi-turn goal.
- Improved test type visual distinction in tests grid.
- Replaced slider with number input for max turns in multi-turn test configuration.
- Updated test title to show goal for multi-turn tests.
- Improved grid layout in knowledge page with flexible columns.

### Fixed

- Improved multi-turn test metrics serialization and frontend display.
- Corrected multi-turn test review display and conflict detection.
- Resolved TypeScript errors in TestsTableView and other frontend components.
- Fixed various PR checker issues and added comprehensive tests.
- Fixed display of metrics for multi-turn tests in test run detail view.
- Resolved ESLint warnings in metrics frontend components.
- Prevented button overlap on single-line fields (Max. Turns).
- Fixed TypeScript linting errors in TestDetailData.
- Fixed theme styles and spacing consistency.
- Allowed detail page access for both rhesis and custom metrics.

### Removed

- Removed Microsoft and Apple login options.
- Removed redundant Score Type label in metric detail view and new metric creation page.
- Removed local development configuration files.
- Removed placeholder goal banner.

## [0.4.1] - 2025-10-30

### Added

- Added support for additional file formats (.pptx, .xlsx, .html, .htm, .zip) for source uploads.
- Added drag-and-drop file upload component for sources.
- Added source indicators to test and test set grids.
- Added context sources to test generation and display in test samples.
- Added project selector to test input screen.
- Added a warning notification when content extraction fails during source upload.
- Added Error status display for test results without metrics.
- Added a re-run button to the test run detail page.
- Added reviews tab to split view and conflict indicators for test runs.
- Added creator information to test sets.
- Added quick search with OData filtering to the test runs grid.
- Added partial status and execution error indicators to test runs.
- Implemented global 404 and 410 error handling with restore functionality.
- Integrated OpenTelemetry for enhanced monitoring.
- Added local deployment models and providers.

### Changed

- Replaced 'Document' terminology with 'Source' throughout the frontend.
- Replaced ContextPreview with a document icon in grids.
- Improved source display in test and test-set pages.
- Updated test generation to use sources instead of documents.
- Updated Rhesis model naming and descriptions.
- Improved AI-based test generation with improved UI and backend support.
- Enhanced hashing mechanism in telemetry for user and organization IDs.
- Updated schemas and initial data for metrics.
- Improved BaseDataGrid quick filter using an uncontrolled input.
- Updated Rhesis Managed badge styling.
- Improved test template usage and flows between screens.
- Made default model indicators more subtle.
- Implemented full editing functionality for knowledge sources.
- Updated test generation to allow an optional test set name parameter.

### Fixed

- Fixed missing ContentCopyIcon import.
- Fixed exhaustive-deps warnings in the `useComments` hook.
- Fixed source name display in confirmation and interface screens for test generation.
- Fixed upload endpoint URL for sources.
- Fixed API key requirement for local deployments.
- Fixed merge conflicts.
- Fixed hardcoded styles.
- Fixed misleading loading state in source preview.
- Fixed 'Name' to 'Title' in source detail.
- Fixed TypeScript error with Chip icon prop in TestRunsGrid.
- Fixed incorrect status color for completed test runs.
- Fixed display of execution time for failed and partial test runs.
- Fixed error breadcrumbs to be reactive to navigation changes.
- Fixed issue where the execute button was enabled when a test set had 0 tests.
- Fixed issue where test results chart had a hardcoded limit of 5 runs.
- Fixed issue where organisation name overlapped.

### Removed

- Removed unused documents section and DescriptionIcon import.
- Removed unused documents state and import.
- Removed undefined documents reference from TestConfigurationConfirmation.
- Removed remaining document references from test generation components.
- Removed scenarios from test templates config and test generation flow.
- Removed the 'rhesis' provider from the user-selectable provider list.
- Removed automatic content extraction during source upload.
- Removed telemetry settings and related components.
- Removed binary score type from new metrics page and metrics detail page.
- Removed import button from manual test writer.

## [0.4.0] - 2025-10-16

### Added

- Implemented Knowledge section with source upload functionality, OData filtering for sources grid, and enhanced source preview with content block design and uploader information display.
- Added comments column to SourcesGrid.
- Implemented user settings API client and interfaces.
- Added conditional endpoint field for self-hosted model providers.
- Added test connection button to model dialog.
- Added friendly error messages with expandable technical details.
- Added validation for website, logo URL, email, and phone fields in organization settings.
- Implemented leave organization feature.
- Added editable test set title functionality.
- Added advanced filtering for test results in test runs.
- Added review management methods to API client.
- Added 'Conflicting Review' filter option.
- Added Tasks & Comments tab to test detail panel.
- Implemented reusable StatusChip component for consistent status display.

### Changed

- Standardized delete button styling across the entire platform.
- Standardized date format to DD/MM/YYYY across knowledge components.
- Moved Knowledge section to appear after Projects in the navigation.
- Improved Knowledge components to match the test-sets pattern.
- Refactored integrations menu to display Models first.
- Renamed "llm-providers" to "models" for consistency.
- Redesigned test runs detail page with a modern dashboard interface.
- Refactored test detail charts with dynamic data and enhanced UI.
- Improved API key field UX and reduced card width.
- Updated model cards to match metrics styling and apply consistent width constraints.
- Applied consistent width constraints to Applications and Tools pages.
- Constrained models page width to match metrics styling.
- Extended DeleteModal with word confirmation, optional top border, bold text support, and simplified DangerZone.
- Improved status card layout and typography in TestRunHeader.
- Improved comparison view layout and real-time comment updates.
- Simplified Review column in table view to a dual-icon system.

### Fixed

- Resolved blank file downloads in the knowledge section.
- Resolved code formatting issues.
- Resolved infinite loop in SourcesGrid component.
- Updated params type for Next.js 15 compatibility.
- Resolved hydration mismatch in date formatting.
- Resolved infinite loading in tasks section.
- Resolved flickering data grid on test runs page.
- Resolved duplicate import ESLint error in TokensGrid.
- Improved token deletion confirmation message.
- Aligned token empty state with theme.
- Resolved user deletion 500 error.
- Prevented automatic headers from being stored in request_headers.
- Prevented button text flicker when closing dialog and in edit mode.
- Properly cleared default model settings when toggling off.
- Improved disabled button visibility and added connection test requirement alerts.
- Corrected machine icon to show original automated result.
- Resolved TypeScript errors and linting issues.
- Fixed hardcoded style violations and replaced them with theme values.
- Fixed Prettier formatting issues.
- Fixed hardcoded styles in DangerZone.
- Fixed hardcoded style values to comply with theme standards.
- Fixed hardcoded font sizes with theme values.
- Fixed hardcoded values with theme tokens.
- Fixed theme borderRadius instead of hard-coded values.
- Fixed Prettier formatting in TasksSection.
- Fixed escape apostrophes in DomainSettingsForm text.
- Fixed: always send endpoint field in test connection request.
- Fixed: preserve natural error messages from all providers in connection test.
- Fixed: fetch all provider types by adding limit parameter.
- Fixed: remove server-side console.logs causing hydration errors.
- Fixed: actually pass additionalMetadata when creating tasks.
- Fixed: correct entity type for tasks created from test results.
- Fixed: improve token deletion confirmation message.

### Removed

- Removed all comment functionality from sources.
- Removed back and copy buttons from source preview header.
- Removed formatted/raw toggle from source preview.
- Removed white container wrapper from source preview.
- Removed header section from Knowledge page.
- Removed file type icons from SourcesGrid title column.
- Removed editor settings from user settings.
- Removed subscription section from organization settings.
- Removed domain settings from organization settings page.
- Removed redundant View Details action.
- Removed redundant test count display.
- Removed step prefix from evaluation steps edit fields.

## [0.3.0] - 2025-10-02

### Added

- Implemented comprehensive frontend testing infrastructure with Jest and React Testing Library.
- Added pre-commit hooks for code formatting and linting.
- Added comments and tasks count columns to entity DataGrids.
- Implemented server-side search for test set selection.
- Added editable task title with validation.
- **Complete rebranding**: Introduced new Rhesis AI logos, color palette, and visual design system.
- Added a demo route with Auth0 login_hint integration.
- Added theme-based circular border radius support.
- Added complete versioning information for backend and frontend.

### Changed

- **Complete application rebranding**: Updated entire application with new Rhesis AI theme, fonts, color palette, and brand elements.
- Redesigned the demo page with a professional UI and brand elements.
- Enhanced task detail page with navigation button and improved UI consistency.
- Standardized avatar sizes and consolidated task details UI.
- Improved metric card chips and UI behavior.
- Improved test results interface clarity.
- Truncated project description after 250 characters in ProjectCard.
- Optimized chart space utilization and fixed alignment issues.
- Improved visual consistency across onboarding components.
- Updated logo to increased platypus variant with dark mode support.
- Reduced default sidebar width.
- Standardized font sizes and added typography variants to the theme.

### Fixed

- Resolved duplicate key error in Run Test Drawer with same project names.
- Resolved initial load issue and improved error handling for tasks.
- Resolved task details page error.
- Resolved TypeScript error in TestSetSelectionDialog useRef initialization.
- Improved error handling and prevented flickering in task components.
- Resolved GitHub Actions testing issues.
- Resolved React 19 compatibility issues in GitHub Actions.
- Fixed hardcoded styles and validation issues across various components.
- Fixed inconsistencies in chip colors and elevation issues.
- Prevented charts from reloading on tab focus.
- Standardized layout consistency and axis visibility across all chart components.
- Improved endpoints detail page design consistency.
- Corrected elevation prop usage to use numeric values.

### Removed

- Removed redundant Final_Summary.md and testing documentation files.
- Removed workflow section from metrics, test-sets, and test-runs pages.
- Removed reports navigation item.

## [0.2.4] - 2025-09-18

### Added

- Added "Source Documents" section to individual Test Detail page, displaying associated documents.
- Added "Source Documents" section to Test Set Details page, displaying associated documents.
- Added document, name, and description fields to the Test Set interface.
- Added `test_metadata` field to the `TestBase` interface.
- Added a send button to the comment text box.

### Changed

- Updated project title and description to update reactively upon editing, without requiring a page reload.
- Updated breadcrumb and title in the test header to display content instead of UUID.
- Improved test coverage.

### Fixed

- Ensured compatibility between comment and token frontend interfaces and the backend.
- Fixed test stepper return behavior.

## [0.2.3] - 2025-09-04

### Added

- Added dynamic charts for test run details.
- Added comments feature for collaboration on tests, test sets, and test runs.
- Added error boundary for improved application stability.
- Added loading spinners to metrics creation and deletion processes.

### Changed

- Improved performance of the test run stats endpoint.
- Optimized API client interfaces and behavior client methods.
- Refactored metrics functionality into separate components for better maintainability.
- Improved environment variable handling for local development and deployment flexibility.
- Updated Dockerfile for enhanced build process and environment configuration.

### Fixed

- Fixed tooltip visibility issues across different themes.
- Fixed display issues with tooltips for test runs.
- Fixed TypeScript warnings.
- Fixed flickering issue in the test run datagrid.
- Eliminated unnecessary re-renders in the metrics detail page.
- Fixed inconsistencies and re-renders during metric editing.
- Resolved issues with multiple API calls during metric editing.
- Fixed display of metrics confirmation page during creation.
- Fixed issue where metrics not associated with behaviors were not displayed.
- Fixed macOS IPv6 localhost connection issues.

## [0.2.2] - 2025-08-22

### Added

- Added document upload step with automatic metadata generation.
- Added support for Central European, Nordic, and Eastern European characters in BaseTag validation.
- Updated frontend supported file extensions to match SDK.

### Changed

- Refactored docker-compose and environment configuration.
- Improved migration and start up scripts for docker backend.
- Adjusted frontend Dockerfile to production mode.
- Updated Complete Setup button behavior after successful onboarding.
- Changed 'Generated Name' and 'Generated Description' to just 'Name' and 'Description' in the frontend.
- Updated supported file extensions for document upload.

### Fixed

- Fixed issue where projects were not automatically refreshing after new project creation.
- Fixed issue where long project names were truncated.
- Fixed various issues in the document generation configuration flow, including:
  - State persistence.
  - Inconsistent button behavior.
  - Test coverage labels.
  - Button label and description.
  - Field label naming.
  - Behaviors and topics display in the final step.
  - File size validation.
  - Next button validation on the first step.
- Fixed `handleNext` double step increment bug.
- Improved document metadata extraction using a structured prompt format.
- Fixed document upload state updates.

### Removed

- Removed projects-legacy and unnecessary navigation items.
- Removed unnecessary refresh button.
- Removed unsupported file extensions (.url, .youtube).

## [0.2.1] - 2025-08-08

### Added

- Introduced Test Results functionality, allowing users to view and analyze test outcomes.
- Added interfaces for handling test results statistics.

### Fixed

- Resolved an issue causing infinite loading for test sets.

### Changed

- Updated contributing guides to reflect new PR creation and update features.

## [0.2.0] - 2025-07-25

### Added

- Display of frontend version information in the application.
- Environment variables are now accessible to the client-side application.
- Functionality to add users outside of the onboarding flow.
- Introduced a team invitation stepper with email uniqueness check, proper email validation, rate limiting (10 invites/hour), and max team size (10).
- Download button added to the test run view.
- Added snack bar notification to test set execution.

### Changed

- Improved team invitation security and validation.
- Enhanced error handling and duplicate detection in team invitation.
- Improved BasePieChart legend position.
- Updated dependencies: `form-data` from 4.0.1 to 4.0.4.
- Adjusted total prompts to total tests throughout the frontend.
- Improved generation of test cases.
- Improved and refactored task orchestration.
- Made run time display more user-friendly.
- Improved contrast in dark mode.

### Fixed

- Prevented email addresses from being used as first names during onboarding.
- Fixed duplicate identifier issues in BaseDataGrid.
- Fixed contrast issues in dark mode.
- Ensured server logout upon session expiration.
- Cleared validation errors for the frontend.
- Hardened application logout and synchronized backend/frontend logout.
- Fixed chips display for test sets and other entities.
- Test set execution via test run list is now functional again.
- Fixed session length issues in the backend/frontend.
- Fixed test set pagination.
- Fixed missing expected response in reliability prompts.
- Fixed the display of behaviors in the context of test runs.
- Fixed execution time display for progress test runs.
- Fixed test run data grid header.
- Fixed total tests display for test runs.
- Fixed endpoint creation notification.
- Fixed new endpoint page.
- Fixed race condition when displaying endpoint.
- Fixed adjusting total_tests display in runs data grid.
- Fixed not showing notification when adding tests to testset.
- Fixed application and endpoint selection not showing values.
- Fixed the testset selection field name as key instead of id as key issue.
- Fixed completion timestamp and endpoint fields.
- Fixed issue with styling in LLM provider overview (grid).
- Replaced empty columns in test run grid.
- Fixed unescaped strings.
- Fixed Windows-type authentication.

## [0.1.0] - 2025-05-15

### Added

- Initial release of the frontend application
- Next.js 15 with App Router implementation
- Material UI v6 component library integration
- Authentication system with NextAuth.js
- Protected routes and middleware
- Dashboard with test management interface
- Projects management screens
- Test sets and test cases visualization
- Test runs monitoring
- API client integration with backend services
- Dark/light theme support
- Responsive design for desktop and mobile
- User onboarding flow
- Organization management

### Note

- This component is part of the repository-wide v0.1.0 release
- After this initial release, the frontend will follow its own versioning lifecycle with frontend-vX.Y.Z tags

[Unreleased]: https://github.com/rhesis-ai/rhesis/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/rhesis-ai/rhesis/releases/tag/v0.1.0
