/* Agents and tools (G1-G8, I7): a sandbox project, the Architect, project migration, the command line. */
import { expect, type Page } from '@playwright/test';
import { execFileSync, spawn, spawnSync, type ChildProcess } from 'child_process';
import fs from 'fs';
import os from 'os';
import path from 'path';
import { Scenario, ADMIN_TOKEN, BACKEND, FRONTEND, REPO, STUB, rows, clean, named, sleep } from '../fixture';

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

/** What exists in a project: requirements, metrics, sets (with their test and Multi-Turn test counts), runs. */
export async function projectInventory(sc: Scenario, projectId: string) {
  const only = (xs: any[]) => xs.filter(x => !x.project_id || x.project_id === projectId);
  const reqs = rows((await sc.api('GET', '/requirements/?limit=100')).body).filter((r: any) => r.project_id === projectId);
  const metrics = rows((await sc.api('GET', '/metrics/?limit=100')).body).filter((m: any) => m.project_id === projectId);
  const sets: { name: string; tests: number; multi_turn: number }[] = [];
  for (const s of only(rows((await sc.api('GET', '/test_sets/?limit=100')).body))) {
    const tests = rows((await sc.api('GET', `/test_sets/${s.id}/tests?limit=100`)).body);
    sets.push({
      name: clean(s.name),
      tests: tests.length,
      multi_turn: tests.filter((t: any) => t.test_type?.type_value === 'Multi-Turn').length,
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
    const out = execFileSync('uv', ['run', 'rhesis', 'migrate', '--work-dir', work, ...args], {
      cwd: path.join(REPO, 'sdk'), encoding: 'utf8', timeout: 5 * 60_000,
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

// ------------------------------------------------------------------ the rhesis command line (G8, I7)

/** A git checkout of its own, outside this repository, where the `rhesis` command of this SDK runs
 *  with its own settings and sign-in. Rhesis finds a repository's project by its folder's name, so
 *  `folder` is the project's name. `remove` deletes it all, keys included. */
export function cliHome(sc: Scenario, folder: string) {
  const home = fs.mkdtempSync(path.join(os.tmpdir(), 'rhesis-scenario-'));
  const dir = path.join(home, folder);
  fs.mkdirSync(dir);
  // No RHESIS_* of the developer's: their key would win over the sign-in.
  const own = Object.fromEntries(Object.entries(process.env).filter(([k]) => !k.startsWith('RHESIS_')));
  const full = { ...own, XDG_CONFIG_HOME: path.join(home, 'config') } as NodeJS.ProcessEnv;
  const rhesis = path.join(REPO, 'sdk', '.venv', 'bin', 'rhesis');
  const git = (...args: string[]) => execFileSync('git', ['-c', 'user.name=Scenario', '-c', 'user.email=scenario@local.dev', '-c', 'commit.gpgsign=false', ...args], { cwd: dir, stdio: 'ignore' });
  const run = (args: string[]) => {
    const r = spawnSync(rhesis, args, { cwd: dir, env: full, encoding: 'utf8', timeout: 8 * 60_000 });
    const out = `${r.stdout ?? ''}${r.stderr ?? ''}`;
    fs.appendFileSync(path.join(sc.dir, 'cli.log'), `$ rhesis ${args.join(' ')}\n${out}\n`);
    return { rc: r.status ?? 1, out };
  };
  const started: ChildProcess[] = [];
  /** Start a command that waits for something else. `remove` ends it if it still waits. */
  const start = (args: string[]) => {
    const child = spawn(rhesis, args, { cwd: dir, env: full, stdio: ['ignore', 'pipe', 'pipe'] });
    started.push(child);
    let text = '';
    child.stdout.on('data', d => (text += d));
    child.stderr.on('data', d => (text += d));
    const ended = new Promise<number>(resolve => child.on('exit', code => resolve(code ?? 1)));
    const waitFor = async (pattern: RegExp, timeoutMs = 60_000) => {
      for (const t0 = Date.now(); Date.now() - t0 < timeoutMs; await sleep(300)) {
        const found = text.match(pattern);
        if (found) return found[0];
      }
      child.kill();
      throw new Error(`rhesis ${args.join(' ')} never printed ${pattern}: ${text.slice(-300)}`);
    };
    return { waitFor, ended, output: () => text };
  };
  git('init', '-q', '-b', 'main');
  const made = run(['init', '--local', '--url', BACKEND]);
  if (made.rc !== 0) throw new Error(`rhesis init: ${made.out}`);
  const remove = () => {
    started.forEach(child => child.kill());
    fs.rmSync(home, { recursive: true, force: true });
  };
  return { dir, git, run, start, remove };
}

/** `rhesis login`, allowed in the browser: as the local admin, or in `page` by whoever `open`
 *  signs in on the way to the approval page. */
export async function signInCli(
  sc: Scenario,
  cli: ReturnType<typeof cliHome>,
  page: Page = sc.page,
  open: (target: string) => Promise<unknown> = target => page.goto(target),
) {
  const login = cli.start(['login', '--no-browser']);
  const url = new URL(await login.waitFor(/https?:\S+\/oauth\/authorize\?\S+/));
  await open(`${url.pathname}${url.search}`);
  await expect(page.getByRole('heading', { name: /wants to use your account/ })).toBeVisible({ timeout: 60_000 });
  await sc.checkpoint('approval');
  await page.getByRole('button', { name: 'Allow', exact: true }).click();
  return { rc: await login.ended, out: login.output() };
}
