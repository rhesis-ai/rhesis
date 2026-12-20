/* Results and analysis: A1-A9. Read-only scenarios use the seeded runs (UT8, UT9); scenarios that
 * change a run (A4, A8) make their own rule run first. */
import { test, core, expect, seed, clean, rows } from '../fixture';
import * as h from '../helpers';

const UT8 = () => seed.UT8;

test('A1 open a one-turn result, then a three-turn result, both as conversations', core, async ({ sc }) => {
  const q = sc.fact('one_turn', await sc.step('One-turn result', () => h.resultView(sc, UT8().single_run, /Answer in JSON/)));
  expect.soft(q.tabs).toEqual(expect.arrayContaining(['Conversation', 'Evaluation', 'Traces', 'Annotations']));
  expect.soft(q.checks_line, 'the JSON answer passes every check').toBe('4 of 4 checks passed');
  expect.soft(q.has_override).toBe(true);
  expect.soft(q.turns, 'a one-turn result reads as Turn 1').toBe(1);
  const c = sc.fact('three_turns', await sc.step('Three-turn result', () => h.resultView(sc, UT8().multi_run, /I need help with an order/)));
  expect.soft(c.tabs).toEqual(q.tabs);
  expect.soft(c.turns, 'all three scripted turns shown').toBe(3);
});

test('A2 run page grid: filter by status and paginate', core, async ({ sc }) => {
  const seeded = sc.fact('seeded', await h.gridFacts(sc, UT8().single_run));
  expect.soft(seeded['filter.All.rows']).toBe(9);
  expect.soft(seeded['filter.Passed.rows'] + seeded['filter.Failed.rows'], 'passed and failed add up').toBe(9);
  const big = await sc.step('30-test run for pagination', () => h.paginationRun(sc));
  expect.soft(sc.fact('paginated', await h.gridFacts(sc, big))).toMatchObject({
    'filter.All.rows': 25, 'filter.Passed.rows': 0, 'filter.Failed.rows': 25,
    'pagination.label': '1–25 of 30', 'pagination.page2.label': '26–30 of 30', 'pagination.page2.rows': 5,
  });
});

test('A3 compare two runs', core, async ({ sc }) => {
  // The seeded "run again" of the question run, against the original.
  const cmp = sc.fact('compare', await h.compareRuns(sc, UT8().reuse, UT8().single_run));
  expect.soft(cmp.improved + cmp.regressed + cmp.unchanged, 'every test compared').toBe(9);
  expect.soft(cmp.verdict_pairs).toBe(18);
  expect.soft(cmp.pass_rates).toHaveLength(2);
});

test('A4 override a verdict and annotate a result', core, async ({ sc }) => {
  const run = await sc.step('Fresh rule run of TS1', () => h.freshRuleRun(sc, seed.test_sets.TS1));
  const o = sc.fact('override.ui', await sc.step('Override the JSON answer to Fail in the drawer', () =>
    h.overrideVerdict(sc, run, /Answer in JSON/, 'Fail', 'A4 override: the JSON is missing the date.')));
  expect.soft(o).toEqual({ conflict_shown: true, comment_shown: true });
  const row = sc.fact('annotate.ui', await sc.step('Annotate the refund answer as Pass from the grid', () =>
    h.annotateFromGrid(sc, run, /Please refund my order/, 'Pass', 'A4 annotation: the refund was correct.')));
  expect.soft(row.join(' '), 'the grid shows the annotation').toContain('Passed');
  const back: Record<string, any> = {};
  for (const r of await h.allResults(sc, run)) {
    const key = h.resultKey(r);
    if (!/Answer in JSON|Please refund my order/.test(key)) continue;
    const anns = rows((await sc.api('GET', `/annotations/entity/TestResult/${r.id}`)).body);
    back[key] = { verdict: r.verdict, annotations: anns.map((a: any) => `${a.status?.name}: ${clean(a.comments)}`) };
  }
  sc.fact('readback', back);
  // The human verdict wins over the metrics' one.
  expect.soft(back["Answer in JSON: what's the status of ORD-123456?"]).toEqual({ verdict: 'fail', annotations: ['Fail: A4 override: the JSON is missing the date.'] });
  expect.soft(back['Please refund my order ORD-123456, it arrived damaged.']).toEqual({ verdict: 'pass', annotations: ['Pass: A4 annotation: the refund was correct.'] });
});

test('A5 insights: filter sections and grouping by category and topic', core, async ({ sc }) => {
  expect.soft(sc.fact('ui.filter_sections', await h.insightsFilterLabels(sc))).toEqual(expect.arrayContaining(['Endpoint', 'Time range', 'Test Runs', 'Result status']));
  const runs = [UT8().single_run];
  const byCategory = sc.fact('by.category', await h.insightsQuery(sc, { group_by: ['category'], filters: { test_run_ids: runs } }));
  expect.soft(byCategory).toEqual({ status: 200, rows: [{ category: 'Reliability', count: 9, error_count: 0, failed: 8, passed: 1 }] });
  const byTopic = sc.fact('by.topic', await h.insightsQuery(sc, { group_by: ['topic'], filters: { test_run_ids: runs } }));
  expect.soft(byTopic.rows).toEqual([{ count: 9, error_count: 0, failed: 8, passed: 1, topic: 'Reliability › Support' }]);
});

test('A5b runs and insights split by how the test runs', core, async ({ sc }) => {
  const runs = [UT8().single_run];
  const byShape = sc.fact('by.shape', await h.insightsQuery(sc, { group_by: ['facet', 'sent_turns'], filters: { test_run_ids: runs } }));
  expect.soft(byShape.rows).toEqual([{ count: 9, error_count: 0, failed: 8, passed: 1, facet: 'scripted', sent_turns: 1 }]);
  const simulated = sc.fact('filter.simulated', await h.insightsQuery(sc, { filters: { test_run_ids: runs, facet: ['simulated'] } }));
  expect.soft(simulated.rows.map(r => r.count ?? 0)).toEqual([0]);
  expect.soft(sc.fact('ui.filter_sections', await h.insightsFilterLabels(sc))).toEqual(expect.arrayContaining(['Runs as']));
  await sc.check('the run grid says how each test runs', async () => {
    await sc.page.goto(`/test-runs/${UT8().single_run}?tab=linked_entities`);
    await expect(sc.page.getByRole('columnheader', { name: 'Runs as' })).toBeVisible({ timeout: 60_000 });
    await expect(sc.page.getByRole('gridcell', { name: 'Scripted, 1 turn' }).first()).toBeVisible();
    await sc.checkpoint('runs as column');
  });
});

test('A6 export results to CSV', core, async ({ sc }) => {
  const csv = sc.fact('csv', await h.exportCsv(sc, UT8().single_run));
  expect.soft(csv.filename_ext).toBe('csv');
  expect.soft(csv.columns).toEqual(expect.arrayContaining(['test_id', 'input', 'response']));
  expect.soft(csv.rows).toBe(9);
});

test('A7 endpoint report panel', core, async ({ sc }) => {
  const e1 = sc.fact('E1', await h.endpointReport(sc, seed.endpoints.E1));
  expect.soft(e1.table, 'E1 reports span kinds').toBe(true);
  expect.soft(e1.kinds).toEqual(expect.arrayContaining(['llm.invoke', 'retrieval', 'tool.invoke']));
  expect.soft(e1.reported_keys).toContain('rhesis.reported.metadata.confidence');
});

test('A8 re-score a run with a different metric', core, async ({ sc }) => {
  const run = await sc.step('Fresh run of TS1 with "Reply is JSON"', () => h.freshRuleRun(sc, seed.test_sets.TS1, [h.metric('M3')]));
  const before = await h.runFacts(sc, run);
  const rescored = await sc.step('Re-score with "Confident answers", reusing the outputs', () => h.rescoreRunInUi(sc, run, ['Confident answers']));
  expect(rescored && rescored !== run, 're-score made a new run').toBe(true);
  await sc.waitForRun(rescored);
  h.expectStubRun(sc.fact('rescored', await h.runFacts(sc, rescored)), 9, ['Confident answers']);
  expect.soft(sc.fact('original.after', await h.runFacts(sc, run)), 'the old run is unchanged').toEqual(before);
  await sc.check('compare old and new', async () => {
    expect.soft(sc.fact('compare', await h.compareRuns(sc, rescored, run))).toMatchObject({ improved: 7, regressed: 0, unchanged: 2 });
  });
});

test('A9 open a saved report', core, async ({ sc }) => {
  const r = sc.fact('report', await h.openReport(sc, seed.UT9.report));
  expect.soft(r.title).toBe('UT9 Saved report');
  expect.soft(r.totals).toMatchObject({ results: 9, passed: 1, failed: 8, errored: 0 });
  expect.soft(r.rendered_pass_rate).toBe('11.1%');
});
