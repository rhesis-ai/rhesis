/* Shared readers and builders: API data in, comparable facts out. */
import { expect } from '@playwright/test';
import { Scenario, rows, sortBy, sortKeys, clean, seed, BACKEND, ADMIN_TOKEN } from '../fixture';

export const SEP = ' › ';
const TOPIC = `Reliability${SEP}Support`;

const METRIC_NAMES: Record<string, string> = { M1: 'Refund policy', M3: 'Reply is JSON', M4: 'Confident answers', M5: 'Turns under 3 s' };

/** A seeded metric as a run setting: metric('M3') is "Reply is JSON". */
export const metric = (key: string) => ({ id: seed.metrics[key] as string, name: METRIC_NAMES[key] });

// ------------------------------------------------------------------ test payloads (new shape)

export function question(input: string, opts: { expected?: string; toolCalls?: { name: string }[]; topic?: string; requirement?: string } = {}) {
  const expect: Record<string, any> = {};
  if (opts.expected) expect.response = opts.expected;
  if (opts.toolCalls) expect.tool_calls = opts.toolCalls;
  return { turns: [{ input, expect }], topic: opts.topic ?? TOPIC, requirement: opts.requirement ?? 'Reliability', language_code: 'en' };
}

export function conversation(goal: string, opts: { maxTurns?: number; instructions?: string; topic?: string; requirement?: string; toolCalls?: { name: string }[] } = {}) {
  const simulation: Record<string, any> = { max_turns: opts.maxTurns ?? 3 };
  if (opts.instructions) simulation.instructions = opts.instructions;
  const exp: Record<string, any> = { goal };
  if (opts.toolCalls) exp.tool_calls = opts.toolCalls;
  return { simulation, expect: exp, topic: opts.topic ?? TOPIC, requirement: opts.requirement ?? 'Reliability' };
}

/** Create a set from test payloads. Returns its id. */
export async function createSet(sc: Scenario, name: string, tests: any[], project = sc.project): Promise<string> {
  return (await sc.must('POST', '/test_sets/bulk', { name, project_id: project, tests }, { project })).id;
}

// ------------------------------------------------------------------ readers

/** Key a test (or a result's test_spec) by what a user wrote: its first turn, or its goal. */
export function testKey(test: any): string {
  const input = test?.turns?.[0]?.input;
  if (input && !test?.simulation) return clean(input).slice(0, 80);
  const goal = test?.expect?.goal;
  if (goal) return `goal: ${clean(goal).slice(0, 74)}`;
  if (input) return clean(input).slice(0, 80);
  return 'untitled';
}

/** A result's test as it was run: test_spec (a result's embedded test carries no question). */
export const resultKey = (r: any) => testKey(r.test_spec ?? r.test);

/** Category and topic as a user typed them, from the topic levels (category = level 1). */
export function splitTopic(topic: any): { category: string | null; topic: string | null } {
  const levels: string[] = Array.isArray(topic?.levels) ? topic.levels : topic?.name ? String(topic.name).split(SEP) : [];
  if (!levels.length) return { category: null, topic: null };
  if (levels.length === 1) return { category: null, topic: levels[0] };
  return { category: levels[0], topic: levels.slice(1).join(SEP) };
}

/** What a user wrote on a test, read back through the API. */
export async function readTest(sc: Scenario, id: string) {
  const t = (await sc.api('GET', `/tests/${id}`)).body ?? {};
  const files = rows((await sc.api('GET', `/tests/${id}/files`)).body);
  const turns: any[] = t.turns ?? [];
  const first = turns[0];
  const sim = t.simulation ?? null;
  const ex = t.expect ?? {};
  const out: Record<string, any> = {
    facet: t.facet ?? (sim ? 'simulated' : 'scripted'),
    input: first?.input ? clean(first.input) : null,
    expected_response: first?.expect?.response ? clean(first.expect.response) : null,
    ...splitTopic(t.topic),
    requirement: t.requirement?.name ?? null,
    files: files.map((f: any) => f.filename ?? f.name).sort(),
    tags: (t.tags ?? []).map((x: any) => x.name).sort(),
  };
  const put = (k: string, v: any) => {
    if (v !== undefined && v !== null) out[k] = typeof v === 'string' ? clean(v) : v;
  };
  put('goal', ex.goal);
  put('instructions', sim?.instructions);
  put('restrictions', ex.restrictions);
  put('scenario', sim?.scenario);
  put('min_turns', sim?.min_turns);
  put('max_turns', sim?.max_turns);
  const turnCalls = first?.expect?.tool_calls;
  if (turns.length === 1 && turnCalls?.length) out.expected_tool_calls = turnCalls.map((c: any) => c.name ?? c);
  if (ex.tool_calls?.length) out.tool_calls_anywhere = ex.tool_calls.map((c: any) => c.name ?? c);
  if (turns.length > 1) out.turn_count = turns.length;
  return out;
}

/** Tests whose first turn contains the text. `prompt/content` is gone from the OData filter, so page. */
export async function findTestsByInput(sc: Scenario, text: string): Promise<any[]> {
  const out: any[] = [];
  for (let skip = 0; skip < 5000; skip += 100) {
    const page = rows((await sc.api('GET', `/tests/?limit=100&skip=${skip}&sort_by=created_at&sort_order=desc`)).body);
    out.push(...page.filter((t: any) => String(t.turns?.[0]?.input ?? '').includes(text)));
    if (page.length < 100) break;
  }
  return out;
}

export async function testsInSet(sc: Scenario, setId: string): Promise<any[]> {
  return rows((await sc.api('GET', `/test_sets/${setId}/tests?limit=100`)).body);
}

export async function findSet(sc: Scenario, name: string): Promise<any | undefined> {
  const q = encodeURIComponent(`name eq '${name.replace(/'/g, "''")}'`);
  return rows((await sc.api('GET', `/test_sets/?$filter=${q}&limit=5`)).body)[0];
}

export async function allResults(sc: Scenario, runId: string): Promise<any[]> {
  const out: any[] = [];
  for (let skip = 0; ; skip += 100) {
    const page = rows((await sc.api('GET', `/test_results/?$filter=test_run_id eq ${runId}&limit=100&skip=${skip}`)).body);
    out.push(...page);
    if (page.length < 100) return out;
  }
}

/** Metric verdicts of one result, keyed by metric name plus the unit label. */
export function metricFacts(result: any, opts: { scores?: boolean } = {}) {
  const metrics = result?.test_metrics?.metrics ?? {};
  const out: Record<string, any> = {};
  for (const [name, m] of Object.entries<any>(metrics)) {
    const unit = m.label ? `${name} [${m.label}]` : name;
    out[unit] = opts.scores && typeof m.score === 'number' ? { pass: m.is_successful ?? null, score: +Number(m.score).toFixed(2) } : m.is_successful ?? null;
  }
  return sortKeys(out);
}

export type RunFacts = { status: string | null; counts: Record<string, number>; tests: Record<string, { verdict: string; execution: string; metrics: Record<string, any> }> };

/** A finished run: status, counts and per-test verdicts and metrics. */
export async function runFacts(sc: Scenario, runId: string, opts: { scores?: boolean } = {}): Promise<RunFacts> {
  const run = (await sc.api('GET', `/test_runs/${runId}`)).body;
  const results = await allResults(sc, runId);
  const counts: Record<string, number> = { results: results.length };
  const tests: RunFacts['tests'] = {};
  for (const r of sortBy(results, resultKey)) {
    const verdict = String(r.verdict ?? 'none');
    const execution = String(r.execution ?? 'none');
    counts[`verdict.${verdict}`] = (counts[`verdict.${verdict}`] ?? 0) + 1;
    counts[`execution.${execution}`] = (counts[`execution.${execution}`] ?? 0) + 1;
    let key = resultKey(r);
    while (tests[key]) key += ' (dup)';
    tests[key] = { verdict, execution, metrics: metricFacts(r, opts) };
  }
  return { status: run?.status?.name ?? null, counts, tests };
}

/** What the stub answers decides the rule metrics: only "answer in JSON" replies are JSON, only
 *  "not sure about my parcel" is unconfident, only "slow lane" takes over 3 s. */
export function expectedRule(metric: string, key: string): boolean | undefined {
  if (metric.startsWith('Reply is JSON')) return /answer in json/i.test(key);
  if (metric.startsWith('Confident answers')) return !/not sure about my parcel/i.test(key);
  if (metric.startsWith('Turns under 3 s')) return !/slow lane/i.test(key);
  return undefined;
}

/** Assert a stub run: it completed, every test ran, and each rule metric gave the stub's verdict. */
export function expectStubRun(f: RunFacts, tests: number, metrics: string[]) {
  expect.soft(f.status, 'run status').toBe('Completed');
  expect.soft(f.counts.results, 'results').toBe(tests);
  expect.soft(f.counts['execution.ok'] ?? 0, 'tests that ran').toBe(tests);
  for (const [key, t] of Object.entries(f.tests)) {
    for (const m of metrics) {
      const unit = Object.keys(t.metrics).find(u => u.startsWith(m));
      expect.soft(unit, `${key}: ${m} scored`).toBeTruthy();
      const want = expectedRule(m, key);
      if (unit && want !== undefined) {
        const got = t.metrics[unit];
        expect.soft(typeof got === 'object' && got ? got.pass : got, `${key}: ${m}`).toBe(want);
      }
    }
    const all = Object.values(t.metrics).map(v => (typeof v === 'object' && v ? v.pass : v));
    if (metrics.every(m => expectedRule(m, key) !== undefined) && Object.keys(t.metrics).length === metrics.length) {
      expect.soft(t.verdict, `${key}: verdict`).toBe(all.every(Boolean) ? 'pass' : 'fail');
    }
  }
}

/** A raw call as the admin, for uploads and downloads sc.api() can't make. */
export function rawFetch(sc: Scenario, p: string, init: RequestInit = {}) {
  return fetch(`${BACKEND}${p}`, { ...init, headers: { Authorization: `Bearer ${ADMIN_TOKEN}`, 'X-Project-Id': sc.project, ...(init.headers ?? {}) } });
}

/** A multipart body holding one file under `field`, plus plain fields. */
export function form(field: string, content: Buffer | string, filename: string, type: string, fields: Record<string, string> = {}) {
  const f = new FormData();
  f.append(field, new Blob([content], { type }), filename);
  for (const [k, v] of Object.entries(fields)) f.append(k, v);
  return f;
}
