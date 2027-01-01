/* Setup and admin: S1-S8. */
import { test, core, full, expect, seed, named, clean, rows, STAMP, STUB, MOCK_JUDGE } from '../fixture';
import * as h from '../helpers';

test('S1 add a model provider and test its connection', core, async ({ sc }) => {
  const name = named('S1 mock model');
  await sc.check('Add the model on the models page, testing the connection first', async () => {
    const page = sc.page;
    await page.goto('/models');
    await page.getByRole('button', { name: 'Add model' }).click();
    const language = page.getByRole('menuitem', { name: 'Language model' });
    if (await language.isVisible({ timeout: 3000 }).catch(() => false)) await language.click();
    await page.getByRole('dialog').getByRole('button', { name: /^LiteLLM/ }).click();
    await page.getByLabel('Connection Name').fill(name);
    await page.getByLabel('Model Name').fill('mock-judge');
    await page.getByLabel(/^API Endpoint/).fill(MOCK_JUDGE);
    const connect = page.getByRole('button', { name: 'Connect', exact: true });
    expect.soft(sc.fact('connect_enabled_before_test', await connect.isEnabled())).toBe(false);
    await page.getByRole('dialog').getByRole('button', { name: 'Test', exact: true }).click();
    await expect(page.getByText('Connection successful')).toBeVisible({ timeout: 60_000 });
    await connect.click();
    await expect(page.getByText(name).first()).toBeVisible({ timeout: 30_000 });
  });
  const model = rows((await sc.api('GET', `/models/?$filter=name eq '${name}'&limit=5`)).body)[0];
  expect(sc.fact('model_saved', !!model)).toBe(true);
  expect.soft(sc.fact('model', { model_name: model.model_name, endpoint: model.endpoint === MOCK_JUDGE })).toEqual({ model_name: 'mock-judge', endpoint: true });
  const saved = await sc.api('POST', `/models/${model.id}/test`);
  expect.soft(sc.fact('saved_model_test', saved.body?.status)).toBe('success');
  const provider = rows((await sc.api('GET', `/type_lookups/?$filter=type_name eq 'ProviderType' and type_value eq 'litellm_proxy'&limit=1`)).body)[0];
  const bad = await sc.api('POST', '/models/test-connection', { provider: provider.type_value, model_name: 'mock-judge', api_key: '', endpoint: 'http://127.0.0.1:9' });
  expect.soft(sc.fact('unreachable_endpoint_test', bad.body?.success ?? bad.status)).toBe(false);
  await sc.api('DELETE', `/models/${model.id}`);
});

const { STUB_ENDPOINT } = h;

test('S2 create an endpoint and test it', core, async ({ sc }) => {
  const draft = { ...STUB_ENDPOINT, url: `${STUB}/chat`, auth_type: 'bearer_token', input_data: { input: 'What is your refund policy?' } };
  const unsaved = await sc.api('POST', '/endpoints/test', draft);
  expect.soft(sc.fact('unsaved_test', { status: unsaved.status, output: clean(JSON.stringify(unsaved.body)).includes('30 days') })).toEqual({ status: 200, output: true });

  const ep = await sc.must('POST', '/endpoints/', { ...STUB_ENDPOINT, name: named('S2 support endpoint'), url: `${STUB}/chat`, project_id: seed.projects.P, environment: 'development' });
  const saved = await sc.api('POST', `/endpoints/${ep.id}/test`, { request_mapping: STUB_ENDPOINT.request_mapping, response_mapping: STUB_ENDPOINT.response_mapping, input_data: { input: 'What is your refund policy?' } });
  expect.soft(sc.fact('saved_test', { status: saved.status, output: clean(JSON.stringify(saved.body)).includes('30 days') })).toEqual({ status: 200, output: true });
  const wrong = await sc.api('POST', '/endpoints/test', { ...draft, url: `${STUB}/no-such-path` });
  sc.fact('wrong_url_test_status', wrong.status);
  expect.soft(clean(JSON.stringify(wrong.body)).includes('30 days'), 'a wrong URL returns no answer').toBe(false);

  await sc.check('The endpoint page sends a test request', async () => {
    const page = sc.page;
    await page.goto(`/endpoints/${ep.id}`);
    await page.getByRole('tab', { name: 'Test', exact: true }).click();
    const panel = page.getByRole('tabpanel', { name: 'Test' });
    await panel.getByRole('textbox').first().fill('What is your refund policy?');
    await panel.getByRole('button', { name: 'Check connection' }).click();
    await expect(page.getByText(/30 days/).first()).toBeVisible({ timeout: 60_000 });
  });
  await sc.api('DELETE', `/endpoints/${ep.id}`);
});

test('S3 auto-configure an endpoint from its URL', full, async ({ sc }) => {
  const r = await sc.must('POST', '/endpoints/auto-configure', {
    input_text: `POST ${STUB}/chat with JSON {"message": "<user text>", "conversation_id": "<optional>"}. It answers {"reply": "<text>", "conversation_id": "<id>"}.`,
    url: `${STUB}/chat`,
    method: 'POST',
    probe: true,
  });
  sc.fact('status', r.status);
  expect.soft(['success', 'partial'], 'auto-configure status').toContain(r.status);
  expect.soft(sc.fact('probe_success', r.probe_success)).toBe(true);
  expect.soft(sc.fact('output_mapping', r.response_mapping?.output)).toBe('$.reply');
  expect.soft(sc.fact('request_maps_input', /\{\{ ?input ?\}\}/.test(JSON.stringify(r.request_mapping ?? {})))).toBe(true);
  const ep = await sc.must('POST', '/endpoints/', { ...STUB_ENDPOINT, request_mapping: r.request_mapping, response_mapping: r.response_mapping, name: named('S3 auto-configured'), url: `${STUB}/chat`, project_id: seed.projects.P });
  const inv = await sc.api('POST', `/endpoints/${ep.id}/invoke`, { input: 'What is your refund policy?' });
  expect.soft(sc.fact('invoke_answers', clean(String(inv.body?.output ?? '')).includes('30 days'))).toBe(true);
  await sc.api('DELETE', `/endpoints/${ep.id}`);
});

test('S4 create, use, refresh and delete an API token', core, async ({ sc }) => {
  const name = named('S4 token');
  let token = '';
  await sc.step('Create a token on the tokens page', async () => {
    const page = sc.page;
    await page.goto('/tokens');
    await page.getByRole('button', { name: 'Create API token' }).click();
    await page.getByLabel('Token Name').fill(name);
    await page.getByRole('button', { name: 'Create', exact: true }).click();
    const dialog = page.getByRole('dialog').filter({ hasText: 'Your New API Token' });
    await expect(dialog).toBeVisible({ timeout: 30_000 });
    token = await dialog.locator('input').first().inputValue();
    await dialog.getByRole('button', { name: /close|done/i }).first().click().catch(() => page.keyboard.press('Escape'));
  });
  expect(sc.fact('token_shown', token.length > 20)).toBe(true);
  const me = await sc.api('GET', '/tokens/current', undefined, { token, project: null });
  expect.soft(sc.fact('token_works', me.status)).toBe(200);
  const row = rows((await sc.api('GET', `/tokens/?$filter=name eq '${name}'&limit=5`)).body)[0];
  expect(row, 'token listed').toBeTruthy();

  const refreshed = await sc.must('POST', `/tokens/${row.id}/refresh`, { expires_in_days: 30 });
  expect.soft(sc.fact('after_refresh', {
    old: (await sc.api('GET', '/tokens/current', undefined, { token, project: null })).status,
    new: (await sc.api('GET', '/tokens/current', undefined, { token: refreshed.access_token, project: null })).status,
  })).toEqual({ old: 401, new: 200 });

  await sc.must('DELETE', `/tokens/${row.id}`);
  expect.soft(sc.fact('after_delete', (await sc.api('GET', '/tokens/current', undefined, { token: refreshed.access_token, project: null })).status)).toBe(401);
});

test('S5 invite a member, who signs in from the mail, then change their role', core, async ({ sc, browser }) => {
  const email = h.address('invitee');
  await sc.step('Invite from the team page', async () => {
    const page = sc.page;
    await page.goto('/organizations/settings?tab=team');
    await page.getByRole('button', { name: 'Invite members' }).click();
    await page.getByLabel('Email Address').first().fill(email);
    await page.getByRole('button', { name: 'Send Invitations' }).click();
    await expect(page.getByText(email).first()).toBeVisible({ timeout: 30_000 });
  });
  const mail = await h.mailTo(email, /invited to join/i);
  sc.fact('invite_subject', clean(mail.subject));
  const { context, page } = await h.freshBrowser(sc, browser, 'invitee');
  try {
    await sc.step('The invitee opens the link in the mail', async () => {
      await h.follow(page, h.linkIn(mail, '/auth/magic-link'));
      expect.soft(sc.fact('invitee_signed_in', (await h.waitSignedIn(page)) === email)).toBe(true);
    });
    const roleOf = async () => rows((await sc.api('GET', '/rbac/organization-members?limit=100', undefined, { project: null })).body).find((m: any) => m.user?.email === email)?.role?.name ?? null;
    expect.soft(sc.fact('role_after_invite', await roleOf())).toBe('Member');

    await sc.step('Make the invitee a viewer on the team page', async () => {
      const admin = sc.page;
      await admin.goto('/organizations/settings?tab=team');
      const row = admin.getByRole('row').filter({ hasText: email });
      await row.getByRole('combobox', { name: 'Role' }).click();
      await admin.getByRole('option', { name: 'Viewer', exact: true }).click();
      await admin.waitForTimeout(2000);
    });
    expect.soft(sc.fact('role_after_change', await roleOf())).toBe('Viewer');
    const write = await h.apiAs(page, 'POST', '/projects/', { name: named('S5 viewer project') }, null);
    expect.soft(sc.fact('viewer_creates_project', write.status)).toBe(403);
  } finally {
    await context.close();
  }
});

test('S6 create a project, switch to it, and its data stays its own', core, async ({ sc }) => {
  const name = named('S6 project');
  const page = sc.page;
  await sc.step('Create the project in the wizard', async () => {
    await page.goto('/projects/create-new');
    await page.getByLabel('Project Name').fill(name);
    await page.getByLabel('Description').fill('Release scenario S6');
    await page.getByRole('button', { name: 'Continue' }).click();
    // The button moves when the owner's details arrive, and a click just then is lost.
    await expect(page.getByRole('button', { name: 'Create Project' })).toBeVisible();
    await expect(page.getByText('Loading owner details...')).toHaveCount(0);
    await page.getByRole('button', { name: 'Create Project' }).click();
    await page.waitForURL(u => !u.pathname.startsWith('/projects/create-new'), { timeout: 60_000 });
  });
  const project = rows((await sc.api('GET', `/projects/?$filter=name eq '${name}'&limit=5`, undefined, { project: null })).body)[0];
  expect(sc.fact('project_created', !!project)).toBe(true);
  await sc.check('Switch to it in the sidebar', async () => {
    await page.goto('/architect');
    await h.switchProjectInSidebar(page, name);
  });
  const set = await h.createSet(sc, named('S6 set'), [h.question(named('S6 only here: where is my parcel?'))], project.id);
  const listedIn = async (p: string) => rows((await sc.api('GET', `/test_sets/?$filter=name eq '${named('S6 set')}'&limit=5`, undefined, { project: p })).body).some((s: any) => s.id === set);
  expect.soft(sc.fact('set_listed', { in_new_project: await listedIn(project.id), in_main_project: await listedIn(seed.projects.P) })).toEqual({ in_new_project: true, in_main_project: false });
  await sc.check('Switch back', () => h.switchProjectInSidebar(page, 'Scenario Main'));
  await sc.api('DELETE', `/test_sets/${set}`, undefined, { project: project.id });
  await sc.api('DELETE', `/projects/${project.id}`, undefined, { project: null });
});

test('S7 change the organization settings and see them kept', core, async ({ sc }) => {
  const before = await sc.must('GET', '/organizations/settings', undefined, { project: null });
  const product = named('S7 Product');
  try {
    await sc.step('Rename the product on the Branding tab', async () => {
      const page = sc.page;
      await page.goto('/organizations/settings?tab=branding');
      // Each field saves when it loses focus.
      const saved = page.waitForResponse(r => r.url().includes('/organizations/settings') && r.request().method() === 'PATCH');
      await page.getByLabel('Product Name').fill(product);
      await page.getByLabel('Product Name').press('Tab');
      expect((await saved).status()).toBe(200);
    });
    const after = await sc.must('GET', '/organizations/settings', undefined, { project: null });
    expect.soft(sc.fact('product_name_saved', after.branding?.product_name === product)).toBe(true);
    const patched = await sc.api('PATCH', '/organizations/settings', { display: { currency: 'EUR' } }, { project: null });
    expect.soft(sc.fact('patch_status', patched.status)).toBe(200);
    const merged = await sc.must('GET', '/organizations/settings', undefined, { project: null });
    expect.soft(sc.fact('patch_keeps_other_fields', { currency: merged.display?.currency, product_name_kept: merged.branding?.product_name === product })).toEqual({ currency: 'EUR', product_name_kept: true });
    const refused = await sc.api('PATCH', '/organizations/settings', { branding: { primary_color: 'blue' } }, { project: null });
    expect.soft(sc.fact('bad_colour_status', refused.status)).toBe(422);
  } finally {
    await sc.api('PATCH', '/organizations/settings', { branding: { product_name: before.branding?.product_name ?? null }, display: { currency: before.display?.currency ?? null } }, { project: null });
  }
});

test('S8 a new user signs in and sets up an organization in onboarding', core, async ({ sc, browser }) => {
  const email = h.address('onboard');
  // Org names take letters, numbers, spaces and basic punctuation, so no [sc:...] tag.
  const orgName = `S8 Onboarded Org ${STAMP}`;
  const { context, page } = await h.freshBrowser(sc, browser, 'onboard');
  // Exact: "Next" alone also matches the dev server's "Open Next.js Dev Tools".
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  try {
    await sc.step('Sign in with a link from the mail', async () => {
      await sc.must('POST', '/auth/magic-link', { email }, h.ANON);
      await h.follow(page, h.linkIn(await h.mailTo(email, /^Welcome to /), '/auth/magic-link'));
      await page.waitForURL('**/onboarding', { timeout: 60_000 });
    });
    await sc.step('Fill in the organization step', async () => {
      await page.getByLabel('First Name').fill('Scenario');
      await page.getByLabel('Last Name').fill('Onboarder');
      await page.getByLabel('Organization Name').fill(orgName);
      await page.getByLabel('Project Name').fill('First project');
      await page.getByRole('combobox', { name: "What's your role?" }).click();
      await page.getByRole('option').first().click();
      const terms = page.getByRole('checkbox');
      if (await terms.count()) await terms.first().check();
      await button('Next').click();
    });
    await sc.step('Skip inviting, review, finish', async () => {
      await button('Skip').click();
      await expect(page.getByText('Review your details').first()).toBeVisible();
      await button('Finish up').click();
      await page.waitForURL(u => !u.pathname.startsWith('/onboarding'), { timeout: 180_000 });
    });
    sc.fact('landing_path', new URL(page.url()).pathname);
    const orgs = rows((await h.apiAs(page, 'GET', '/organizations/', undefined, null)).body).map((o: any) => clean(o.name));
    expect.soft(sc.fact('orgs', orgs.map((o: string) => o.replace(STAMP, '<stamp>')))).toEqual(['S8 Onboarded Org <stamp>']);
    const projects = rows((await h.apiAs(page, 'GET', '/projects/?limit=50', undefined, null)).body).map((p: any) => clean(p.name));
    expect.soft(sc.fact('has_first_project', projects.includes('First project'))).toBe(true);
  } finally {
    await context.close();
  }
});
