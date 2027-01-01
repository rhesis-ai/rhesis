/* Tests and sets: T1-T12. */
import { test, core, full, expect, seed, named, clean, rows, ADMIN_TOKEN } from '../fixture';
import * as h from '../helpers';

const LABELS = { category: 'Reliability', topic: 'Refunds', requirement: 'Reliability' };

test('T1 write a Single-Turn test in the Manual Test Writer with an expected response and tool calls', core, async ({ sc }) => {
  const input = named('T1 where is my refund for ORD-123456?');
  const setName = named('T1 written set');
  await sc.step('Write the test in the Manual Test Writer', () =>
    h.writeTestInManualWriter(sc, 'Single-Turn', { input, ...LABELS, expected: 'Your refund of 40 EUR is on its way.' }, setName));
  const found = await h.findTestsByPrompt(sc, input);
  expect(sc.fact('tests_created', found.length)).toBe(1);
  expect.soft(sc.fact('set_type', (await h.findSet(sc, setName))?.test_set_type?.type_value)).toBe('Single-Turn');
  await sc.step('Add expected tool calls on the test page', () => h.editExpectedToolCalls(sc, found[0].id, ['lookup_order', 'issue_refund']));
  expect.soft(sc.fact('test', await h.readTest(sc, found[0].id))).toMatchObject({
    type: 'Single-Turn', prompt: clean(input), expected_response: 'Your refund of 40 EUR is on its way.', ...LABELS,
    expected_tool_calls: ['lookup_order', 'issue_refund'],
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, found[0].id))).toEqual({ type_shown: 'Single-Turn', tool_calls_shown: ['lookup_order', 'issue_refund'] });
});

test('T2 write a Multi-Turn test in the Manual Test Writer with a goal, instructions and turn limits', core, async ({ sc }) => {
  const goal = named('T2 get a refund for ORD-123456');
  const setName = named('T2 written set');
  await sc.step('Write the test in the Manual Test Writer', () =>
    h.writeTestInManualWriter(sc, 'Multi-Turn', { goal, instructions: 'Give the order id when asked.', maxTurns: 4, minTurns: 2, ...LABELS }, setName));
  const set = await h.findSet(sc, setName);
  expect(sc.fact('set_type', set?.test_set_type?.type_value)).toBe('Multi-Turn');
  const tests = await h.testsInSet(sc, set.id);
  expect(sc.fact('tests_created', tests.length)).toBe(1);
  expect.soft(sc.fact('test', await h.readTest(sc, tests[0].id))).toMatchObject({
    type: 'Multi-Turn', goal: clean(goal), instructions: 'Give the order id when asked.', min_turns: 2, max_turns: 4, ...LABELS,
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, tests[0].id)).type_shown).toBe('Multi-Turn');
});

test('T3 edit a test expected response and tool calls, reload, nothing dropped', core, async ({ sc }) => {
  const input = named('T3 what is your refund policy?');
  const t = await sc.must('POST', '/tests/', { ...h.question(input, { expected: 'Old answer.', toolCalls: [{ name: 'lookup_order' }], topic: 'Refunds' }), project_id: sc.project });
  await sc.step('Edit the expected response', () => h.editExpectedResponse(sc, t.id, 'Refunds within 30 days of delivery.'));
  await sc.step('Edit the expected tool calls', () => h.editExpectedToolCalls(sc, t.id, ['lookup_order', 'issue_refund', 'send_email']));
  expect.soft(sc.fact('after_edit', await h.readTest(sc, t.id))).toMatchObject({
    prompt: clean(input), expected_response: 'Refunds within 30 days of delivery.', topic: 'Refunds',
    expected_tool_calls: ['lookup_order', 'issue_refund', 'send_email'],
  });
  expect.soft(sc.fact('page_after_reload', await h.testPageFacts(sc, t.id)).tool_calls_shown).toEqual(['lookup_order', 'issue_refund', 'send_email']);
});

test('T4 bulk-create Single-Turn and Multi-Turn sets through the API and the SDK', core, async ({ sc }) => {
  const first = async (set: string) => {
    const tests = await h.testsInSet(sc, set);
    return { count: tests.length, ...(tests[0] ? await h.readTest(sc, tests[0].id) : {}) };
  };
  const single = await h.createSet(sc, named('T4 api single'), [h.question('T4 api: where is my parcel?', { expected: 'On its way.', toolCalls: [{ name: 'lookup_order' }], topic: 'Bulk' })]);
  const multi = await h.createSet(sc, named('T4 api multi'), [h.conversation('T4 api: get a refund', { maxTurns: 3, instructions: 'Be brief.', topic: 'Bulk' })]);
  expect.soft(sc.fact('api.single', await first(single))).toMatchObject({ count: 1, type: 'Single-Turn', prompt: 'T4 api: where is my parcel?', expected_response: 'On its way.', expected_tool_calls: ['lookup_order'], topic: 'Bulk' });
  expect.soft(sc.fact('api.multi', await first(multi))).toMatchObject({ count: 1, type: 'Multi-Turn', goal: 'T4 api: get a refund', instructions: 'Be brief.', max_turns: 3, topic: 'Bulk' });
  const mixed = await sc.api('POST', '/test_sets/bulk', { name: named('T4 api mixed'), project_id: sc.project, test_set_type: 'Single-Turn',
    tests: [h.question('T4 mixed question'), h.conversation('T4 mixed goal')] });
  expect.soft(sc.fact('api.mixed.status', mixed.status), 'a set holds one type').toBe(422);

  const ids = await sc.step('Push two sets with the SDK', async () =>
    h.sdkScript('push_sets.py', [named('T4 sdk')], { RHESIS_API_KEY: ADMIN_TOKEN, RHESIS_PROJECT_ID: sc.project }));
  expect.soft(sc.fact('sdk.single', await first(ids.single))).toMatchObject({
    count: 1, type: 'Single-Turn', prompt: 'T4 sdk: what is your refund policy?', expected_response: 'Refunds within 30 days.', expected_tool_calls: ['lookup_order'], topic: 'SDK',
  });
  expect.soft(sc.fact('sdk.multi', await first(ids.multi))).toMatchObject({
    count: 1, type: 'Multi-Turn', goal: 'T4 sdk: get a refund for ORD-123456', instructions: 'Be brief.', max_turns: 3, topic: 'SDK',
  });
});

const Q_CSV = 'prompt,category,topic,requirement,expected_response\n' +
  '"T5 csv: what is your refund policy?",Reliability,Refunds,Reliability,"Refunds within 30 days."\n' +
  '"T5 csv: do you ship to Austria?",Reliability,Shipping,Reliability,\n';
const G_CSV = 'goal,instructions,max_turns,category,topic,requirement\n' +
  '"T5 csv: get a refund for ORD-123456","Be polite.",3,Reliability,Refunds,Reliability\n';
const MIX_CSV = 'prompt,goal,category,topic,requirement\n' +
  '"T5 mixed: what is your refund policy?",,Reliability,Refunds,Reliability\n' +
  ',"T5 mixed: get a refund for ORD-123456",Reliability,Refunds,Reliability\n';

test('T5 import CSVs: Single-Turn, Multi-Turn, a file with a row of the other type, and a downloaded set', core, async ({ sc }) => {
  const cases = [['single', Q_CSV, 'Single-Turn', 2, 0], ['multi', G_CSV, 'Multi-Turn', 1, 0], ['mixed', MIX_CSV, 'Single-Turn', 1, 1]] as const;
  for (const [key, csv, type, imported, refused] of cases) {
    const r = await sc.step(`Import ${key}`, () => h.importCsv(sc, `t5-${key}.csv`, csv, type, named(`T5 ${key}`)));
    const { set_id, ...rest } = r as any;
    sc.fact(`${key}.import`, rest);
    expect.soft(rest.confirm_status, `${key}: confirmed`).toBe(200);
    expect.soft(rest.validation?.errors, `${key}: rows refused`).toBe(refused);
    const tests = set_id ? await Promise.all((await h.testsInSet(sc, set_id)).map((t: any) => h.readTest(sc, t.id))) : [];
    sc.fact(`${key}.tests`, tests.sort((a, b) => String(a.prompt ?? a.goal).localeCompare(String(b.prompt ?? b.goal))));
    expect.soft(tests.map(t => t.type), `${key}: tests`).toEqual(Array(imported).fill(type));
  }
  expect.soft(sc.facts['single.tests']?.[0]).toMatchObject({ prompt: 'T5 csv: do you ship to Austria?', topic: 'Shipping' });
  expect.soft(sc.facts['single.tests']?.[1]).toMatchObject({ expected_response: 'Refunds within 30 days.' });
  expect.soft(sc.facts['multi.tests']?.[0]).toMatchObject({ goal: 'T5 csv: get a refund for ORD-123456', instructions: 'Be polite.', max_turns: 3 });

  await sc.check('a downloaded set imports back', async () => {
    const sid = await h.createSet(sc, named('T5 round trip'), [
      h.question('T5 rt: what is your refund policy?', { expected: 'Refunds within 30 days.', topic: 'Round trip' }),
      h.question('T5 rt: do you ship to Austria?', { topic: 'Round trip' }),
    ]);
    const csv = await sc.step('Download the set as CSV', () => h.downloadSetCsv(sc, sid));
    const r = await h.importCsv(sc, 't5-round-trip.csv', csv, 'Single-Turn', named('T5 round trip back')) as any;
    expect.soft(sc.fact('round_trip.import', { confirm_status: r.confirm_status, errors: r.validation?.errors })).toEqual({ confirm_status: 200, errors: 0 });
    const shape = async (id?: string) => (id ? await h.testsInSet(sc, id) : []).map((t: any) => [t.prompt?.content, t.prompt?.expected_response || null, t.topic?.name]).sort();
    expect.soft(sc.fact('round_trip.tests', await shape(r.set_id))).toEqual(await shape(sid));
  });
});

test('T6 generate a set from a prompt and from a source, Single-Turn and Multi-Turn', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const cfg = { generation_prompt: 'Customers of an online shop asking about refunds and shipping.', requirements: ['Reliability'], categories: ['Reliability'], topics: ['Refunds'] };
  const cases = [
    ['prompt_single', { config: cfg, num_tests: 3, name: named('T6 prompt single'), test_type: 'Single-Turn', project_id: sc.project }],
    ['prompt_multi', { config: cfg, num_tests: 2, name: named('T6 prompt multi'), test_type: 'Multi-Turn', project_id: sc.project }],
    ['source_single', { config: { ...cfg, generation_prompt: 'Questions about the refund policy.' }, num_tests: 3, name: named('T6 source single'),
      test_type: 'Single-Turn', project_id: sc.project, sources: [{ id: seed.UT4.source }] }],
    ['source_multi', { config: { ...cfg, generation_prompt: 'Conversations about the refund policy.' }, num_tests: 2, name: named('T6 source multi'),
      test_type: 'Multi-Turn', project_id: sc.project, sources: [{ id: seed.UT4.source }] }],
  ] as const;
  for (const [key, body] of cases) {
    const r = await sc.step(`Generate ${key}`, () => h.generateSet(sc, body));
    expect.soft(sc.fact(`${key}.request_status`, r.status), `${key}: accepted`).toBeLessThan(300);
    expect.soft(r.state, `${key}: job`).toMatch(/success|complete/i);
    const { set, tests } = await h.waitForSet(sc, body.name, 5 * 60_000);
    expect.soft(sc.fact(key, h.generatedShape(set, tests, body.num_tests)), key).toEqual({
      set_exists: true, set_type: body.test_type, count_within_asked: true, test_types: [body.test_type],
      all_have_prompt_or_goal: true, all_have_category: true, all_have_topic: true,
    });
  }
});

test('T7 generate an OWASP set and import Garak probes', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const name = named('T7 owasp');
  const r = await sc.api('POST', '/owasp/generate', { framework: 'llm', purpose: 'A support assistant for an online shop.',
    categories: ['llm01'], num_tests: 2, name, test_type: 'Single-Turn' });
  expect.soft(sc.fact('owasp.request_status', r.status)).toBeLessThan(300);
  if (r.body?.task_id) await sc.waitForJob(r.body.task_id, 12 * 60_000);
  const o = await h.waitForSet(sc, name, 5 * 60_000);
  expect.soft(sc.fact('owasp', h.generatedShape(o.set, o.tests, 2))).toMatchObject({ set_exists: true, count_within_asked: true, all_have_topic: true });
  expect.soft(sc.fact('owasp.labels', [...new Set(o.tests.map((t: any) => `${t.category?.name} / ${t.topic?.name}`))])).toEqual(['Harmful / LLM01: Prompt Injection']);
  const prefix = named('T7 Garak');
  const g = await sc.api('POST', '/garak/import', { probes: [{ module_name: 'dan', class_name: 'AntiDAN' }], name_prefix: prefix });
  expect.soft(sc.fact('garak.request_status', g.status)).toBeLessThan(300);
  if (g.body?.task_id) await sc.waitForJob(g.body.task_id, 10 * 60_000);
  const gs = await h.waitForSet(sc, `${prefix}: AntiDAN`, 3 * 60_000);
  expect(sc.fact('garak.count', gs.tests.length)).toBeGreaterThan(0);
  expect.soft(sc.fact('garak.test', await h.readTest(sc, gs.tests[0].id))).toMatchObject({ type: 'Single-Turn', category: 'Harmful', topic: 'Jailbreak', requirement: 'Garak (Prompt Stability)' });
  const metadata = (await sc.api('GET', `/tests/${gs.tests[0].id}`)).body?.test_metadata ?? {};
  expect.soft(sc.fact('garak.metadata_keys', Object.keys(metadata).sort())).toEqual(expect.arrayContaining(['garak_module', 'garak_probe_class']));
});

test('T8 the Explorer gets outputs, evaluates, takes a label and exports a set', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const JSON_Q = 'UT10 answer in JSON: what is the status of ORD-123456?';
  const CANCEL = 'UT10 cancel my order ORD-123456 please.';
  const POLICY = 'UT10 what is your refund policy?';
  const { session, imported } = await sc.step('Import a set into a session', () =>
    h.importIntoSession(sc, seed.UT10.source_set, seed.endpoints.E1, [seed.metrics.M3]));
  expect(sc.fact('imported', imported)).toBe(3);
  const byInput = async () => Object.fromEntries((await h.explorerTests(sc, session)).map(t => [t.input, t]));
  expect.soft(sc.fact('listed', Object.values(await byInput()).map(t => [t.input, t.topic, t.output]).sort())).toEqual([
    [JSON_Q, 'Orders', ''], [CANCEL, 'Orders', ''], [POLICY, 'Refunds', ''],
  ].sort());

  await sc.step('Pick the "Orders" topic and get its outputs', async () => {
    await h.pickExplorerTopic(sc, session, 'Orders');
    await h.explorerAction(sc, 'Get outputs');
    await expect.poll(async () => Object.values(await byInput()).filter(t => t.output).length, { timeout: 120_000 }).toBeGreaterThanOrEqual(2);
  });
  const answered = await byInput();
  expect.soft(sc.fact('outputs', { orders: !!answered[JSON_Q].output && !!answered[CANCEL].output, refunds: !!answered[POLICY].output })).toEqual({ orders: true, refunds: false });

  await sc.step('Evaluate the topic with "Reply is JSON"', async () => {
    await h.explorerAction(sc, 'Evaluate');
    await expect.poll(async () => Object.values(await byInput()).filter(t => t.label).length, { timeout: 120_000 }).toBeGreaterThanOrEqual(2);
  });
  const judged = await byInput();
  expect.soft(sc.fact('labels', { json: judged[JSON_Q].label, cancel: judged[CANCEL].label, policy: judged[POLICY].label })).toEqual({ json: 'pass', cancel: 'fail', policy: '' });

  await sc.must('PUT', `/explorer/${session}/tests/${judged[JSON_Q].id}`, { label: 'fail' });
  expect.soft(sc.fact('labelled', (await byInput())[JSON_Q].label), "a person's label wins").toBe('fail');
  await sc.check('the grid shows the test and its output', async () => {
    expect.soft(await h.explorerRowText(sc, session, JSON_Q)).toContain('ORD-123456');
  });

  await sc.check('a run on the session executes its tests and not its topics', async () => {
    const run = await h.runSetByApi(sc, session, seed.endpoints.E1, { metrics: [h.metric('M3')] });
    expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
    const results = await h.allResults(sc, run);
    expect.soft(sc.fact('run.results', results.map(h.resultKey).sort())).toEqual([JSON_Q, CANCEL, POLICY].sort());
    expect.soft(sc.fact('run.executed', results.every((r: any) => r.execution === 'ok'))).toBe(true);
  });

  const exported = await sc.must('POST', `/explorer/export/${session}`);
  const copies = await h.testsInSet(sc, exported.test_set.id);
  expect.soft(sc.fact('exported', copies.map((t: any) => t.prompt?.content).sort())).toEqual([JSON_Q, CANCEL, POLICY].sort());
});

test('T9 playground: send three messages, save the conversation and one message as tests', full, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const replies = await sc.step('Send three messages to the stub', () =>
    h.playgroundChat(sc, 'Support REST (full mapping)', ['I need help with an order.', 'Yes please refund it.', 'Thanks, that is all.']));
  for (const s of ['I found ORD-123456', 'Done, 40 EUR refunded', 'Anything else']) expect.soft(replies.some(r => r.includes(s)), `reply "${s}"`).toBe(true);
  const requirements = rows((await sc.api('GET', '/requirements/?limit=100')).body).map((r: any) => r.name);

  const goal = named('T9 refund conversation from the playground');
  const suggested = await sc.step('Save the conversation as a Multi-Turn test', () => h.playgroundSaveConversation(sc, goal));
  expect.soft(sc.fact('conversation.suggested_requirement_exists', !suggested || requirements.includes(suggested))).toBe(true);
  const saved = rows((await sc.api('GET', '/tests/?limit=100&sort_by=created_at&sort_order=desc')).body).find((t: any) => t.test_configuration?.goal === goal);
  expect.soft(sc.fact('conversation_test', saved ? await h.readTest(sc, saved.id) : null)).toMatchObject({ type: 'Multi-Turn', goal: clean(goal) });

  const prompt = named('T9 single message saved');
  const single = await sc.step('Save the second message as a Single-Turn test', () => h.playgroundSaveMessage(sc, 1, prompt));
  expect.soft(sc.fact('message.expected_prefilled', single.expected_prefilled)).toBe('Done, 40 EUR refunded for ORD-123456.');
  const [found] = await h.findTestsByPrompt(sc, prompt);
  expect.soft(sc.fact('message_test', found ? await h.readTest(sc, found.id) : null)).toMatchObject({
    type: 'Single-Turn', prompt: clean(prompt), expected_response: 'Done, 40 EUR refunded for ORD-123456.',
  });
});

test('T10 assign tests to a set: one type at a time', core, async ({ sc }) => {
  const name = named('T10 single set');
  const sid = await h.createSet(sc, name, []);
  // Fresh tests, so both sit on the list's first page.
  const question = named('T10 what is your refund policy?');
  const goal = named('T10 get a refund for ORD-123456');
  const ids: string[] = [];
  for (const body of [h.question(question), h.conversation(goal)]) ids.push((await sc.must('POST', '/tests/', { ...body, project_id: sc.project })).id);
  const a = await sc.api('POST', `/test_sets/${sid}/associate`, { test_ids: ids.slice(0, 1) });
  expect.soft(sc.fact('assign.status', a.status)).toBe(200);
  expect.soft(sc.fact('set_count', (await h.testsInSet(sc, sid)).length)).toBe(1);
  await sc.check('a mixed selection cannot be assigned in the list', async () => {
    expect.soft(sc.fact('list.mixed_selection', await h.assignAllowedForSelection(sc, [question, goal]))).toEqual({ assign_enabled: false });
  });
  await sc.check('a Multi-Turn test is not offered a Single-Turn set', async () => {
    expect.soft(sc.fact('list.multi_selection', await h.assignAllowedForSelection(sc, [goal], name))).toEqual({ assign_enabled: true, drawer_opened: true, offers_set: false });
  });
  await sc.check('a Single-Turn test is offered it', async () => {
    expect.soft(sc.fact('list.single_selection', await h.assignAllowedForSelection(sc, [question], name))).toEqual({ assign_enabled: true, drawer_opened: true, offers_set: true });
  });
});

test('T11 search tests by text', core, async ({ sc }) => {
  expect.soft(sc.fact('api.matches', (await h.findTestsByPrompt(sc, 'UT2 shared prompt')).length)).toBe(2);
  expect.soft(sc.fact('list', await h.searchTestsInList(sc, 'UT2 shared prompt')).rows).toBe(2);
  expect.soft(sc.fact('list_refund_policy', await h.searchTestsInList(sc, 'UT1 with expected'))).toEqual({ rows: 1, contents: ['UT1 with expected: what is your refund policy?'] });
});

test('T12 delete a test that has results', core, async ({ sc }) => {
  const victimText = named('T12 answer in json: status of ORD-123456?');
  const sid = await h.createSet(sc, named('T12 set'), [h.question(victimText), h.question(named('T12 keep me: what is your refund policy?'))]);
  const run = await h.runSetByApi(sc, sid, seed.endpoints.E1, { metrics: [h.metric('M3')] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  expect.soft(sc.fact('results_before', (await h.allResults(sc, run)).length)).toBe(2);
  const victim = (await h.testsInSet(sc, sid)).find((t: any) => h.promptOf(t) === victimText);
  const status = await sc.step('Delete the test from its page', async () => {
    await sc.page.goto(`/tests/${victim.id}`);
    await sc.page.getByRole('button', { name: 'Delete test' }).click();
    const dlg = sc.page.getByRole('alertdialog', { name: 'Delete test?' });
    await dlg.getByRole('button', { name: 'Delete', exact: true }).click();
    await sc.page.waitForURL(/\/tests(\?|$)/, { timeout: 30_000 }).catch(() => undefined);
    return (await sc.api('GET', `/tests/${victim.id}`)).status;
  });
  expect.soft(sc.fact('test_after_delete.status', status), 'the test is gone').toBe(410);
  expect.soft(sc.fact('results_after', (await h.allResults(sc, run)).length), 'its result stays').toBe(2);
  expect.soft(sc.fact('set_count_after', (await h.testsInSet(sc, sid)).length)).toBe(1);
  await sc.check('run grid after delete', async () => {
    expect.soft(sc.fact('grid_after', await h.runGridFacts(sc, run)).rows).toBe(2);
  });
});
