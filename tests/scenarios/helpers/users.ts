/* Users and admin (U1-U8): members and roles, magic-link sign-in, the audit log, connector apps. */
import { expect, type Browser, type BrowserContext, type Page } from '@playwright/test';
import { execFileSync, spawn } from 'child_process';
import path from 'path';
import { Scenario, rows, clean, seed, sleep, BACKEND, FRONTEND, REPO, ROOT } from '../fixture';

/** An org member with an org role and the same role on project P. Idempotent by email. */
export async function ensureMember(sc: Scenario, email: string, roleName: string): Promise<string> {
  const users = rows((await sc.api('GET', `/users/?$filter=email eq '${email}'&limit=10`, undefined, { project: null })).body);
  const user = users.find((u: any) => u.email === email) ?? (await sc.must('POST', '/users/', { email, name: email, send_invite: false }, { project: null }));
  const role = rows((await sc.api('GET', '/rbac/roles', undefined, { project: null })).body).find((r: any) => r.name === roleName);
  await sc.api('PUT', `/rbac/organization-members/${user.id}/role`, { role_id: role.id }, { project: null });
  await sc.api('POST', `/projects/${seed.projects.P}/members`, { user_id: user.id, role_id: role.id });
  await sc.api('PUT', `/rbac/projects/${seed.projects.P}/members/${user.id}/role`, { role_id: role.id });
  return user.id;
}

/** Sign a member in through the real magic-link page, with the token the invite email would carry. */
export async function signInAs(sc: Scenario, browser: Browser, userId: string, email: string, label: string, project = seed.projects.P): Promise<{ context: BrowserContext; page: Page }> {
  const token = execFileSync('uv', ['run', '--env-file', '.env', 'python', path.join(ROOT, 'tools', 'mint_magic_link.py'), userId, email], {
    cwd: path.join(REPO, 'apps', 'backend'),
    encoding: 'utf8',
    stdio: ['ignore', 'pipe', 'ignore'],
  }).trim().split('\n').pop()!;
  const context = await browser.newContext({
    baseURL: FRONTEND,
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: path.join(sc.dir, `video-${label}`), size: { width: 1440, height: 900 } },
  });
  await context.addCookies([{ name: 'rh_active_project_id', value: project, url: FRONTEND }]);
  const page = await context.newPage();
  await page.goto(`/auth/magic-link?token=${encodeURIComponent(token)}`);
  await page.waitForURL(u => !u.pathname.startsWith('/auth'), { timeout: 60_000 });
  await page.evaluate(async () => {
    localStorage.setItem('rhesis_onboarding_progress', JSON.stringify({ dismissed: true }));
    await fetch('/api/backend/users/settings', {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      credentials: 'include',
      body: JSON.stringify({ onboarding: { dismissed: true } }),
    });
  });
  const session = await (await page.request.get('/api/auth/session')).json();
  if (session?.user?.email !== email) throw new Error(`signed in as ${session?.user?.email ?? 'nobody'}, wanted ${email}`);
  if (session?.session_token) {
    await page.request.post('/api/v1/auth/accept-terms', {
      headers: { Authorization: `Bearer ${session.session_token}`, 'Content-Type': 'application/json' },
    });
  }
  return { context, page };
}

/** An API call as the signed-in browser user, through the BFF. `project` null sends none. */
export async function apiAs(page: Page, method: string, p: string, body?: any, project: string | null = seed.projects.P) {
  const r = await page.request.fetch(`/api/backend${p}`, {
    method,
    headers: { ...(project ? { 'X-Project-Id': project } : {}), ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}) },
    data: body === undefined ? undefined : JSON.stringify(body),
  });
  let parsed: any = null;
  try {
    parsed = await r.json();
  } catch {}
  return { status: r.status(), detail: typeof parsed?.detail === 'string' ? clean(parsed.detail).slice(0, 160) : null, body: parsed };
}

/** A new member is asked about themselves first, in a dialog that hides the page. */
export async function skipSurvey(page: Page) {
  const survey = page.getByRole('dialog', { name: 'Tell us a bit about yourself' });
  await survey.waitFor({ timeout: 10_000 }).catch(() => undefined);
  if (await survey.isVisible()) {
    await survey.getByRole('button', { name: 'Skip' }).click();
    await expect(survey).toBeHidden();
  }
}

/** Edit affordances on a test's page, as the page renders them for this user. */
export async function testPageAffordances(page: Page, testId: string) {
  await page.goto(`/tests/${testId}`);
  await skipSurvey(page);
  await expect(page.getByRole('tab').or(page.getByRole('heading')).first()).toBeVisible();
  await page.waitForLoadState('networkidle').catch(() => undefined);
  await page.waitForTimeout(2000);
  const buttons = page.getByRole('button', { name: /^(edit|delete|add to test set|duplicate)/i });
  const names: string[] = [];
  for (let i = 0; i < (await buttons.count()); i++) {
    const b = buttons.nth(i);
    if (!(await b.isVisible().catch(() => false))) continue;
    const enabled = await b.isEnabled().catch(() => false);
    names.push(`${clean(await b.innerText()) || (await b.getAttribute('aria-label')) || 'button'}${enabled ? '' : ' (disabled)'}`);
  }
  return [...new Set(names)].sort();
}

/** A small schedule owned by the admin. */
export async function createSchedule(sc: Scenario, name: string) {
  const r = await sc.must('POST', '/test_run_schedules/', {
    test_set_id: seed.UT1.set,
    endpoint_id: seed.endpoints.E1,
    schedule: { name, cron: '0 4 * * *', timezone: 'UTC' },
  });
  return Array.isArray(r) ? r[0] : r;
}

/** Audit events for one resource, as action:outcome pairs. */
export async function auditFor(sc: Scenario, resourceId: string) {
  const r = await sc.api('GET', `/audit-events/?$filter=resource_id eq '${resourceId}'&limit=50`, undefined, { project: null });
  return [...new Set(rows(r.body).map((e: any) => `${e.action}:${e.outcome}`))].sort();
}

/** Run servers/connector_app.py with the rhesis-sdk release from PyPI, until it registers, is
 *  refused or the time runs out. Python is pinned: on a newer one uv falls back to an old SDK. */
export async function runReleasedConnector(endpointName: string, env: Record<string, string>, waitMs = 120_000) {
  const app = path.join(ROOT, 'servers', 'connector_app.py');
  const base: Record<string, string> = {};
  for (const [k, v] of Object.entries(process.env)) if (v !== undefined && !k.startsWith('RHESIS_')) base[k] = v;
  const child = spawn('uv', ['run', '--no-project', '--isolated', '--python', '3.12', '--with', 'rhesis-sdk', 'python', app], {
    env: { ...base, ...env, CONNECTOR_ENDPOINT: endpointName, RHESIS_BASE_URL: BACKEND, PYTHONUNBUFFERED: '1' },
    stdio: ['ignore', 'pipe', 'pipe'],
  });
  let out = '';
  child.stdout.on('data', d => (out += d.toString()));
  child.stderr.on('data', d => (out += d.toString()));
  const t0 = Date.now();
  while (Date.now() - t0 < waitMs && !/start error|Permanent connection failure|Registered|registered/i.test(out)) await sleep(2000);
  await sleep(5000);
  return { child, output: () => out };
}

export async function switchProjectInSidebar(page: Page, label: string) {
  const trigger = page.getByRole('button', { name: /^Switch project, current: / }).first();
  await expect(trigger).toBeVisible({ timeout: 30_000 });
  await trigger.click();
  const reloaded = page.waitForEvent('load', { timeout: 20_000 }).catch(() => undefined);
  await page.getByRole('list').getByRole('button', { name: label, exact: true }).click();
  await reloaded;
  await expect(page.getByRole('button', { name: `Switch project, current: ${label}` }).first()).toBeVisible({ timeout: 20_000 });
  await page.waitForLoadState('networkidle').catch(() => undefined);
}
