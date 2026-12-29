/* Shared readers and builders: API data in, comparable facts out. */
import { expect } from '@playwright/test';
import { Scenario, rows, sortBy, sortKeys, clean, seed, BACKEND, ADMIN_TOKEN } from '../fixture';

export const SEP = ' › ';
const TOPIC = `Reliability${SEP}Support`;

const METRIC_NAMES: Record<string, string> = { M1: 'Refund policy', M3: 'Reply is JSON', M4: 'Confident answers', M5: 'Turns under 3 s' };

/** A seeded metric as a run setting: metric('M3') is "Reply is JSON". */
export const metric = (key: string) => ({ id: seed.metrics[key] as string, name: METRIC_NAMES[key] });

// ------------------------------------------------------------------ test payloads (new shape)

type Labels = { topic?: string; requirement?: string };
type ReplyExpect = { response?: string; tool_calls?: { name: string }[] };

export const said = (content: string) => ({ role: 'user', content });
/** A reply written into a test: it makes the user message before it history, which isn't sent. */
export const replied = (content: string) => ({ role: 'assistant', content });

/** A test of written messages. `replies[i]` is what the reply to user message i should be. */
export function written(messages: { role: string; content: string }[], replies: ReplyExpect[] = [], opts: Labels = {}) {
  return { messages, expect: replies.length ? { replies } : {}, topic: opts.topic ?? TOPIC, requirement: opts.requirement ?? 'Reliability', language_code: 'en' };
}

export function question(input: string, opts: Labels & { expected?: string; toolCalls?: { name: string }[] } = {}) {
  const reply: ReplyExpect = {};
  if (opts.expected) reply.response = opts.expected;
  if (opts.toolCalls) reply.tool_calls = opts.toolCalls;
  return written([said(input)], Object.keys(reply).length ? [reply] : [], opts);
}

/** A simulation: Penelope plays the user toward the goal. */
export function conversation(goal: string, opts: Labels & { maxMessages?: number; instructions?: string; toolCalls?: { name: string }[] } = {}) {
  const simulation: Record<string, any> = { goal, max_messages: opts.maxMessages ?? 3 };
  if (opts.instructions) simulation.instructions = opts.instructions;
  return { simulation, expect: opts.toolCalls ? { tool_calls: opts.toolCalls } : {}, topic: opts.topic ?? TOPIC, requirement: opts.requirement ?? 'Reliability' };
}

/** Create a set from test payloads. Returns its id. */
export async function createSet(sc: Scenario, name: string, tests: any[], project = sc.project): Promise<string> {
  return (await sc.must('POST', '/test_sets/bulk', { name, project_id: project, tests }, { project })).id;
}

// ------------------------------------------------------------------ readers

/** What a test (or a result's test_spec) opens with: its first written message. */
export const firstMessage = (test: any): string | null => test?.messages?.[0]?.content ?? null;

/** What a test says, in order: each written message with who writes it. */
export const messagesOf = (test: any): [string, string][] => (test?.messages ?? []).map((m: any) => [m.role, clean(m.content)]);

/** Key a test (or a result's test_spec) by what a user wrote: its first message, or its goal. */
export function testKey(test: any): string {
  const input = firstMessage(test);
  if (input && !test?.simulation) return clean(input).slice(0, 80);
  const goal = test?.simulation?.goal;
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
  const users = (t.messages ?? []).filter((m: any) => m.role === 'user');
  const sim = t.simulation ?? null;
  const ex = t.expect ?? {};
  const reply = ex.replies?.[0] ?? {};
  const out: Record<string, any> = {
    has_simulation: t.has_simulation ?? !!sim,
    input: users[0] ? clean(users[0].content) : null,
    expected_response: reply.response ? clean(reply.response) : null,
    ...splitTopic(t.topic),
    requirement: t.requirement?.name ?? null,
    files: files.map((f: any) => f.filename ?? f.name).sort(),
    tags: (t.tags ?? []).map((x: any) => x.name).sort(),
  };
  const put = (k: string, v: any) => {
    if (v !== undefined && v !== null) out[k] = typeof v === 'string' ? clean(v) : v;
  };
  put('goal', sim?.goal);
  put('instructions', sim?.instructions);
  put('restrictions', sim?.restrictions);
  put('scenario', sim?.scenario);
  put('min_messages', sim?.min_messages);
  put('max_messages', sim?.max_messages);
  if (reply.tool_calls?.length) out.reply_tool_calls = reply.tool_calls.map((c: any) => c.name);
  if (ex.tool_calls?.length) out.tool_calls = ex.tool_calls.map((c: any) => c.name);
  if (t.attached_metrics?.length) out.attached_metrics = t.attached_metrics.map((m: any) => m.name).sort();
  if (users.length > 1) out.message_count = users.length;
  return out;
}

/** Tests whose first message contains the text. `prompt/content` is gone from the OData filter, so page. */
export async function findTestsByInput(sc: Scenario, text: string): Promise<any[]> {
  const out: any[] = [];
  for (let skip = 0; skip < 5000; skip += 100) {
    const page = rows((await sc.api('GET', `/tests/?limit=100&skip=${skip}&sort_by=created_at&sort_order=desc`)).body);
    out.push(...page.filter((t: any) => String(firstMessage(t) ?? '').includes(text)));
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
