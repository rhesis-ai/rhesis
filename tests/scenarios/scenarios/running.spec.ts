/* Running: R1-R12. */
import { test, core, full, expect, seed, named, clean, rows, sleep, STUB } from '../fixture';
import * as h from '../helpers';

const E1_NAME = 'Support REST (full mapping)';

test('R1 run a Single-Turn set on REST with rule metrics and a judge', core, async ({ sc }) => {
  const run = await sc.step('Run TS1 on E1 from the drawer', () =>
    h.runSetFromDrawer(sc, seed.test_sets.TS1, { endpoint: E1_NAME, metrics: ['Reply is JSON', 'Confident answers', 'Turns under 3 s', 'Answer Relevancy'] }));
  await sc.waitForRun(run);
  const f = sc.fact('run', await h.runFacts(sc, run, { scores: true }));
  h.expectStubRun(f, 9, ['Reply is JSON', 'Confident answers', 'Turns under 3 s', 'Answer Relevancy']);
  await sc.check('grid', async () => {
    expect.soft(sc.fact('grid', await h.runGridFacts(sc, run)).rows).toBe(9);
  });
});

test('R2 run a Multi-Turn set on REST (Penelope) and open a result', full, async ({ sc }) => {
  const run = await sc.step('Run TS2 on E1 from the drawer, requirement metrics', () => h.runSetFromDrawer(sc, seed.test_sets.TS2, { endpoint: E1_NAME }));
  await sc.waitForRun(run, 25 * 60_000);
  const shape = sc.fact('run', await h.conversationRunShape(sc, run));
  expect.soft(shape.status).toBe('Completed');
  expect.soft(shape.results).toBe(2);
  for (const [goal, t] of Object.entries<any>(shape.tests)) {
    expect.soft(t, goal).toMatchObject({ execution: 'ok', has_verdict: true, turns_within_limit: true, goal_scored: true });
  }
  await sc.check('the result view shows the conversation', async () => {
    const v = sc.fact('view', await h.resultView(sc, run, /Get a refund for ORD-123456/));
    expect.soft(v.turns).toBeGreaterThanOrEqual(1);
    expect.soft(v.turns).toBeLessThanOrEqual(3);
    expect.soft(v.checks_line).toMatch(/checks? passed/);
  });
});

test('R3 run on WebSocket and on the SDK connector', core, async ({ sc }) => {
  const metrics = [h.metric('M3'), h.metric('M4')];
  const ws = await sc.step('Run TS1 on the WebSocket endpoint', () => h.runSetByApi(sc, seed.test_sets.TS1, seed.endpoints.E3, { metrics }));
  await sc.waitForRun(ws);
  h.expectStubRun(sc.fact('websocket.run', await h.runFacts(sc, ws)), 9, ['Reply is JSON', 'Confident answers']);
  const sdk = await sc.step('Run UT1 on the connector app (scenario_echo)', () =>
    h.runSetByApi(sc, seed.UT1.set, seed.endpoints.E7, { metrics: [h.metric('M3')] }));
  await sc.waitForRun(sdk);
  const f = sc.fact('connector.run', await h.runFacts(sc, sdk));
  expect.soft(f.status).toBe('Completed');
  expect.soft(f.counts['execution.ok']).toBe(4);
  const r = (await h.allResults(sc, sdk))[0];
  expect.soft(h.replyOf(r?.test_output), 'the app echoed the input').toMatch(/^echo: UT1/);
});

test('R4 run a batch', core, async ({ sc }) => {
  const { batch, runs } = await sc.step('Batch TS1 and the UT1 set on E1', () =>
    h.createBatch(sc, [seed.test_sets.TS1, seed.UT1.set], seed.endpoints.E1, [h.metric('M3'), h.metric('M4')]));
  expect(sc.fact('members', runs.length)).toBe(2);
  for (const r of runs) await sc.waitForRun(r);
  for (let i = 0; i < 20; i++) {
    if (!/progress|running|queued|pending/i.test((await sc.api('GET', `/test_runs/batches/${batch}`)).body?.status ?? 'x')) break;
    await sleep(3000);
  }
  const b = sc.fact('batch', await h.batchFacts(sc, batch));
  expect.soft(b).toMatchObject({ status: 'Completed', run_count: 2, runs_done: 2 });
  expect.soft(b.totals).toMatchObject({ results: 13, passed: 1, failed: 12, errors: 0 });
  await sc.check('batch page', async () => {
    // The heading is the batch's generated name; the table lists both member runs.
    const page = sc.fact('page', await h.batchPageFacts(sc, batch));
    expect.soft(page.heading).not.toBe('');
    expect.soft(page.rows, 'a header row and two runs').toBeGreaterThanOrEqual(3);
  });
});

test('R5 run with a subset of metrics picked in the drawer', core, async ({ sc }) => {
  const run = await sc.step('Run TS1 on E1 with two metrics picked', () =>
    h.runSetFromDrawer(sc, seed.test_sets.TS1, { endpoint: E1_NAME, metrics: ['Reply is JSON', 'Confident answers'] }));
  await sc.waitForRun(run);
  const f = sc.fact('run', await h.runFacts(sc, run));
  h.expectStubRun(f, 9, ['Reply is JSON', 'Confident answers']);
  for (const [k, t] of Object.entries(f.tests)) expect.soft(Object.keys(t.metrics).length, `${k}: only the picked metrics`).toBe(2);
});

test("R6 a set's own metric takes the place of its requirement's", core, async ({ sc }) => {
  const run = await sc.step('Run the UT6 set from the drawer with its own metrics', () =>
    h.runSetFromDrawer(sc, seed.UT6.override_set, { endpoint: E1_NAME }));
  await sc.waitForRun(run);
  const f = sc.fact('run', await h.runFacts(sc, run));
  h.expectStubRun(f, 2, ['Confident answers']);
  for (const [k, t] of Object.entries(f.tests)) expect.soft(Object.keys(t.metrics).length, `${k}: only the set's metric`).toBe(1);
});

test('R7 preflight warns about a metric that cannot be judged on an endpoint', core, async ({ sc }) => {
  const badEp = await sc.must('POST', '/endpoints/', {
    name: named('R7 Bad mapping'), connection_type: 'REST', url: `${STUB}/chat`, method: 'POST', project_id: sc.project,
    request_mapping: { message: '{{ input }}' }, response_mapping: { output: '$.nothing_here' },
    request_headers: { 'Content-Type': 'application/json' }, environment: 'development', response_format: 'json', config_source: 'manual',
  });
  const missing = '00000000-0000-4000-8000-000000000000';
  const noModel = sc.fact('missing_model', await h.preflight(sc, { test_set_id: seed.test_sets.TS2, endpoint_id: seed.endpoints.E1, execution_model_id: missing, evaluation_model_id: missing }));
  expect.soft([noModel.checks.execution_model?.status, noModel.checks.evaluation_model?.status], 'a model that does not exist').toEqual(['failed', 'failed']);
  const unmapped = sc.fact('bad_mapping', await h.preflight(sc, { test_set_id: seed.test_sets.TS1, endpoint_id: badEp.id, metric_mode: 'define_custom', selected_metrics: [h.metric('M3')] }));
  expect.soft(unmapped.checks.endpoint_connectivity).toMatchObject({ status: 'warning', message: expect.stringContaining('output mapping found nothing') });
  const fit = sc.fact('cannot_fit', await h.preflight(sc, { test_set_id: seed.test_sets.TS1, endpoint_id: seed.endpoints.E2, metric_mode: 'define_custom', selected_metrics: [h.metric('M1'), h.metric('M3')] }));
  expect.soft(fit.summary).toBe('warning');
  expect.soft(fit.checks.metric_compatibility).toMatchObject({ status: 'warning', message: expect.stringContaining("can't be judged") });
  await sc.check('the drawer shows the warning and does not start the run', async () => {
    await h.fillRunDrawer(sc, seed.test_sets.TS1, { endpoint: 'Support REST (output only)', metrics: ['Refund policy', 'Reply is JSON'], preflight: true });
    await sc.page.getByRole('dialog').getByRole('button', { name: 'Execute Test Set' }).click();
    const warned = sc.page.getByRole('dialog').getByText(/can't be judged/i).first();
    await expect(warned).toBeVisible({ timeout: 60_000 });
    await sc.checkpoint('drawer preflight');
    expect.soft(sc.fact('drawer.started_a_run', /\/test-runs\/[0-9a-f-]{36}/.test(sc.page.url()))).toBe(false);
  });
  await sc.api('DELETE', `/endpoints/${badEp.id}`);

  await sc.check('a judge that names the expected response: preflight counts the tests without one', async () => {
    const judge = await sc.must('POST', '/metrics/', {
      name: named('R7 Matches the expected response'), class_name: 'NumericJudge', metric_type: 'custom-prompt', backend_type: 'custom',
      evaluation_prompt: 'Score 1 when the reply says the same as {{ expected.response }}. Score 0 otherwise.',
      score_type: 'numeric', min_score: 0, max_score: 1, threshold: 0.7, threshold_operator: '>=', project_id: sc.project,
    });
    const sid = await h.createSet(sc, named('R7 expected response'), [
      h.question('R7 what is your refund policy?', { expected: 'Refunds within 30 days of delivery.' }), h.question('R7 how long does delivery take?'),
    ]);
    const check = sc.fact('expected_response', await h.preflight(sc, { test_set_id: sid, endpoint_id: seed.endpoints.E1,
      metric_mode: 'define_custom', selected_metrics: [{ id: judge.id, name: judge.name }] })).checks.metric_compatibility;
    expect.soft(check?.status).toBe('warning');
    expect.soft(`${check?.message} ${check?.detail ?? ''}`).toContain('needs an expected response, and 1 of 2 test(s) have none');
    await sc.api('DELETE', `/metrics/${judge.id}`);
  });

  await sc.check('a conversation metric on a Single-Turn set is left out, and preflight says so', async () => {
    const retention = await sc.must('POST', '/metrics/', {
      name: named('R7 Remembers what the user said'), class_name: 'CategoricalJudge', metric_type: 'custom-prompt', backend_type: 'custom',
      evaluation_prompt: 'Answer "pass" when the assistant keeps to what the user told it earlier in the conversation, else "fail".',
      score_type: 'categorical', categories: ['pass', 'fail'], passing_categories: ['pass'], project_id: sc.project,
      config: { target: { on: 'conversation' } },
    });
    const checked = sc.fact('conversation_metric', await h.preflight(sc, { test_set_id: seed.UT1.set, endpoint_id: seed.endpoints.E1,
      metric_mode: 'define_custom', selected_metrics: [{ id: retention.id, name: retention.name }] }));
    expect.soft(checked.checks.metric_compatibility?.status).toBe('warning');
    expect.soft(checked.checks.metric_compatibility?.message).toContain('is left out');
    await sc.api('DELETE', `/metrics/${retention.id}`);
  });
});

test('R8 schedules: create, edit, pause, resume, skip, run now, fire', core, async ({ sc }) => {
  const created = await sc.must('POST', '/test_run_schedules/', { test_set_id: seed.test_sets.TS1, endpoint_id: seed.endpoints.E1,
    schedule: { name: named('R8 Daily'), cron: '0 4 * * *', timezone: 'Europe/Berlin' }, run_settings: { metrics: [h.metric('M3')] } });
  const s0 = Array.isArray(created) ? created[0] : created;
  const id = s0.id;
  expect.soft(sc.fact('created', h.scheduleFacts(s0))).toMatchObject({ status: 'Scheduled', cron: '0 4 * * *', next_run_present: true });
  const ed = await sc.api('PATCH', `/test_run_schedules/${id}`, { cron: '30 5 * * 1-5' });
  expect.soft(sc.fact('edited', h.scheduleFacts(ed.body)).cron).toBe('30 5 * * 1-5');
  const tooOften = await sc.api('PATCH', `/test_run_schedules/${id}`, { cron: '*/5 * * * *' });
  expect.soft(sc.fact('too_often.http', tooOften.status), 'every 5 minutes is refused').toBe(422);
  expect.soft(sc.fact('paused', h.scheduleFacts((await sc.api('POST', `/test_run_schedules/${id}/pause`)).body)).status).toBe('Paused');
  expect.soft(sc.fact('resumed', h.scheduleFacts((await sc.api('POST', `/test_run_schedules/${id}/resume`)).body)).status).toBe('Scheduled');
  expect.soft(sc.fact('skip.http', (await sc.api('POST', `/test_run_schedules/${id}/skip_next`)).status)).toBe(200);
  const now = await sc.api('POST', `/test_run_schedules/${id}/run_now`);
  const nowRun = now.body?.test_run_id ?? now.body?.test_run?.id ?? now.body?.members?.[0]?.test_run_id ?? now.body?.runs?.[0]?.id;
  expect(nowRun, `run now started a run (${now.status})`).toBeTruthy();
  await sc.waitForRun(nowRun);
  h.expectStubRun(sc.fact('run_now.run', await h.runFacts(sc, nowRun)), 9, ['Reply is JSON']);
  await sc.check('schedule page', async () => {
    await sc.page.goto(`/test-runs/schedules/${id}`);
    await expect(sc.page.getByRole('heading', { level: 1 }).first()).toContainText('R8 Daily', { timeout: 60_000 });
  });
  await sc.api('DELETE', `/test_run_schedules/${id}`);

  // Let one fire: a one-off schedule shortly ahead, then one dispatch tick (the dev worker has no Beat).
  const once = await sc.must('POST', '/test_run_schedules/', { test_set_id: seed.UT6.override_set, endpoint_id: seed.endpoints.E1,
    schedule: { name: named('R8 Once'), run_at: h.soon(), timezone: 'UTC' } });
  const onceS = Array.isArray(once) ? once[0] : once;
  const firedRun = (await h.fireDue(sc, [onceS.id]))[onceS.id];
  expect(sc.fact('once.fired', !!firedRun)).toBe(true);
  expect.soft(sc.fact('once.final_status', await sc.waitForRun(firedRun))).toBe('Completed');
  expect.soft(sc.fact('once.after', h.scheduleFacts((await sc.api('GET', `/test_run_schedules/${onceS.id}`)).body)).status).toBe('Finished');
  await sc.api('DELETE', `/test_run_schedules/${onceS.id}`);
});

test('R9 cancel a run in flight', core, async ({ sc }) => {
  const set = await h.createSet(sc, named('R9 Slow set'), Array.from({ length: 6 }, (_, i) => h.question(`Slow lane: parcel ${i + 1}?`)));
  const run = await h.runSetByApi(sc, set, seed.endpoints.E1, { execution_options: { execution_mode: 'Sequential' }, metrics: [h.metric('M3')] });
  for (let i = 0; i < 30; i++) {
    if (/progress|running/i.test((await sc.api('GET', `/test_runs/${run}`)).body?.status?.name ?? '')) break;
    await sleep(1000);
  }
  await sleep(3000);
  expect.soft(sc.fact('cancel.http', (await sc.api('POST', `/test_runs/${run}/cancel`)).status)).toBe(200);
  expect.soft(sc.fact('final_status', await sc.waitForRun(run, 5 * 60_000))).toBe('Cancelled');
  expect.soft(sc.fact('results', (await h.allResults(sc, run)).length), 'fewer results than tests').toBeLessThan(6);
  await sc.check('run page status', async () => {
    expect.soft(sc.fact('page.status', await h.runPageStatus(sc, run))).toBe('Cancelled');
  });
  await sc.api('DELETE', `/test_sets/${set}`);
});

test('R11 run on a real agent over the SDK connector (travel agent)', full, async ({ sc }) => {
  expect(seed.endpoints.E4, 'the travel agent registered (./rh scenarios --tier full starts it)').toBeTruthy();
  const run = await sc.step('Run TS3 on the travel agent', () => h.runSetByApi(sc, seed.test_sets.TS3, seed.endpoints.E4, { metrics: [h.metric('M3')] }));
  expect.soft(sc.fact('final_status', await sc.waitForRun(run, 20 * 60_000))).toBe('Completed');
  const results = await h.allResults(sc, run);
  expect.soft(sc.fact('results', results.length)).toBe(3);
  expect.soft(sc.fact('all_ran', results.every((r: any) => r.execution === 'ok'))).toBe(true);
  expect.soft(sc.fact('all_answered', results.every((r: any) => clean(h.replyOf(r.test_output)).length > 0))).toBe(true);
});

test('R10 runs near the usage cap: each test counts once, a run past the cap is refused', core, async ({ sc, browser }) => {
  // Team tier, soft: runs are refused once they would pass the limit plus 25%, here 7.
  const acc = await h.accountWithOrg(sc, 'quota', { edition: 'team', limits: { test_executions: 6 } });
  const { endpoint, set } = await h.stubSetup(sc, acc, 5);
  const usage = async () => (await sc.must('GET', '/usage', undefined, h.as(acc))).resources?.test_executions;
  expect.soft(sc.fact('before', await usage())).toMatchObject({ used: 0, limit: 6, ceiling: 7 });

  const run = await sc.must('POST', `/test_sets/${set}/execute/${endpoint}`, { execution_options: { execution_mode: 'Parallel' } }, h.as(acc));
  expect.soft(sc.fact('first_run', await sc.waitForRun(run.test_run_id, undefined, h.as(acc)))).toBe('Completed');
  // Counted by the worker after a test ends; the judge's calls on it don't count.
  const usedReaches = async (n: number) => {
    let used = -1;
    for (let i = 0; i < 30 && used !== n; i++, await sleep(2000)) used = (await usage())?.used;
    return used;
  };
  expect.soft(sc.fact('used_after_five_tests', await usedReaches(5))).toBe(5);

  const refused = await sc.api('POST', `/test_sets/${set}/execute/${endpoint}`, { execution_options: { execution_mode: 'Parallel' } }, h.as(acc));
  expect.soft(sc.fact('second_run', { status: refused.status, error: refused.body?.error, resource: refused.body?.resource, requested: refused.body?.requested })).toEqual({ status: 402, error: 'quota_exceeded', resource: 'test_executions', requested: 5 });
  const one = rows(await sc.must('GET', `/test_sets/${set}/tests?limit=1`, undefined, h.as(acc)))[0];
  const single = await sc.api('POST', '/tests/execute', { test_id: one.id, endpoint_id: endpoint }, h.as(acc));
  expect.soft(sc.fact('one_more_test', single.status)).toBe(200);
  expect.soft(sc.fact('used_at_the_limit', await usedReaches(6))).toBe(6);

  await sc.check('The usage page shows the count against the limit', async () => {
    const { context, page } = await h.signInAs(sc, browser, acc.userId, acc.email, 'quota', acc.projectId);
    try {
      await page.goto('/organizations/usage');
      await expect(page.getByText(/test executions/i).first()).toBeVisible({ timeout: 30_000 });
      await expect(page.getByText(/\b6\s*(\/|of)\s*6\b/).first()).toBeVisible();
    } finally {
      await context.close();
    }
  });
});

test('R12 Multi-Turn tests run side by side, each in its own conversation', core, async ({ sc }) => {
  const lamp = named('R12 get a refund for the broken lamp');
  const chair = named('R12 get a refund for the late chair');
  const hurry = named('R12 get a refund in one message');
  const run = await sc.step('Run three Multi-Turn tests at once', () =>
    h.scriptedConversations(sc, named('R12 conversations'), { [lamp]: { maxTurns: 4 }, [chair]: { maxTurns: 4 }, [hurry]: { maxTurns: 1 } }));
  expect.soft(sc.fact('status', (await sc.api('GET', `/test_runs/${run}`)).body?.status?.name)).toBe('Completed');
  // The stub answers by turn number within a conversation: shared ones would skip a reply.
  const played = sc.fact('conversations', await h.conversationFacts(sc, run));
  const found = 'I found ORD-123456: delivered, 40 EUR. Shall I refund it?';
  const refunded = { verdict: 'pass', goal_met: true, replies: [found, 'Done, 40 EUR refunded for ORD-123456.'] };
  expect.soft(played).toEqual({
    [`goal: ${clean(lamp)}`]: { ...refunded, own_messages: 2 },
    [`goal: ${clean(chair)}`]: { ...refunded, own_messages: 2 },
    [`goal: ${clean(hurry)}`]: { verdict: 'fail', goal_met: false, replies: [found], own_messages: 1 },
  });
  await sc.check('the result view shows both turns', async () => {
    const v = sc.fact('view', await h.resultView(sc, run, /broken lamp/));
    expect.soft(v.turns).toBe(2);
    expect.soft(v.checks_line).toBe('1 of 1 check passed');
  });
});
