/* Results and analysis: A1-A10. Read-only scenarios use the seeded runs (UT8, UT9); scenarios that
 * change a run (A4, A8) make their own rule run first. */
import { test, core, expect, seed, named, clean, rows } from '../fixture';
import * as h from '../helpers';

const UT8 = () => seed.UT8;

test('A1 open the result of a Single-Turn test', core, async ({ sc }) => {
  const q = sc.fact('single', await sc.step('Single-Turn result', () => h.resultView(sc, UT8().single_run, /Answer in JSON/)));
  expect.soft(q.tabs).toEqual(expect.arrayContaining(['Conversation', 'Evaluation', 'Traces', 'Annotations']));
  expect.soft(q.checks_line, 'the JSON answer passes every check').toBe('4 of 4 checks passed');
  expect.soft(q.has_override).toBe(true);
  expect.soft(q.scores_shown, 'one score per metric').toBe(4);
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
  // The seeded second run of the same set, against the first.
  const cmp = sc.fact('compare', await h.compareRuns(sc, UT8().second_run, UT8().single_run));
  expect.soft(cmp.improved + cmp.regressed + cmp.unchanged + cmp.unclear, 'every test compared').toBe(9);
  expect.soft(cmp.sides_with_status, 'the chosen test shows both sides').toBe(2);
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
  expect.soft(sc.fact('ui.filter_sections', await h.insightsFilterLabels(sc))).toEqual(expect.arrayContaining(['Endpoint', 'Time range', 'Test Runs', 'Status']));
  const runs = [UT8().single_run];
  const byCategory = sc.fact('by.category', await h.insightsQuery(sc, { group_by: ['category'], filters: { test_run_ids: runs } }));
  expect.soft(byCategory).toEqual({ status: 200, rows: [{ category: 'Reliability', count: 9, error_count: 0, failed: 8, passed: 1 }] });
  const byTopic = sc.fact('by.topic', await h.insightsQuery(sc, { group_by: ['topic'], filters: { test_run_ids: runs } }));
  expect.soft(byTopic.rows).toEqual([{ count: 9, error_count: 0, failed: 8, passed: 1, topic: 'Support' }]);
});

test('A5b insights split into Single-Turn and Multi-Turn tests', core, async ({ sc }) => {
  const conversations = await sc.step('Run two Multi-Turn tests', () =>
    h.scriptedConversations(sc, named('A5b conversations'), { [named('A5b get a refund')]: { maxTurns: 3 }, [named('A5b get a refund in one message')]: { maxTurns: 1 } }));
  const filters = { test_run_ids: [UT8().single_run, conversations] };
  const typeId = async (name: string) => rows((await sc.api('GET', `/type_lookups/?$filter=type_name eq 'TestType' and type_value eq '${name}'&limit=1`)).body)[0]?.id;
  const count = async (name: string) => (await h.insightsQuery(sc, { filters: { ...filters, test_type_ids: [await typeId(name)] } })).rows.map((r: any) => ({ count: r.count, passed: r.passed, failed: r.failed }));
  expect.soft(sc.fact('single', await count('Single-Turn'))).toEqual([{ count: 9, passed: 1, failed: 8 }]);
  expect.soft(sc.fact('multi', await count('Multi-Turn'))).toEqual([{ count: 2, passed: 1, failed: 1 }]);
});

test('A6 export results to CSV', core, async ({ sc }) => {
  const csv = sc.fact('csv', await h.exportCsv(sc, UT8().single_run));
  expect.soft(csv.filename_ext).toBe('csv');
  expect.soft(csv.columns).toEqual(expect.arrayContaining(['test_id', 'prompt_content', 'response']));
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

test('A10 insights and the Tests page with hundreds of failed tests and over 100 runs', core, async ({ sc, browser }) => {
  test.setTimeout(20 * 60_000);
  const tests = 320;
  const runs = 105;
  // Its own org, so the numbers on the page are this scenario's alone.
  const acc = await h.accountWithOrg(sc, 'large', { edition: 'enterprise' });
  const { endpoint } = await h.stubSetup(sc, acc, 1);
  const rule = await sc.must('POST', '/metrics/', {
    name: 'Reply is JSON', class_name: 'FieldRule', metric_type: 'rule', backend_type: 'rhesis', evaluation_prompt: 'Rule', score_type: 'numeric',
    min_score: 0, max_score: 1, threshold: 1, threshold_operator: '>=', project_id: acc.projectId, config: { field: 'output', op: 'is_json', target: { on: 'turn' } },
  }, h.as(acc));
  const execute = async (name: string, asks: string[]) => {
    const set = await sc.must('POST', '/test_sets/bulk', { name, project_id: acc.projectId, test_set_type: 'Single-Turn', tests: asks.map(a => h.question(a)) }, h.as(acc));
    return async () => (await sc.must('POST', `/test_sets/${set.id}/execute/${endpoint}`, {
      execution_options: { execution_mode: 'Parallel' }, metrics: [{ id: rule.id, name: rule.name }],
    }, h.as(acc))).test_run_id as string;
  };
  // None of the answers is JSON, so every test fails. The small set's test passes.
  const large = await sc.step(`Run ${tests} tests that fail`, async () =>
    (await execute('Large set', Array.from({ length: tests }, (_, i) => `A10 question ${i + 1}: what is your refund policy?`)))());
  expect.soft(sc.fact('large_run', await sc.waitForRun(large, 10 * 60_000, h.as(acc)))).toBe('Completed');
  await sc.step(`Run one passing test ${runs - 1} times`, async () => {
    const again = await execute('Small set', ['A10 answer in JSON: status of ORD-123456?']);
    // An org may have 10 jobs at once.
    for (let done = 1; done < runs; done = await h.finishedRuns(acc.orgId)) {
      const group = Math.min(8, runs - done);
      await Promise.all(Array.from({ length: group }, again));
      await expect.poll(() => h.finishedRuns(acc.orgId), { timeout: 3 * 60_000, intervals: [500] }).toBe(done + group);
    }
  });

  const { context, page } = await h.signInAs(sc, browser, acc.userId, acc.email, 'large', acc.projectId);
  try {
    await sc.step('Open the insights of the endpoint', async () => {
      await page.goto('/insights');
      const failed = page.getByRole('button', { name: 'View failed test results' });
      await expect(failed).toBeEnabled({ timeout: 60_000 });
      const main = clean(await page.locator('main').innerText());
      expect.soft(sc.fact('insights', main.match(/\d+\/\d+ test results passed, \d+\/\d+ failed/)?.[0]))
        .toBe(`${runs - 1}/${tests + runs - 1} test results passed, ${tests}/${tests + runs - 1} failed`);
    });
    await sc.step('Follow the link to the failed tests', async () => {
      await page.getByRole('button', { name: 'View failed test results' }).click();
      await page.waitForURL(/\/tests\?/, { timeout: 60_000 });
      await expect(page.getByText(`1–25 of ${tests}`)).toBeVisible({ timeout: 60_000 });
      await page.getByRole('button', { name: /next page/i }).first().click();
      await expect(page.getByText(`26–50 of ${tests}`)).toBeVisible({ timeout: 30_000 });
    });
  } finally {
    await context.close();
  }
});
