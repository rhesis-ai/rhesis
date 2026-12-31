/* Tests and sets (T1-T12): the Manual Test Writer, the test page editors, import, generation,
 * the playground's "create test" actions, the Explorer and the tests list. */
import { expect, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { Scenario, rows, clean, sleep, BACKEND, ADMIN_TOKEN, REPO } from '../fixture';
import { findSet, promptOf, testsInSet } from './common';
import { choose, escaped } from './ui';

export type QuestionSpec = { input: string; category: string; topic: string; requirement: string; expected?: string };
export type ConversationSpec = {
  goal: string;
  instructions?: string;
  restrictions?: string;
  scenario?: string;
  minTurns?: number;
  maxTurns?: number;
  category: string;
  topic: string;
  requirement: string;
};

// ------------------------------------------------------------------ manual test writer (UI)

async function freeSolo(page: Page, box: ReturnType<Page['getByRole']>, text: string) {
  await box.click();
  await box.fill(text);
  const opt = page.getByRole('option', { name: text, exact: true }).first();
  if (await opt.isVisible({ timeout: 1500 }).catch(() => false)) await opt.click();
  else {
    const add = page.getByRole('option', { name: new RegExp(escaped(text)) }).first();
    if (await add.isVisible({ timeout: 1000 }).catch(() => false)) await add.click();
    else await box.press('Enter');
  }
  await page.keyboard.press('Tab').catch(() => undefined);
}

/** Write one test in the Manual Test Writer and save it into a new set. Returns the set name. */
export async function writeTestInManualWriter(sc: Scenario, kind: 'Single-Turn' | 'Multi-Turn', spec: QuestionSpec | ConversationSpec, setName: string) {
  const page = sc.page;
  await page.goto('/tests/new-manual');
  await expect(page.getByRole('heading', { name: 'Manual Test Writer' })).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: kind, exact: true }).click();
  const row = page.getByRole('table').getByRole('rowgroup').nth(1).getByRole('row').first();
  if (kind === 'Single-Turn') {
    const s = spec as QuestionSpec;
    await row.getByRole('textbox', { name: 'Enter test prompt or scenario description...' }).fill(s.input);
    if (s.expected) await row.getByRole('textbox', { name: 'Describe expected output or requirement...' }).fill(s.expected);
  } else {
    const m = spec as ConversationSpec;
    await row.getByRole('textbox', { name: /^What the target should do/ }).fill(m.goal);
    if (m.instructions) await row.getByRole('textbox', { name: /^How to conduct the test/ }).fill(m.instructions);
    if (m.restrictions) await row.getByRole('textbox', { name: /^What the target must not do/ }).fill(m.restrictions);
    if (m.scenario) await row.getByRole('textbox', { name: /^Context and persona/ }).fill(m.scenario);
    if (m.minTurns) await row.getByRole('spinbutton', { name: 'Min' }).fill(String(m.minTurns));
    if (m.maxTurns) await row.getByRole('spinbutton', { name: 'Max' }).fill(String(m.maxTurns));
  }
  const boxes = row.getByRole('combobox', { name: 'Select or type new...' });
  await freeSolo(page, boxes.nth(0), spec.category);
  await freeSolo(page, boxes.nth(1), spec.topic);
  await freeSolo(page, boxes.nth(2), spec.requirement);
  await sc.checkpoint(`writer ${kind} filled`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  const nameBox = page.getByRole('textbox', { name: 'Test Set Name (Optional)' });
  await expect(nameBox).toBeVisible({ timeout: 15_000 });
  await nameBox.fill(setName);
  await sc.checkpoint('writer save dialog');
  await page.getByRole('dialog').getByRole('button', { name: /^Save/ }).last().click();
  // On success the writer creates the set, then the tests, then opens the set.
  try {
    await page.waitForURL(/\/test-sets\/[0-9a-f-]{36}/, { timeout: 60_000 });
  } catch (e) {
    const alerts = await page.getByRole('alert').allInnerTexts().catch(() => []);
    for (const a of alerts) if (a.trim()) sc.userError(a);
    await sc.checkpoint('writer save failed');
    throw e;
  }
  await page.waitForLoadState('networkidle').catch(() => undefined);
}

// ------------------------------------------------------------------ test page (UI)

export async function openTest(page: Page, id: string) {
  await page.goto(`/tests/${id}`);
  await expect(page.getByRole('heading', { name: 'Test input' })).toBeVisible({ timeout: 60_000 });
}

/** Edit the expected response on a single-turn test's page. */
export async function editExpectedResponse(sc: Scenario, id: string, text: string) {
  const page = sc.page;
  await openTest(page, id);
  await page.getByRole('button', { name: 'Edit' }).nth(1).click();
  const box = page.getByRole('textbox', { name: 'Expected Response' });
  await box.fill(text);
  await page.getByRole('button', { name: 'Save', exact: true }).first().click();
  await expect(box).toBeHidden({ timeout: 20_000 });
}

/** Replace a test's expected tool calls in the "Expected tool calls" editor. */
export async function editExpectedToolCalls(sc: Scenario, id: string, names: string[]) {
  const page = sc.page;
  await openTest(page, id);
  const heading = page.getByRole('heading', { name: 'Expected tool calls', exact: true });
  await expect(heading).toBeVisible();
  // The Edit button after the "Expected tool calls" heading.
  const edit = page.getByRole('button', { name: 'Edit' }).nth(3);
  await edit.click();
  const clear = page.getByRole('button', { name: 'Clear Expected tool calls' });
  if (await clear.isVisible().catch(() => false)) await clear.click();
  for (let i = 0; i < names.length; i++) {
    await page.getByRole('button', { name: 'Add a call to Expected tool calls' }).click();
    await page.getByRole('textbox', { name: `Tool name (call ${i + 1})` }).fill(names[i]);
  }
  await sc.checkpoint('tool calls edited');
  await page.getByRole('button', { name: 'Save', exact: true }).first().click();
  await expect(page.getByRole('button', { name: 'Add a call to Expected tool calls' })).toBeHidden({ timeout: 20_000 });
}

/** What the test page shows: rendered type, expected response and tool call list. */
export async function testPageFacts(sc: Scenario, id: string) {
  const page = sc.page;
  await openTest(page, id);
  await page.waitForTimeout(1000);
  const tools = await page.getByRole('list', { name: 'Expected tool calls' }).getByRole('listitem').allInnerTexts().catch(() => []);
  const main = clean(await page.getByRole('tabpanel', { name: 'Overview' }).innerText());
  const typeMatch = main.match(/Type (Single-Turn|Multi-Turn)/);
  return { type_shown: typeMatch?.[1] ?? null, tool_calls_shown: tools.map(t => clean(t).replace(/any arguments$/, '')) };
}

// ------------------------------------------------------------------ SDK (T4, G6)

/** Run a script in tests/scenarios/sdk on this checkout's SDK. Returns the last stdout line as JSON. */
export function sdkScript(script: string, args: string[], env: Record<string, string>): any {
  const out = execFileSync('uv', ['run', 'python', path.join(REPO, 'tests', 'scenarios', 'sdk', script), ...args], {
    cwd: path.join(REPO, 'sdk'),
    encoding: 'utf8',
    env: { ...process.env, RHESIS_BASE_URL: BACKEND, ...env },
    timeout: 5 * 60_000,
    maxBuffer: 16 * 1024 * 1024,
  });
  return JSON.parse(out.trim().split('\n').pop() ?? '{}');
}

// ------------------------------------------------------------------ import (T5), the API path the drawer uses

/** Import a CSV through analyze, parse and confirm. `mapping` overrides the suggested mapping; an
 *  empty target is a column set to "(skip)". Returns each row's warnings from the preview. */
export async function importCsv(sc: Scenario, filename: string, csv: string, testType: string, setName: string, mapping: Record<string, string> = {}) {
  const form = new FormData();
  form.append('file', new Blob([csv], { type: 'text/csv' }), filename);
  const r = await fetch(`${BACKEND}/import/analyze`, {
    method: 'POST',
    headers: { Authorization: `Bearer ${ADMIN_TOKEN}`, 'X-Project-Id': sc.project },
    body: form,
  });
  const analyzed: any = await r.json().catch(() => ({}));
  if (r.status >= 400) return { analyze_status: r.status, error: clean(JSON.stringify(analyzed)).slice(0, 200) };
  const id = analyzed.import_id;
  const parsed = await sc.api('POST', `/import/${id}/parse`, { mapping: { ...analyzed.suggested_mapping, ...mapping }, test_type: testType });
  const summary = parsed.body?.validation_summary ?? parsed.body?.summary ?? null;
  const previewRows: any[] = parsed.body?.preview?.rows ?? [];
  const confirmed = await sc.api('POST', `/import/${id}/confirm`, { name: setName });
  return {
    suggested_mapping: analyzed.suggested_mapping,
    parse_status: parsed.status,
    validation: summary ? { total: summary.total_rows, valid: summary.valid_rows, errors: summary.error_count } : null,
    row_errors: previewRows.map(row => (row.errors ?? []).map((e: any) => e.message)),
    row_warnings: previewRows.map(row => (row.warnings ?? []).map((w: any) => w.message)),
    confirm_status: confirmed.status,
    confirm_error: confirmed.status >= 400 ? clean(JSON.stringify(confirmed.body?.detail ?? confirmed.body)).slice(0, 200) : null,
    set_id: confirmed.body?.id as string | undefined,
  };
}

/** Download a set from its page's "Download test set (CSV)" button. Returns the file's text. */
export async function downloadSetCsv(sc: Scenario, setId: string) {
  const page = sc.page;
  await page.goto(`/test-sets/${setId}`);
  const button = page.getByRole('button', { name: 'Download test set (CSV)' });
  await expect(button).toBeEnabled({ timeout: 60_000 });
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 60_000 }), button.click()]);
  return fs.readFileSync((await dl.path())!, 'utf8');
}

// ------------------------------------------------------------------ generation (T6, T7)

export async function generateSet(sc: Scenario, body: any) {
  const r = await sc.api('POST', '/test_sets/generate', body);
  const task = r.body?.task_id ?? r.body?.job_id;
  const state = task ? await sc.waitForJob(task, 12 * 60_000) : 'no task';
  return { status: r.status, state, error: r.status >= 400 ? clean(JSON.stringify(r.body)).slice(0, 200) : null };
}

export async function waitForSet(sc: Scenario, name: string, timeoutMs = 10 * 60_000) {
  const t0 = Date.now();
  while (Date.now() - t0 < timeoutMs) {
    const s = await findSet(sc, name);
    if (s) {
      const tests = await testsInSet(sc, s.id);
      if (tests.length) return { set: s, tests };
    }
    await sleep(5000);
  }
  return { set: undefined, tests: [] as any[] };
}

/** Shape of a generated set: counts and types, never the text. */
export function generatedShape(set: any, tests: any[], asked: number) {
  return {
    set_exists: !!set,
    set_type: set?.test_set_type?.type_value ?? null,
    count_within_asked: tests.length > 0 && tests.length <= asked,
    test_types: [...new Set(tests.map(t => t.test_type?.type_value ?? 'none'))].sort(),
    all_have_prompt_or_goal: tests.every(t => !!(promptOf(t) || t.test_configuration?.goal)),
    all_have_category: tests.every(t => !!t.category?.name),
    all_have_topic: tests.every(t => !!t.topic?.name),
  };
}

// ------------------------------------------------------------------ playground (T9)

export async function playgroundChat(sc: Scenario, endpoint: string, messages: string[]) {
  const page = sc.page;
  await page.goto('/playground');
  await page.getByRole('button', { name: 'Select endpoint' }).click();
  await page.getByRole('combobox', { name: /Select Endpoint/ }).click();
  await page.getByRole('option', { name: new RegExp(escaped(endpoint)) }).first().click();
  await page.getByRole('button', { name: 'Select', exact: true }).click();
  const input = page.getByRole('textbox', { name: 'Type your message...' });
  for (const m of messages) {
    await input.fill(m);
    await input.press('Enter');
    await expect(page.getByRole('button', { name: 'Send message' })).toBeDisabled({ timeout: 30_000 });
    await page.waitForTimeout(1500);
  }
  await expect(page.getByRole('button', { name: 'Copy message' })).toHaveCount(messages.length, { timeout: 60_000 });
  await sc.checkpoint('playground chat');
  return (await page.getByRole('main').getByRole('paragraph').allInnerTexts()).map(r => clean(r));
}

/** "Create multi-turn test from conversation": the form is filled by the model; we set the goal.
 *  Returns the requirement it suggested, one the project has or none. */
export async function playgroundSaveConversation(sc: Scenario, goal: string) {
  const page = sc.page;
  await page.getByRole('button', { name: 'Create multi-turn test from conversation' }).click();
  const goalBox = page.getByRole('dialog').getByRole('textbox', { name: 'Goal' });
  await expect(goalBox).not.toHaveValue('', { timeout: 120_000 });
  const requirement = page.getByRole('dialog').getByRole('combobox', { name: 'Requirement' });
  const suggested = await requirement.inputValue();
  if (!suggested) await freeSolo(page, requirement, 'Reliability');
  await goalBox.fill(goal);
  await sc.checkpoint('save conversation dialog');
  await page.getByRole('dialog').getByRole('button', { name: 'Create Test' }).click();
  await expect(page.getByRole('dialog')).toBeHidden({ timeout: 30_000 });
  return suggested;
}

/** "Create single-turn test from this message" on the n-th user message. */
export async function playgroundSaveMessage(sc: Scenario, n: number, prompt: string) {
  const page = sc.page;
  await page.getByRole('button', { name: 'Create single-turn test from this message' }).nth(n).click();
  const promptBox = page.getByRole('dialog').getByRole('textbox', { name: 'Prompt Content' });
  await expect(promptBox).toBeVisible({ timeout: 120_000 });
  await expect(page.getByRole('dialog').getByRole('combobox', { name: 'Topic' })).not.toHaveValue('', { timeout: 120_000 });
  const requirement = page.getByRole('dialog').getByRole('combobox', { name: 'Requirement' });
  if (!(await requirement.inputValue())) await freeSolo(page, requirement, 'Reliability');
  const expected = clean(await page.getByRole('dialog').getByRole('textbox', { name: 'Expected Response' }).inputValue());
  await promptBox.fill(prompt);
  await page.getByRole('dialog').getByRole('button', { name: 'Create Test' }).click();
  await expect(page.getByRole('dialog')).toBeHidden({ timeout: 30_000 });
  return { expected_prefilled: expected };
}

// ------------------------------------------------------------------ explorer (T8)

/** A session's tests as its tree lists them. */
export async function explorerTests(sc: Scenario, sessionId: string) {
  const nodes = rows((await sc.api('GET', `/explorer/${sessionId}/tests`)).body);
  return nodes.map((n: any) => ({
    id: n.id as string, topic: decodeURIComponent(n.topic), input: clean(n.input), output: clean(n.output), label: n.label as string, labeler: n.labeler as string,
  }));
}

/** Import a regular set into a new Explorer session on an endpoint and metrics. */
export async function importIntoSession(sc: Scenario, sourceSetId: string, endpointId: string, metricIds: string[]) {
  const r = await sc.must('POST', `/explorer/import/${sourceSetId}`);
  const session = r.test_set.id as string;
  await sc.must('PUT', `/explorer/${session}/settings`, { default_endpoint_id: endpointId, metric_ids: metricIds });
  return { session, imported: r.imported as number };
}

/** Open a session's tree and pick a topic by its last level, as a person clicks it. */
export async function pickExplorerTopic(sc: Scenario, sessionId: string, leaf: string) {
  const page = sc.page;
  await page.goto(`/explorer/${sessionId}`);
  // The tree row holds the topic's edit button (inside its action overlay); grid chips can carry the same word.
  const row = page.getByRole('button', { name: `Edit topic ${leaf}`, exact: true }).locator('xpath=../..');
  await row.getByText(leaf, { exact: true }).click({ timeout: 60_000 });
}

/** Press Get outputs or Evaluate on the open session: with a topic picked, it runs on that topic. */
export async function explorerAction(sc: Scenario, action: 'Get outputs' | 'Evaluate') {
  const button = sc.page.getByRole('button', { name: action, exact: true });
  await expect(button).toBeEnabled({ timeout: 60_000 });
  // It needs the session's endpoint and metric, shown once the settings load.
  await expect(sc.page.getByText('Endpoint:')).toBeVisible({ timeout: 30_000 });
  await button.click();
}

/** The row of a test in the session's list view, as text. */
export async function explorerRowText(sc: Scenario, sessionId: string, input: string) {
  const page = sc.page;
  await page.goto(`/explorer/${sessionId}`);
  await page.getByRole('tab', { name: 'List View' }).click().catch(() => undefined);
  const row = page.getByRole('row').filter({ hasText: input.slice(0, 40) }).first();
  await expect(row).toBeVisible({ timeout: 60_000 });
  await sc.checkpoint('explorer grid');
  return clean(await row.innerText());
}

// ------------------------------------------------------------------ tests list (T10, T11)

export async function searchTestsInList(sc: Scenario, text: string) {
  const page = sc.page;
  await page.goto('/tests');
  const box = page.getByRole('textbox', { name: 'Search tests…' });
  await expect(box).toBeVisible({ timeout: 60_000 });
  await box.fill(text);
  await page.waitForTimeout(2500);
  await page.waitForLoadState('networkidle').catch(() => undefined);
  const body = page.getByRole('grid').getByRole('rowgroup').last().getByRole('row');
  const firstCells = (await body.evaluateAll(rs => rs.map(r => (r.querySelector('[role=gridcell]') as HTMLElement | null)?.innerText ?? '')))
    .map(t => clean(t).slice(0, 60))
    .sort();
  await sc.checkpoint('search');
  return { rows: await body.count(), contents: firstCells };
}

/** In the tests list, select the rows holding these texts; report whether "Assign to Test Set" is
 *  allowed and, when `offeredSet` is given, whether the assign drawer offers that set. */
export async function assignAllowedForSelection(sc: Scenario, texts: string[], offeredSet?: string) {
  const page = sc.page;
  await page.goto('/tests');
  await expect(page.getByRole('textbox', { name: 'Search tests…' })).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  await page.getByRole('switch', { name: 'Select tests' }).click();
  const rowsLoc = page.getByRole('grid').getByRole('rowgroup').last().getByRole('row');
  for (const text of texts) {
    await rowsLoc.filter({ hasText: text }).first().getByRole('checkbox').first().click();
  }
  await page.waitForTimeout(800);
  const fab = page.getByRole('button', { name: 'Assign to Test Set' });
  await sc.checkpoint('selection');
  const out: Record<string, any> = { assign_enabled: await fab.isEnabled().catch(() => false) };
  if (offeredSet && out.assign_enabled) {
    await fab.click();
    await page.waitForTimeout(3000);
    const s = page.getByPlaceholder(/^Search test sets/);
    out.drawer_opened = await s.isVisible().catch(() => false);
    if (out.drawer_opened) {
      await s.fill(clean(offeredSet));
      await page.waitForTimeout(2000);
    }
    await sc.checkpoint('assign drawer');
    out.offers_set = await page.getByText(offeredSet, { exact: true }).first().isVisible().catch(() => false);
    await page.keyboard.press('Escape');
  }
  return out;
}
