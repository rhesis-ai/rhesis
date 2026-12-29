/* Agents and tools (G1-G7): a sandbox project, the Architect, project migration. */
import { expect } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { Scenario, ADMIN_TOKEN, FRONTEND, REPO, STUB, rows, clean, named } from '../fixture';

/** A fresh project for one scenario, with a stub REST endpoint, made the active project. */
export async function sandboxProject(sc: Scenario, label: string, endpointName: string) {
  const projectId = (await sc.must('POST', '/projects/', { name: named(label), description: `${label} sandbox` }, { project: null })).id as string;
  sc.project = projectId;
  const ep = await sc.must('POST', '/endpoints/', {
    name: endpointName, connection_type: 'REST', url: `${STUB}/chat`, method: 'POST', project_id: projectId,
    request_headers: { 'Content-Type': 'application/json' }, environment: 'development', response_format: 'json',
    config_source: 'manual',
    request_mapping: { message: '{{ input }}', conversation_id: '{{ conversation_id | default(none) }}' },
    response_mapping: { output: '$.reply', conversation_id: '$.conversation_id', tool_calls: '$.tool_calls', context: '$.context' },
  });
  await sc.context.addCookies([{ name: 'rh_active_project_id', value: projectId, url: FRONTEND }]);
  return { projectId, endpointId: ep.id as string };
}

/** What exists in a project: requirements, metrics, sets (with counts of simulations and of tests with history), runs. */
export async function projectInventory(sc: Scenario, projectId: string) {
  const only = (xs: any[]) => xs.filter(x => !x.project_id || x.project_id === projectId);
  const reqs = rows((await sc.api('GET', '/requirements/?limit=100')).body).filter((r: any) => r.project_id === projectId);
  const metrics = rows((await sc.api('GET', '/metrics/?limit=100')).body).filter((m: any) => m.project_id === projectId);
  const sets: { name: string; tests: number; simulated: number; given: number }[] = [];
  for (const s of only(rows((await sc.api('GET', '/test_sets/?limit=100')).body))) {
    const tests = rows((await sc.api('GET', `/test_sets/${s.id}/tests?limit=100`)).body);
    sets.push({
      name: clean(s.name),
      tests: tests.length,
      simulated: tests.filter((t: any) => !!t.simulation).length,
      // Tests with a written reply: history the writer made up unless the user gave it.
      given: tests.filter((t: any) => (t.messages ?? []).some((m: any) => m.role === 'assistant')).length,
    });
  }
  // The Architect can link existing org-wide metrics instead of creating project ones.
  const linked = new Set<string>();
  for (const r of reqs) for (const m of rows((await sc.api('GET', `/requirements/${r.id}/metrics/`)).body)) linked.add(m.id ?? m.metric_id);
  const runs = rows((await sc.api('GET', '/test_runs/?limit=100')).body).length;
  return { requirements: reqs.length, metrics: metrics.length, requirement_metrics: linked.size, sets, runs };
}

// ------------------------------------------------------------------ Architect (UI)
export async function architectOpen(sc: Scenario) {
  const { page } = sc;
  await page.goto('/architect');
  await expect(page.getByRole('button', { name: 'Send message' }).first()).toBeVisible({ timeout: 60_000 });
  const nc = page.getByRole('button', { name: 'New conversation' });
  if (await nc.isVisible().catch(() => false)) await nc.click();
  // Auto-approve, so the Architect doesn't stop at every action.
  const sw = page.getByLabel('Auto-approve');
  if ((await sw.count()) && !(await sw.isChecked().catch(() => true))) await sw.check().catch(() => undefined);
}

export async function architectSend(sc: Scenario, text: string) {
  const { page } = sc;
  const input = page.getByPlaceholder(/Describe what you want to test|Describe your agent/).first();
  await expect(input).toBeEnabled({ timeout: 60_000 });
  const send = page.getByRole('button', { name: 'Send message' }).first();
  // The input can re-render right after a new conversation starts and lose the typed text.
  for (let attempt = 0; attempt < 5; attempt++) {
    await input.fill(text);
    await page.waitForTimeout(800);
    if (await send.isEnabled().catch(() => false)) break;
  }
  await send.click();
}

/** Wait until the Architect stops streaming and nothing changes for 10 s. */
async function architectSettle(sc: Scenario, maxMs: number) {
  const { page } = sc;
  const t0 = Date.now();
  const before = (await page.locator('main').innerText().catch(() => '')).length;
  let lastLen = before;
  let stableSince = Date.now();
  while (Date.now() - t0 < maxMs) {
    await page.waitForTimeout(3000);
    const busy = await page.getByText(/^(Thinking|Executing|Working)/).first().isVisible().catch(() => false);
    const len = (await page.locator('main').innerText().catch(() => '')).length;
    if (busy || len !== lastLen) {
      stableSince = Date.now();
      lastLen = len;
      continue;
    }
    if (len > before && Date.now() - stableSince > 10_000) return;
  }
}

/** Drive the Architect until `done`, accepting plans and answering questions with `nudge`. */
export async function architectUntil(sc: Scenario, done: () => Promise<boolean>, budgetMs: number, nudge = 'Yes, go ahead with all of it, no more questions.') {
  const t0 = Date.now();
  let accepts = 0;
  let nudges = 0;
  while (Date.now() - t0 < budgetMs) {
    await architectSettle(sc, Math.min(6 * 60_000, budgetMs - (Date.now() - t0)));
    if (await done()) return { done: true, accepts, nudges };
    const accept = sc.page.getByRole('button', { name: 'Accept', exact: true }).last();
    if (await accept.isVisible({ timeout: 5000 }).catch(() => false)) {
      await accept.click();
      accepts += 1;
      continue;
    }
    if (nudges >= 4) break;
    nudges += 1;
    await architectSend(sc, nudge);
  }
  return { done: await done(), accepts, nudges };
}

// ------------------------------------------------------------------ project migration (G7)
export function projectMigrate(sc: Scenario, args: string[]): { rc: number; out: string } {
  const work = path.join(sc.dir, 'migrate');
  fs.mkdirSync(work, { recursive: true });
  try {
    const out = execFileSync(path.join(REPO, 'rh'), ['project-migrate', '--work-dir', work, ...args], {
      cwd: REPO, encoding: 'utf8', timeout: 5 * 60_000,
      env: { ...process.env, RHESIS_SRC_API_KEY: ADMIN_TOKEN, RHESIS_DST_API_KEY: ADMIN_TOKEN },
    });
    return { rc: 0, out };
  } catch (e: any) {
    return { rc: e.status ?? 1, out: `${e.stdout ?? ''}${e.stderr ?? ''}` };
  }
}

export function latestSnapshot(sc: Scenario): string {
  const dir = path.join(sc.dir, 'migrate', 'snapshots');
  const files: string[] = [];
  for (const d of fs.readdirSync(dir)) for (const f of fs.readdirSync(path.join(dir, d))) files.push(path.join(dir, d, f));
  return files.sort().pop()!;
}

/** The plan/apply summary table as {entity: {column: n}}. */
export function migrateTable(out: string) {
  const lines = out.split('\n');
  const head = lines.findIndex(l => /^entity\s+linked/.test(l));
  const res: Record<string, Record<string, number>> = {};
  if (head < 0) return res;
  const cols = lines[head].trim().split(/\s{2,}/).slice(1);
  for (const l of lines.slice(head + 1)) {
    if (!l.trim()) break;
    const parts = l.trim().split(/\s{2,}/);
    res[parts[0]] = Object.fromEntries(cols.map((c, i) => [c, Number(parts[i + 1])]));
  }
  return res;
}
