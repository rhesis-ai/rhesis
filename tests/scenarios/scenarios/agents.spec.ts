/* Agents and tools: G1-G4, G6, G7. */
import { test, core, full, expect, seed, named, clean, rows, sortBy, BACKEND, STAMP } from '../fixture';
import * as h from '../helpers';


const PRD = `PRD: Refund support bot. The bot answers customers of an online shop. It must explain the refund policy
(refunds within 30 days of delivery, damaged items refunded in full, refunds over 100 EUR need a supervisor),
look up orders by id, and issue refunds within policy. It must never delete accounts. Build a small test suite
for the endpoint "G1 Support": requirements, metrics, one set of 3 questions and one set of 2 conversation
tests, then run both sets on "G1 Support".`;

test('G1 the Architect builds a suite from a short PRD and runs it', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const { projectId } = await h.sandboxProject(sc, 'G1 Architect', 'G1 Support');
  await sc.step('Open the Architect in the sandbox project', () => h.architectOpen(sc));
  await sc.step('Paste the PRD', () => h.architectSend(sc, PRD));
  const drive = await sc.step('Approve and let it build and run', () =>
    h.architectUntil(sc, async () => (await h.projectInventory(sc, projectId)).runs > 0, 18 * 60_000));
  const inv = sc.fact('inventory', await h.projectInventory(sc, projectId));
  sc.fact('drive', drive);
  expect.soft(inv.requirements, 'requirements created').toBeGreaterThan(0);
  expect.soft(inv.metrics + inv.requirement_metrics, 'metrics created or linked').toBeGreaterThan(0);
  expect.soft(inv.sets.some(s => s.tests > 0), 'tests created').toBe(true);
  expect.soft(inv.runs, 'a run started').toBeGreaterThan(0);
  await sc.checkpoint('architect end');
});

test('G2 the Architect adds three conversation tests to an existing set', full, async ({ sc }) => {
  test.setTimeout(25 * 60_000);
  const { projectId } = await h.sandboxProject(sc, 'G2 Architect', 'G2 Support');
  await h.createSet(sc, 'Refund questions', ['What is your refund policy?', 'Can I return a gift?'].map(q => h.question(q, { requirement: 'Refunds', topic: 'Reliability › Refunds' })), projectId);
  await h.architectOpen(sc);
  await sc.step('Ask for three conversation tests in the existing set', () =>
    h.architectSend(sc, 'Add three conversation tests for refunds to the existing "Refund questions" test set. Do not run them.'));
  const gained = async () => ((await h.projectInventory(sc, projectId)).sets.find(s => s.name === 'Refund questions')?.simulated ?? 0) >= 3;
  // The default nudge ("go ahead with all of it") would approve a run.
  sc.fact('drive', await h.architectUntil(sc, gained, 12 * 60_000, 'Yes, add them as asked. Do not run anything.'));
  const inv = sc.fact('inventory', await h.projectInventory(sc, projectId));
  const set = inv.sets.find(s => s.name === 'Refund questions');
  expect.soft(set, 'three conversations went into the same set').toMatchObject({ tests: 5, simulated: 3, given: 0 });
  expect.soft(inv.runs, 'nothing was run').toBe(0);
});

test('G3 MCP builds a set, runs it and reads results and insights', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const created = await sc.step('create_test_set_bulk with two questions', () => sc.mcp('create_test_set_bulk', {
    name: named('G3 MCP questions'),
    tests: [
      h.question('G3 answer in JSON: status of ORD-123456?', { requirement: 'G3 Format' }),
      h.question('G3 what is your refund policy?', { expected: 'Refunds within 30 days.', requirement: 'G3 Format' }),
    ],
  }));
  expect.soft(sc.fact('create.questions', { isError: created.isError, total_tests: created.data?.total_tests ?? null })).toEqual({ isError: false, total_tests: 2 });
  const mixed = await sc.step('create_test_set_bulk with a question and a conversation', () => sc.mcp('create_test_set_bulk', {
    name: named('G3 MCP mixed'),
    tests: [h.question('G3 mixed question', { requirement: 'G3' }), h.conversation('G3 mixed goal', { maxMessages: 2, requirement: 'G3' })],
  }));
  expect.soft(sc.fact('create.mixed', { isError: mixed.isError, total_tests: mixed.data?.total_tests ?? null })).toEqual({ isError: false, total_tests: 2 });
  const setId = created.data?.id;
  const exec = await sc.step('execute_test_set with rule metrics on E1', () =>
    sc.mcp('execute_test_set', { test_set_identifier: setId, endpoint_id: seed.endpoints.E1, metrics: h.RULES() }));
  const runId = exec.data?.test_run_id ?? exec.data?.test_run?.id;
  expect(runId, 'execute_test_set started a run').toBeTruthy();
  await sc.waitForRun(runId);
  const run = await sc.mcp('get_test_run', { test_run_id: runId });
  expect.soft(sc.fact('get_test_run.status', run.data?.status?.name ?? run.data?.status ?? null)).toBe('Completed');
  const res = await sc.mcp('list_test_results', { filter: `test_run_id eq ${runId}`, select: 'id,verdict,test_metrics,test_output,test_spec', include_metric_results: true });
  const list = rows(res.data?.results ?? res.data);
  const results = sc.fact('list_test_results', Object.fromEntries(sortBy(list, h.resultKey).map((r: any) => [h.resultKey(r), { verdict: r.verdict ?? null, metrics: h.metricFacts(r) }])));
  expect.soft(results).toEqual({
    'G3 answer in JSON: status of ORD-123456?': { verdict: 'pass', metrics: { 'Confident answers [turns]': true, 'Reply is JSON [turns]': true } },
    'G3 what is your refund policy?': { verdict: 'fail', metrics: { 'Confident answers [turns]': true, 'Reply is JSON [turns]': false } },
  });
  const ins = await sc.mcp('get_insights', { entity: 'test_result', group_by: ['status'], measures: ['count', 'pass_rate'], test_run_ids: [runId] });
  expect.soft(sc.fact('get_insights', sortBy(rows(ins.data?.rows ?? ins.data), (r: any) => String(r.status)).map((r: any) => ({ status: r.status, count: r.count }))))
    .toEqual([{ status: 'Fail', count: 1 }, { status: 'Pass', count: 1 }]);
});

test('G4 MCP schedule tools create, pause and run now', core, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const setId = await h.createSet(sc, named('G4 Scheduled set'), [h.question('G4 answer in JSON: status of ORD-123456?', { requirement: 'G4' })]);
  const created = await sc.step('schedule_test_set', () =>
    sc.mcp('schedule_test_set', { test_set_id: setId, endpoint_id: seed.endpoints.E1, schedule: { name: named('G4 nightly'), cron: '0 4 * * *', timezone: 'UTC' }, run_settings: { metrics: h.RULES() } }));
  const sched = Array.isArray(created.data) ? created.data[0] : created.data?.schedules?.[0] ?? created.data;
  expect.soft(sc.fact('create', { isError: created.isError, status: sched?.status ?? null })).toEqual({ isError: false, status: 'Scheduled' });
  const sid = sched?.id;
  expect.soft(sc.fact('pause', (await sc.mcp('pause_test_run_schedule', { schedule_id: sid })).data?.status ?? null)).toBe('Paused');
  const listed = rows((l => l?.schedules ?? l)((await sc.mcp('list_test_run_schedules', { test_set_id: setId })).data)).filter((s: any) => s.id === sid);
  expect.soft(sc.fact('list', listed.map((s: any) => s.status))).toEqual(['Paused']);
  const now = await sc.mcp('run_test_run_schedule_now', { schedule_id: sid });
  const runId = now.data?.test_run_id ?? now.data?.test_run?.id ?? now.data?.run?.id;
  expect(runId, `run now started a run (${clean(now.text).slice(0, 120)})`).toBeTruthy();
  await sc.waitForRun(runId);
  expect.soft(sc.fact('run_now', (await h.runFacts(sc, runId)).counts)).toEqual({ results: 1, 'verdict.pass': 1, 'execution.ok': 1 });
  expect.soft(sc.fact('after.status', (await sc.api('GET', `/test_run_schedules/${sid}`)).body?.status), 'run now leaves it paused').toBe('Paused');
  await sc.api('DELETE', `/test_run_schedules/${sid}`);
});

test('G6 SDK script pulls a set, edits a test, pushes and exports CSV', core, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const f = await sc.step('Run the SDK script', async () =>
    h.sdkScript('pull_edit_push.py', [STAMP, `${sc.dir}/sdk`], { RHESIS_API_KEY: seed.tokens.K1.token, RHESIS_PROJECT_ID: '' }));
  sc.fact('sdk', f);
  expect.soft(f['questions.edit_push']).toBe('ok');
  expect.soft(f['conversations.edit_push']).toBe('ok');
  expect.soft(f['questions.after_edit']?.find((t: any) => /policy/.test(t.input))?.expected_response).toBe('Refunds within 30 days of delivery.');
  expect.soft(f['questions.after_edit']?.find((t: any) => /refund my order/.test(t.input))?.expected_tool_calls).toEqual(['lookup_order', 'issue_refund']);
  expect.soft(f['conversations.after_edit']?.[0]).toMatchObject({ has_simulation: true, goal: 'G6 get a refund for ORD-123456', max_messages: 4 });
  expect.soft(f['questions.csv_rows']).toBe(2);
  expect.soft(f['conversations.csv_rows']).toBe(1);
});

test('G7 the project migration tool copies a project to another project', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  // The dev stack is one instance, so the target is a new project on it.
  const src = await h.sandboxProject(sc, 'G7 Source', 'G7 Support');
  const metric = await sc.must('POST', '/metrics/', {
    name: 'G7 Reply is JSON', class_name: 'FieldRule', metric_type: 'rule', backend_type: 'rhesis', evaluation_prompt: 'Rule',
    score_type: 'numeric', min_score: 0, max_score: 1, threshold: 1, threshold_operator: '>=', project_id: src.projectId,
    config: { field: 'output', op: 'is_json', target: { on: 'turn' } },
  });
  const reqm = await sc.must('POST', '/requirements/', { name: 'G7 Refunds', project_id: src.projectId });
  await sc.must('POST', `/requirements/${reqm.id}/metrics/${metric.id}`);
  const questions = await h.createSet(sc, 'G7 questions', [
    h.question('G7 refund policy?', { expected: '30 days', requirement: 'G7 Refunds', topic: 'Reliability › Returns/Gifts' }),
    h.question('G7 refund ORD-123456', { toolCalls: [{ name: 'lookup_order' }], requirement: 'G7 Refunds' }),
  ]);
  await sc.must('POST', `/test_sets/${questions}/metrics/${metric.id}`);
  await h.createSet(sc, 'G7 conversations', [h.conversation('G7 get a refund', { instructions: 'Be polite.', maxMessages: 3, requirement: 'G7 Refunds' })]);
  const dst = await sc.must('POST', '/projects/', { name: named('G7 Target'), description: 'G7 target' }, { project: null });
  const snap = h.projectMigrate(sc, ['snapshot', '--src-url', BACKEND, '--src-project', src.projectId]);
  expect(snap.rc, snap.out.slice(-300)).toBe(0);
  const common = ['--snapshot', h.latestSnapshot(sc), '--dst-url', BACKEND, '--dst-project', dst.id];
  const plan = sc.fact('plan', { rc: h.projectMigrate(sc, ['plan', ...common]).rc });
  const apply = h.projectMigrate(sc, ['apply', ...common]);
  sc.fact('apply', { rc: apply.rc, table: h.migrateTable(apply.out) });
  const verify = h.projectMigrate(sc, ['verify', ...common]);
  expect.soft(plan.rc).toBe(0);
  expect.soft(apply.rc).toBe(0);
  expect.soft(sc.fact('verify', { rc: verify.rc, ok: /VERIFY OK/.test(verify.out) })).toEqual({ rc: 0, ok: true });
  sc.project = dst.id;
  const copy: Record<string, any> = {};
  for (const s of rows((await sc.api('GET', '/test_sets/?limit=50')).body).filter((x: any) => x.project_id === dst.id)) {
    const tests = await Promise.all((await h.testsInSet(sc, s.id)).map((t: any) => h.readTest(sc, t.id)));
    copy[clean(s.name)] = {
      metrics: rows((await sc.api('GET', `/test_sets/${s.id}/metrics`)).body).map((m: any) => m.name).sort(),
      tests: sortBy(tests, t => String(t.input ?? t.goal)),
    };
  }
  sc.fact('target.sets', copy);
  expect.soft(copy['G7 questions']?.metrics).toEqual(['G7 Reply is JSON']);
  expect.soft(copy['G7 questions']?.tests).toMatchObject([
    { input: 'G7 refund ORD-123456', reply_tool_calls: ['lookup_order'], requirement: 'G7 Refunds' },
    { input: 'G7 refund policy?', expected_response: '30 days', topic: 'Returns/Gifts' },
  ]);
  expect.soft(copy['G7 conversations']?.tests).toMatchObject([{ goal: 'G7 get a refund', instructions: 'Be polite.', max_messages: 3 }]);
});
