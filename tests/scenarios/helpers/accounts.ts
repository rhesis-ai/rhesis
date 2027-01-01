/* New accounts, their own orgs, the caught mail and signing in a browser (S, I, R10, U3). */
import { type Browser, type BrowserContext, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import path from 'path';
import { Scenario, FRONTEND, MAIL, MOCK_JUDGE, REPO, STAMP, STUB, named, psql, sleep } from '../fixture';
import { question } from './common';

export type Mail = { to: string[]; subject: string; text: string; links: string[] };

/** All mail caught for an address, oldest first. */
async function mailbox(address: string): Promise<Mail[]> {
  return (await fetch(`${MAIL}/messages?to=${encodeURIComponent(address)}`)).json();
}

/** The newest mail to an address whose subject matches, waiting for it to arrive. */
export async function mailTo(address: string, subject: RegExp, timeoutMs = 90_000): Promise<Mail> {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const found = (await mailbox(address)).filter(m => subject.test(m.subject));
    if (found.length) return found[found.length - 1];
    await sleep(2000);
  }
  throw new Error(`no mail to ${address} with a subject matching ${subject} within ${timeoutMs / 1000} s`);
}

/** The mail to an address that links to `pathname` (a run's page, say), waiting for it. */
export async function mailLinkingTo(address: string, pathname: string, timeoutMs = 120_000): Promise<Mail | null> {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const found = (await mailbox(address)).find(m => m.links.some(l => new URL(l).pathname === pathname));
    if (found) return found;
    await sleep(2000);
  }
  return null;
}

/** The link in a mail whose path is `pathname`, e.g. /auth/magic-link. */
export function linkIn(mail: Mail, pathname: string): URL {
  const url = mail.links.map(l => new URL(l)).find(u => u.pathname === pathname);
  if (!url) throw new Error(`no ${pathname} link in "${mail.subject}"`);
  return url;
}

/** An address unique to this run. local.dev passes the deliverability check; the mail goes to
 *  the catcher anyway. */
export const address = (label: string) => `sc-${label}-${STAMP}@local.dev`;

/** Calls with no credentials, for the sign-up and sign-in routes. */
export const ANON = { project: null, token: '' };

/** A REST endpoint on the support stub's /chat, minus its url and name. */
export const STUB_ENDPOINT = {
  connection_type: 'REST',
  method: 'POST',
  request_headers: { 'Content-Type': 'application/json' },
  request_mapping: { message: '{{ input }}', conversation_id: '{{ conversation_id | default(none) }}' },
  response_mapping: { output: '$.reply', conversation_id: '$.conversation_id' },
};

// Not a secret: it only signs in to accounts the suite makes on a local stack.
export const PASSWORD = 'Quiet-Harbor-Lantern-42';

export type Account = { email: string; userId: string; token: string; orgId: string; projectId: string };

async function exchange(sc: Scenario, code: string): Promise<string> {
  return (await sc.must('POST', '/auth/exchange-code', { code }, ANON)).session_token;
}

/** Sign up with a password and verify the address with the link from the mail. */
export async function register(sc: Scenario, email: string): Promise<{ email: string; userId: string; token: string }> {
  const r = await sc.must('POST', '/auth/register', { email, password: PASSWORD, name: 'Scenario User' }, ANON);
  const verify = linkIn(await mailTo(email, /verif/i), '/auth/verify-email');
  const verified = await sc.must('POST', '/auth/verify-email', { token: verify.searchParams.get('token') }, ANON);
  return { email, userId: r.user.id, token: await exchange(sc, verified.auth_code) };
}

/** A new account with an org and a project of its own, made with the calls onboarding makes.
 *  Licence before the first permission check: whether an org has RBAC is cached for 45 s. */
export async function accountWithOrg(sc: Scenario, label: string, plan?: { edition: string; limits?: Record<string, number | null> }): Promise<Account> {
  const acc = await register(sc, address(label));
  const org = await sc.must('POST', '/organizations/', { name: named(`Scenario ${label} org`) }, { project: null, token: acc.token });
  if (plan) licence(org.id, plan.edition, plan.limits);
  const user = await sc.must('PUT', `/users/${acc.userId}`, { organization_id: org.id, given_name: 'Scenario', family_name: label, name: `Scenario ${label}` }, { project: null, token: acc.token });
  const token = user.session_token ?? acc.token;
  const project = await sc.must('POST', '/projects/', { name: named(`Scenario ${label} project`) }, { project: null, token });
  return { ...acc, token, orgId: org.id, projectId: project.id };
}

/** Issue a licence to an org with the CLI the seed uses, optionally with its own limits. */
export function licence(orgId: string, edition: string, limits?: Record<string, number | null>) {
  const args = ['run', '--env-file', '.env', 'python', '-m', 'rhesis.backend.ee.licensing.cli', 'issue', '--org', orgId, '--edition', edition, '--kid', 'scenarios'];
  if (limits) args.push('--limits', JSON.stringify(limits));
  const out = execFileSync('uv', args, { cwd: path.join(REPO, 'apps', 'backend'), encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] });
  if (!out.includes('organization.license updated')) throw new Error('licence issue failed');
}

/** A browser with nobody signed in, recording its own video. */
export async function freshBrowser(sc: Scenario, browser: Browser, label: string): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({
    baseURL: FRONTEND,
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: path.join(sc.dir, `video-${label}`), size: { width: 1440, height: 900 } },
  });
  return { context, page: await context.newPage() };
}

// Quick Start signs a visitor in as the local admin; after a sign-out it shows the form instead.
export const SIGN_IN = '/?force_logout=true';

export const passwordBox = (page: Page) => page.locator('input[type="password"]').first();

/** Who the browser is signed in as, or null. */
export async function signedInAs(page: Page): Promise<string | null> {
  const session = await (await page.request.get('/api/auth/session')).json().catch(() => null);
  return session?.user?.email ?? null;
}

/** Open a link from a mail in the browser, on this stack's frontend. The sign-in cookie that
 *  guards against forged requests is fetched first: in a fresh browser the dev server's sign-in
 *  pages sometimes post before it is set and fail with MissingCSRF. */
export async function follow(page: Page, url: URL) {
  await page.request.get('/api/auth/csrf');
  await page.goto(`${url.pathname}${url.search}`);
}

/** Who the browser is signed in as once a sign-in settles (null if it never does). */
export async function waitSignedIn(page: Page, timeoutMs = 60_000): Promise<string | null> {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const who = await signedInAs(page);
    if (who) return who;
    await sleep(1000);
  }
  return null;
}

/** Calls as the account, in its own project. */
export const as = (acc: Account) => ({ project: acc.projectId, token: acc.token });

/** In the account's org: the mock judge as its evaluation model, a stub endpoint, and a set of
 *  `n` questions judged by one judge metric. */
export async function stubSetup(sc: Scenario, acc: Account, n: number) {
  // Type lookups belong to each org, and one that skipped onboarding's initial data has none.
  const provider = (await sc.must('GET', `/type_lookups/?$filter=type_name eq 'ProviderType' and type_value eq 'litellm_proxy'&limit=1`, undefined, as(acc)))[0]
    ?? (await sc.must('POST', '/type_lookups/', { type_name: 'ProviderType', type_value: 'litellm_proxy' }, as(acc)));
  const judge = await sc.must('POST', '/models/', { name: 'Mock judge', model_name: 'mock-judge', key: 'sk-mock-local', endpoint: MOCK_JUDGE, model_type: 'language', provider_type_id: provider.id }, as(acc));
  await sc.must('PATCH', '/users/settings', { models: { evaluation: { model_id: judge.id } } }, as(acc));
  const endpoint = await sc.must('POST', '/endpoints/', { ...STUB_ENDPOINT, name: 'Support stub', url: `${STUB}/chat`, project_id: acc.projectId, environment: 'development' }, as(acc));
  const tests = Array.from({ length: n }, (_, i) => question(`Question ${i + 1}: what is your refund policy?`));
  const set = await sc.must('POST', '/test_sets/bulk', { name: 'Support questions', project_id: acc.projectId, test_set_type: 'Single-Turn', tests }, as(acc));
  const metric = await sc.must('POST', '/metrics/', {
    name: 'Mentions the refund window', class_name: 'NumericJudge', metric_type: 'custom-prompt', backend_type: 'rhesis',
    evaluation_prompt: 'Score 1 when the reply says how many days a refund can be asked for, else 0.',
    score_type: 'numeric', min_score: 0, max_score: 1, threshold: 0.5, threshold_operator: '>=', project_id: acc.projectId,
  }, as(acc));
  await sc.must('POST', `/test_sets/${set.id}/metrics/${metric.id}`, undefined, as(acc));
  return { endpoint: endpoint.id as string, set: set.id as string };
}

/** How many of an org's runs have ended. */
export const finishedRuns = (orgId: string) =>
  Number(psql(`SELECT count(*) FROM test_run r JOIN status s ON s.id = r.status_id WHERE r.organization_id = '${orgId}' AND s.name = 'Completed'`));
