/* The `sc` fixture: one browser context per scenario, facts written to out/<run>/<id>.json. */
import { test as base, expect, type BrowserContext, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import path from 'path';

function env(name: string): string {
  const v = process.env[name];
  if (!v) throw new Error(`${name} is not set: run the suite through ./rh scenarios`);
  return v;
}

export const ROOT = __dirname;
export const REPO = path.resolve(ROOT, '..', '..');
export const RUN = process.env.SCENARIO_RUN ?? 'local';
export const OUT = path.join(ROOT, 'out', RUN);
export const STATE = path.join(ROOT, 'out', 'state');
export const BACKEND = env('BACKEND_URL');
export const FRONTEND = env('FRONTEND_URL');
export const STUB = env('STUB_URL');
export const PG = env('PG_CONTAINER');
export const MOCK_JUDGE = env('MOCK_JUDGE_URL');
export const MAIL = env('MAIL_URL');
export const IDP = env('IDP_URL');
// Quick Start's local admin token, not a secret: it only works on a local stack.
export const ADMIN_TOKEN = 'rh-local-token';
export const seed: any = JSON.parse(fs.readFileSync(path.join(STATE, 'seed.json'), 'utf8'));

const CAPTION = `
(() => {
  const paint = () => {
    const text = sessionStorage.getItem('__sc_caption');
    if (!text || !document.body) return;
    let el = document.getElementById('__sc_caption');
    if (!el) { el = document.createElement('div'); el.id = '__sc_caption'; el.setAttribute('aria-hidden', 'true');
      el.style.cssText = 'position:fixed;left:8px;bottom:8px;z-index:2147483647;background:rgba(0,0,0,.78);color:#fff;font:600 13px/1.3 system-ui;padding:6px 10px;border-radius:6px;pointer-events:none;max-width:70vw';
      document.body.appendChild(el); }
    el.textContent = text;
  };
  document.addEventListener('DOMContentLoaded', paint);
  setInterval(paint, 500);
})();`;

export function psql(sql: string): string {
  return execFileSync('docker', ['exec', '-i', PG, 'psql', '-U', 'rhesis-user', '-d', 'rhesis-db', '-tA', '-f', '-'], {
    encoding: 'utf8',
    input: sql,
  }).trim();
}

export type ApiResult = { status: number; body: any };

/** Sort objects by a key, so outcome order does not depend on the API's order. */
export function sortBy<T>(xs: T[], key: (x: T) => string): T[] {
  return [...xs].sort((a, b) => key(a).localeCompare(key(b)));
}

export function rows(body: any): any[] {
  return Array.isArray(body) ? body : body?.data ?? body?.items ?? [];
}

/** A name unique to this run, so a scenario can run twice on one stack. `clean` strips the tag. */
export const STAMP = Date.now().toString(36).slice(-5);
export function named(name: string): string {
  return `${name} [sc:${STAMP}]`;
}

/** Collapse whitespace and drop ids, times and run tags, so a rendered string compares across runs. */
export function clean(text: string | null | undefined): string {
  return (text ?? '')
    .replace(/\s*\[sc:[a-z0-9]+\]/g, '')
    // eslint-disable-next-line no-control-regex
    .replace(/\x1b\[[0-9;]*m/g, '')
    .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi, '<id>')
    .replace(/\b\d{1,2}:\d\d(:\d\d)?\s*(AM|PM)?\b/gi, '<time>')
    .replace(/\b\d+(\.\d+)?\s*(ms|s|sec|seconds|minutes?|min)\b/gi, '<dur>')
    .replace(/\s+/g, ' ')
    .trim();
}

export const sleep = (ms: number) => new Promise(r => setTimeout(r, ms));

/** Give up on a teardown step after `ms`, so a hung page can't stop the outcome file being written. */
const within = (p: Promise<unknown>, ms = 60_000) => Promise.race([p.catch(() => undefined), sleep(ms)]);

export class Scenario {
  id: string;
  dir: string;
  page!: Page;
  context!: BrowserContext;
  project: string = seed.projects.P;
  facts: Record<string, any> = {};
  errors: string[] = [];
  notes: string[] = [];

  constructor(id: string) {
    this.id = id;
    this.dir = path.join(OUT, id);
    fs.rmSync(this.dir, { recursive: true, force: true });
    fs.mkdirSync(this.dir, { recursive: true });
  }

  /** Record what the scenario saw. Values must not hold ids, times or durations. */
  fact<T>(key: string, value: T): T {
    this.facts[key] = value;
    return value;
  }

  /** An error the user saw (toast, inline message, refusal). */
  userError(text: string) {
    this.errors.push(clean(text));
  }

  note(text: string) {
    this.notes.push(text);
  }

  async caption(text: string) {
    await this.page
      ?.evaluate(t => {
        sessionStorage.setItem('__sc_caption', t);
        const el = document.getElementById('__sc_caption');
        if (el) el.textContent = t;
      }, `${this.id} · ${text}`)
      .catch(() => undefined);
  }

  async step<T>(title: string, fn: () => Promise<T>): Promise<T> {
    return base.step(title, async () => {
      await this.caption(title);
      return fn();
    });
  }

  /** A UI step whose failure fails the scenario softly: the rest still runs and records. */
  async check(title: string, fn: () => Promise<void>) {
    try {
      await this.step(title, fn);
    } catch (e: any) {
      const msg = clean(String(e.message ?? e).split('\n')[0]).slice(0, 200);
      this.facts[`failed.${title}`] = msg;
      expect.soft(msg, `step "${title}"`).toBe('');
    }
  }

  /** A call as the local admin, or as `token` ('' sends none). */
  async api(method: string, p: string, body?: any, opts: { project?: string | null; token?: string } = {}): Promise<ApiResult> {
    const token = opts.token ?? ADMIN_TOKEN;
    const headers: Record<string, string> = token ? { Authorization: `Bearer ${token}` } : {};
    const project = opts.project === undefined ? this.project : opts.project;
    if (project) headers['X-Project-Id'] = project;
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    let status = 0;
    let parsed: any = null;
    // Retry once on a network error: after a long child process uvicorn has closed the reused
    // keep-alive socket, and the first request on it fails with status 0.
    for (let attempt = 0; attempt < 2 && status === 0; attempt++) {
      try {
        // A stuck backend should fail the call, not hold the scenario until the test timeout.
        const r = await fetch(`${BACKEND}${p}`, { method, headers, body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(180_000) });
        status = r.status;
        const text = await r.text();
        try {
          parsed = JSON.parse(text);
        } catch {
          parsed = text;
        }
      } catch (e: any) {
        parsed = { fetch_error: String(e.message ?? e) };
      }
    }
    const response = (typeof parsed === 'string' ? parsed : JSON.stringify(parsed) ?? '').slice(0, 1000);
    fs.appendFileSync(path.join(this.dir, 'api.jsonl'), JSON.stringify({ method, path: p, status, request: body, response }) + '\n');
    return { status, body: parsed };
  }

  /** Like api(), but throws on an HTTP error: for setup calls the scenario depends on. */
  async must(method: string, p: string, body?: any, opts: { project?: string | null; token?: string } = {}) {
    const r = await this.api(method, p, body, opts);
    if (r.status >= 400 || r.status === 0) throw new Error(`${method} ${p} -> ${r.status}: ${JSON.stringify(r.body).slice(0, 300)}`);
    return r.body;
  }

  async mcp(tool: string, args: Record<string, unknown>) {
    const headers: Record<string, string> = {
      Authorization: `Bearer ${seed.tokens.K1.token}`,
      'X-Project-Id': this.project,
      'Content-Type': 'application/json',
      Accept: 'application/json, text/event-stream',
    };
    const req = { jsonrpc: '2.0', id: Date.now(), method: 'tools/call', params: { name: tool, arguments: args } };
    const r = await fetch(`${BACKEND}/mcp/`, { method: 'POST', headers, body: JSON.stringify(req), signal: AbortSignal.timeout(300_000) });
    const text = await r.text();
    const data = text.includes('data:') ? text.split('\n').filter(l => l.startsWith('data:')).map(l => l.slice(5)).join('') : text;
    let parsed: any;
    try {
      parsed = JSON.parse(data);
    } catch {
      parsed = text;
    }
    const res = parsed?.result;
    const txt = res?.content?.map((c: any) => c.text).join('') ?? '';
    let out: any = null;
    try {
      out = res?.structuredContent ?? JSON.parse(txt);
    } catch {
      out = null;
    }
    fs.appendFileSync(path.join(this.dir, 'mcp.jsonl'), JSON.stringify({ tool, args, status: r.status, reply: parsed }).slice(0, 200_000) + '\n');
    return { status: r.status, isError: !!res?.isError, data: out, text: txt, error: parsed?.error };
  }

  /** Poll a run until it leaves the running states. Returns the status name. */
  async waitForRun(runId: string, timeoutMs = 15 * 60_000, opts: { project?: string | null; token?: string } = {}) {
    const t0 = Date.now();
    let status = '';
    while (Date.now() - t0 < timeoutMs) {
      const r = await this.api('GET', `/test_runs/${runId}`, undefined, opts);
      status = String(r.body?.status?.name ?? '');
      if (status && !/progress|queued|pending|running|processing/i.test(status)) return status;
      await sleep(4000);
    }
    return `timeout (${status})`;
  }

  async waitForJob(taskId: string, timeoutMs = 10 * 60_000) {
    const t0 = Date.now();
    while (Date.now() - t0 < timeoutMs) {
      let last = await this.api('GET', `/jobs/detail/${taskId}`);
      if (last.status === 404) last = await this.api('GET', `/jobs/${taskId}`);
      const s = String(last.body?.status ?? last.body?.state ?? '');
      if (/SUCCESS|FAILURE|REVOKED|complete|failed|cancel/i.test(s)) return s;
      await sleep(3000);
    }
    return 'timeout';
  }

  private shot = 0;
  async checkpoint(name: string) {
    this.shot += 1;
    const file = `${String(this.shot).padStart(2, '0')}-${name.replace(/[^a-z0-9]+/gi, '-').slice(0, 60)}.png`;
    await this.page?.screenshot({ path: path.join(this.dir, file) }).catch(() => undefined);
  }

  async start(context: BrowserContext) {
    this.context = context;
    this.page = await context.newPage();
  }

  async finish(testStatus: string, error?: string) {
    const video = this.page?.video();
    await within(this.context.close());
    if (video) {
      try {
        fs.copyFileSync((await within(video.path())) as string, path.join(this.dir, 'video.webm'));
      } catch {}
    }
    const outcome = {
      id: this.id,
      run: RUN,
      status: testStatus,
      facts: sortKeys(this.facts),
      user_errors: this.errors,
      error: error ? clean(error).slice(0, 400) : null,
      notes: this.notes,
    };
    fs.writeFileSync(path.join(OUT, `${this.id}.json`), JSON.stringify(outcome, null, 1));
  }
}

export function sortKeys(o: Record<string, any>) {
  return Object.fromEntries(Object.entries(o).sort(([a], [b]) => a.localeCompare(b)));
}

export const test = base.extend<{ sc: Scenario }>({
  sc: async ({ browser }, use, testInfo) => {
    const id = testInfo.title.split(' ')[0];
    fs.mkdirSync(OUT, { recursive: true });
    const sc = new Scenario(id);
    const context = await browser.newContext({
      baseURL: FRONTEND,
      storageState: path.join(STATE, 'auth.json'),
      viewport: { width: 1440, height: 900 },
      recordVideo: { dir: path.join(ROOT, 'out', '.video-tmp'), size: { width: 1440, height: 900 } },
    });
    await context.addCookies([{ name: 'rh_active_project_id', value: seed.projects.P, url: FRONTEND }]);
    await context.addInitScript(CAPTION);
    await context.tracing.start({ screenshots: true, snapshots: true });
    await sc.start(context);
    try {
      await use(sc);
    } finally {
      const error = testInfo.errors.map(e => e.message?.split('\n')[0]).join(' | ') || undefined;
      await within(context.tracing.stop({ path: path.join(sc.dir, 'trace.zip') }));
      await sc.finish(error ? 'failed' : 'passed', error);
    }
  },
});

export { expect };

// Tier tags: @core runs on mocks only, @full needs the stack's real model.
export const core = { tag: '@core' };
export const full = { tag: '@full' };
