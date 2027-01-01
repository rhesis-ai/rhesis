/* Users and admin: U1-U8. */
import path from 'path';
import type { Page } from '@playwright/test';
import { test, core, expect, seed, named, clean, rows, psql, FRONTEND, sleep } from '../fixture';
import * as h from '../helpers';


test('U1 a viewer cannot edit tests or schedules, a member can', core, async ({ sc, browser }) => {
  const target = await sc.must('POST', '/tests/', { ...h.question(named('U1 role check: where is my parcel?')), project_id: seed.projects.P });
  const sched = await h.createSchedule(sc, named('U1 schedule'));
  const allowed = { viewer: false, editor: true };
  for (const [label, email, role] of [['viewer', 'sc-viewer@local.dev', 'Viewer'], ['editor', 'sc-editor@local.dev', 'Member']] as const) {
    const userId = await sc.step(`Give ${email} the ${role} role`, () => h.ensureMember(sc, email, role));
    const { context, page } = await sc.step(`Sign in as the ${label}`, () => h.signInAs(sc, browser, userId, email, label));
    try {
      const acts: Record<string, number> = {};
      const call = async (k: string, m: string, p: string, b?: any) => {
        const r = await h.apiAs(page, m, p, b);
        acts[k] = r.status;
        return r;
      };
      await call('read_test', 'GET', `/tests/${target.id}`);
      await call('edit_test', 'PUT', `/tests/${target.id}`, { test_metadata: { edited_by: label } });
      const created = await call('create_test', 'POST', '/tests/', { ...h.question(named(`U1 created by ${label}`)), project_id: seed.projects.P });
      if (created.status < 300 && created.body?.id) await sc.api('DELETE', `/tests/${created.body.id}`);
      await call('read_schedule', 'GET', `/test_run_schedules/${sched.id}`);
      await call('edit_schedule', 'PATCH', `/test_run_schedules/${sched.id}`, { name: named(`U1 schedule renamed by ${label}`) });
      await call('pause_schedule', 'POST', `/test_run_schedules/${sched.id}/pause`);
      await call('resume_schedule', 'POST', `/test_run_schedules/${sched.id}/resume`);
      const ns = await call('create_schedule', 'POST', '/test_run_schedules/', {
        test_set_id: seed.UT1.set, endpoint_id: seed.endpoints.E1, schedule: { name: named(`U1 by ${label}`), cron: '0 5 * * *', timezone: 'UTC' },
      });
      const nsId = Array.isArray(ns.body) ? ns.body[0]?.id : ns.body?.id;
      if (nsId) await sc.api('DELETE', `/test_run_schedules/${nsId}`);
      sc.fact(`${label}.api`, acts);
      const can = allowed[label];
      for (const [k, status] of Object.entries(acts)) {
        const want = k.startsWith('read') || can ? 200 : 403;
        expect.soft(status, `${label} ${k}`).toBe(want);
      }
      await sc.check(`${label}: test page affordances`, async () => {
        const buttons = sc.fact(`${label}.test_page_buttons`, await h.testPageAffordances(page, target.id));
        // A viewer reads the page without a button that changes the test.
        if (can) expect.soft(buttons, 'an editor can edit').toContainEqual(expect.stringMatching(/^edit/i));
        else expect.soft(buttons, 'a viewer cannot').toEqual([]);
        await page.screenshot({ path: path.join(sc.dir, `${label}-test-page.png`) });
      });
    } finally {
      await context.close();
    }
  }
  await sc.api('DELETE', `/test_run_schedules/${sched.id}`);
  await sc.api('DELETE', `/tests/${target.id}`);
});

test('U2 the audit log shows test, set, schedule and run changes', core, async ({ sc }) => {
  const t = await sc.must('POST', '/tests/', { ...h.question(named('U2 audited test')), project_id: seed.projects.P });
  await sc.must('PUT', `/tests/${t.id}`, { test_metadata: { audited: true } });
  const set = await h.createSet(sc, named('U2 audited set'), [h.question(named('U2 set test: what is your refund policy?'))]);
  await sc.must('PUT', `/test_sets/${set}`, { description: 'U2 changed' });
  const sch = await h.createSchedule(sc, named('U2 audited schedule'));
  await sc.must('POST', `/test_run_schedules/${sch.id}/pause`);
  const run = await h.runSetByApi(sc, set, seed.endpoints.E1);
  await sc.waitForRun(run);
  await sc.must('PUT', `/test_runs/${run}`, { name: named('U2 audited run') });
  await sc.must('DELETE', `/test_run_schedules/${sch.id}`);
  await sleep(3000);
  expect.soft(sc.fact('audit.test', await h.auditFor(sc, t.id))).toEqual(['test.created:success', 'test.updated:success']);
  expect.soft(sc.fact('audit.set', await h.auditFor(sc, set))).toEqual(['test_set.created:success', 'test_set.updated:success']);
  // A schedule is kept on its test configuration, and is logged as one.
  expect.soft(sc.fact('audit.schedule', await h.auditFor(sc, sch.id))).toEqual(['test_configuration.created:success', 'test_configuration.updated:success']);
  expect.soft(sc.fact('audit.run', await h.auditFor(sc, run))).toEqual(['test_run.created:success', 'test_run.updated:success']);
  await sc.check('audit log page', async () => {
    await sc.page.goto('/organizations/settings?tab=audit-log');
    const table = sc.page.getByRole('grid').or(sc.page.getByRole('table')).first();
    await expect(table).toBeVisible({ timeout: 30_000 });
    expect.soft(sc.fact('page.headers', (await table.getByRole('columnheader').allInnerTexts()).map(clean).filter(Boolean)))
      .toEqual(expect.arrayContaining(['Actor', 'Action', 'Resource']));
    expect.soft(await table.getByRole('row').count(), 'rows shown').toBeGreaterThan(1);
  });
});

test('U4 sign in, switch project, land on the Architect', core, async ({ sc, browser }) => {
  const context = await browser.newContext({
    baseURL: FRONTEND,
    viewport: { width: 1440, height: 900 },
    recordVideo: { dir: path.join(sc.dir, 'video-signin'), size: { width: 1440, height: 900 } },
  });
  const page = await context.newPage();
  try {
    await page.goto('/');
    await page.waitForURL('**/architect', { timeout: 90_000 });
    expect.soft(sc.fact('landing_path', new URL(page.url()).pathname)).toBe('/architect');
    await h.switchProjectInSidebar(page, 'Scenario Second');
    expect.soft(sc.fact('after_switch', new URL(page.url()).pathname)).toBe('/architect');
    await page.screenshot({ path: path.join(sc.dir, 'after-switch.png') });
    await h.switchProjectInSidebar(page, 'Scenario Main');
  } finally {
    await context.close();
  }
});

test('U5 a connector app registers on this SDK, and the PyPI release registers or is told to upgrade', core, async ({ sc }) => {
  // This checkout's SDK: ./rh scenarios runs servers/connector_app.py as "scenario_echo".
  const eps = rows((await sc.api('GET', `/endpoints/?$filter=name eq 'scenario_echo'&limit=5`)).body);
  expect(sc.fact('this_sdk.registered', eps.length)).toBe(1);
  expect.soft(sc.fact('this_sdk.endpoint', { connection_type: eps[0].connection_type })).toEqual({ connection_type: 'SDK' });
  const inv = await sc.api('POST', `/endpoints/${eps[0].id}/invoke`, { input: 'hello' });
  expect.soft(sc.fact('this_sdk.invoke', { status: inv.status, output: clean(String(inv.body?.output ?? '')) })).toEqual({ status: 200, output: 'echo: hello' });
  await sc.check('endpoint page', async () => {
    await sc.page.goto(`/endpoints/${eps[0].id}`);
    await expect(sc.page.getByText('scenario_echo').first()).toBeVisible({ timeout: 30_000 });
    await sc.checkpoint('endpoint page');
  });

  // The release on PyPI: users upgrading the platform keep it until they upgrade their app.
  const name = named('sc_pypi_echo').replace(/\W+/g, '_');
  const { child, output } = await sc.step('Start the connector app on the PyPI release', () =>
    h.runReleasedConnector(name, { RHESIS_API_KEY: seed.tokens.K1.token, RHESIS_PROJECT_ID: seed.projects.P, RHESIS_ENVIRONMENT: 'development' }));
  try {
    const out = output();
    sc.fact('pypi.output', out.split('\n').filter(l => /^sdk |start error|connector started|rhesis-sdk/.test(l)).map(clean).slice(0, 5));
    const registered = rows((await sc.api('GET', `/endpoints/?$filter=name eq '${name}'&limit=5`)).body);
    const refused = /Install rhesis-sdk [\d.]+ or later/.test(out);
    sc.fact('pypi.registered', registered.length === 1);
    sc.fact('pypi.refused_with_upgrade_hint', refused);
    expect.soft(registered.length === 1 || refused, 'the PyPI SDK either registers or names the version to install').toBe(true);
    for (const e of registered) await sc.api('DELETE', `/endpoints/${e.id}`);
  } finally {
    child.kill();
  }
});

/** Rows per org-scoped table for the orgs `where` picks (SQL on organization_id), leaving out
 *  tables with none. */
function orgRows(where: string): Record<string, number> {
  const tables = psql(`SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'organization_id' AND NOT a.attisdropped
    WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') AND NOT c.relispartition ORDER BY 1`).split('\n').filter(Boolean);
  const sql = [...tables.map(t => `SELECT '${t}', count(*) FROM "${t}" WHERE organization_id ${where}`), `SELECT 'organization', count(*) FROM organization WHERE id ${where}`].join(' UNION ALL ');
  return Object.fromEntries(psql(sql).split('\n').map(l => l.split('|')).filter(([, n]) => Number(n) > 0).map(([t, n]) => [t, Number(n)]));
}

test('U3 deleting an org removes its rows and keeps every other org\'s', core, async ({ sc }) => {
  const acc = await h.accountWithOrg(sc, 'doomed');
  const { endpoint, set } = await h.stubSetup(sc, acc, 2);
  const run = await sc.must('POST', `/test_sets/${set}/execute/${endpoint}`, { execution_options: { execution_mode: 'Parallel' } }, h.as(acc));
  expect.soft(sc.fact('run', await sc.waitForRun(run.test_run_id, undefined, h.as(acc)))).toBe('Completed');
  await sc.must('POST', '/test_run_schedules/', { test_set_id: set, endpoint_id: endpoint, schedule: { name: 'Nightly', cron: '0 3 * * *', timezone: 'UTC' } }, h.as(acc));
  const doomed = orgRows(`= '${acc.orgId}'`);
  for (const t of ['organization', 'project', 'endpoint', 'test', 'test_set', 'test_run', 'test_result']) {
    expect.soft(doomed[t] ?? 0, `the org has ${t} rows before`).toBeGreaterThan(0);
  }
  // The run's configuration and the schedule's.
  expect.soft(doomed.test_configuration ?? 0, 'the org has a schedule before').toBe(2);
  const othersBefore = orgRows(`<> '${acc.orgId}'`);
  await sc.step('Delete the org with the operator procedure', async () => {
    psql(`CALL delete_user_and_organization_data('${acc.email}')`);
  });

  expect.soft(sc.fact('rows_left_in_deleted_org', orgRows(`= '${acc.orgId}'`))).toEqual({});
  expect.soft(sc.fact('user_left', psql(`SELECT count(*) FROM "user" WHERE email = '${acc.email}'`))).toBe('0');
  const othersAfter = orgRows(`<> '${acc.orgId}'`);
  const lost = Object.entries(othersBefore).filter(([t, n]) => (othersAfter[t] ?? 0) < n).map(([t]) => t);
  expect.soft(sc.fact('other_orgs_tables_that_lost_rows', lost)).toEqual([]);
  expect.soft((await sc.api('GET', `/test_sets/${seed.UT1.set}`)).status, 'a main-org set still opens').toBe(200);
});

test('U6 leave an organization, remove a member, and the owner leaves last', core, async ({ sc, browser }) => {
  const owner = await h.accountWithOrg(sc, 'owner', { edition: 'enterprise' });
  const orgName = (await sc.must('GET', `/organizations/${owner.orgId}`, undefined, h.as(owner))).name;
  const join = async (label: string) => {
    const email = h.address(label);
    return { email, id: (await sc.must('POST', '/users/', { email, name: `Scenario ${label}`, send_invite: false }, h.as(owner))).id as string };
  };
  const leaver = await join('leaver');
  const removed = await join('removed');
  const orgOf = (id: string) => psql(`SELECT coalesce(organization_id::text, 'none') FROM "user" WHERE id = '${id}'`);
  const leave = async (page: Page) => {
    await page.goto('/organizations/settings?tab=danger');
    await page.getByRole('button', { name: 'Leave Organization' }).click();
    const dialog = page.getByRole('alertdialog');
    await dialog.getByRole('textbox').fill(orgName);
    await dialog.getByRole('button', { name: 'Leave Organization' }).click();
  };
  const { context, page } = await h.signInAs(sc, browser, owner.userId, owner.email, 'owner', owner.projectId);
  try {
    await sc.step('The owner cannot leave while others are in it', async () => {
      await leave(page);
      await expect(page.getByText(/You own this organization/).first()).toBeVisible({ timeout: 30_000 });
    });
    expect.soft(sc.fact('owner_still_in', orgOf(owner.userId) === owner.orgId)).toBe(true);

    await sc.step('The owner removes a member on the team page', async () => {
      await page.goto('/organizations/settings?tab=team');
      const row = page.getByRole('row').filter({ hasText: removed.email });
      await row.hover();
      await row.getByRole('button', { name: 'Remove from organization' }).click();
      const done = page.waitForResponse(r => r.url().includes(`/users/${removed.id}`) && r.request().method() === 'DELETE');
      await page.getByRole('alertdialog').getByRole('button', { name: 'Remove from Organization' }).click();
      expect((await done).status()).toBe(200);
      await expect(row).toHaveCount(0, { timeout: 30_000 });
    });
    expect.soft(sc.fact('removed_member_org', orgOf(removed.id))).toBe('none');

    const member = await h.signInAs(sc, browser, leaver.id, leaver.email, 'leaver', owner.projectId);
    try {
      await sc.step('A member in no project leaves', async () => {
        await member.page.goto('/architect');
        await expect(member.page.getByText('No project access')).toBeVisible({ timeout: 60_000 });
        await sc.checkpoint('no-project');
        await member.page.goto('/organizations/settings?tab=danger');
        await h.skipSurvey(member.page);
        await leave(member.page);
        await member.page.waitForURL(u => !u.pathname.startsWith('/organizations'), { timeout: 60_000 });
      });
    } finally {
      await member.context.close();
    }
    expect.soft(sc.fact('leaver_org', orgOf(leaver.id))).toBe('none');

    await sc.step('Alone, the owner can leave', async () => {
      await leave(page);
      await page.waitForURL(u => !u.pathname.startsWith('/organizations'), { timeout: 60_000 });
    });
    expect.soft(sc.fact('owner_org', orgOf(owner.userId))).toBe('none');
  } finally {
    await context.close();
  }
});

test('U7 a custom role allows what it grants, until it changes', core, async ({ sc, browser }) => {
  const admin = sc.page;
  const role = named('U7 Test author');
  const openRoles = () => admin.goto('/organizations/settings?tab=roles');
  const setLevel = async (area: string, level: string) => {
    const box = admin.getByRole('dialog').getByText(area, { exact: true }).locator('xpath=ancestor::*[.//button[text()="Manage"]][1]');
    await box.getByRole('button', { name: level, exact: true }).click();
  };
  await sc.step('Create the role: edit tests, nothing else', async () => {
    await openRoles();
    await admin.getByRole('button', { name: /new role/i }).click();
    await admin.getByRole('dialog').getByLabel('Role name').fill(role);
    await setLevel('Test Resources', 'Edit');
    await admin.getByRole('dialog').getByRole('button', { name: 'Create role' }).click();
    await expect(admin.getByText(role)).toBeVisible({ timeout: 30_000 });
  });
  const email = h.address('author');
  const member = await sc.must('POST', '/users/', { email, name: email, send_invite: false }, { project: null });
  await sc.must('POST', `/projects/${seed.projects.P}/members`, { user_id: member.id });
  await sc.step('Give it to a member on the team page', async () => {
    await admin.goto('/organizations/settings?tab=team');
    await admin.getByPlaceholder('Search team members…').fill(email);
    const saved = admin.waitForResponse(r => r.url().includes(`/organization-members/${member.id}/role`) && r.request().method() === 'PUT');
    await admin.getByRole('row').filter({ hasText: email }).getByRole('combobox', { name: 'Role' }).click();
    await admin.getByRole('option', { name: role, exact: true }).click();
    expect((await saved).status()).toBe(200);
  });
  const { context, page } = await h.signInAs(sc, browser, member.id, email, 'author');
  try {
    const createTest = async () => (await h.apiAs(page, 'POST', '/tests/', { ...h.question(named('U7 written by the author')), project_id: seed.projects.P })).status;
    expect.soft(sc.fact('edit_tests', {
      test: await createTest(),
      audit_log: (await h.apiAs(page, 'GET', '/audit-events/?limit=1', undefined, null)).status,
      invite: (await h.apiAs(page, 'POST', '/users/', { email: h.address('uninvited'), send_invite: false }, null)).status,
    })).toEqual({ test: 200, audit_log: 403, invite: 403 });
    await sc.step('Lower the role to viewing tests', async () => {
      await openRoles();
      // The cell covers its own button (MUI tooltip clone), so dispatch the click.
      await admin.getByRole('row').filter({ hasText: role }).getByRole('button', { name: 'Edit role' }).dispatchEvent('click');
      await setLevel('Test Resources', 'View');
      await admin.getByRole('dialog').getByRole('button', { name: 'Save changes' }).click();
      await expect(admin.getByRole('dialog')).toBeHidden({ timeout: 30_000 });
    });
    // Roles are cached for a short while.
    await expect.poll(createTest, { timeout: 90_000, intervals: [3000] }).toBe(403);
    expect.soft(sc.fact('reads_tests', (await h.apiAs(page, 'GET', '/tests/?limit=1')).status)).toBe(200);
  } finally {
    await context.close();
  }
});

test('U8 delete a test set and restore it with its tests and run', core, async ({ sc }) => {
  const page = sc.page;
  const set = await h.createSet(sc, named('U8 set'), [h.question(named('U8 answer in JSON: status of ORD-123456?')), h.question(named('U8 what is your refund policy?'))]);
  const run = await h.freshRuleRun(sc, set);
  const before = (await h.runFacts(sc, run)).counts;
  await sc.step('Delete the set on its page', async () => {
    await page.goto(`/test-sets/${set}`);
    await page.getByRole('button', { name: 'Delete test set' }).click();
    await page.getByRole('alertdialog').getByRole('button', { name: 'Delete', exact: true }).click();
    await page.waitForURL(u => u.pathname === '/test-sets', { timeout: 60_000 });
  });
  expect.soft(sc.fact('deleted_status', (await sc.api('GET', `/test_sets/${set}`)).status)).toBe(410);
  await sc.step('Open it again and restore it', async () => {
    await page.goto(`/test-sets/${set}`);
    await page.getByRole('button', { name: 'Restore' }).click();
    await expect(page.getByRole('button', { name: 'Execute test set', exact: true })).toBeVisible({ timeout: 60_000 });
  });
  expect.soft(sc.fact('tests_after', (await h.testsInSet(sc, set)).length)).toBe(2);
  expect.soft(sc.fact('run_after', (await h.runFacts(sc, run)).counts)).toEqual(before);
});
