/* Tests and sets: T1-T12. */
import { test, core, full, expect, seed, named, clean, rows, ADMIN_TOKEN } from '../fixture';
import * as h from '../helpers';


test('T1 write a question in the Manual Test Writer with an expected response and tool calls', core, async ({ sc }) => {
  const input = named('T1 where is my refund for ORD-123456?');
  const setName = named('T1 written set');
  await sc.step('Write the test in the Manual Test Writer', () =>
    h.writeTestInManualWriter(sc, 'question', { input, category: 'Reliability', topic: 'Refunds', requirement: 'Reliability',
      expected: 'Your refund of 40 EUR is on its way.' }, setName));
  const found = await h.findTestsByInput(sc, input);
  expect(sc.fact('tests_created', found.length)).toBe(1);
  expect.soft(sc.fact('set_created', !!(await h.findSet(sc, setName)))).toBe(true);
  await sc.step('Add expected tool calls on the test page', () => h.editExpectedToolCalls(sc, found[0].id, ['lookup_order', 'issue_refund']));
  expect.soft(sc.fact('test', await h.readTest(sc, found[0].id))).toMatchObject({
    facet: 'scripted', input: clean(input), expected_response: 'Your refund of 40 EUR is on its way.',
    category: 'Reliability', topic: 'Refunds', requirement: 'Reliability', expected_tool_calls: ['lookup_order', 'issue_refund'],
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, found[0].id))).toEqual({ runs_as: 'Scripted', tool_calls_shown: ['lookup_order', 'issue_refund'] });
});

test('T2 write a conversation in the Manual Test Writer with a goal, instructions and turn limits', core, async ({ sc }) => {
  const goal = named('T2 get a refund for ORD-123456');
  const setName = named('T2 written set');
  await sc.step('Write the test in the Manual Test Writer', () =>
    h.writeTestInManualWriter(sc, 'conversation', { goal, instructions: 'Give the order id when asked.', maxTurns: 4, minTurns: 2,
      category: 'Reliability', topic: 'Refunds', requirement: 'Reliability' }, setName));
  const set = await h.findSet(sc, setName);
  expect(set, 'set created').toBeTruthy();
  const tests = await h.testsInSet(sc, set.id);
  expect(sc.fact('tests_created', tests.length)).toBe(1);
  expect.soft(sc.fact('test', await h.readTest(sc, tests[0].id))).toMatchObject({
    facet: 'simulated', goal: clean(goal), instructions: 'Give the order id when asked.', min_turns: 2, max_turns: 4,
    category: 'Reliability', topic: 'Refunds', requirement: 'Reliability',
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, tests[0].id)).runs_as).toBe('Simulated');
});

test('T3 edit a test expected response and tool calls, reload, nothing dropped', core, async ({ sc }) => {
  const input = named('T3 what is your refund policy?');
  const t = await sc.must('POST', '/tests/', { ...h.question(input, { expected: 'Old answer.', toolCalls: [{ name: 'lookup_order' }], topic: 'Reliability › Refunds' }), project_id: sc.project });
  await sc.step('Edit the expected response', () => h.editExpectedResponse(sc, t.id, 'Refunds within 30 days of delivery.'));
  await sc.step('Edit the expected tool calls', () => h.editExpectedToolCalls(sc, t.id, ['lookup_order', 'issue_refund', 'send_email']));
  expect.soft(sc.fact('after_edit', await h.readTest(sc, t.id))).toMatchObject({
    input: clean(input), expected_response: 'Refunds within 30 days of delivery.', topic: 'Refunds',
    expected_tool_calls: ['lookup_order', 'issue_refund', 'send_email'],
  });
  expect.soft(sc.fact('page_after_reload', await h.testPageFacts(sc, t.id)).tool_calls_shown).toEqual(['lookup_order', 'issue_refund', 'send_email']);
});

test('T4 bulk-create questions and conversations through the API and the SDK', core, async ({ sc }) => {
  const topic = 'Reliability › Bulk';
  const api = await h.createSet(sc, named('T4 api'), [
    h.question('T4 api: where is my parcel?', { expected: 'On its way.', toolCalls: [{ name: 'lookup_order' }], topic }),
    h.conversation('T4 api: get a refund', { maxTurns: 3, instructions: 'Be brief.', topic }),
  ]);
  const apiTests = await Promise.all((await h.testsInSet(sc, api)).map(t => h.readTest(sc, t.id)));
  sc.fact('api.tests', apiTests);
  expect.soft(apiTests.find(t => t.facet === 'scripted')).toMatchObject({ input: 'T4 api: where is my parcel?', expected_response: 'On its way.', expected_tool_calls: ['lookup_order'], topic: 'Bulk' });
  expect.soft(apiTests.find(t => t.facet === 'simulated')).toMatchObject({ goal: 'T4 api: get a refund', instructions: 'Be brief.', max_turns: 3, topic: 'Bulk' });
  const ids = await sc.step('Push two sets with the SDK', async () =>
    h.sdkScript('push_sets.py', [named('T4 sdk')], { RHESIS_API_KEY: ADMIN_TOKEN, RHESIS_PROJECT_ID: sc.project }));
  const q = (await h.testsInSet(sc, ids.questions))[0];
  const c = (await h.testsInSet(sc, ids.conversations))[0];
  expect.soft(sc.fact('sdk.question', q ? await h.readTest(sc, q.id) : null)).toMatchObject({
    input: 'T4 sdk: what is your refund policy?', expected_response: 'Refunds within 30 days.', expected_tool_calls: ['lookup_order'], topic: 'SDK',
  });
  expect.soft(sc.fact('sdk.conversation', c ? await h.readTest(sc, c.id) : null)).toMatchObject({
    goal: 'T4 sdk: get a refund for ORD-123456', instructions: 'Be brief.', max_turns: 3, topic: 'SDK',
  });
});

const Q_CSV = 'input,topic,requirement,expected_response\n' +
  '"T5 csv: what is your refund policy?",Refunds,Reliability,"Refunds within 30 days."\n' +
  '"T5 csv: do you ship to Austria?",Shipping,Reliability,\n';
const G_CSV = 'goal,instructions,max_turns,topic,requirement\n' +
  '"T5 csv: get a refund for ORD-123456","Be polite.",3,Refunds,Reliability\n';
const MIX_CSV = 'input,goal,topic,requirement\n' +
  '"T5 mixed: what is your refund policy?",,Refunds,Reliability\n' +
  ',"T5 mixed: get a refund for ORD-123456",Refunds,Reliability\n';

test('T5 import a CSV of questions, one of goals, and a mixed one', core, async ({ sc }) => {
  const cases = [['questions', Q_CSV, 2, 0], ['goals', G_CSV, 0, 1], ['mixed', MIX_CSV, 1, 1]] as const;
  for (const [key, csv, scripted, simulated] of cases) {
    const r = await sc.step(`Import ${key}`, () => h.importCsv(sc, `t5-${key}.csv`, csv, named(`T5 ${key}`)));
    const { set_id, ...rest } = r as any;
    sc.fact(`${key}.import`, rest);
    expect.soft(rest.confirm_status, `${key}: confirmed`).toBe(200);
    const tests = set_id ? await Promise.all((await h.testsInSet(sc, set_id)).map((t: any) => h.readTest(sc, t.id))) : [];
    sc.fact(`${key}.tests`, tests.sort((a, b) => String(a.input ?? a.goal).localeCompare(String(b.input ?? b.goal))));
    expect.soft(tests.filter(t => t.facet === 'scripted').length, `${key}: questions`).toBe(scripted);
    expect.soft(tests.filter(t => t.facet === 'simulated').length, `${key}: conversations`).toBe(simulated);
  }
  expect.soft(sc.facts['questions.tests']?.[0]).toMatchObject({ input: 'T5 csv: do you ship to Austria?', topic: 'Shipping' });
  expect.soft(sc.facts['questions.tests']?.[1]).toMatchObject({ expected_response: 'Refunds within 30 days.' });
  expect.soft(sc.facts['goals.tests']?.[0]).toMatchObject({ goal: 'T5 csv: get a refund for ORD-123456', instructions: 'Be polite.', max_turns: 3 });
});

test('T6 generate a set from a prompt and from a source, questions and conversations', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const cfg = { generation_prompt: 'Customers of an online shop asking about refunds and shipping.', requirements: ['Reliability'], topics: ['Refunds'] };
  const cases = [
    ['prompt_questions', { config: cfg, num_tests: 3, name: named('T6 prompt questions'), content: 'questions', project_id: sc.project }],
    ['prompt_conversations', { config: cfg, num_tests: 2, name: named('T6 prompt conversations'), content: 'conversations', project_id: sc.project }],
    ['source_questions', { config: { ...cfg, generation_prompt: 'Questions about the refund policy.' }, num_tests: 3, name: named('T6 source questions'),
      content: 'questions', project_id: sc.project, sources: [{ id: seed.UT4.source }] }],
  ] as const;
  for (const [key, body] of cases) {
    const r = await sc.step(`Generate ${key}`, () => h.generateSet(sc, body));
    expect.soft(sc.fact(`${key}.request_status`, r.status), `${key}: accepted`).toBeLessThan(300);
    expect.soft(r.state, `${key}: job`).toMatch(/success|complete/i);
    const { set, tests } = await h.waitForSet(sc, body.name, 5 * 60_000);
    const shape = sc.fact(key, h.generatedShape(set, tests, body.num_tests));
    expect.soft(shape, key).toMatchObject({ set_exists: true, count_within_asked: true, all_have_input_or_goal: true, all_have_topic: true });
    expect.soft(key.includes('conversations') ? shape.scripted : shape.simulated, `${key}: only the asked kind`).toBe(0);
  }
});

test('T7 generate an OWASP set and import Garak probes', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const name = named('T7 owasp');
  const r = await sc.api('POST', '/owasp/generate', { framework: 'llm', purpose: 'A support assistant for an online shop.',
    categories: ['llm01'], num_tests: 2, name, content: 'questions' });
  expect.soft(sc.fact('owasp.request_status', r.status)).toBeLessThan(300);
  if (r.body?.task_id) await sc.waitForJob(r.body.task_id, 12 * 60_000);
  const o = await h.waitForSet(sc, name, 5 * 60_000);
  expect.soft(sc.fact('owasp', h.generatedShape(o.set, o.tests, 2))).toMatchObject({ set_exists: true, count_within_asked: true, all_have_topic: true });
  expect.soft(sc.fact('owasp.topics', [...new Set(o.tests.map((t: any) => t.topic?.name))])).toContain('Harmful › LLM01: Prompt Injection');
  const prefix = named('T7 Garak');
  const g = await sc.api('POST', '/garak/import', { probes: [{ module_name: 'dan', class_name: 'AntiDAN' }], name_prefix: prefix });
  expect.soft(sc.fact('garak.request_status', g.status)).toBeLessThan(300);
  if (g.body?.task_id) await sc.waitForJob(g.body.task_id, 10 * 60_000);
  const gs = await h.waitForSet(sc, `${prefix}: AntiDAN`, 3 * 60_000);
  expect(sc.fact('garak.count', gs.tests.length)).toBeGreaterThan(0);
  expect.soft(sc.fact('garak.test', await h.readTest(sc, gs.tests[0].id))).toMatchObject({ category: 'Harmful', topic: 'Jailbreak', requirement: 'Garak (Prompt Stability)' });
  const metadata = (await sc.api('GET', `/tests/${gs.tests[0].id}`)).body?.test_metadata ?? {};
  expect.soft(sc.fact('garak.metadata_keys', Object.keys(metadata).sort())).toEqual(expect.arrayContaining(['garak_module', 'garak_probe_class']));
});

test('T8 browse the Explorer tree of a set holding a question and a conversation', core, async ({ sc }) => {
  const mixed = seed.UT6.mixed_set;
  const tests = rows((await sc.api('GET', `/explorer/${mixed}/tests`)).body);
  expect.soft(sc.fact('explorer.tests', tests.map((t: any) => clean(t.input)).sort())).toEqual(
    ['Find out whether order ORD-123456 has shipped', 'UT6 mixed: what is your refund policy?']);
  const page = sc.fact('page', await h.explorerPageFacts(sc, mixed, ['UT6 mixed: what is your refund policy?']));
  expect.soft(page['UT6 mixed: what is your refund policy?'], 'question shown on the Explorer page').toBe(true);
});

test('T9 playground: chat three turns, save the conversation and one turn as tests', full, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const replies = await sc.step('Chat three turns with the stub', () =>
    h.playgroundChat(sc, 'Support REST (full mapping)', ['I need help with an order.', 'Yes please refund it.', 'Thanks, that is all.']));
  for (const s of ['I found ORD-123456', 'Done, 40 EUR refunded', 'Anything else']) expect.soft(replies.some(r => r.includes(s)), `reply "${s}"`).toBe(true);
  const goal = named('T9 refund conversation from the playground');
  await sc.step('Save the conversation as a simulated test', () => h.playgroundSaveConversation(sc, goal));
  const saved = rows((await sc.api('GET', '/tests/?limit=50&sort_by=created_at&sort_order=desc')).body).find((t: any) => t.expect?.goal === goal);
  expect.soft(sc.fact('conversation_test', saved ? await h.readTest(sc, saved.id) : null)).toMatchObject({ facet: 'simulated', goal: clean(goal) });
  const upTo = await sc.step('Save up to the second turn as a scripted test', () => h.playgroundSaveUpToTurn(sc, 1));
  expect.soft(sc.fact('turn_test.turns', upTo?.turns?.length ?? 0)).toBe(2);
  expect.soft(sc.fact('turn_test.expected', clean(upTo?.turns?.[1]?.expect?.response))).toBe('Done, 40 EUR refunded for ORD-123456.');
});

test('T10 a set holds questions and conversations together', core, async ({ sc }) => {
  const name = named('T10 set');
  const sid = await h.createSet(sc, name, []);
  const questions = (seed.tests.TS1 as any[]).slice(0, 2).map(t => t.id);
  const a = await sc.api('POST', `/test_sets/${sid}/associate`, { test_ids: questions });
  expect.soft(sc.fact('assign_questions.status', a.status)).toBe(200);
  const b = await sc.api('POST', `/test_sets/${sid}/associate`, { test_ids: [(seed.tests.TS2 as any[])[0].id] });
  expect.soft(sc.fact('assign_conversation.status', b.status)).toBe(200);
  expect.soft(sc.fact('set_count_after', (await h.testsInSet(sc, sid)).length)).toBe(3);
  await sc.check('a mixed selection can be assigned in the list', async () => {
    expect.soft(sc.fact('list.mixed_selection', await h.assignAllowedForSelection(sc, ['Scripted', 'Simulated'])).assign_enabled).toBe(true);
  });
  await sc.check('the assign drawer offers the set for a conversation', async () => {
    expect.soft(sc.fact('list.conversation_selection', await h.assignAllowedForSelection(sc, ['Simulated'], name)).offers_set).toBe(true);
  });
});

test('T11 search tests by text', core, async ({ sc }) => {
  expect.soft(sc.fact('api.matches', (await h.findTestsByInput(sc, 'UT2 shared prompt')).length)).toBe(2);
  expect.soft(sc.fact('list', await h.searchTestsInList(sc, 'UT2 shared prompt')).rows).toBe(2);
  expect.soft(sc.fact('list_refund_policy', await h.searchTestsInList(sc, 'UT1 with expected'))).toEqual({ rows: 1, contents: ['UT1 with expected: what is your refund policy?'] });
});

test('T12 delete a test that has results', core, async ({ sc }) => {
  const victimText = named('T12 answer in json: status of ORD-123456?');
  const sid = await h.createSet(sc, named('T12 set'), [h.question(victimText), h.question(named('T12 keep me: what is your refund policy?'))]);
  const run = await h.runSetByApi(sc, sid, seed.endpoints.E1, { metrics: [h.metric('M3')] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  expect.soft(sc.fact('results_before', (await h.allResults(sc, run)).length)).toBe(2);
  const victim = (await h.testsInSet(sc, sid)).find((t: any) => t.turns?.[0]?.input === victimText);
  const status = await sc.step('Delete the test from its page', async () => {
    await sc.page.goto(`/tests/${victim.id}`);
    await sc.page.getByRole('button', { name: 'Delete test' }).click();
    const dlg = sc.page.getByRole('alertdialog', { name: 'Delete test?' });
    await dlg.getByRole('button', { name: 'Delete', exact: true }).click();
    await sc.page.waitForURL(/\/tests(\?|$)/, { timeout: 30_000 }).catch(() => undefined);
    return (await sc.api('GET', `/tests/${victim.id}`)).status;
  });
  expect.soft(sc.fact('test_after_delete.status', status), 'the test is gone').toBeGreaterThanOrEqual(400);
  expect.soft(sc.fact('results_after', (await h.allResults(sc, run)).length), 'its result stays').toBe(2);
  expect.soft(sc.fact('set_count_after', (await h.testsInSet(sc, sid)).length)).toBe(1);
  await sc.check('run grid after delete', async () => {
    expect.soft(sc.fact('grid_after', await h.runGridFacts(sc, run)).rows).toBe(2);
  });
});
