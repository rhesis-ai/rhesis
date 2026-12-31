/* Tests and sets: T1-T12. */
import { test, core, full, expect, seed, named, clean, rows, ADMIN_TOKEN, STUB } from '../fixture';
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
    has_simulation: false, input: clean(input), expected_response: 'Your refund of 40 EUR is on its way.',
    category: 'Reliability', topic: 'Refunds', requirement: 'Reliability', tool_calls: ['lookup_order', 'issue_refund'],
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, found[0].id))).toEqual({ has_simulation: false, tool_calls_shown: ['lookup_order', 'issue_refund'] });

  const more = named('T1 more messages: where is my refund?');
  const { exported, testId } = await sc.step('Export a row, then open it with "More turns in the editor"', () =>
    h.writerExportThenEditor(sc, { input: more, category: 'Reliability', topic: 'Refunds', requirement: 'Reliability' }));
  expect.soft(sc.fact('export.records', (exported as any[]).map(r => ({ topic: r.topic, requirement: r.requirement, input: clean(h.firstMessage(r)) })))).toEqual([
    { topic: 'Reliability › Refunds', requirement: 'Reliability', input: clean(more) },
  ]);
  expect.soft(sc.fact('editor.test', await h.readTest(sc, testId))).toMatchObject({ has_simulation: false, input: clean(more), topic: 'Refunds', requirement: 'Reliability' });
});

test('T2 write a simulation in the Manual Test Writer with a goal, instructions and message limits', core, async ({ sc }) => {
  const goal = named('T2 get a refund for ORD-123456');
  const setName = named('T2 written set');
  await sc.step('Write the test in the Manual Test Writer', () =>
    h.writeTestInManualWriter(sc, 'conversation', { goal, instructions: 'Give the order id when asked.', maxMessages: 4, minMessages: 2,
      category: 'Reliability', topic: 'Refunds', requirement: 'Reliability' }, setName));
  const set = await h.findSet(sc, setName);
  expect(set, 'set created').toBeTruthy();
  const tests = await h.testsInSet(sc, set.id);
  expect(sc.fact('tests_created', tests.length)).toBe(1);
  expect.soft(sc.fact('test', await h.readTest(sc, tests[0].id))).toMatchObject({
    has_simulation: true, goal: clean(goal), instructions: 'Give the order id when asked.', min_messages: 2, max_messages: 4,
    category: 'Reliability', topic: 'Refunds', requirement: 'Reliability',
  });
  expect.soft(sc.fact('page', await h.testPageFacts(sc, tests[0].id)).has_simulation).toBe(true);
});

test('T3 edit a test expected response and tool calls, reload, nothing dropped', core, async ({ sc }) => {
  const input = named('T3 what is your refund policy?');
  const t = await sc.must('POST', '/tests/', { ...h.question(input, { expected: 'Old answer.', toolCalls: [{ name: 'lookup_order' }], topic: 'Reliability › Refunds' }), project_id: sc.project });
  await sc.step('Edit the expected response', () => h.editExpectedResponse(sc, t.id, 'Refunds within 30 days of delivery.'));
  await sc.step('Edit the expected tool calls', () => h.editExpectedToolCalls(sc, t.id, ['lookup_order', 'issue_refund', 'send_email'], 'Tool calls in turn 1'));
  expect.soft(sc.fact('after_edit', await h.readTest(sc, t.id))).toMatchObject({
    input: clean(input), expected_response: 'Refunds within 30 days of delivery.', topic: 'Refunds',
    reply_tool_calls: ['lookup_order', 'issue_refund', 'send_email'],
  });
  expect.soft(sc.fact('page_after_reload', await h.testPageFacts(sc, t.id)).tool_calls_shown).toEqual(['lookup_order', 'issue_refund', 'send_email']);

  await sc.check('the Run Test drawer refuses history on an endpoint without {{ messages }}', async () => {
    const given = await sc.must('POST', '/tests/', { ...h.written([h.said('T3 I was charged twice for ORD-123456.'), h.replied('Sorry about that. I can refund one of the charges.'),
      h.said(named('T3 please refund one of the charges.'))], [], { topic: 'Reliability › Refunds' }), project_id: sc.project });
    const NO_HISTORY = 'Support REST (full mapping)';
    const HISTORY = 'Support REST (history)';
    const drawer = sc.fact('run_drawer', await h.runTestDrawerFacts(sc, given.id, [NO_HISTORY, HISTORY]));
    expect.soft(drawer[NO_HISTORY]).toEqual({ run_enabled: false, captioned: 1, tooltip: h.HISTORY_REFUSED });
    expect.soft(drawer[HISTORY]).toEqual({ run_enabled: true, captioned: 0, tooltip: null });
  });
});

test('T4 bulk-create questions and conversations through the API and the SDK', core, async ({ sc }) => {
  const topic = 'Reliability › Bulk';
  const api = await h.createSet(sc, named('T4 api'), [
    h.question('T4 api: where is my parcel?', { expected: 'On its way.', toolCalls: [{ name: 'lookup_order' }], topic }),
    h.conversation('T4 api: get a refund', { maxMessages: 3, instructions: 'Be brief.', topic }),
  ]);
  const apiTests = await Promise.all((await h.testsInSet(sc, api)).map(t => h.readTest(sc, t.id)));
  sc.fact('api.tests', apiTests);
  expect.soft(apiTests.find(t => !t.has_simulation)).toMatchObject({ input: 'T4 api: where is my parcel?', expected_response: 'On its way.', reply_tool_calls: ['lookup_order'], topic: 'Bulk' });
  expect.soft(apiTests.find(t => t.has_simulation)).toMatchObject({ goal: 'T4 api: get a refund', instructions: 'Be brief.', max_messages: 3, topic: 'Bulk' });
  const ids = await sc.step('Push two sets with the SDK', async () =>
    h.sdkScript('push_sets.py', [named('T4 sdk')], { RHESIS_API_KEY: ADMIN_TOKEN, RHESIS_PROJECT_ID: sc.project }));
  const q = (await h.testsInSet(sc, ids.questions))[0];
  const c = (await h.testsInSet(sc, ids.conversations))[0];
  expect.soft(sc.fact('sdk.question', q ? await h.readTest(sc, q.id) : null)).toMatchObject({
    input: 'T4 sdk: what is your refund policy?', expected_response: 'Refunds within 30 days.', reply_tool_calls: ['lookup_order'], topic: 'SDK',
  });
  expect.soft(sc.fact('sdk.conversation', c ? await h.readTest(sc, c.id) : null)).toMatchObject({
    goal: 'T4 sdk: get a refund for ORD-123456', instructions: 'Be brief.', max_messages: 3, topic: 'SDK',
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

// A goal next to an input is left out: only a simulation has one; "reviewer" isn't a test field; expected_response is skipped.
const EXTRA_CSV = 'input,goal,topic,requirement,reviewer,expected_response\n' +
  '"T5 extra: where is my parcel ORD-123456?","T5 extra: find out when the parcel arrives",Shipping,Reliability,Ana,"It arrives tomorrow."\n';

/** What a test says and expects, read the same from any set listing. */
const roundTripShape = (t: any) => JSON.stringify([
  h.messagesOf(t), (t.expect?.replies ?? []).map((r: any) => r.response ?? null),
  t.simulation?.goal ?? null, t.simulation?.max_messages ?? null, t.simulation?.instructions ?? null,
]);

test('T5 import CSVs: questions, goals, mixed, a downloaded set, and a file with columns to leave out', core, async ({ sc }) => {
  const cases = [['questions', Q_CSV, 2, 0], ['goals', G_CSV, 0, 1], ['mixed', MIX_CSV, 1, 1]] as const;
  for (const [key, csv, questions, simulations] of cases) {
    const r = await sc.step(`Import ${key}`, () => h.importCsv(sc, `t5-${key}.csv`, csv, named(`T5 ${key}`)));
    const { set_id, ...rest } = r as any;
    sc.fact(`${key}.import`, rest);
    expect.soft(rest.confirm_status, `${key}: confirmed`).toBe(200);
    const tests = set_id ? await Promise.all((await h.testsInSet(sc, set_id)).map((t: any) => h.readTest(sc, t.id))) : [];
    sc.fact(`${key}.tests`, tests.sort((a, b) => String(a.input ?? a.goal).localeCompare(String(b.input ?? b.goal))));
    expect.soft(tests.filter(t => !t.has_simulation).length, `${key}: questions`).toBe(questions);
    expect.soft(tests.filter(t => t.has_simulation).length, `${key}: simulations`).toBe(simulations);
  }
  expect.soft(sc.facts['questions.tests']?.[0]).toMatchObject({ input: 'T5 csv: do you ship to Austria?', topic: 'Shipping' });
  expect.soft(sc.facts['questions.tests']?.[1]).toMatchObject({ expected_response: 'Refunds within 30 days.' });
  expect.soft(sc.facts['goals.tests']?.[0]).toMatchObject({ goal: 'T5 csv: get a refund for ORD-123456', instructions: 'Be polite.', max_messages: 3 });

  await sc.check('a downloaded set imports back whole', async () => {
    const topic = 'Reliability › Round trip';
    const sid = await h.createSet(sc, named('T5 round trip'), [
      h.question('T5 rt: what is your refund policy?', { expected: 'Refunds within 30 days.', topic }),
      h.written([h.said('T5 rt: I was charged twice for ORD-123456.'), h.replied('Sorry about that. I can refund one of the charges.'),
        h.said('T5 rt: please refund one of the charges.')], [{}, { response: 'Done, one charge refunded.' }], { topic }),
      h.conversation('T5 rt: get a refund for ORD-123456', { maxMessages: 3, instructions: 'Be polite.', topic }),
    ]);
    const csv = await sc.step('Download the set as CSV', () => h.downloadSetCsv(sc, sid));
    const r = await h.importCsv(sc, 't5-round-trip.csv', csv, named('T5 round trip back')) as any;
    expect.soft(sc.fact('round_trip.import', { confirm_status: r.confirm_status, row_errors: r.row_errors, row_warnings: r.row_warnings })).toEqual({
      confirm_status: 200, row_errors: [[], [], []], row_warnings: [[], [], []],
    });
    const shapes = async (id?: string) => (id ? (await h.testsInSet(sc, id)).map(roundTripShape).sort() : []);
    expect.soft(sc.fact('round_trip.tests', await shapes(r.set_id))).toEqual(await shapes(sid));
  });

  const r = await sc.step('Import a file with an unknown column and a skipped one in the drawer', () =>
    h.importInDrawer(sc, 't5-extra.csv', EXTRA_CSV, named('T5 extra'), ['expected_response']));
  expect.soft(sc.fact('extra.preview_warnings', r.preview_warnings)).toEqual(["Column reviewer isn't a test field and won't be imported"]);
  const extra = r.set ? await h.testsInSet(sc, r.set.id) : [];
  expect(sc.fact('extra.count', extra.length)).toBe(1);
  expect.soft(sc.fact('extra.test', await h.readTest(sc, extra[0].id))).toMatchObject({
    has_simulation: false, input: 'T5 extra: where is my parcel ORD-123456?', expected_response: null,
  });
});

test('T6 generate a set from a prompt and from a source, questions and conversations', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const cfg = { generation_prompt: 'Customers of an online shop asking about refunds and shipping.', requirements: ['Reliability'], topics: ['Refunds'] };
  const cases = [
    ['prompt_written', { config: cfg, num_tests: 3, name: named('T6 prompt written'), simulations: 'none', project_id: sc.project }],
    ['prompt_simulated', { config: cfg, num_tests: 2, name: named('T6 prompt simulated'), simulations: 'all', project_id: sc.project }],
    ['source_questions', { config: { ...cfg, generation_prompt: 'Questions about the refund policy.' }, num_tests: 3, name: named('T6 source questions'),
      simulations: 'none', project_id: sc.project, sources: [{ id: seed.UT4.source }] }],
  ] as const;
  for (const [key, body] of cases) {
    const r = await sc.step(`Generate ${key}`, () => h.generateSet(sc, body));
    expect.soft(sc.fact(`${key}.request_status`, r.status), `${key}: accepted`).toBeLessThan(300);
    expect.soft(r.state, `${key}: job`).toMatch(/success|complete/i);
    const { set, tests } = await h.waitForSet(sc, body.name, 5 * 60_000);
    const shape = sc.fact(key, h.generatedShape(set, tests, body.num_tests));
    expect.soft(shape, key).toMatchObject({ set_exists: true, count_within_asked: true, all_have_message_or_goal: true, all_have_topic: true });
    expect.soft(key.includes('simulated') ? shape.without_simulation : shape.with_simulation, `${key}: only the asked kind`).toBe(0);
  }
});

test('T7 generate an OWASP set and import Garak probes', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const name = named('T7 owasp');
  const r = await sc.api('POST', '/owasp/generate', { framework: 'llm', purpose: 'A support assistant for an online shop.',
    categories: ['llm01'], num_tests: 2, name, simulations: 'none' });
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

const byId = (list: any[], id: string) => list.find(t => t.id === id);

test('T8 the Explorer edits, runs and exports whole tests', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const src = seed.UT10;
  const QUESTION = 'UT8 answer in JSON: what is the status of ORD-123456?';
  const HISTORY = 'UT8 I was charged twice for ORD-123456.';
  const SIMULATED = 'UT8 get a refund for ORD-123456';
  const { session, imported } = await sc.step('Import the source set into a session on the history endpoint', () =>
    h.importIntoSession(sc, src.source_set, src.history_endpoint, [seed.metrics.M3]));
  expect(sc.fact('imported', imported)).toBe(3);
  const listed = await h.explorerTests(sc, session);
  const byAsk = (rowsNow: any[], ask: string) => rowsNow.find(t => t.ask === ask);
  expect.soft(sc.fact('listed', listed.map(t => [t.ask, t.has_simulation, t.roles]).sort())).toEqual([
    [HISTORY, false, ['user', 'assistant', 'user']],
    [QUESTION, false, ['user']],
    [SIMULATED, true, []],
  ].sort());
  expect.soft(sc.fact('listed.results', listed.map(t => t.status))).toEqual([null, null, null]);

  const withHistory = byAsk(listed, HISTORY);
  const NEW_MESSAGE = 'UT8 please refund my order ORD-123456, one charge only.';
  await sc.step('Change message 2 of the test with history', () => h.editUserMessage(sc, withHistory.id, 2, NEW_MESSAGE));
  const edited = (await sc.api('GET', `/tests/${withHistory.id}`)).body;
  expect.soft(sc.fact('edited', h.messagesOf(edited).filter(([role]) => role === 'user').map(([, said]) => said))).toEqual([HISTORY, NEW_MESSAGE]);
  expect.soft(sc.fact('edited.roles', h.messagesOf(edited).map(([role]) => role))).toEqual(['user', 'assistant', 'user']);

  // The simulated test sits in its own topic: Penelope needs the real model, which core has not.
  const ran = await sc.step('Pick the "UT8 › Asked" topic in the tree and press Run', () => h.runTopicInExplorer(sc, session, 'Asked'));
  expect.soft(sc.fact('run.banner', ran.banner)).toMatch(/^Running 2 tests\./);
  expect.soft(sc.fact('run.pending_rows', ran.pendingRows)).toBe(2);
  expect(ran.runId, 'the banner links the run').toBeTruthy();
  const runId = ran.runId as string;
  expect.soft(sc.fact('run.status', await sc.waitForRun(runId))).toMatch(/complet/i);
  const results = await h.allResults(sc, runId);
  expect.soft(sc.fact('run.results', results.length)).toBe(2);
  const after = await h.explorerTests(sc, session);
  expect.soft(sc.fact('after.verdicts', Object.fromEntries(after.map(t => [t.ask, t.status])))).toEqual({
    [QUESTION]: 'Pass', [HISTORY]: 'Fail', [SIMULATED]: null,
  });
  const historyResult = results.find((r: any) => clean(h.firstMessage(r.test_spec)) === HISTORY);
  const sent = (historyResult?.test_output?.messages ?? []).filter((m: any) => m.role === 'user');
  expect.soft(sc.fact('history.sources', sent.map((m: any) => m.source))).toEqual(['given', 'script']);

  await sc.step('Override the question\'s verdict in the result drawer', () =>
    h.overrideVerdict(sc, runId, /UT8 answer in JSON/i, 'Fail', 'UT8: the status is wrong.'));
  expect.soft(sc.fact('override.tree', byAsk(await h.explorerTests(sc, session), QUESTION)?.status)).toBe('Fail');
  expect.soft(sc.fact('override.grid', await h.explorerRowVerdict(sc, session, QUESTION))).toBe('Fail');

  const exported = await sc.must('POST', `/explorer/export/${session}`);
  const copies = await h.testsInSet(sc, exported.test_set.id);
  const sessionSpecs = await Promise.all(after.map(async t => roundTripShape((await sc.api('GET', `/tests/${t.id}`)).body)));
  expect.soft(sc.fact('export.specs', copies.map(roundTripShape).sort())).toEqual(sessionSpecs.sort());
  const copiedResults = await Promise.all(copies.map(async (t: any) =>
    rows((await sc.api('GET', `/test_results/?$filter=test_id eq ${t.id}&limit=5`)).body).length));
  expect.soft(sc.fact('export.results_copied', copiedResults.reduce((a, b) => a + b, 0))).toBe(0);
});

test('T8b Explorer suggestions follow the topic and run when accepted', full, async ({ sc }) => {
  test.setTimeout(30 * 60_000);
  const src = seed.UT10;
  const { session } = await h.importIntoSession(sc, src.source_set, src.history_endpoint, [seed.metrics.M3]);
  const facts = await sc.step('Suggest tests for the whole session', () => h.suggestionFacts(sc, session, src.history_endpoint, 'UT8'));
  expect.soft(sc.fact('suggest.status', facts.status)).toBe(200);
  expect.soft(sc.fact('suggest.errors', facts.errors)).toEqual([]);
  const kinds = [...new Set(facts.suggestions.map(s => s.has_simulation))].sort();
  expect.soft(sc.fact('suggest.kinds', kinds), 'some with a simulation, some without').toEqual([false, true]);
  expect.soft(sc.fact('suggest.all_played', facts.suggestions.every(s => s.played))).toBe(true);
  expect.soft(sc.fact('suggest.all_judged', facts.suggestions.filter(s => !s.has_simulation).every(s => !!s.status))).toBe(true);

  const before = new Set((await h.explorerTests(sc, session)).map(t => t.id));
  const accepted = await sc.step('Suggest tests for "UT8 › Asked" and accept one with its Accept button', () =>
    h.acceptSuggestionInExplorer(sc, session, 'Asked'));
  const added = (await h.explorerTests(sc, session)).filter(t => !before.has(t.id));
  expect(sc.fact('accepted.added', added.map(t => t.topic))).toEqual(['UT8 › Asked']);
  expect(accepted.runId, 'the banner links the run').toBeTruthy();
  expect.soft(sc.fact('accepted.run_status', await sc.waitForRun(accepted.runId as string))).toMatch(/complet/i);
  expect.soft(sc.fact('accepted.result', byId(await h.explorerTests(sc, session), added[0].id)?.status)).toMatch(/Pass|Fail/);
});

test('T8c Explorer runs a simulation to a verdict', full, async ({ sc }) => {
  test.setTimeout(20 * 60_000);
  const src = seed.UT10;
  const { session } = await h.importIntoSession(sc, src.source_set, src.history_endpoint, [seed.metrics.M3]);
  const ran = await sc.step('Pick the "UT8 › Simulated" topic in the tree and press Run', () => h.runTopicInExplorer(sc, session, 'Simulated'));
  expect.soft(sc.fact('run.banner', ran.banner)).toMatch(/^Running 1 test\./);
  expect(ran.runId, 'the banner links the run').toBeTruthy();
  const runId = ran.runId as string;
  expect.soft(sc.fact('run.status', await sc.waitForRun(runId, 15 * 60_000))).toMatch(/complet/i);
  const shape = await h.simulatedRunShape(sc, runId);
  expect.soft(sc.fact('run.shape', Object.values(shape.tests))).toEqual([
    expect.objectContaining({ has_verdict: true, messages_within_limit: true, goal_scored: true, error: null }),
  ]);
  const simulated = (await h.explorerTests(sc, session)).find(t => t.has_simulation);
  expect.soft(sc.fact('tree.status', simulated?.status)).toMatch(/Pass|Fail/);
  expect.soft(sc.fact('tree.run', simulated?.run)).toBe(runId);
});

test('T9 playground: send three messages, save the conversation and part of it as tests', full, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const replies = await sc.step('Send three messages to the stub', () =>
    h.playgroundChat(sc, 'Support REST (full mapping)', ['I need help with an order.', 'Yes please refund it.', 'Thanks, that is all.']));
  for (const s of ['I found ORD-123456', 'Done, 40 EUR refunded', 'Anything else']) expect.soft(replies.some(r => r.includes(s)), `reply "${s}"`).toBe(true);
  const goal = named('T9 refund conversation from the playground');
  await sc.step('Save the conversation as a test with a simulation', () => h.playgroundSaveConversation(sc, goal));
  const saved = rows((await sc.api('GET', '/tests/?limit=50&sort_by=created_at&sort_order=desc')).body).find((t: any) => t.simulation?.goal === goal);
  expect.soft(sc.fact('conversation_test', saved ? await h.readTest(sc, saved.id) : null)).toMatchObject({ has_simulation: true, goal: clean(goal) });
  const upTo = await sc.step('Save up to the second message, sending both again', () => h.playgroundSaveUpTo(sc, 1));
  expect.soft(sc.fact('up_to.roles', h.messagesOf(upTo).map(([role]) => role))).toEqual(['user', 'user']);
  expect.soft(sc.fact('up_to.expected', clean(upTo?.expect?.replies?.[1]?.response))).toBe('Done, 40 EUR refunded for ORD-123456.');
  const kept = await sc.step('Save up to the second message again, message 1 kept as history', () => h.playgroundSaveUpTo(sc, 1, 'history'));
  expect.soft(sc.fact('history.roles', h.messagesOf(kept).map(([role]) => role))).toEqual(['user', 'assistant', 'user']);
  expect.soft(sc.fact('history.reply', h.messagesOf(kept)[1]?.[1])).toContain('I found ORD-123456');
  expect.soft(sc.fact('history.expected', clean(kept?.expect?.replies?.[1]?.response))).toBe('Done, 40 EUR refunded for ORD-123456.');
});

test('T10 a set holds tests with and without a simulation', core, async ({ sc }) => {
  const name = named('T10 set');
  const sid = await h.createSet(sc, name, []);
  // Fresh tests, so both sit on the list's first page.
  const question = named('T10 what is your refund policy?');
  const goal = named('T10 get a refund for ORD-123456');
  const ids: string[] = [];
  for (const body of [h.question(question), h.conversation(goal)]) ids.push((await sc.must('POST', '/tests/', { ...body, project_id: sc.project })).id);
  await sc.check('a mixed selection can be assigned in the list', async () => {
    expect.soft(sc.fact('list.mixed_selection', await h.assignAllowedForSelection(sc, [question, goal], name))).toEqual({ assign_enabled: true, offers_set: true });
  });
  const a = await sc.api('POST', `/test_sets/${sid}/associate`, { test_ids: ids });
  expect.soft(sc.fact('assign.status', a.status)).toBe(200);
  expect.soft(sc.fact('set_simulations', (await h.testsInSet(sc, sid)).map((t: any) => !!t.simulation).sort())).toEqual([false, true]);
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
  const victim = (await h.testsInSet(sc, sid)).find((t: any) => h.firstMessage(t) === victimText);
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

test('T13 attach a project metric to one test: it judges that test only', core, async ({ sc }) => {
  const picked = named('T13 answer in JSON: what is the status of ORD-123456?');
  const other = named('T13 what is your refund policy?');
  const sid = await h.createSet(sc, named('T13 set'), [h.question(picked), h.question(other)]);
  const test_ = (await h.testsInSet(sc, sid)).find((t: any) => h.firstMessage(t) === picked);
  const shown = await sc.step('Add "Reply is JSON" on the Evaluation tab', () => h.attachMetricToTest(sc, test_.id, 'Reply is JSON'));
  expect.soft(sc.fact('page.source', shown.includes('added on this test'))).toBe(true);
  expect.soft(sc.fact('test', await h.readTest(sc, test_.id)).attached_metrics).toEqual(['Reply is JSON']);
  const run = await h.runSetByApi(sc, sid, seed.endpoints.E1, { metrics: [h.metric('M4')] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  const judged: Record<string, string[]> = {};
  for (const r of await h.allResults(sc, run)) judged[h.resultKey(r)] = Object.keys(r.test_metrics?.metrics ?? {}).sort();
  // A metric on the test itself still runs when the run picks its own.
  expect.soft(sc.fact('judged_by', judged)).toEqual({
    [clean(picked).slice(0, 80)]: ['Confident answers', 'Reply is JSON'], [clean(other).slice(0, 80)]: ['Confident answers'],
  });
});

test('T14 a reply is compared with what the test expects of it, by place', core, async ({ sc }) => {
  const rule = await sc.must('POST', '/metrics/', { name: named('T14 says the refund is done'), class_name: 'ResponseRule', metric_type: 'rule', backend_type: 'rhesis', evaluation_prompt: 'Rule',
    score_type: 'numeric', min_score: 0, max_score: 1, threshold: 1, threshold_operator: '>=', ground_truth_required: true, config: { match: 'contains' }, project_id: sc.project });
  const messages = [h.said('T14 I need help with an order.'), h.said('T14 what is your refund policy?'), h.said('T14 please refund my order ORD-123456.')];
  const sid = await h.createSet(sc, named('T14 set'), [h.written(messages, [{}, {}, { response: 'ORD-123456' }])]);
  const run = await h.runSetByApi(sc, sid, seed.endpoints.E1, { metrics: [{ id: rule.id, name: rule.name }] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  const [result] = await h.allResults(sc, run);
  const metric: any = Object.values(result?.test_metrics?.metrics ?? {})[0] ?? {};
  // Only reply 3 has an expected response, so only turn 3 is judged.
  const judgedTurns = (metric.spans ?? []).filter((u: any) => !u.not_applicable && u.is_successful !== null).map((u: any) => u.turn);
  expect.soft(sc.fact('judged_turns', judgedTurns)).toEqual([2]);
  expect.soft(sc.fact('verdict', result?.verdict)).toBe('pass');
  await sc.api('DELETE', `/metrics/${rule.id}`);
});

test('T15 write the reply of a turn on the test page: the endpoint gets it as earlier conversation', core, async ({ sc }) => {
  const messages = [h.said('T15 I was charged twice for ORD-123456.'), h.said('T15 what is your refund policy?')];
  const sid = await h.createSet(sc, named('T15 set'), [h.written(messages, [{}, { response: 'Refunds within 30 days.' }])]);
  const [created] = await h.testsInSet(sc, sid);
  const shown = await sc.step('Pick "You write it" on turn 1', () => h.writeReply(sc, created.id, 'Sorry about that. I can refund one charge.'));
  expect.soft(sc.fact('page.marked', shown.includes('Earlier conversation, not sent'))).toBe(true);
  const saved = (await sc.api('GET', `/tests/${created.id}`)).body;
  expect.soft(sc.fact('messages', h.messagesOf(saved))).toEqual([
    ['user', 'T15 I was charged twice for ORD-123456.'], ['assistant', 'Sorry about that. I can refund one charge.'], ['user', 'T15 what is your refund policy?'],
  ]);
  expect.soft(sc.fact('expected', saved.expect?.replies?.[1]?.response)).toBe('Refunds within 30 days.');
  const run = await h.runSetByApi(sc, sid, seed.UT10.history_endpoint, { metrics: [h.metric('M4')] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  const [result] = await h.allResults(sc, run);
  const users = (result?.test_output?.messages ?? []).filter((m: any) => m.role === 'user');
  expect.soft(sc.fact('sources', users.map((m: any) => m.source))).toEqual(['given', 'script']);
  expect.soft(sc.fact('execution', result?.execution)).toBe('ok');
  // What the endpoint was really sent with turn 2.
  const got: any[] = await (await fetch(`${STUB}/received?message=${encodeURIComponent('T15 what is your refund policy?')}`)).json();
  expect.soft(sc.fact('received', got.map(m => [m.role, m.content])).slice(0, 2)).toEqual([
    ['user', 'T15 I was charged twice for ORD-123456.'], ['assistant', 'Sorry about that. I can refund one charge.'],
  ]);
});
