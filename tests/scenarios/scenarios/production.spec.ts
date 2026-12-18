/* Production: P1-P4. The run sends its own traffic once (helpers/production.ts) and only reads the
 * traces it made. Project trace metrics are "Confident answers" and "Turns under 3 s" (seed links). */
import { test, core, expect, seed, named, clean } from '../fixture';
import * as h from '../helpers';

const P = () => seed.projects.P;
const CONF = (span: string) => `${span} turn_metrics Confident answers`;
const FAST = (span: string) => `${span} turn_metrics Turns under 3 s`;
const REST = 'function.endpoint_rest_invoke';

test('P1 stub and OTLP traces arrive and are scored by project trace metrics', core, async ({ sc }) => {
  const t = await sc.step('Send production traffic', () => h.sendProductionTraffic(sc));
  const want: Record<string, { verdict: string; confident: boolean }> = {
    refund: { verdict: 'pass', confident: true }, json: { verdict: 'pass', confident: true }, lowconf: { verdict: 'fail', confident: false },
  };
  for (const [key, cid] of Object.entries(t.stub)) {
    const traces = await h.waitScored(sc, cid, 1);
    expect.soft(sc.fact(`stub.${key}.traces`, traces.length), `${key}: one trace`).toBe(1);
    if (!traces[0]) continue;
    const f = sc.fact(`stub.${key}`, await h.traceMetricFacts(sc, traces[0].trace_id));
    expect.soft(f.verdict, `${key}: verdict`).toBe(want[key].verdict);
    expect.soft(f.metrics[CONF(REST)], `${key}: confident`).toBe(want[key].confident);
    expect.soft(f.metrics[FAST(REST)], `${key}: fast`).toBe(true);
  }
  const conv = await h.waitScored(sc, t.conversation, 1);
  expect.soft(sc.fact('conversation.statuses', conv.map(r => r.trace_metrics_status).sort())).toEqual(['Pass']);
  const otlp = await h.waitScored(sc, t.otlp, 1, 120_000);
  expect(sc.fact('otlp.traces', otlp.length), 'the OTLP trace arrived').toBe(1);
  const o = sc.fact('otlp.scored', await h.traceMetricFacts(sc, otlp[0].trace_id));
  expect.soft(o).toMatchObject({ verdict: 'pass', spans: 5 });
  expect.soft(o.metrics[FAST('ai.agent.invoke')]).toBe(true);
  await sc.check('the traces list shows the refund turn', async () => {
    await sc.page.goto('/traces');
    await sc.page.getByRole('grid').waitFor({ timeout: 60_000 });
    await expect(sc.page.getByText('Please refund my order ORD-123456').first()).toBeVisible({ timeout: 30_000 });
  });
});

test('P2 trace list filters', core, async ({ sc }) => {
  const t = await h.sendProductionTraffic(sc);
  await h.waitScored(sc, t.conversation, 1);
  const labels = await sc.step('Filter drawer labels', () => h.traceFilterLabels(sc));
  expect.soft(sc.fact('drawer.environment', labels.environment)).toEqual(['Environment', 'Development', 'Staging', 'Production']);
  expect.soft(sc.fact('drawer.source', labels.source)).toEqual(['Source', 'Tests', 'Live']);
  expect.soft(sc.fact('drawer.evaluation', labels.evaluation)).toEqual(['Evaluation', 'Pass', 'Fail', 'Error']);
  sc.fact('drawer.conversation', labels.conversation);
  sc.fact('filters.before', labels.before);
  await sc.check('apply the last conversation chip', async () => {
    const chip = labels.conversation[labels.conversation.length - 1];
    const applied = sc.fact('apply.conversation', await h.applyTraceChip(sc, chip));
    const count = (label: string) => Number(label.match(/\d+/)?.[0] ?? 0);
    // Applying the drawer can also pin its time range, so the count rises by one or two.
    expect.soft(count(applied.button), 'the chip is applied').toBeGreaterThan(count(labels.before));
  });
  expect.soft(sc.fact('api.lowconf_in_fail_filter', (await h.tracesFor(sc, t.stub.lowconf, '&trace_metrics_status=Fail')).length)).toBe(1);
  expect.soft(sc.fact('api.refund_in_fail_filter', (await h.tracesFor(sc, t.stub.refund, '&trace_metrics_status=Fail')).length)).toBe(0);
});

test('P3 re-score a production window keeps history', core, async ({ sc }) => {
  const t = await h.sendProductionTraffic(sc);
  const ids: string[] = [];
  for (const cid of Object.values(t.stub)) {
    const traces = await h.waitScored(sc, cid, 1);
    if (traces[0]) ids.push(traces[0].trace_id);
  }
  expect(sc.fact('traces', ids.length)).toBe(3);
  const refused = await sc.api('POST', '/telemetry/rescore', { project_id: P(), trace_ids: ids, metric_ids: [seed.metrics.M3], dry_run: true });
  expect.soft(sc.fact('refused.status', refused.status), 'a metric that is not a trace metric is refused').toBe(422);
  const M4 = seed.metrics.M4;
  const before = h.prodResultRows(ids, M4);
  const dry = await sc.api('POST', '/telemetry/rescore', { project_id: P(), trace_ids: ids, metric_ids: [M4], dry_run: true });
  expect.soft(sc.fact('dry_run', { status: dry.status, matched: dry.body?.matched, turns: dry.body?.turns })).toEqual({ status: 200, matched: 3, turns: 3 });
  const r = await sc.api('POST', '/telemetry/rescore', { project_id: P(), trace_ids: ids, metric_ids: [M4] });
  expect.soft(sc.fact('rescore', { status: r.status, matched: r.body?.matched, creates_run: !!r.body?.test_run_id })).toEqual({ status: 200, matched: 3, creates_run: true });
  if (r.body?.task_id || r.body?.job_id) expect.soft(sc.fact('job', await sc.waitForJob(r.body.job_id ?? r.body.task_id))).toMatch(/success|complete/i);
  const after = sc.fact('rows', { before, after: h.prodResultRows(ids, M4) });
  expect.soft(after.after.rows, 'old rows kept next to the new ones').toBe(before.rows * 2);
  expect.soft(after.after.with_run, 'new rows belong to the re-score run').toBe(before.rows);
  expect.soft(sc.fact('after', await h.traceMetricFacts(sc, ids[0])).verdict).toBe('pass');
});

test('P4 trace view: results on turns and spans', core, async ({ sc }) => {
  const t = await h.sendProductionTraffic(sc);
  const id = (await h.waitScored(sc, t.stub.refund, 1))[0]?.trace_id;
  expect(id, 'the refund trace arrived').toBeTruthy();
  expect.soft(sc.fact('api', await h.traceMetricFacts(sc, id)).verdict).toBe('pass');
  expect.soft(sc.fact('view', await sc.step('Open the trace', () => h.traceViewFacts(sc, id))).verdict_icons).toBeGreaterThanOrEqual(1);
  await sc.check('root span evaluation', async () => {
    const root = sc.fact('root', await h.spanEvaluationFacts(sc, /endpoint_rest_invoke|invoke/i));
    expect.soft(root.text).toContain('2 of 2 checks passed');
  });
  await sc.check('tool span evaluation', async () => {
    expect.soft(sc.fact('tool', await h.spanEvaluationFacts(sc, /issue_refund/)).evaluation_tab).toBe(true);
  });
  await sc.check('a test drafted from the last turn of a given-history result keeps every turn', async () => {
    const GIVEN = 'P4 I was charged twice for ORD-123456.';
    const SENT = 'P4 please refund my order ORD-123456.';
    const sid = await h.createSet(sc, named('P4 given history'), [{
      ...h.question(SENT, { topic: 'Reliability › Refunds' }),
      turns: [{ input: GIVEN, reply: 'Sorry about that. I can refund one of the charges.' }, { input: SENT, expect: {} }],
    }]);
    const runId = await h.runSetByApi(sc, sid, seed.UT10.history_endpoint, { metrics: [h.metric('M3')] });
    expect.soft(sc.fact('given.run_status', await sc.waitForRun(runId))).toMatch(/complet/i);
    const made = await h.createTestFromResultTurn(sc, runId, /P4 /, 2, 'Reliability › Refunds');
    expect.soft(sc.fact('given.create_buttons', made.offered), 'no create button on the given turn').toEqual([2]);
    expect.soft(sc.fact('given.drawer', made.drawer)).toMatchObject({ kept_as_given: true });
    expect.soft(made.drawer.turns.length, 'the drawer holds both turns').toBe(2);
    const turns: any[] = made.saved?.turns ?? [];
    expect.soft(sc.fact('given.saved', turns.map(t => ({ input: clean(t.input), given: t.reply != null, expected: !!t.expect?.response })))).toEqual([
      { input: GIVEN, given: true, expected: false }, { input: SENT, given: false, expected: true },
    ]);
  });
});
