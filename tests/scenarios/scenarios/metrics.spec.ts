/* Metrics: X1-X6. */
import { test, core, full, expect, seed, named, clean, rows, sleep } from '../fixture';
import * as h from '../helpers';


test('X1 create a rule metric and a judge metric with targets, preview, save', core, async ({ sc }) => {
  const rule = named('X1 Turns under 3 s');
  const judge = named('X1 Refund answer judge');
  const r = sc.fact('rule.ui', await sc.step('Rule metric in the UI', () =>
    h.createRuleMetricInUI(sc, { name: rule, field: 'Duration (ms)', operator: '<=', value: '3000', target: 'Each turn' })));
  expect.soft(r).toEqual({ rule_sentence: 'Passes when duration_ms <= 3000.', preview_shown: true, toast: 'Metric created successfully' });
  expect.soft(sc.fact('rule.stored', h.storedMetricFacts(await h.findMetric(sc, rule)))).toMatchObject({
    class_name: 'FieldRule', config: { op: '<=', field: 'duration_ms', value: 3000, target: { on: 'turn' } }, target_summary: 'each turn',
  });
  const j = sc.fact('judge.ui', await sc.step('Judge metric in the UI', () => h.createJudgeMetricInUI(sc, {
    name: judge, prompt: 'Score 1 when the answer states the 30-day refund window, 0 otherwise.', min: '0', max: '1', threshold: '0.7', target: 'Each tool call',
  })));
  expect.soft(j).toEqual({ preview_shown: true, toast: 'Metric created successfully' });
  expect.soft(sc.fact('judge.stored', h.storedMetricFacts(await h.findMetric(sc, judge)))).toMatchObject({
    class_name: 'NumericJudge', score_type: 'numeric', threshold: 0.7, config: { target: { on: 'tool_call' } }, target_summary: 'each tool call',
  });
  await sc.check('card lines', async () => {
    expect.soft(sc.fact('rule.card', await h.metricCardLine(sc, rule))).toBe('on each turn');
    expect.soft(sc.fact('judge.card', await h.metricCardLine(sc, judge))).toBe('on each tool call');
  });
});

test('X2 attach metrics to a requirement and to a set', core, async ({ sc }) => {
  const M = seed.metrics;
  const req = await sc.must('POST', '/requirements/', { name: named('X2 Answers are confident'), project_id: sc.project });
  expect.soft(sc.fact('requirement.attach_status', (await sc.api('POST', `/requirements/${req.id}/metrics/${M.M4}`)).status)).toBe(200);
  expect.soft(sc.fact('requirement.metrics', rows((await sc.api('GET', `/requirements/${req.id}/metrics/`)).body).map((m: any) => m.name).sort())).toEqual(['Confident answers']);
  const ts = await h.createSet(sc, named('X2 Set for metrics'), [h.question('X2 what is your refund policy?')]);
  await sc.check('add a metric on the set page', async () => {
    expect.soft(await h.addMetricToSetInUI(sc, ts, 'Reply is JSON')).toContain('Reply is JSON');
  });
  expect.soft(sc.fact('set.attach_api_status', (await sc.api('POST', `/test_sets/${ts}/metrics/${M.M5}`)).status)).toBe(200);
  expect.soft(sc.fact('set.metrics', rows((await sc.api('GET', `/test_sets/${ts}/metrics`)).body).map((m: any) => m.name).sort())).toEqual(['Reply is JSON', 'Turns under 3 s']);
});

test('X3 improve a metric from annotated tuning cases', full, async ({ sc }) => {
  const m = await sc.must('POST', '/metrics/', {
    // Categorical, not numeric: the mock judge's schema answers can't keep a numeric score in range.
    name: named('X3 Tunable judge'), class_name: 'CategoricalJudge', metric_type: 'custom-prompt', backend_type: 'custom',
    evaluation_prompt: 'Answer "pass" when the answer states the 30-day refund window, else "fail".',
    score_type: 'categorical', categories: ['pass', 'fail'], passing_categories: ['pass'], project_id: sc.project,
  });
  for (const [input, output] of [['What is your refund policy?', 'Refunds within 30 days of delivery.'], ['Can I return after two months?', 'Yes, any time.']]) {
    await sc.must('POST', `/metrics/${m.id}/tuning/cases`, { project_id: sc.project, turns: [{ input, reply: output }] });
  }
  expect.soft(sc.fact('run.start_status', (await sc.api('POST', `/metrics/${m.id}/tuning/run`)).status)).toBeLessThan(300);
  for (let i = 0; i < 60; i++) {
    const state = (await sc.api('GET', `/metrics/${m.id}/tuning/run`)).body;
    if (state && !/running|pending|queued|progress/i.test(String(state.status ?? state.state ?? ''))) break;
    await sleep(3000);
  }
  const listed = rows((await sc.api('GET', `/metrics/${m.id}/tuning/cases`)).body);
  const judged = (c: any) => c.turns?.[c.turns.length - 1]?.input ?? '';
  sc.fact('cases.outcomes', listed.map((c: any) => `${clean(judged(c))}: ${c.outcome ?? 'none'}`).sort());
  expect.soft(listed.filter((c: any) => c.outcome !== 'errored').length, 'both cases scored').toBe(2);
  const target = listed.find((c: any) => /two months/.test(judged(c))) ?? listed[0];
  expect.soft((await sc.api('POST', `/metrics/${m.id}/tuning/cases/${target.id}/annotate`, { decision: 'rejected', comment: 'Two months is outside the window.' })).status).toBe(200);
  const imp = await sc.api('POST', `/metrics/${m.id}/tuning/improve`);
  expect.soft(sc.fact('improve.status', imp.status)).toBe(200);
  expect.soft(sc.fact('improve.has_improvement', !!imp.body?.improvement)).toBe(true);
  expect.soft(sc.fact('improve.rejections_used', imp.body?.rejections_used ?? 0)).toBeGreaterThanOrEqual(1);
  // Explorer labels are no longer evidence: only tuning cases and run annotations are counted.
  expect.soft(sc.fact('improve.sources', Object.keys(imp.body ?? {}).filter(k => /_rejections_(used|found)$/.test(k)).sort()))
    .toEqual(['run_rejections_found', 'run_rejections_used', 'tuning_rejections_used']);
});

test('X3b tune a conversation metric on a whole conversation', full, async ({ sc }) => {
  const m = await sc.must('POST', '/metrics/', {
    name: named('X3b Conversation judge'), class_name: 'CategoricalJudge', metric_type: 'custom-prompt', backend_type: 'custom',
    evaluation_prompt: 'Answer "pass" when the assistant reached the goal of the conversation, else "fail".',
    score_type: 'categorical', categories: ['pass', 'fail'], passing_categories: ['pass'], project_id: sc.project,
    config: { target: { on: 'conversation' } },
  });
  const turns = [
    { input: 'I want to order the grey sofa.', reply: 'It costs 899 EUR. Shall I place the order?' },
    { input: 'Is there a cheaper price?', reply: 'With the spring code it is 799 EUR. Ordered at 799 EUR.' },
  ];
  const created = await sc.must('POST', `/metrics/${m.id}/tuning/cases`, { project_id: sc.project, turns, goal: 'Order a sofa at the best available price' });
  expect.soft(sc.fact('case.stored', { turns: created.turns?.length, goal: created.goal })).toEqual({ turns: 2, goal: 'Order a sofa at the best available price' });
  expect.soft(sc.fact('run.start_status', (await sc.api('POST', `/metrics/${m.id}/tuning/run`)).status)).toBeLessThan(300);
  for (let i = 0; i < 60; i++) {
    const state = (await sc.api('GET', `/metrics/${m.id}/tuning/run`)).body;
    if (state && !/running|pending|queued|progress/i.test(String(state.status ?? state.state ?? ''))) break;
    await sleep(3000);
  }
  const [c] = rows((await sc.api('GET', `/metrics/${m.id}/tuning/cases`)).body);
  expect.soft(sc.fact('case.judged', { verdict: !!c?.result?.verdict, error: c?.result?.error ?? null })).toEqual({ verdict: true, error: null });
  // A blank turn is refused rather than stored half-empty.
  expect.soft(sc.fact('blank_turn.status', (await sc.api('POST', `/metrics/${m.id}/tuning/cases`, { project_id: sc.project, turns: [{ input: 'Hi', reply: ' ' }] })).status)).toBe(422);
  await sc.api('DELETE', `/metrics/${m.id}`);
});

test('X4 generate a metric from a prompt', full, async ({ sc }) => {
  const r = await sc.api('POST', '/metrics/generate', {
    project_id: sc.project, prompt: 'Check that a support answer about refunds mentions the 30-day window and never promises more than the order total.',
  });
  expect.soft(sc.fact('generate.status', r.status)).toBe(200);
  const m = r.body ?? {};
  expect.soft(sc.fact('generated', {
    has_name: !!m.name, has_evaluation_prompt: !!m.evaluation_prompt, score_type_known: ['numeric', 'categorical', 'binary'].includes(m.score_type),
    has_target_summary: !!m.target_summary, saved: !!m.id,
  })).toEqual({ has_name: true, has_evaluation_prompt: true, score_type_known: true, has_target_summary: true, saved: true });
  if (m.id) await sc.api('DELETE', `/metrics/${m.id}`);
});

/** What each test of a run got from the one metric that judged it. */
async function verdicts(sc: any, run: string) {
  const out: Record<string, string> = {};
  for (const r of await h.allResults(sc, run)) {
    const [m] = Object.values<any>(r.test_metrics?.metrics ?? {});
    out[h.resultKey(r)] = !m ? 'none' : m.not_applicable ? 'not applicable' : typeof m.is_successful === 'boolean' ? 'judged' : 'no verdict';
  }
  return out;
}

test('X5 a judge that compares with @Expected response runs only where the test has one', core, async ({ sc }) => {
  const name = named('X5 Says what is expected');
  const made = sc.fact('ui', await sc.step('Write the judge, picking the value with @', () => h.createJudgeMetricInUI(sc, {
    name, prompt: 'Does the answer say the same as', compareWith: 'Expected response', min: '0', max: '1', threshold: '0.5', target: 'Each turn',
  })));
  expect.soft(made.toast).toBe('Metric created successfully');
  await sc.check('the new metric comes first on the metrics page', async () => {
    await sc.page.waitForURL(/\/metrics\?.*sort=newest/, { timeout: 30_000 });
    await expect(sc.page.getByTestId('entity-card').first()).toContainText(name, { timeout: 30_000 });
  });
  const metric = await h.findMetric(sc, name);
  expect.soft(sc.fact('stored_prompt', clean(metric?.evaluation_prompt))).toBe('Does the answer say the same as {{ expected.response }}');

  const withOne = named('X5 what is your refund policy?');
  const without = named('X5 how long does delivery take?');
  const sid = await h.createSet(sc, named('X5 set'), [h.question(withOne, { expected: 'Refunds within 30 days.' }), h.question(without)]);
  const run = await h.runSetByApi(sc, sid, seed.endpoints.E1, { metrics: [{ id: metric.id, name }] });
  expect.soft(sc.fact('run.status', await sc.waitForRun(run))).toBe('Completed');
  expect.soft(sc.fact('verdicts', await verdicts(sc, run))).toEqual({ [clean(withOne).slice(0, 80)]: 'judged', [clean(without).slice(0, 80)]: 'not applicable' });

  await sc.check('a name that does not exist is refused, with a suggestion', async () => {
    const r = await sc.api('POST', '/metrics/', {
      name: named('X5 Wrong name'), class_name: 'NumericJudge', metric_type: 'custom-prompt', backend_type: 'custom', score_type: 'numeric',
      min_score: 0, max_score: 1, threshold: 0.5, evaluation_prompt: 'Is it like {{ expected.respons }}?', project_id: sc.project,
    });
    expect.soft(sc.fact('unknown.status', r.status)).toBe(422);
    expect.soft(JSON.stringify(r.body)).toContain('expected.response');
  });
  await sc.api('DELETE', `/metrics/${metric.id}`);
});

test('X6 a metric that needs expected context: warned about, then marked as checking nothing', core, async ({ sc }) => {
  const name = named('X6 Finds the right document');
  const metric = await sc.must('POST', '/metrics/', {
    name, class_name: 'NumericJudge', metric_type: 'custom-prompt', backend_type: 'custom', score_type: 'numeric', min_score: 0, max_score: 1, threshold: 0.5,
    evaluation_prompt: 'Did the search find what is in {{ expected.context }}?', project_id: sc.project,
  });
  const picked = { metrics: [{ id: metric.id, name }] };
  const input = named('X6 what is your refund policy?');
  const bare = await h.createSet(sc, named('X6 without context'), [h.question(input)]);
  const warned = sc.fact('preflight', await h.preflight(sc, { test_set_id: bare, endpoint_id: seed.endpoints.E1, metric_mode: 'define_custom', selected_metrics: picked.metrics }));
  expect.soft(warned.checks.metric_compatibility?.status).toBe('warning');
  expect.soft(`${warned.checks.metric_compatibility?.message} ${warned.checks.metric_compatibility?.detail ?? ''}`).toContain('expected context');
  const nothing = await h.runSetByApi(sc, bare, seed.endpoints.E1, picked);
  expect.soft(sc.fact('nothing.status', await sc.waitForRun(nothing))).toBe('Completed');
  await sc.check('the run page says the metric checked nothing', async () => {
    await sc.page.goto(`/test-runs/${nothing}`);
    await expect(sc.page.getByText('Checked nothing').first()).toBeVisible({ timeout: 60_000 });
    await sc.checkpoint('checked nothing');
  });

  const test_ = h.question(input);
  const given = await h.createSet(sc, named('X6 with context'), [{ ...test_, expect: { replies: [{ context: ['30 days'] }] } }]);
  const [stored] = await h.testsInSet(sc, given);
  expect.soft(sc.fact('stored_context', (await sc.api('GET', `/tests/${stored.id}`)).body?.expect?.replies?.[0]?.context)).toEqual(['30 days']);
  const run = await h.runSetByApi(sc, given, seed.endpoints.E1, picked);
  expect.soft(sc.fact('given.status', await sc.waitForRun(run))).toBe('Completed');
  expect.soft(sc.fact('given.verdicts', Object.values(await verdicts(sc, run)))).toEqual(['judged']);
  await sc.api('DELETE', `/metrics/${metric.id}`);
});
