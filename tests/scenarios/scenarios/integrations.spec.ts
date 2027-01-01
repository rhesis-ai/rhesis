/* Integrations and sign-in: I1-I8. Mail goes to the mail catcher, SSO to the mock IdP. */
import type { Page } from '@playwright/test';
import { test, core, expect, seed, named, clean, rows, IDP, BACKEND, STAMP } from '../fixture';
import * as h from '../helpers';

test('I4 sign in with a link from the mail', core, async ({ sc, browser }) => {
  const email = h.address('magic');
  const { context, page } = await h.freshBrowser(sc, browser, 'magic');
  try {
    await sc.step('Ask for a sign-in link on the sign-in page', async () => {
      await page.goto(h.SIGN_IN);
      await page.getByRole('button', { name: 'Continue with email' }).click();
      await page.getByText('Email me a link', { exact: true }).first().click();
      await page.getByLabel('Email').fill(email);
      await page.getByRole('button', { name: 'Email me a link' }).click();
      await expect(page.getByText('Check your email!')).toBeVisible();
    });
    // A new address gets the welcome subject; the link is the same.
    const mail = await h.mailTo(email, /^(Welcome to|Sign in to) /);
    sc.fact('mail.subject', clean(mail.subject));
    await sc.step('Open the link', async () => {
      await h.follow(page, h.linkIn(mail, '/auth/magic-link'));
      await page.waitForURL(u => !u.pathname.startsWith('/auth'), { timeout: 60_000 });
    });
    expect.soft(sc.fact('signed_in_as_the_mail_owner', (await h.waitSignedIn(page)) === email)).toBe(true);
    // A new account has no org yet, so it lands on onboarding.
    expect.soft(sc.fact('landing_path', new URL(page.url()).pathname)).toBe('/onboarding');
    await sc.step('The same link a second time is refused', async () => {
      const again = await h.freshBrowser(sc, browser, 'magic-again');
      try {
        await h.follow(again.page, h.linkIn(mail, '/auth/magic-link'));
        expect.soft(sc.fact('reused_link_signs_in', !!(await h.waitSignedIn(again.page, 20_000)))).toBe(false);
      } finally {
        await again.context.close();
      }
    });
  } finally {
    await context.close();
  }
});

test('I5 sign up, sign in with a password and reset it', core, async ({ sc, browser }) => {
  const email = h.address('password');
  // Where the person was heading. A new account has no org yet, and onboarding is open to it.
  const heading = '/onboarding?from=i5';
  const keep = `return_to=${encodeURIComponent(heading)}`;
  const { context, page } = await h.freshBrowser(sc, browser, 'password');
  const landsOn = async () => {
    await page.waitForURL(u => u.pathname === '/onboarding', { timeout: 60_000 }).catch(() => {});
    const url = new URL(page.url());
    return `${url.pathname}${url.search}`;
  };
  try {
    // Quick Start would sign the local admin in instead of showing the form.
    await page.route('**/auth/local-login', route => route.abort());
    await sc.step('Create an account on the sign-up page', async () => {
      await page.goto(`/auth/register?${keep}`);
      await page.getByLabel('Name').fill('Scenario Password');
      await page.getByLabel('Email').fill(email);
      await h.passwordBox(page).fill(h.PASSWORD);
      await page.getByRole('button', { name: 'Create Account' }).click();
      await expect(page.getByRole('heading', { name: 'Check your email' })).toBeVisible({ timeout: 60_000 });
    });
    expect.soft(sc.fact('signed_in_before_verifying', await h.signedInAs(page)), 'the address comes first').toBeNull();
    const verify = await h.mailTo(email, /verif/i);
    sc.fact('verification_mail', clean(verify.subject));
    await sc.step('Verify the address with the link from the mail', async () => {
      // The dev server verifies twice: the reused link shows "verified" while the first still signs in.
      const signedIn = page.waitForResponse(r => r.url().includes('/api/auth/callback/credentials'), { timeout: 30_000 });
      await h.follow(page, h.linkIn(verify, '/auth/verify-email'));
      await expect(page.getByText(/verified/i).first()).toBeVisible({ timeout: 30_000 });
      await signedIn;
      await page.getByRole('link', { name: 'Go back to app' }).click();
    });
    expect.soft(sc.fact('after_verifying', await landsOn()), 'the mail leads back to where they were heading').toBe(heading);
    // Leave the page so nothing still running on it can set a session after the cookies go.
    await page.goto('about:blank');
    await context.clearCookies();
    expect(sc.fact('signed_out_before_sign_in', await h.signedInAs(page))).toBeNull();

    const signIn = async (password: string, from = h.SIGN_IN) => {
      await page.goto(from);
      await page.getByRole('button', { name: 'Continue with email' }).click();
      await page.getByLabel('Email').fill(email);
      await h.passwordBox(page).fill(password);
      await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    };
    await sc.step('A wrong password is refused', async () => {
      const refused = page.waitForResponse(r => r.url().includes('/auth/login/email'));
      await signIn('Not-The-Password-0000');
      sc.fact('wrong_password_status', (await refused).status());
      expect.soft(sc.fact('wrong_password_signs_in', !!(await h.waitSignedIn(page, 5000)))).toBe(false);
    });
    await sc.step('The right password signs in', async () => {
      await signIn(h.PASSWORD);
      expect.soft(sc.fact('signed_in_as', (await h.waitSignedIn(page)) === email)).toBe(true);
    });

    const changed = `${h.PASSWORD}-2`;
    let backToSignIn = '';
    let resetLink: URL;
    await sc.step('Reset a forgotten password with the link from the mail', async () => {
      await page.goto('about:blank');
      await context.clearCookies();
      await page.goto(`/auth/forgot-password?${keep}`);
      await page.getByLabel('Email').fill(email);
      await page.getByRole('button', { name: 'Send reset link' }).click();
      resetLink = h.linkIn(await h.mailTo(email, /reset/i), '/auth/reset-password');
      await h.follow(page, resetLink);
      await page.getByLabel('New password').fill(changed);
      await page.getByRole('textbox', { name: 'Confirm password' }).fill(changed);
      const saved = page.waitForResponse(r => r.url().includes('/auth/reset-password') && r.request().method() === 'POST');
      await page.getByRole('button', { name: 'Reset password' }).click();
      expect.soft(sc.fact('reset_status', (await saved).status())).toBe(200);
      backToSignIn = (await page.getByRole('link', { name: /sign in/i }).first().getAttribute('href')) ?? '';
    });
    await sc.step('The reset link a second time is refused', async () => {
      const again = await sc.api('POST', '/auth/reset-password', { token: resetLink.searchParams.get('token'), new_password: `${h.PASSWORD}-3` }, h.ANON);
      expect.soft(sc.fact('reused_reset_link_works', again.status < 400)).toBe(false);
    });
    await sc.step('Only the new password signs in', async () => {
      await page.goto('about:blank');
      await context.clearCookies();
      await signIn(h.PASSWORD);
      expect.soft(sc.fact('old_password_signs_in', !!(await h.waitSignedIn(page, 5000)))).toBe(false);
      await signIn(changed, backToSignIn);
      expect.soft(sc.fact('new_password_signs_in', (await h.waitSignedIn(page)) === email)).toBe(true);
      expect.soft(sc.fact('after_resetting', await landsOn()), 'the reset leads back to where they were heading').toBe(heading);
    });
  } finally {
    await context.close();
  }
});

test('I1 a tool connection that cannot be reached says so and is not saved', core, async ({ sc }) => {
  const page = sc.page;
  const name = named('I1 Jira');
  await sc.step('Fill in a Jira connection on the tools page', async () => {
    await page.goto('/tools');
    await page.getByRole('button', { name: 'Add tool connection' }).first().click();
    await page.getByRole('radio', { name: 'Jira' }).click();
    await page.getByLabel('Connection Name').fill(name);
    // Jira offers approving Rhesis first; a token is the other way in.
    await page.getByRole('button', { name: 'Paste a key or token instead' }).click();
    await page.getByLabel(/^Workspace URL/).fill('https://jira.invalid');
    await page.getByLabel(/^Atlassian email/).fill('sc-tools@local.dev');
    await page.getByLabel(/^API token/).fill('not-a-real-token');
    await page.getByLabel(/^Project key/).fill('SC');
  });
  const connect = page.getByRole('button', { name: 'Connect', exact: true });
  expect.soft(sc.fact('connect_enabled_before_test', await connect.isEnabled())).toBe(false);
  await sc.step('Test the connection', async () => {
    const tested = page.waitForResponse(r => r.url().includes('/tools/test-connection'));
    await page.getByRole('button', { name: 'Test Connection' }).click();
    sc.fact('test_status', (await tested).status());
  });
  expect.soft(sc.facts.test_status, 'the test fails').toBe(400);
  expect.soft(sc.fact('connect_enabled_after_failed_test', await connect.isEnabled())).toBe(false);
  const tools = rows((await sc.api('GET', '/tools/?limit=100')).body).filter((t: any) => t.name === name);
  expect.soft(sc.fact('saved', tools.length)).toBe(0);
});

test('I2 an API client trades an identity provider token for API access', core, async ({ sc, browser }) => {
  const acc = await h.accountWithOrg(sc, 'apiclient', { edition: 'enterprise' });
  const as = { project: null, token: acc.token };
  await sc.must('PUT', `/organizations/${acc.orgId}/sso`, {
    enabled: true, provider_type: 'oidc', issuer_url: IDP, client_id: 'rhesis-scenarios', client_secret: 'scenario-secret',
    scopes: 'openid email profile', auto_provision_users: false, slug: `sc-cli-${STAMP}`,
  }, as);
  const clientId = `sc-agent-${STAMP}`;
  const client = await sc.must('POST', `/organizations/${acc.orgId}/auth-clients`, {
    client_id: clientId, name: 'Scenario agent', expected_subject_azp: 'sc-agent', expected_subject_audience: 'rhesis-api', allowed_scopes: ['read', 'full'], default_scope: 'read',
  }, as);
  const subject = async () => (await (await fetch(`${IDP}/mint`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ sub: 'sc-agent-user', email: acc.email, azp: 'sc-agent', aud: 'rhesis-api' }) })).json()).token;
  const exchange = async (secret: string, scope = 'read') => {
    const r = await fetch(`${BACKEND}/auth/token-exchange`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      body: new URLSearchParams({
        grant_type: 'urn:ietf:params:oauth:grant-type:token-exchange', subject_token: await subject(),
        subject_token_type: 'urn:ietf:params:oauth:token-type:access_token', audience: `rhesis:org:sc-cli-${STAMP}`,
        scope, client_id: clientId, client_secret: secret,
      }),
    });
    return { status: r.status, body: await r.json().catch(() => null) };
  };
  const read = await exchange(client.client_secret);
  expect(sc.fact('exchange', { status: read.status, scope: read.body?.scope })).toEqual({ status: 200, scope: 'read' });
  const asClient = (t: string) => ({ project: acc.projectId, token: t });
  const listed = await sc.api('GET', '/projects/', undefined, asClient(read.body.access_token));
  expect.soft(sc.fact('read_projects', { status: listed.status, sees_own_project: rows(listed.body).some((p: any) => p.id === acc.projectId) })).toEqual({ status: 200, sees_own_project: true });
  const readToken = read.body.access_token;
  expect.soft(sc.fact('read_scope_writes', {
    test_set: (await sc.api('POST', '/test_sets/bulk', { name: 'Not allowed', project_id: acc.projectId, test_set_type: 'Single-Turn', tests: [h.question('Not allowed?')] }, asClient(readToken))).status,
    project: (await sc.api('POST', '/projects/', { name: 'Not allowed' }, asClient(readToken))).status,
  })).toEqual({ test_set: 403, project: 403 });

  await sc.check('The API tab lists the client', async () => {
    const { context, page } = await h.signInAs(sc, browser, acc.userId, acc.email, 'apiclient', acc.projectId);
    try {
      await page.goto('/organizations/settings?tab=api');
      await expect(page.getByText(clientId).first()).toBeVisible({ timeout: 30_000 });
    } finally {
      await context.close();
    }
  });

  const rotated = await sc.must('POST', `/organizations/${acc.orgId}/auth-clients/${client.id}/rotate`, {}, as);
  expect.soft(sc.fact('after_rotate', {
    old_secret: (await exchange(client.client_secret)).status,
    old_token: (await sc.api('GET', '/projects/', undefined, asClient(readToken))).status,
    new_secret: (await exchange(rotated.client_secret)).status,
  })).toEqual({ old_secret: 401, old_token: 401, new_secret: 200 });
  await sc.must('POST', `/organizations/${acc.orgId}/auth-clients/${client.id}/disable`, {}, as);
  expect.soft(sc.fact('disabled_client_exchange', (await exchange(rotated.client_secret)).status)).toBe(401);
});

test('I3 a finished run mails its owner, and a schedule mails as its notify setting says', core, async ({ sc }) => {
  test.setTimeout(10 * 60_000);
  const owner = 'admin@local.dev';
  const set = await h.createSet(sc, named('I3 mailed set'), [h.question(named('I3 what is your refund policy?'))]);
  const run = await h.runSetByApi(sc, set, seed.endpoints.E1);
  await sc.waitForRun(run);
  const mail = await h.mailLinkingTo(owner, `/test-runs/${run}`);
  expect.soft(sc.fact('run_mail', mail ? clean(mail.subject).replace(/"[^"]*"/, '"…"') : null)).toMatch(/^Test Execution "…" /);
  expect.soft(sc.fact('run_mail_counts', /1\/1 passed|0\/1 passed/.test(mail?.text ?? ''))).toBe(true);

  // Only a fired run follows the schedule's notify setting; "run now" mails like any run.
  const schedules: Record<string, string> = {};
  for (const notify of ['always', 'never']) {
    const sch = await sc.must('POST', '/test_run_schedules/', { test_set_id: set, endpoint_id: seed.endpoints.E1, schedule: { name: named(`I3 notify ${notify}`), run_at: h.soon(), timezone: 'UTC', notify } });
    schedules[notify] = (Array.isArray(sch) ? sch[0] : sch).id;
  }
  const fired = await h.fireDue(sc, Object.values(schedules));
  for (const [notify, id] of Object.entries(schedules)) {
    const runId = fired[id];
    expect(runId, `the "${notify}" schedule fired`).toBeTruthy();
    await sc.waitForRun(runId);
    const got = await h.mailLinkingTo(owner, `/test-runs/${runId}`, notify === 'always' ? 120_000 : 30_000);
    expect.soft(sc.fact(`schedule_${notify}_mailed`, !!got)).toBe(notify === 'always');
    await sc.api('DELETE', `/test_run_schedules/${id}`);
  }
});

test('I6 set up SSO with an identity provider and sign in through it', core, async ({ sc, browser }) => {
  const acc = await h.accountWithOrg(sc, 'sso', { edition: 'enterprise' });
  const slug = `sc-sso-${STAMP}`;
  const admin = await h.signInAs(sc, browser, acc.userId, acc.email, 'sso-admin', acc.projectId);
  try {
    await sc.step('Fill in the SSO tab and save', async () => {
      const page = admin.page;
      await page.goto('/organizations/settings?tab=sso');
      await page.getByLabel('Enable SSO').check();
      await page.getByLabel('SSO Slug').fill(slug);
      await page.getByLabel('Issuer URL').fill(IDP);
      await page.getByLabel('Client ID').fill('rhesis-scenarios');
      await page.getByLabel('Client Secret').fill('scenario-secret');
      const saved = page.waitForResponse(r => r.url().includes(`/organizations/${acc.orgId}/sso`) && r.request().method() === 'PUT');
      await page.getByRole('button', { name: 'Save', exact: true }).click();
      expect((await saved).status()).toBe(200);
    });
    await sc.check('Test the connection from the tab', async () => {
      const page = admin.page;
      const tested = page.waitForResponse(r => r.url().includes('/sso/test'));
      await page.getByRole('button', { name: 'Test Connection' }).click();
      sc.fact('ui_test_success', (await (await tested).json()).success);
    });
  } finally {
    await admin.context.close();
  }
  expect.soft(sc.facts.ui_test_success, 'the tab\'s connection test passes').toBe(true);
  const cfg = await sc.must('GET', `/organizations/${acc.orgId}/sso`, undefined, { project: null, token: acc.token });
  expect.soft(sc.fact('saved', { enabled: cfg.enabled, issuer: cfg.issuer_url === IDP, slug: cfg.slug === slug })).toEqual({ enabled: true, issuer: true, slug: true });

  const ssoSignIn = async (email: string, label: string) => {
    await fetch(`${IDP}/next-login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email }) });
    const { context, page } = await h.freshBrowser(sc, browser, label);
    try {
      await page.goto(`/?force_logout=true&org=${slug}`);
      await page.getByRole('button', { name: 'Continue with SSO' }).click();
      return await h.waitSignedIn(page, 30_000);
    } finally {
      await context.close();
    }
  };
  expect.soft(sc.fact('member_signs_in', (await ssoSignIn(acc.email, 'sso-member')) === acc.email)).toBe(true);
  const back = await sc.step('Sign out after SSO and come back without the organization in the address', async () => {
    const { context, page } = await h.freshBrowser(sc, browser, 'sso-return');
    const buttons = async () => {
      await expect(page.getByRole('button', { name: 'Continue with email' })).toBeVisible({ timeout: 30_000 });
      return page.getByRole('button', { name: `Continue with SSO (${slug})` }).count();
    };
    try {
      await page.goto('/?force_logout=true');
      const before = await buttons();
      await fetch(`${IDP}/next-login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: acc.email }) });
      await page.goto(`/?force_logout=true&org=${slug}`);
      await page.getByRole('button', { name: 'Continue with SSO' }).click();
      await h.waitSignedIn(page, 30_000);
      await page.goto('/auth/signout');
      await page.waitForURL(url => url.pathname === '/');
      return { before, after: await buttons() };
    } finally {
      await context.close();
    }
  });
  expect.soft(sc.fact('sso_offered', back), 'the browser remembers the organization').toEqual({ before: 0, after: 1 });
  // New users aren't provisioned unless the org turns that on.
  const refused = await sc.step('An unknown address is refused, and can try another account', async () => {
    await fetch(`${IDP}/next-login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: h.address('sso-stranger') }) });
    const { context, page } = await h.freshBrowser(sc, browser, 'sso-stranger');
    try {
      // Quick Start would sign the local admin in instead of showing the form.
      await page.route('**/auth/local-login', route => route.abort());
      await page.goto(`/?force_logout=true&org=${slug}&return_to=${encodeURIComponent('/test-sets?from=i6')}`);
      await page.getByRole('button', { name: 'Continue with SSO' }).click();
      await expect(page.getByText('You don’t have an account in this organization yet')).toBeVisible({ timeout: 30_000 });
      const back = await page.getByRole('link', { name: 'Back to sign in' }).getAttribute('href');
      const kept = new URL(back ?? '', page.url()).searchParams;
      return {
        signed_in_as: await h.signedInAs(page),
        keeps_the_organization: [slug, acc.orgId].includes(kept.get('org') ?? ''),
        asks_for_another_account: kept.get('switch_account') === 'true',
        return_to: kept.get('return_to'),
      };
    } finally {
      await context.close();
    }
  });
  expect.soft(sc.fact('stranger', refused)).toEqual({
    signed_in_as: null, keeps_the_organization: true, asks_for_another_account: true, return_to: '/test-sets?from=i6',
  });
});

test('I7 rhesis login is approved in the browser, and signing the app out ends it', core, async ({ sc }) => {
  const cli = h.cliHome(sc, 'i7-agent');
  try {
    const login = await sc.step('Allow the command line in the browser', () => h.signInCli(sc, cli));
    expect.soft(sc.fact('login', { rc: login.rc, signed_in: /Signed in to .* as admin@local\.dev/.test(login.out) })).toEqual({ rc: 0, signed_in: true });
    const who = cli.run(['whoami']);
    expect.soft(sc.fact('whoami', { rc: who.rc, session: /Auth: signed-in session/.test(who.out) })).toEqual({ rc: 0, session: true });

    await sc.step('Sign the app out on the API tokens page', async () => {
      await sc.page.goto('/tokens');
      const apps = sc.page.getByRole('button', { name: /^Sign out / });
      await expect(apps.first()).toBeVisible({ timeout: 30_000 });
      const before = await apps.count();
      await apps.first().click();
      await sc.page.getByRole('alertdialog').getByRole('button', { name: 'Sign out', exact: true }).click();
      await expect(apps).toHaveCount(before - 1, { timeout: 30_000 });
    });
    expect.soft(sc.fact('whoami_after_sign_out', cli.run(['whoami']).rc), 'the command line is signed out').not.toBe(0);
  } finally {
    cli.remove();
  }
});

test('I8 rhesis login finishes after signing in with a mailed link and through SSO', core, async ({ sc, browser }) => {
  const acc = await h.accountWithOrg(sc, 'back', { edition: 'enterprise' });
  const slug = `sc-back-${STAMP}`;
  await sc.must('PUT', `/organizations/${acc.orgId}/sso`, {
    enabled: true, provider_type: 'oidc', issuer_url: IDP, client_id: 'rhesis-scenarios', client_secret: 'scenario-secret',
    scopes: 'openid email profile', auto_provision_users: false, slug,
  }, { project: null, token: acc.token });

  const login = async (label: string, signIn: (page: Page) => Promise<void>) => {
    const cli = h.cliHome(sc, `i8-${label}`);
    const { context, page } = await h.freshBrowser(sc, browser, label);
    try {
      // Quick Start would sign the local admin in instead of showing the form.
      await page.route('**/auth/local-login', route => route.abort());
      const done = await h.signInCli(sc, cli, page, async target => {
        await page.goto(`/?${new URLSearchParams({ org: slug, return_to: target, switch_account: 'true' })}`);
        await signIn(page);
      });
      return { rc: done.rc, signed_in: done.out.includes(`as ${acc.email}`) };
    } finally {
      await context.close();
      cli.remove();
    }
  };

  const mailed = await sc.step('Sign in with a link from the mail', () => login('mail', async page => {
    await page.getByRole('button', { name: 'Continue with email' }).click();
    await page.getByText('Email me a link', { exact: true }).first().click();
    await page.getByLabel('Email').fill(acc.email);
    await page.getByRole('button', { name: 'Email me a link' }).click();
    await h.follow(page, h.linkIn(await h.mailTo(acc.email, /^Sign in to /), '/auth/magic-link'));
  }));
  expect.soft(sc.fact('after_mailed_link', mailed)).toEqual({ rc: 0, signed_in: true });

  const sso = await sc.step('Sign in through SSO', () => login('sso', async page => {
    await fetch(`${IDP}/next-login`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ email: acc.email }) });
    const asked = page.waitForRequest(r => r.url().startsWith(`${IDP}/authorize`));
    await page.getByRole('button', { name: 'Continue with SSO' }).click();
    sc.fact('sso_prompt', new URL((await asked).url()).searchParams.get('prompt'));
  }));
  expect.soft(sc.fact('after_sso', sso)).toEqual({ rc: 0, signed_in: true });
  expect.soft(sc.facts.sso_prompt, 'another account can be chosen').toBe('login');
});
