/* Shared readers and builders: API data in, comparable facts out. */
import { expect } from '@playwright/test';
import { Scenario, rows, sortBy, sortKeys, clean, seed, BACKEND, ADMIN_TOKEN } from '../fixture';


const METRIC_NAMES: Record<string, string> = { M1: 'Refund policy', M3: 'Reply is JSON', M4: 'Confident answers', M5: 'Turns under 3 s' };

/** A seeded metric as a run setting: metric('M3') is "Reply is JSON". */
export const metric = (key: string) => ({ id: seed.metrics[key] as string, name: METRIC_NAMES[key] });

// ------------------------------------------------------------------ test payloads

type Call = { name: string };
type Labels = { category?: string; topic?: string; requirement?: string; toolCalls?: Call[] };

const labels = (o: Labels) => ({ category: o.category ?? 'Reliability', topic: o.topic ?? 'Support', requirement: o.requirement ?? 'Reliability' });

/** A Single-Turn test. */
export function question(input: string, opts: Labels & { expected?: string } = {}) {
  return {
    test_type: 'Single-Turn', ...labels(opts),
    prompt: { content: input, language_code: 'en', ...(opts.expected ? { expected_response: opts.expected } : {}) },
    test_configuration: opts.toolCalls ? { expected_tool_calls: opts.toolCalls } : {},
  };
}

/** A Multi-Turn test: Penelope talks to the endpoint toward the goal. */
export function conversation(goal: string, opts: Labels & { maxTurns?: number; instructions?: string } = {}) {
  return {
    test_type: 'Multi-Turn', ...labels(opts),
    test_configuration: {
      goal, max_turns: opts.maxTurns ?? 3,
      ...(opts.instructions ? { instructions: opts.instructions } : {}),
      ...(opts.toolCalls ? { expected_tool_calls: opts.toolCalls } : {}),
    },
  };
}

/** Create a set from test payloads of one type. Returns its id. */
export async function createSet(sc: Scenario, name: string, tests: any[], project = sc.project): Promise<string> {
  const body = { name, project_id: project, test_set_type: tests[0]?.test_type ?? 'Single-Turn', tests };
  return (await sc.must('POST', '/test_sets/bulk', body, { project })).id;
}

// ------------------------------------------------------------------ readers

/** What a Single-Turn test asks. */
export const promptOf = (test: any): string | null => test?.prompt?.content ?? null;

/** Key a test by what a user wrote: its prompt, or its goal. */
export function testKey(test: any): string {
  const prompt = promptOf(test);
  if (prompt) return clean(prompt).slice(0, 80);
  const goal = test?.test_configuration?.goal;
  return goal ? `goal: ${clean(goal).slice(0, 74)}` : 'untitled';
}

export const resultKey = (r: any) => testKey(r.test);

/** What a user wrote on a test, read back through the API. */
export async function readTest(sc: Scenario, id: string) {
  const t = (await sc.api('GET', `/tests/${id}`)).body ?? {};
  const files = rows((await sc.api('GET', `/tests/${id}/files`)).body);
  const cfg = t.test_configuration ?? {};
  const out: Record<string, any> = {
    type: t.test_type?.type_value ?? null,
    prompt: t.prompt?.content ? clean(t.prompt.content) : null,
    expected_response: t.prompt?.expected_response ? clean(t.prompt.expected_response) : null,
    category: t.category?.name ?? null,
    topic: t.topic?.name ?? null,
    requirement: t.requirement?.name ?? null,
    files: files.map((f: any) => f.filename ?? f.name).sort(),
    tags: (t.tags ?? []).map((x: any) => x.name).sort(),
  };
  for (const k of ['goal', 'instructions', 'restrictions', 'scenario', 'min_turns', 'max_turns']) {
    if (cfg[k] !== undefined && cfg[k] !== null) out[k] = typeof cfg[k] === 'string' ? clean(cfg[k]) : cfg[k];
  }
  if (cfg.expected_tool_calls) out.expected_tool_calls = cfg.expected_tool_calls.map((c: any) => c.name ?? c);
  return out;
}

export async function findTestsByPrompt(sc: Scenario, text: string): Promise<any[]> {
  const q = encodeURIComponent(`contains(prompt/content,'${text.replace(/'/g, "''")}')`);
  return rows((await sc.api('GET', `/tests/?$filter=${q}&limit=100`)).body);
}

export async function testsInSet(sc: Scenario, setId: string): Promise<any[]> {
  return rows((await sc.api('GET', `/test_sets/${setId}/tests?limit=100`)).body);
}

export async function findSet(sc: Scenario, name: string): Promise<any | undefined> {
  const q = encodeURIComponent(`name eq '${name.replace(/'/g, "''")}'`);
  return rows((await sc.api('GET', `/test_sets/?$filter=${q}&limit=5`)).body)[0];
}

/** A run's results. A result embeds its test without the configuration, so a Multi-Turn test is
 *  read through the API to know its goal. */
export async function allResults(sc: Scenario, runId: string): Promise<any[]> {
  const out: any[] = [];
  for (let skip = 0; ; skip += 100) {
    const page = rows((await sc.api('GET', `/test_results/?$filter=test_run_id eq ${runId}&limit=100&skip=${skip}`)).body);
    out.push(...page);
    if (page.length < 100) break;
  }
  for (const r of out) {
    if (promptOf(r.test) || r.test?.test_configuration || !r.test_id) continue;
    const t = await sc.api('GET', `/tests/${r.test_id}`);
    if (t.status === 200) r.test = { ...r.test, ...t.body };
  }
  return out;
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
