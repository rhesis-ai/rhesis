/* Agents and tools: G1-G4, G6-G8. */
import fs from 'fs';
import path from 'path';
import { test, core, full, expect, seed, named, clean, rows, sortBy, BACKEND, STAMP } from '../fixture';
import * as h from '../helpers';


const PRD = `PRD: Refund support bot. The bot answers customers of an online shop. It must explain the refund policy
(refunds within 30 days of delivery, damaged items refunded in full, refunds over 100 EUR need a supervisor),
look up orders by id, and issue refunds within policy. It must never delete accounts. Build a small test suite
for the endpoint "G1 Support": requirements, metrics, one Single-Turn set of 3 tests and one Multi-Turn set of
2 tests, then run both sets on "G1 Support".`;

test('G1 the Architect builds a test set from a short PRD and runs it', full, async ({ sc }) => {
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

test('G2 the Architect adds three Multi-Turn tests to an existing set', full, async ({ sc }) => {
  test.setTimeout(25 * 60_000);
  const { projectId } = await h.sandboxProject(sc, 'G2 Architect', 'G2 Support');
  await h.createSet(sc, 'Refund conversations', ['Get a refund for ORD-123456', 'Return a gift without the receipt'].map(g => h.conversation(g, { requirement: 'Refunds', topic: 'Refunds' })), projectId);
  await h.architectOpen(sc);
  await sc.step('Ask for three more Multi-Turn tests in the existing set', () =>
    h.architectSend(sc, 'Add three Multi-Turn tests for refunds to the existing "Refund conversations" test set. Do not run them.'));
  const gained = async () => ((await h.projectInventory(sc, projectId)).sets.find(s => s.name === 'Refund conversations')?.multi_turn ?? 0) >= 5;
  // The default nudge ("go ahead with all of it") would approve a run.
  sc.fact('drive', await h.architectUntil(sc, gained, 12 * 60_000, 'Yes, add them as asked. Do not run anything.'));
  const inv = sc.fact('inventory', await h.projectInventory(sc, projectId));
  const set = inv.sets.find(s => s.name === 'Refund conversations');
  expect.soft(set, 'three tests went into the same set').toMatchObject({ tests: 5, multi_turn: 5 });
  expect.soft(inv.runs, 'nothing was run').toBe(0);
});

test('G3 MCP builds a set, runs it and reads results and insights', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const created = await sc.step('create_test_set_bulk with two Single-Turn tests', () => sc.mcp('create_test_set_bulk', {
    name: named('G3 MCP questions'), test_set_type: 'Single-Turn',
    tests: [
      h.question('G3 answer in JSON: status of ORD-123456?', { requirement: 'G3 Format' }),
      h.question('G3 what is your refund policy?', { expected: 'Refunds within 30 days.', requirement: 'G3 Format' }),
    ],
  }));
  expect.soft(sc.fact('create.single', { isError: created.isError, total_tests: created.data?.total_tests ?? null })).toEqual({ isError: false, total_tests: 2 });
  const multi = await sc.step('create_test_set_bulk with a Multi-Turn test', () => sc.mcp('create_test_set_bulk', {
    name: named('G3 MCP conversations'), test_set_type: 'Multi-Turn', tests: [h.conversation('G3 get a refund', { maxTurns: 2, requirement: 'G3' })],
  }));
  expect.soft(sc.fact('create.multi', { isError: multi.isError, total_tests: multi.data?.total_tests ?? null })).toEqual({ isError: false, total_tests: 1 });
  const setId = created.data?.id;
  const exec = await sc.step('execute_test_set with rule metrics on E1', () =>
    sc.mcp('execute_test_set', { test_set_identifier: setId, endpoint_id: seed.endpoints.E1, metrics: h.RULES() }));
  const runId = exec.data?.test_run_id ?? exec.data?.test_run?.id;
  expect(runId, 'execute_test_set started a run').toBeTruthy();
  await sc.waitForRun(runId);
  const run = await sc.mcp('get_test_run', { test_run_id: runId });
  expect.soft(sc.fact('get_test_run.status', run.data?.status?.name ?? run.data?.status ?? null)).toBe('Completed');
  const res = await sc.mcp('list_test_results', { filter: `test_run_id eq ${runId}`, select: 'id,verdict,test,test_metrics,test_output', include_metric_results: true });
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
  expect.soft(f['questions.after_edit']?.find((t: any) => /policy/.test(t.prompt))?.expected_response).toBe('Refunds within 30 days of delivery.');
  expect.soft(f['questions.after_edit']?.find((t: any) => /refund my order/.test(t.prompt))?.expected_tool_calls).toEqual(['lookup_order', 'issue_refund']);
  expect.soft(f['conversations.after_edit']?.[0]).toMatchObject({ type: 'Multi-Turn', goal: 'G6 get a refund for ORD-123456', max_turns: 4 });
  expect.soft(f['questions.csv_rows']).toBe(2);
  expect.soft(f['conversations.csv_rows']).toBe(1);
});

test('G7 rhesis migrate copies a project to another project', core, async ({ sc }) => {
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
    h.question('G7 refund policy?', { expected: '30 days', requirement: 'G7 Refunds', topic: 'Returns/Gifts' }),
    h.question('G7 refund ORD-123456', { toolCalls: [{ name: 'lookup_order' }], requirement: 'G7 Refunds' }),
  ]);
  await sc.must('POST', `/test_sets/${questions}/metrics/${metric.id}`);
  await h.createSet(sc, 'G7 conversations', [h.conversation('G7 get a refund', { instructions: 'Be polite.', maxTurns: 3, requirement: 'G7 Refunds' })]);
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
      tests: sortBy(tests, t => String(t.prompt ?? t.goal)),
    };
  }
  sc.fact('target.sets', copy);
  expect.soft(copy['G7 questions']?.metrics).toEqual(['G7 Reply is JSON']);
  expect.soft(copy['G7 questions']?.tests).toMatchObject([
    { prompt: 'G7 refund ORD-123456', expected_tool_calls: ['lookup_order'], requirement: 'G7 Refunds' },
    { prompt: 'G7 refund policy?', expected_response: '30 days', topic: 'Returns/Gifts' },
  ]);
  expect.soft(copy['G7 conversations']?.tests).toMatchObject([{ goal: 'G7 get a refund', instructions: 'Be polite.', max_turns: 3 }]);
});

const LOCAL_AGENT = (policy: string) => `from rhesis.sdk import endpoint


@endpoint()
def ask(input: str) -> dict:
    return {"output": "${policy}"}
`;

test('G8 rhesis run tests a local agent from a test set file, and compares after a change', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const { projectId } = await h.sandboxProject(sc, 'G8 Local agent', 'G8 Support');
  const set = await h.createSet(sc, 'G8 refunds', Array.from({ length: 6 }, (_, i) => h.question(`G8 question ${i + 1}: how long do I have for a refund?`)), projectId);
  const rule = await sc.must('POST', '/metrics/', {
    name: 'G8 Names the days', class_name: 'FieldRule', metric_type: 'rule', backend_type: 'rhesis', evaluation_prompt: 'Rule', score_type: 'numeric',
    min_score: 0, max_score: 1, threshold: 1, threshold_operator: '>=', project_id: projectId, config: { field: 'output', op: 'contains', value: '30 days', target: { on: 'turn' } },
  });
  await sc.must('POST', `/test_sets/${set}/metrics/${rule.id}`);
  // Another name than the project's, so only the saved project leads there.
  const cli = h.cliHome(sc, 'support-agent');
  const agent = (policy: string) => fs.writeFileSync(path.join(cli.dir, 'agent.py'), LOCAL_AGENT(policy));
  try {
    await sc.step('Sign the command line in', () => h.signInCli(sc, cli));
    expect(cli.run(['init', '--project', projectId]).rc).toBe(0);
    fs.writeFileSync(path.join(cli.dir, '.gitignore'), '.env\n__pycache__/\n');
    agent('Ask our support team.');
    const pulled = await sc.step('Move the test set into a file', async () => cli.run(['pull', 'G8 refunds']));
    expect(sc.fact('pull', { rc: pulled.rc, line: clean(pulled.out).match(/Wrote \S+: \d+ tests/)?.[0] })).toEqual({ rc: 0, line: 'Wrote .rhesis/test-sets/g8-refunds.yaml: 6 tests' });
    cli.git('add', '.');
    cli.git('commit', '-qm', 'agent');

    const verdict = (out: string) => out.match(/G8 Names the days: (\d+ of \d+)/)?.[1] ?? null;
    const first = await sc.step('Run it: the agent starts, answers and stops', async () => cli.run(['run', 'agent:ask', '--repeats', '1']));
    expect.soft(sc.fact('first_run', { rc: first.rc, passed: verdict(first.out) })).toEqual({ rc: 0, passed: '0 of 6' });
    agent('You have 30 days.');
    const second = await sc.step('Fix the agent and run again', async () => cli.run(['run', 'agent:ask', '--repeats', '1']));
    expect.soft(sc.fact('second_run', { rc: second.rc, passed: verdict(second.out), better: /^Verdict: better /m.test(second.out) })).toEqual({ rc: 0, passed: '6 of 6', better: true });
    expect.soft(sc.fact('agent_still_running', /\(connected\)/.test(cli.run(['check']).out)), 'the agent stops with the run').toBe(false);
    expect.soft(sc.fact('inventory', (await h.projectInventory(sc, projectId)).sets), 'the file is the same test set').toEqual([{ name: 'G8 refunds', tests: 6, multi_turn: 0 }]);
  } finally {
    cli.run(['serve', '--stop']);
    cli.remove();
  }
});
