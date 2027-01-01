/* Running (R1-R12): the run drawer, batches, preflight, schedules. */
import { expect, type Locator, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import path from 'path';
import { Scenario, clean, seed, sleep, REPO } from '../fixture';
import { allResults, conversation, createSet, testKey } from './common';
import { escaped } from './ui';

export type RunSpec = { endpoint: string; metrics?: string[]; preflight?: boolean };

/** Open a drawer section by its header. A folded header carries a summary and no
 *  aria-expanded, so match the start and look for its content. */
export async function openSection(page: Page, name: string, content?: Locator) {
  const h = page.getByRole('dialog').getByRole('button', { name: new RegExp(`^${name}`) }).first();
  if ((await h.getAttribute('aria-expanded').catch(() => null)) === 'true') return;
  if (content && (await content.isVisible().catch(() => false))) return;
  await h.click();
  await page.waitForTimeout(300);
}

/** The run drawer: endpoint, custom metrics, preflight. */
export async function runDrawerSetup(page: Page, opts: { endpoint?: string; metrics?: string[]; preflight?: boolean }) {
  const dlg = page.getByRole('dialog');
  if (opts.endpoint) {
    const ep = dlg.getByRole('combobox', { name: 'Endpoint' });
    await openSection(page, 'Run against', ep);
    await ep.click();
    await ep.fill(opts.endpoint);
    await page.getByRole('option', { name: new RegExp('^' + escaped(opts.endpoint)) }).first().click();
  }
  if (opts.metrics) {
    const src = dlg.getByRole('combobox', { name: /^Metrics Source/ });
    await openSection(page, 'Scoring', src);
    // The option click sometimes lands while the menu is still opening; retry until it sticks.
    // A retry can reopen the menu just as the first click takes effect, so it starts closed.
    const menu = page.getByRole('listbox');
    await expect(async () => {
      if (await menu.isVisible()) await page.keyboard.press('Escape');
      if (!/Custom Metrics/.test((await src.innerText().catch(() => '')) ?? '')) {
        await src.click();
        await page.getByRole('option', { name: /^Custom Metrics/ }).click({ timeout: 5000 });
      }
      await expect(menu).toBeHidden({ timeout: 3000 });
      await expect(page.getByRole('button', { name: 'Add metric' })).toBeVisible({ timeout: 3000 });
    }).toPass({ timeout: 30_000 });
    for (const m of opts.metrics) {
      if (await page.getByRole('button', { name: `Remove ${m}` }).isVisible().catch(() => false)) continue;
      await page.getByRole('button', { name: 'Add metric' }).click();
      await page.getByPlaceholder('Search metrics...').last().fill(m);
      await page.getByText(m, { exact: true }).last().click();
      await expect(page.getByRole('button', { name: `Remove ${m}` })).toBeVisible();
    }
  }
  if (opts.preflight !== undefined) {
    const sw = page.getByLabel(/^Run Preflight Checks/);
    await openSection(page, 'More options', sw);
    if ((await sw.isChecked()) !== opts.preflight) await sw.click();
  }
}

/** Run a test set from its page through the run drawer. Returns the new run id. */
export async function runSetFromDrawer(sc: Scenario, testSetId: string, spec: RunSpec): Promise<string> {
  const page = sc.page;
  await fillRunDrawer(sc, testSetId, { ...spec, preflight: spec.preflight ?? false });
  await sc.checkpoint('run drawer filled');
  await page.getByRole('dialog').getByRole('button', { name: 'Execute Test Set' }).click();
  await page.waitForURL(/\/test-runs\/[0-9a-f-]{36}/, { timeout: 60_000 });
  return page.url().match(/test-runs\/([0-9a-f-]{36})/)![1];
}

/** Open the drawer and fill it, without executing. Leaves the drawer open. */
export async function fillRunDrawer(sc: Scenario, testSetId: string, spec: RunSpec) {
  await sc.page.goto(`/test-sets/${testSetId}`);
  await sc.page.getByRole('button', { name: 'Execute test set', exact: true }).click();
  await runDrawerSetup(sc.page, spec);
}

/** The Tests tab grid of a run: visible row count and the header labels. */
export async function runGridFacts(sc: Scenario, runId: string) {
  await sc.page.goto(`/test-runs/${runId}?tab=linked_entities`);
  const grid = sc.page.getByRole('grid');
  await expect(grid).toBeVisible({ timeout: 60_000 });
  await sc.page.waitForTimeout(1500);
  const headers = (await grid.getByRole('columnheader').allInnerTexts()).map(h => h.trim()).filter(Boolean);
  return { rows: (await grid.getByRole('row').count()) - 1, headers };
}

/** Start a run of a set through the API (where the drawer is not the point). */
export async function runSetByApi(sc: Scenario, testSetId: string, endpointId: string, body: Record<string, any> = {}) {
  const r = await sc.api('POST', `/test_sets/${testSetId}/execute/${endpointId}`, { execution_options: { execution_mode: 'Parallel' }, ...body });
  const id = r.body?.test_run_id ?? r.body?.test_run?.id ?? r.body?.id;
  if (!id) throw new Error(`execute ${r.status}: ${JSON.stringify(r.body).slice(0, 300)}`);
  return id as string;
}

/** Create a batch over explicit sets. Returns the batch id and its member run ids. */
export async function createBatch(sc: Scenario, testSetIds: string[], endpointId: string, metrics: { id: string; name: string }[]) {
  const b = await sc.must('POST', '/test_runs/batches', { test_set_ids: testSetIds, endpoint_id: endpointId, experiments: [], run_settings: { metrics } });
  return { batch: b.batch_id as string, runs: (b.members ?? []).map((m: any) => m.test_run_id as string) };
}

export async function batchFacts(sc: Scenario, batchId: string) {
  const b = (await sc.api('GET', `/test_runs/batches/${batchId}`)).body;
  const members: Record<string, any> = {};
  for (const r of b?.runs ?? []) members[clean(r.test_set?.name)] = { status: r.status, totals: r.totals };
  return { status: b?.status, run_count: b?.run_count, runs_done: b?.runs_done, trigger: b?.trigger, totals: b?.totals, members };
}

export async function batchPageFacts(sc: Scenario, batchId: string) {
  await sc.page.goto(`/test-runs/batches/${batchId}`);
  await sc.page.waitForLoadState('networkidle').catch(() => undefined);
  await sc.page.waitForTimeout(1500);
  const h1 = clean(await sc.page.getByRole('heading', { level: 1 }).first().innerText().catch(() => ''));
  return { heading: h1, rows: await sc.page.getByRole('row').count().catch(() => 0) };
}

/** A sync preflight. Returns per check: status and message. */
export async function preflight(sc: Scenario, body: Record<string, any>) {
  const r = await sc.api('POST', '/preflight-checks', { mode: 'sync', ...body });
  const checks: Record<string, any> = {};
  for (const c of r.body?.checks ?? []) checks[c.composite_key ?? c.check_id] = { status: c.status, message: clean(c.message), ...(c.detail ? { detail: clean(c.detail) } : {}) };
  return { http: r.status, summary: r.body?.summary ?? null, checks };
}

/** Schedule facts a user sees (no times). */
export function scheduleFacts(s: any) {
  return {
    name: clean(s?.name),
    status: s?.status ?? null,
    cron: s?.cron ?? null,
    timezone: s?.timezone ?? null,
    next_run_present: !!s?.next_run_at,
    has_last_skip: !!s?.last_skip,
  };
}

/** Stand in for Celery Beat, which `./rh dev worker` does not start: queue one dispatch tick. */
export function dispatchDueSchedules(): string {
  const code = "from rhesis.backend.worker import app\nr=app.send_task('rhesis.backend.jobs.test_run_schedules.dispatch_due_schedules')\nprint(r.get(timeout=60))";
  try {
    return execFileSync('uv', ['run', 'python', '-c', code], { cwd: path.join(REPO, 'apps', 'backend'), encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim();
  } catch (e: any) {
    return `dispatch failed: ${String(e.stderr ?? e.message).trim().split('\n').slice(-3).join(' | ')}`;
  }
}

/** A run_at for a one-off schedule that fireDue() will fire. */
export const soon = () => new Date(Date.now() + 75_000).toISOString();

/** Fire one-off schedules made with soon(): wait past their time, run one dispatch tick, then
 *  return each schedule's run id (undefined if it didn't fire). */
export async function fireDue(sc: Scenario, scheduleIds: string[]): Promise<Record<string, string | undefined>> {
  await sleep(90_000);
  sc.note(`dispatch: ${dispatchDueSchedules()}`);
  const runs: Record<string, string | undefined> = {};
  for (const id of scheduleIds) {
    let fired: any = null;
    for (let i = 0; i < 20 && !fired; i++) {
      const s = (await sc.api('GET', `/test_run_schedules/${id}`)).body;
      fired = s?.last_run ?? (s?.recent_runs ?? [])[0] ?? null;
      if (!fired) await sleep(3000);
    }
    runs[id] = fired?.test_run_id ?? fired?.id ?? fired?.runs?.[0]?.id;
  }
  return runs;
}

/** A run's page: the status word a user sees. */
export async function runPageStatus(sc: Scenario, runId: string) {
  await sc.page.goto(`/test-runs/${runId}`);
  await sc.page.waitForLoadState('networkidle').catch(() => undefined);
  await sc.page.waitForTimeout(1500);
  const body = clean(await sc.page.locator('main').innerText().catch(() => ''));
  return body.match(/\b(Completed|Cancelled|Canceled|Failed|Partial|In Progress|Queued|Running)\b/)?.[1] ?? null;
}

/** What the endpoint answered to a Single-Turn test. */
export const replyOf = (out: any): string => clean(typeof out?.output === 'string' ? out.output : JSON.stringify(out?.output ?? ''));

/** Shape of a Multi-Turn run, keyed by each test's goal: the real model's text never enters the
 *  facts, only whether each conversation ran within its limits and got a verdict. */
export async function conversationRunShape(sc: Scenario, runId: string) {
  const run = (await sc.api('GET', `/test_runs/${runId}`)).body;
  const results = await allResults(sc, runId);
  const tests: Record<string, any> = {};
  for (const r of results) {
    const out = r.test_output ?? {};
    const turns = (out.conversation_summary ?? out.history ?? []).length;
    const max = r.test?.test_configuration?.max_turns ?? null;
    tests[testKey(r.test)] = {
      execution: String(r.execution ?? 'none'),
      has_verdict: r.verdict != null,
      turns_within_limit: turns >= 1 && (max === null || turns <= max),
      goal_scored: !!(out.goal_evaluation ?? r.test_metrics?.metrics?.['Goal Achievement']),
    };
  }
  return { status: run?.status?.name ?? null, results: results.length, tests };
}

/** Each conversation of a scripted run by its goal: the verdict, the replies in order, and how many
 *  of the messages sent in it were its own test's. */
export async function conversationFacts(sc: Scenario, runId: string) {
  const out: Record<string, any> = {};
  for (const r of await allResults(sc, runId)) {
    const turns: any[] = r.test_output?.conversation_summary ?? [];
    const goal = r.test?.test_configuration?.goal ?? '';
    out[testKey(r.test)] = {
      verdict: r.verdict ?? null,
      goal_met: r.test_metrics?.metrics?.['Goal Achievement']?.is_successful ?? null,
      replies: turns.map(t => clean(t.target_response)),
      own_messages: turns.filter(t => String(t.penelope_message).includes(goal)).length,
    };
  }
  return out;
}

/** Run Multi-Turn tests on E1 with the mock judge playing the simulated user, so each test goes
 *  the same way every time. Waits for the run and returns its id. */
export async function scriptedConversations(sc: Scenario, name: string, goals: Record<string, { maxTurns: number }>): Promise<string> {
  const set = await createSet(sc, name, Object.entries(goals).map(([goal, o]) => conversation(goal, o)));
  const playWith = (id: string | null) => sc.must('PATCH', '/users/settings', { models: { execution: { model_id: id } } });
  await playWith(seed.judge_model);
  try {
    const run = await runSetByApi(sc, set, seed.endpoints.E1, { metrics: [] });
    await sc.waitForRun(run);
    return run;
  } finally {
    // The full tier plays its conversations with the real model.
    await playWith(null);
  }
}
