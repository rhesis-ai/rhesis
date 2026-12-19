/* Metrics: X1-X4. */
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
