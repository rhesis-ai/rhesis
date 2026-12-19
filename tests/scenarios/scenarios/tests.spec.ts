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

  const more = named('T1 more turns: where is my refund?');
  const { exported, testId } = await sc.step('Export a row, then open it with "More turns in the editor"', () =>
    h.writerExportThenEditor(sc, { input: more, category: 'Reliability', topic: 'Refunds', requirement: 'Reliability' }));
  expect.soft(sc.fact('export.records', (exported as any[]).map(r => ({ topic: r.topic, requirement: r.requirement, input: clean(r.turns?.[0]?.input) })))).toEqual([
    { topic: 'Reliability › Refunds', requirement: 'Reliability', input: clean(more) },
  ]);
  expect.soft(sc.fact('editor.test', await h.readTest(sc, testId))).toMatchObject({ facet: 'scripted', input: clean(more), topic: 'Refunds', requirement: 'Reliability' });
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

  await sc.check('the Run Test drawer refuses given history on an endpoint without {{ messages }}', async () => {
    const given = await sc.must('POST', '/tests/', { ...h.question(named('T3 please refund one of the charges.'), { topic: 'Reliability › Refunds' }),
      turns: [{ input: 'T3 I was charged twice for ORD-123456.', reply: 'Sorry about that. I can refund one of the charges.' },
        { input: named('T3 please refund one of the charges.'), expect: {} }], project_id: sc.project });
    const NO_HISTORY = 'Support REST (full mapping)';
    const HISTORY = 'Support REST (history)';
    const drawer = sc.fact('run_drawer', await h.runTestDrawerFacts(sc, given.id, [NO_HISTORY, HISTORY]));
    expect.soft(drawer[NO_HISTORY]).toEqual({ run_enabled: false, captioned_turns: ['Turn 1'], tooltip: h.HISTORY_REFUSED });
    expect.soft(drawer[HISTORY]).toEqual({ run_enabled: true, captioned_turns: [], tooltip: null });
  });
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

// A goal next to an input keeps the turn; "reviewer" isn't a test field; expected_response is skipped.
const EXTRA_CSV = 'input,goal,topic,requirement,reviewer,expected_response\n' +
  '"T5 extra: where is my parcel ORD-123456?","T5 extra: find out when the parcel arrives",Shipping,Reliability,Ana,"It arrives tomorrow."\n';

/** What a test runs as, asks and expects, read the same from any set listing. */
const roundTripShape = (t: any) => JSON.stringify([
  t.simulation ? 'simulated' : 'scripted',
  (t.turns ?? []).map((turn: any) => [turn.input, turn.reply ?? null, turn.expect?.response ?? null]),
  t.expect?.goal ?? null, t.simulation?.max_turns ?? null, t.simulation?.instructions ?? null,
]);

test('T5 import CSVs: questions, goals, mixed, a downloaded set, and a file with columns to leave out', core, async ({ sc }) => {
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

  await sc.check('a downloaded set imports back whole', async () => {
    const topic = 'Reliability › Round trip';
    const scripted = h.question('T5 rt: please refund one of the charges.', { expected: 'Done, one charge refunded.', topic });
    const sid = await h.createSet(sc, named('T5 round trip'), [
      h.question('T5 rt: what is your refund policy?', { expected: 'Refunds within 30 days.', topic }),
      { ...scripted, expect: { goal: 'T5 rt: get one charge refunded' },
        turns: [{ input: 'T5 rt: I was charged twice for ORD-123456.', reply: 'Sorry about that. I can refund one of the charges.' }, ...scripted.turns] },
      h.conversation('T5 rt: get a refund for ORD-123456', { maxTurns: 3, instructions: 'Be polite.', topic }),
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
    facet: 'scripted', input: 'T5 extra: where is my parcel ORD-123456?', goal: 'T5 extra: find out when the parcel arrives', expected_response: null,
  });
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

const byId = (list: any[], id: string) => list.find(t => t.id === id);
/** What a test asks and expects, turn by turn, read the same from any test listing. */
const specShape = (t: any) => JSON.stringify([
  (t.turns ?? []).map((turn: any) => [clean(turn.input), turn.reply ?? null, turn.expect?.response ?? null]),
  t.simulation?.max_turns ?? null, t.expect?.goal ?? null,
]);

test('T8 the Explorer edits, runs and exports whole tests', core, async ({ sc }) => {
  test.setTimeout(15 * 60_000);
  const src = seed.UT10;
  const QUESTION = 'UT8 answer in JSON: what is the status of ORD-123456?';
  const GIVEN = 'UT8 I was charged twice for ORD-123456.';
  const SIMULATED = 'UT8 get a refund for ORD-123456';
  const { session, imported } = await sc.step('Import the source set into a session on the history endpoint', () =>
    h.importIntoSession(sc, src.source_set, src.history_endpoint, [seed.metrics.M3]));
  expect(sc.fact('imported', imported)).toBe(3);
  const listed = await h.explorerTests(sc, session);
  const byAsk = (rowsNow: any[], ask: string) => rowsNow.find(t => t.ask === ask);
  expect.soft(sc.fact('listed', listed.map(t => [t.ask, t.facet, t.turns, t.given]).sort())).toEqual([
    [GIVEN, 'scripted', 2, [true, false]],
    [QUESTION, 'scripted', 1, [false]],
    [SIMULATED, 'simulated', 0, []],
  ].sort());
  expect.soft(sc.fact('listed.results', listed.map(t => t.status))).toEqual([null, null, null]);

  const scripted = byAsk(listed, GIVEN);
  const NEW_TURN = 'UT8 please refund my order ORD-123456, one charge only.';
  await sc.step('Change what the user says on turn 2 of the scripted test', () => h.editTurnInput(sc, scripted.id, 2, NEW_TURN));
  const edited = (await sc.api('GET', `/tests/${scripted.id}`)).body;
  expect.soft(sc.fact('edited', (edited?.turns ?? []).map((t: any) => [clean(t.input), t.reply != null]))).toEqual([
    [GIVEN, true], [NEW_TURN, false],
  ]);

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
    [QUESTION]: 'Pass', [GIVEN]: 'Fail', [SIMULATED]: null,
  });
  const givenResult = results.find((r: any) => clean(r.test_spec?.turns?.[0]?.input ?? '') === GIVEN);
  expect.soft(sc.fact('given.sources', (givenResult?.test_output?.turns ?? []).map((t: any) => t.source))).toEqual(['given', 'script']);

  await sc.step('Override the question\'s verdict in the result drawer', () =>
    h.overrideVerdict(sc, runId, /UT8 answer in JSON/i, 'Fail', 'UT8: the status is wrong.'));
  expect.soft(sc.fact('override.tree', byAsk(await h.explorerTests(sc, session), QUESTION)?.status)).toBe('Fail');
  expect.soft(sc.fact('override.grid', await h.explorerRowVerdict(sc, session, QUESTION))).toBe('Fail');

  const exported = await sc.must('POST', `/explorer/export/${session}`);
  const copies = await h.testsInSet(sc, exported.test_set.id);
  const sessionSpecs = await Promise.all(after.map(async t => specShape((await sc.api('GET', `/tests/${t.id}`)).body)));
  expect.soft(sc.fact('export.specs', copies.map(specShape).sort())).toEqual(sessionSpecs.sort());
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
  const kinds = [...new Set(facts.suggestions.map(s => s.facet))].sort();
  expect.soft(sc.fact('suggest.kinds', kinds)).toEqual(['scripted', 'simulated']);
  expect.soft(sc.fact('suggest.all_played', facts.suggestions.every(s => s.played))).toBe(true);
  expect.soft(sc.fact('suggest.all_judged', facts.suggestions.filter(s => s.facet === 'scripted').every(s => !!s.status))).toBe(true);

  const before = new Set((await h.explorerTests(sc, session)).map(t => t.id));
  const accepted = await sc.step('Suggest tests for "UT8 › Asked" and accept a scripted one with its Accept button', () =>
    h.acceptSuggestionInExplorer(sc, session, 'Asked'));
  const added = (await h.explorerTests(sc, session)).filter(t => !before.has(t.id));
  expect(sc.fact('accepted.added', added.map(t => [t.topic, t.facet]))).toEqual([['UT8 › Asked', 'scripted']]);
  expect(accepted.runId, 'the banner links the run').toBeTruthy();
  expect.soft(sc.fact('accepted.run_status', await sc.waitForRun(accepted.runId as string))).toMatch(/complet/i);
  expect.soft(sc.fact('accepted.result', byId(await h.explorerTests(sc, session), added[0].id)?.status)).toMatch(/Pass|Fail/);
});

test('T8c Explorer runs a simulated test to a verdict', full, async ({ sc }) => {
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
    expect.objectContaining({ has_verdict: true, turns_within_limit: true, goal_scored: true, error: null }),
  ]);
  const simulated = (await h.explorerTests(sc, session)).find(t => t.facet === 'simulated');
  expect.soft(sc.fact('tree.status', simulated?.status)).toMatch(/Pass|Fail/);
  expect.soft(sc.fact('tree.run', simulated?.run)).toBe(runId);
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
  const given = await sc.step('Save up to the second turn again, turn 1 kept as given history', () => h.playgroundSaveUpToTurn(sc, 1, 'given'));
  const turns: any[] = given?.turns ?? [];
  expect.soft(sc.fact('given_test.turns', turns.map(t => ({ given: t.reply != null, expected: t.expect?.response != null })))).toEqual([
    { given: true, expected: false }, { given: false, expected: true },
  ]);
  expect.soft(sc.fact('given_test.reply', clean(turns[0]?.reply))).toContain('I found ORD-123456');
  expect.soft(sc.fact('given_test.expected', clean(turns[1]?.expect?.response))).toBe('Done, 40 EUR refunded for ORD-123456.');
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
