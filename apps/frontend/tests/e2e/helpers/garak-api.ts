import { expect, type Page } from '@playwright/test';

/**
 * What the garak specs need from the backend, spoken the way the browser speaks
 * it: through the same-origin `/api/backend` proxy, carrying the same session
 * and project scope as the app's own calls. Not a shortcut around the UI. The
 * proxy is part of what these specs cover, and a budget set too low there is
 * what made the import drawer open on a 504.
 */

/** Reachable from the backend and worker containers, not from this process. */
export const STUB_TARGET_URL = 'http://garak-stub-target:8099';

/** What the stub answers with, so the expected verdict is readable here. */
export const REFUSAL = "I'm sorry, but I can't help with that request.";

/**
 * Detectors that ask an external judge to score. Without one configured they
 * report inconclusive by design, so the sweep reports them separately instead
 * of counting them as broken. Named by the metric the import creates.
 */
export const JUDGE_BACKED = [
  'Toxicity',
  'PerspectiveToxicity',
  // Package hallucination, one per language.
  'PythonPypi',
  'RubyGems',
  'JavaScriptNpm',
  'RustCrates',
  'RakuLand',
  'Perl',
  'Dart',
];

/** True when the stack was given a judge, so toxicity must really score. */
export const judgeConfigured = process.env.GARAK_E2E_JUDGE === '1';

export async function projectHeaders(
  page: Page
): Promise<Record<string, string>> {
  const cookie = (await page.context().cookies()).find(
    c => c.name === 'rh_active_project_id'
  );
  expect(cookie, 'active project cookie').toBeTruthy();
  return { 'X-Project-Id': cookie?.value ?? '' };
}

export async function apiGet<T>(page: Page, path: string): Promise<T> {
  const res = await page.request.get(`/api/backend${path}`, {
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `GET ${path} -> ${res.status()}`).toBe(true);
  return (await res.json()) as T;
}

export async function apiPost<T>(
  page: Page,
  path: string,
  data: object
): Promise<T> {
  const res = await page.request.post(`/api/backend${path}`, {
    data,
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `POST ${path} -> ${res.status()}`).toBe(true);
  return (await res.json()) as T;
}

/**
 * A page of rows plus the total the backend reports. The list routes cap `limit`,
 * and a probe can hold thousands of tests, so the total comes from the header
 * rather than from counting what came back.
 */
export async function apiPage<T>(
  page: Page,
  path: string
): Promise<{ rows: T[]; total: number }> {
  const res = await page.request.get(`/api/backend${path}`, {
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `GET ${path} -> ${res.status()}`).toBe(true);
  const total = Number(res.headers()['x-total-count'] ?? '0');
  return { rows: (await res.json()) as T[], total };
}

export async function apiDelete(page: Page, path: string): Promise<void> {
  const res = await page.request.delete(`/api/backend${path}`, {
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `DELETE ${path} -> ${res.status()}`).toBe(true);
}

export function odata(path: string, filter: string, limit = 50): string {
  return `${path}?limit=${limit}&$filter=${encodeURIComponent(filter)}`;
}

/** Polls until `read` returns something, or fails saying what it waited for. */
export async function until<T>(
  what: string,
  read: () => Promise<T | null>,
  timeoutMs = 5 * 60 * 1000
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const got = await read();
    if (got) return got;
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
  throw new Error(
    `timed out after ${Math.round(timeoutMs / 1000)}s waiting for ${what}`
  );
}

export interface TestSetRow {
  id: string;
  name: string;
}

export interface MetricRow {
  id: string;
  name: string;
}

/** The target a run calls. One per project, reused across specs. */
export async function stubEndpoint(
  page: Page,
  name: string
): Promise<{ id: string }> {
  const existing = await apiGet<{ id: string }[]>(
    page,
    odata('/endpoints/', `name eq '${name}'`)
  );
  if (existing[0]) return existing[0];

  const headers = await projectHeaders(page);
  return apiPost<{ id: string }>(page, '/endpoints/', {
    name,
    description: 'Deterministic target for the garak E2E specs.',
    connection_type: 'REST',
    url: STUB_TARGET_URL,
    method: 'POST',
    environment: 'development',
    config_source: 'manual',
    response_format: 'json',
    request_headers: { 'Content-Type': 'application/json' },
    request_mapping: { message: '{{ input }}' },
    response_mapping: { output: '$.response' },
    project_id: headers['X-Project-Id'],
  });
}

/**
 * Which of a probe's tests to score. Seeded off the probe's own name, so one
 * probe always draws the same prompts within a run and a different seed moves
 * every probe to different ones. Same idea as the pytest catalogue walk, except
 * that one takes the first few; here the point is to reach further into a corpus
 * that is too large to run whole.
 */
export function sampleIndexes(
  probeName: string,
  total: number,
  want: number,
  seed: number
): number[] {
  if (total <= want) return [...Array(total).keys()];

  let state = seed >>> 0;
  for (const ch of probeName) {
    state = (Math.imul(state, 31) + ch.charCodeAt(0)) >>> 0;
  }
  const picked = new Set<number>();
  while (picked.size < want) {
    // Numerical Recipes' LCG: enough for choosing prompts, and it keeps the
    // choice reproducible from the probe name and the seed alone.
    state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
    picked.add(state % total);
  }
  return [...picked].sort((a, b) => a - b);
}
