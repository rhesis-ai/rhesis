/* Work items: W1-W8. */
import { test, core, full, expect, seed, named, clean, rows } from '../fixture';
import * as h from '../helpers';
import { choose } from '../helpers/ui';

const POLICY_DOC = 'Scenario returns guide. Parcels can be returned within 45 days. Gift cards are never refunded.';
// A 1x1 PNG.
const PNG = Buffer.from('89504e470d0a1a0a0000000d4948445200000001000000010806000000' + '1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2a62f9e0000000049454e44ae426082', 'hex');

async function findSource(sc: any, title: string) {
  return rows((await sc.api('GET', `/sources/?$filter=title eq '${title}'&limit=5`)).body)[0];
}

test('W1 upload a knowledge source and read its text back', core, async ({ sc }) => {
  const title = named('W1 returns guide');
  await sc.step('Upload a file on the knowledge page', async () => {
    const page = sc.page;
    await page.goto('/knowledge');
    await page.getByRole('button', { name: 'Upload Source' }).first().click();
    await page.locator('input[type="file"]').setInputFiles({ name: 'returns-guide.md', mimeType: 'text/markdown', buffer: Buffer.from(POLICY_DOC) });
    await page.getByLabel('Title').fill(title);
    await page.getByRole('button', { name: 'Upload Source' }).last().click();
    await expect(page.getByText(title).first()).toBeVisible({ timeout: 60_000 });
  });
  const source = await findSource(sc, title);
  expect(sc.fact('source_listed', !!source)).toBe(true);
  const content = await sc.must('GET', `/sources/${source.id}/content`);
  expect.soft(sc.fact('text_extracted', clean(content.content).includes('within 45 days'))).toBe(true);
  await sc.check('The source page shows the text', async () => {
    await sc.page.goto(`/knowledge/${source.id}`);
    await expect(sc.page.getByText(/within 45 days/).first()).toBeVisible({ timeout: 30_000 });
  });
});

test('W2 generate tests from an uploaded source', full, async ({ sc }) => {
  const title = named('W2 returns guide');
  const r = await h.rawFetch(sc, '/sources/upload', { method: 'POST', body: h.form('file', POLICY_DOC, 'returns-guide.md', 'text/markdown', { title }) });
  expect(r.status, 'upload').toBe(200);
  const source = await r.json();
  const name = named('W2 from the returns guide');
  const job = await sc.must('POST', '/test_sets/generate', {
    name,
    config: { requirements: ['Reliability'], generation_prompt: 'Questions a customer asks about returning a parcel.' },
    num_tests: 3,
    sources: [{ id: source.id }],
    test_type: 'Single-Turn',
    project_id: sc.project,
  });
  const status = await sc.waitForJob(job.task_id ?? job.job_id ?? job.id);
  sc.fact('job', status);
  const set = await h.findSet(sc, name);
  const tests = set ? await h.testsInSet(sc, set.id) : [];
  expect.soft(sc.fact('tests', tests.length)).toBeGreaterThanOrEqual(1);
  expect.soft(tests.length, 'at most the asked number').toBeLessThanOrEqual(3);
  expect.soft(sc.fact('all_questions', tests.every((t: any) => h.promptOf(t) && !t.test_configuration?.goal))).toBe(true);
});

test('W3 attach a file to a test, download it, delete it', core, async ({ sc }) => {
  const t = await sc.must('POST', '/tests/', { ...h.question(named('W3 is this receipt enough?')), project_id: seed.projects.P });
  const page = sc.page;
  await sc.step('Attach a picture on the test page', async () => {
    await page.goto(`/tests/${t.id}`);
    await expect(page.getByText('Attachments').first()).toBeVisible({ timeout: 30_000 });
    await page.locator('input[type="file"]').first().setInputFiles({ name: 'receipt.png', mimeType: 'image/png', buffer: PNG });
    await expect(page.getByText('receipt.png').first()).toBeVisible({ timeout: 30_000 });
  });
  const files = rows((await sc.api('GET', `/tests/${t.id}/files`)).body);
  expect.soft(sc.fact('files', files.map((f: any) => f.filename))).toEqual(['receipt.png']);
  if (files[0]) {
    const content = await h.rawFetch(sc, `/files/${files[0].id}/content`);
    expect.soft(sc.fact('download_matches', Buffer.from(await content.arrayBuffer()).equals(PNG))).toBe(true);
  }
  const text = await h.rawFetch(sc, `/files/?entity_id=${t.id}&entity_type=Test`, { method: 'POST', body: h.form('files', 'plain text', 'notes.txt', 'text/plain') });
  sc.fact('text_file_status', text.status);
  expect.soft(text.status, 'a text file is refused').toBeGreaterThanOrEqual(400);
  await sc.check('Delete it on the test page', async () => {
    await page.reload();
    await page.getByRole('button', { name: 'Delete file' }).first().click();
    const confirm = page.getByRole('dialog').getByRole('button', { name: /delete/i });
    if (await confirm.isVisible({ timeout: 3000 }).catch(() => false)) await confirm.click();
    await expect(page.getByText('receipt.png')).toHaveCount(0, { timeout: 30_000 });
  });
  expect.soft(sc.fact('files_after_delete', rows((await sc.api('GET', `/tests/${t.id}/files`)).body).length)).toBe(0);
  await sc.api('DELETE', `/tests/${t.id}`);
});

test('W4 create a task, assign it, comment and complete it', core, async ({ sc }) => {
  const assignee = h.address('assignee');
  const assigneeId = await h.ensureMember(sc, assignee, 'Member');
  const title = named('W4 check the refund answers');
  await sc.step('Create the task on the tasks page', async () => {
    const page = sc.page;
    await page.goto('/tasks');
    await page.getByRole('button', { name: 'New Task' }).click();
    await page.getByLabel('Task Title').fill(title);
    await page.getByRole('combobox', { name: 'Assignee' }).click();
    await page.getByRole('option', { name: new RegExp(assignee.replace(/[.+]/g, '\\$&')) }).first().click();
    await page.getByRole('button', { name: 'Create Task' }).click();
    await expect(page.getByText(title).first()).toBeVisible({ timeout: 30_000 });
  });
  const task = rows((await sc.api('GET', `/tasks/?$filter=title eq '${title}'&limit=5`)).body)[0];
  expect(sc.fact('task_created', !!task)).toBe(true);
  expect.soft(sc.fact('assigned', task.assignee?.id === assigneeId)).toBe(true);
  const mail = await h.mailTo(assignee, /^New Task Assignment/);
  expect.soft(sc.fact('assignment_mail', clean(mail.subject))).toBe(clean(`New Task Assignment: ${title}`));

  await sc.must('POST', '/comments/', { content: 'W4 the refund answer cites the old policy.', entity_id: task.id, entity_type: 'Task' });
  const comments = rows((await sc.api('GET', `/comments/entity/Task/${task.id}`)).body);
  expect.soft(sc.fact('comments', comments.map((c: any) => clean(c.content)))).toEqual(['W4 the refund answer cites the old policy.']);
  const statuses = rows((await sc.api('GET', `/statuses/?$filter=entity_type/type_value eq 'Task'&limit=50`)).body);
  const done = statuses.find((s: any) => s.name === 'Completed');
  expect(done, 'a Completed status for tasks').toBeTruthy();
  await sc.must('PATCH', `/tasks/${task.id}`, { status_id: done.id });
  const after = await sc.must('GET', `/tasks/${task.id}`);
  expect.soft(sc.fact('after', { status: after.status?.name, comment_count: after.comment_count })).toEqual({ status: 'Completed', comment_count: 1 });
  await sc.check('The task page shows the comment and status', async () => {
    await sc.page.goto(`/tasks/${task.id}`);
    await expect(sc.page.getByText('Completed').first()).toBeVisible({ timeout: 30_000 });
    await sc.page.getByRole('tab', { name: 'Comments' }).click();
    await expect(sc.page.getByText('W4 the refund answer cites the old policy.').first()).toBeVisible({ timeout: 30_000 });
  });
  await sc.api('DELETE', `/tasks/${task.id}`);
});

test('W5 open annotations are listed until resolved', core, async ({ sc }) => {
  const result = (await h.allResults(sc, seed.UT8.single_run))[2];
  const statuses = rows((await sc.api('GET', `/statuses/?$filter=entity_type/type_value eq 'TestResult'&limit=50`)).body);
  const fail = statuses.find((s: any) => s.name === 'Fail' || s.name === 'Failed');
  const note = named('W5 answer misses the order number');
  const ann = await sc.must('POST', '/annotations/', { project_id: seed.projects.P, entity_type: 'TestResult', entity_id: result.id, status_id: fail.id, comments: note, resolved: false });
  const open = async () => rows((await sc.api('GET', '/annotations/?resolved=false&limit=100')).body).some((a: any) => a.id === ann.id);
  expect.soft(sc.fact('listed_as_open', await open())).toBe(true);
  await sc.check('The annotations page lists it as open', async () => {
    await sc.page.goto('/annotations');
    const row = sc.page.getByRole('row').filter({ hasText: note });
    await expect(row).toBeVisible({ timeout: 30_000 });
    await expect(row.getByText('Open')).toBeVisible();
  });
  await sc.must('PUT', `/annotations/${ann.id}`, { resolved: true });
  expect.soft(sc.fact('listed_as_open_after_resolve', await open())).toBe(false);
  const facets = await sc.must('GET', '/annotations/facets');
  expect.soft(sc.fact('facets_have_annotators', (facets.annotators ?? []).length > 0)).toBe(true);
  await sc.api('DELETE', `/annotations/${ann.id}`);
});

test('W6 create a report, publish it, export a PDF, copy it', core, async ({ sc }) => {
  const title = named('W6 release report');
  await sc.step('Create a draft in the drawer', async () => {
    const page = sc.page;
    await page.goto('/reports');
    await page.getByRole('button', { name: /New Report|Create report/ }).first().click();
    await page.getByLabel('Title').fill(title);
    await choose(page, 'Endpoint', 'Support REST (full mapping)');
    // Exact: "Next" alone also matches the dev server's "Open Next.js Dev Tools".
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    // "Select all" does nothing until the rows are there.
    await expect(page.getByRole('checkbox').nth(1)).toBeVisible({ timeout: 30_000 });
    await page.getByRole('checkbox').first().check();
    await page.getByRole('button', { name: 'Next', exact: true }).click();
    await page.getByRole('button', { name: 'Create draft' }).click();
    await expect(page.getByText(title).first()).toBeVisible({ timeout: 30_000 });
  });
  const report = rows((await sc.api('GET', `/reports/?$filter=title eq '${title}'&limit=5`)).body)[0];
  expect(sc.fact('draft', report?.status)).toBe('draft');
  expect.soft(sc.fact('runs_picked', ((await sc.must('GET', `/reports/${report.id}`)).test_run_ids ?? []).length)).toBeGreaterThanOrEqual(1);
  await sc.step('Publish it', async () => {
    const page = sc.page;
    await page.goto(`/reports/${report.id}`);
    await page.getByRole('button', { name: 'Publish' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Publish' }).click();
    await page.waitForTimeout(2000);
  });
  const published = await sc.must('GET', `/reports/${report.id}`);
  expect.soft(sc.fact('published', { status: published.status, stamped: !!published.published_at })).toEqual({ status: 'published', stamped: true });
  const pdf = await h.rawFetch(sc, `/reports/${report.id}/pdf`);
  expect.soft(sc.fact('pdf', { status: pdf.status, pdf: Buffer.from(await pdf.arrayBuffer()).subarray(0, 4).toString() })).toEqual({ status: 200, pdf: '%PDF' });
  const copy = await sc.must('POST', `/reports/${report.id}/copy`, {});
  expect.soft(sc.fact('copy_is_draft', copy.status)).toBe('draft');
  await sc.api('DELETE', `/reports/${copy.id}`);
});

test('W7 create an experiment and version its parameters', core, async ({ sc }) => {
  // The experiments page works in the active project, which is P; its schema is put back after.
  const schemaPath = `/projects/${seed.projects.P}/parameters/schema`;
  const schemaBefore = await sc.must('GET', schemaPath);
  await sc.must('PUT', schemaPath, { fields: [{ name: 'tone', type: 'text', required: false }, { name: 'max_words', type: 'integer', required: false }] });
  const name = named('W7 friendlier replies');
  await sc.step('Create the experiment on the experiments page', async () => {
    const page = sc.page;
    await page.goto('/experiments');
    await page.getByRole('button', { name: 'New Experiment', exact: true }).first().click();
    await page.getByLabel('Name').fill(name);
    await page.getByRole('button', { name: 'Create', exact: true }).click();
    await expect(page.getByText(name).first()).toBeVisible({ timeout: 30_000 });
  });
  const exp = rows((await sc.api('GET', '/experiments?limit=100')).body).find((e: any) => e.name === name);
  expect(sc.fact('created', !!exp)).toBe(true);
  const add = (tone: string) => sc.api('POST', `/experiments/${exp.id}/versions`, { values: { tone: { type: 'text', value: tone } }, message: tone });
  const v1 = await add('friendly');
  const same = await add('friendly');
  const v2 = await add('formal');
  const bad = await sc.api('POST', `/experiments/${exp.id}/versions`, { values: { max_words: 'lots' } });
  expect.soft(sc.fact('versions', { v1: v1.status, same_again: same.status, v2: v2.status, wrong_type: bad.status })).toEqual({ v1: 201, same_again: 200, v2: 201, wrong_type: 422 });
  const detail = await sc.must('GET', `/experiments/${exp.id}`);
  expect.soft(sc.fact('labels', (detail.versions ?? []).map((v: any) => v.version ?? v.label).sort())).toEqual(['v1', 'v2']);
  await sc.check('The Versions tab lists both', async () => {
    await sc.page.goto(`/experiments/${exp.id}`);
    await sc.page.getByRole('tab', { name: 'Versions' }).click();
    await expect(sc.page.getByText('v2').first()).toBeVisible({ timeout: 30_000 });
  });
  await sc.api('DELETE', `/experiments/${exp.id}`);
  await sc.api('PUT', schemaPath, { fields: schemaBefore.fields ?? [] });
});

test('W8 the dashboard opens the insights with the seeded runs', core, async ({ sc }) => {
  const page = sc.page;
  await page.goto('/dashboard');
  await page.waitForURL('**/insights**', { timeout: 60_000 });
  expect.soft(sc.fact('lands_on', new URL(page.url()).pathname)).toBe('/insights');
  // Insights show one endpoint; when the open one has no results, switch to one that has.
  const bar = page.getByRole('progressbar', { name: 'Pass rate' });
  const empty = page.getByRole('heading', { name: /^No test results for/ });
  await expect(bar.or(empty).first()).toBeVisible({ timeout: 60_000 });
  if (await empty.isVisible()) {
    await page.getByRole('button', { name: 'Switch endpoint' }).click();
    await choose(page, 'Endpoint', 'Support REST (full mapping)');
    await page.getByRole('button', { name: 'Apply', exact: true }).click();
  }
  await expect(bar.first()).toBeVisible({ timeout: 60_000 });
  const rate = Number(await bar.first().getAttribute('aria-valuenow'));
  expect.soft(sc.fact('pass_rate_shown', rate >= 0 && rate <= 100), `pass rate ${rate}`).toBe(true);
});
