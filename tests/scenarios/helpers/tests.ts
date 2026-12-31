/* Tests and sets (T1-T12): the Manual Test Writer, the test page editors, import, generation,
 * the playground's "Save as test", the Explorer and the tests list. */
import { expect, type Locator, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { Scenario, rows, clean, sleep, BACKEND, ADMIN_TOKEN, REPO } from '../fixture';
import { SEP, findSet, firstMessage, messagesOf, splitTopic, testsInSet } from './common';
import { choose } from './ui';
import { openResultRow } from './results';

export type QuestionSpec = { input: string; category: string; topic: string; requirement: string; expected?: string };
export type ConversationSpec = {
  goal: string;
  instructions?: string;
  restrictions?: string;
  scenario?: string;
  minMessages?: number;
  maxMessages?: number;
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
  else await box.press('Enter');
  await page.keyboard.press('Tab').catch(() => undefined);
}

/** Fill row 1 of a fresh Manual Test Writer. A question is a row with what the user says; a
 *  conversation is a row with the Simulation switch on and a goal. */
async function fillWriterRow(sc: Scenario, kind: 'question' | 'conversation', spec: QuestionSpec | ConversationSpec) {
  const page = sc.page;
  await page.goto('/tests/new-manual');
  await expect(page.getByRole('heading', { name: 'Manual Test Writer' })).toBeVisible({ timeout: 60_000 });
  const r = 'row 1';
  await expect(page.getByRole('textbox', { name: `What the user says, ${r}` })).toBeEnabled({ timeout: 60_000 });
  if (kind === 'question') {
    const s = spec as QuestionSpec;
    await page.getByRole('textbox', { name: `What the user says, ${r}` }).fill(s.input);
    if (s.expected) await page.getByRole('textbox', { name: `Expected response, ${r}` }).fill(s.expected);
  } else {
    const m = spec as ConversationSpec;
    // The goal and the rest of the simulation's fields show once it is on.
    await page.getByLabel(`Simulation, ${r}`, { exact: true }).check();
    await page.getByRole('textbox', { name: `Goal, ${r}` }).fill(m.goal);
    if (m.restrictions) await page.getByRole('textbox', { name: `Restrictions, ${r}` }).fill(m.restrictions);
    if (m.instructions) await page.getByRole('textbox', { name: `How Penelope plays the user, ${r}` }).fill(m.instructions);
    if (m.scenario) await page.getByRole('textbox', { name: `Situation, ${r}` }).fill(m.scenario);
    if (m.maxMessages) await page.getByRole('spinbutton', { name: 'Maximum turns' }).fill(String(m.maxMessages));
  }
  await freeSolo(page, page.getByRole('combobox', { name: `Topic *, ${r}` }), `${spec.category}${SEP}${spec.topic}`);
  await freeSolo(page, page.getByRole('combobox', { name: `Requirement *, ${r}` }), spec.requirement);
}

/** Write one test in the Manual Test Writer and save it into a new set. The writer has no
 *  minimum messages, so that is set on the test page afterwards. */
export async function writeTestInManualWriter(sc: Scenario, kind: 'question' | 'conversation', spec: QuestionSpec | ConversationSpec, setName: string) {
  const page = sc.page;
  await fillWriterRow(sc, kind, spec);
  await sc.checkpoint(`writer ${kind} filled`);
  await page.getByRole('button', { name: 'Save', exact: true }).click();
  const nameBox = page.getByRole('textbox', { name: 'Test Set Name (Optional)' });
  await expect(nameBox).toBeVisible({ timeout: 15_000 });
  await nameBox.fill(setName);
  await sc.checkpoint('writer save dialog');
  await page.getByRole('dialog').getByRole('button', { name: /^Save/ }).last().click();
  try {
    await page.waitForURL(/\/test-sets\/[0-9a-f-]{36}/, { timeout: 60_000 });
  } catch (e) {
    for (const a of await page.getByRole('alert').allInnerTexts().catch(() => [])) if (a.trim()) sc.userError(a);
    await sc.checkpoint('writer save failed');
    throw e;
  }
  await page.waitForLoadState('networkidle').catch(() => undefined);
  const m = spec as ConversationSpec;
  if (kind === 'conversation' && m.minMessages) {
    const setId = page.url().match(/test-sets\/([0-9a-f-]{36})/)![1];
    const tests = await testsInSet(sc, setId);
    if (tests[0]) await setMinMessages(sc, tests[0].id, m.minMessages);
  }
}

/** Fill a question in the writer, export it, then send the row to the editor with "More turns
 *  in the editor". Returns the exported records and the test page the row landed on. */
export async function writerExportThenEditor(sc: Scenario, spec: QuestionSpec) {
  const page = sc.page;
  await fillWriterRow(sc, 'question', spec);
  const [dl] = await Promise.all([
    page.waitForEvent('download', { timeout: 30_000 }),
    page.getByRole('button', { name: 'Export test cases' }).click(),
  ]);
  const exported = JSON.parse(fs.readFileSync((await dl.path())!, 'utf8'));
  await page.getByRole('button', { name: 'More turns in the editor, row 1' }).click();
  await page.waitForURL(/\/tests\/[0-9a-f-]{36}(?:[?#]|$)/, { timeout: 60_000 });
  await expect(configTabs(page)).toBeVisible({ timeout: 60_000 });
  await sc.checkpoint('writer row in the editor');
  return { exported, testId: page.url().match(/tests\/([0-9a-f-]{36})/)![1] };
}

// ------------------------------------------------------------------ test page (UI)

type ConfigTab = 'Conversation' | 'Simulation' | 'Evaluation' | 'Parameters';

const configTabs = (scope: Page | Locator) => scope.getByRole('tablist', { name: 'Test configuration' });
/** The Test configuration card: its tabs, the open tab's panel, and one Edit and Save for all. */
const configCard = (scope: Page | Locator) =>
  configTabs(scope).locator('xpath=ancestor::*[contains(concat(" ", @class, " "), " MuiPaper-root ")][1]');

async function configTab(scope: Page | Locator, tab: ConfigTab) {
  await configTabs(scope).getByRole('tab', { name: tab }).click();
  const panel = scope.getByRole('tabpanel', { name: tab });
  await expect(panel).toBeVisible({ timeout: 20_000 });
  return panel;
}

export async function openTest(page: Page, id: string) {
  await page.goto(`/tests/${id}`);
  await expect(configTabs(page)).toBeVisible({ timeout: 60_000 });
}

/** Open the test's page with its configuration in edit mode, on a tab. Returns the tab's panel. */
async function editTest(page: Page, id: string, tab: ConfigTab) {
  await openTest(page, id);
  await configCard(page).getByRole('button', { name: 'Edit', exact: true }).click();
  await expect(configCard(page).getByRole('button', { name: 'Save', exact: true })).toBeVisible({ timeout: 20_000 });
  return configTab(page, tab);
}

async function saveTest(page: Page) {
  await configCard(page).getByRole('button', { name: 'Save', exact: true }).click();
  // Edit comes back once the save is in; Save itself is gone as soon as it reads "Saving".
  await expect(configCard(page).getByRole('button', { name: 'Edit', exact: true })).toBeVisible({ timeout: 20_000 });
  await page.waitForLoadState('networkidle').catch(() => undefined);
}

async function setSlider(scope: Locator, name: string, value: number) {
  const s = scope.getByRole('slider', { name });
  await s.focus();
  for (let i = 0; i < 40; i++) {
    const now = Number(await s.getAttribute('aria-valuenow'));
    if (now === value) return;
    await s.press(now < value ? 'ArrowRight' : 'ArrowLeft');
  }
}

async function setMinMessages(sc: Scenario, id: string, min: number) {
  const panel = await editTest(sc.page, id, 'Simulation');
  await panel.getByRole('button', { name: 'More options: turn limits' }).click();
  await setSlider(panel, 'Minimum turns', min);
  await sc.checkpoint('min messages set');
  await saveTest(sc.page);
}

/** Edit what the reply in turn 1 should say, on the Conversation tab. */
export async function editExpectedResponse(sc: Scenario, id: string, text: string) {
  const panel = await editTest(sc.page, id, 'Conversation');
  await panel.getByRole('textbox', { name: 'Expected response' }).first().fill(text);
  await sc.checkpoint('expected response edited');
  await saveTest(sc.page);
}

/** Write the reply of turn 1 in the test, so the endpoint gets that turn as earlier conversation. */
export async function writeReply(sc: Scenario, id: string, reply: string) {
  const panel = await editTest(sc.page, id, 'Conversation');
  const choice = panel.getByRole('group', { name: 'Reply' }).first();
  await choice.getByRole('button', { name: 'You write it', exact: true }).click();
  await panel.getByRole('textbox', { name: 'Reply', exact: true }).fill(reply);
  await sc.checkpoint('reply written');
  await saveTest(sc.page);
  return clean(await (await configTab(sc.page, 'Conversation')).innerText());
}

/** Replace a list of expected tool calls on the Evaluation tab: the whole test's, or a turn's. */
export async function editExpectedToolCalls(sc: Scenario, id: string, names: string[], list = 'Tool calls for the whole test') {
  const panel = await editTest(sc.page, id, 'Evaluation');
  const calls = panel.getByRole('textbox', { name: /^Tool name \(call \d+\)$/ });
  // Only lists that get longer are needed: the calls there are renamed, the rest added.
  for (let i = 0; i < names.length; i++) {
    if (i >= (await calls.count())) await panel.getByRole('button', { name: `Add a call to ${list}` }).click();
    await calls.nth(i).fill(names[i]);
  }
  await sc.checkpoint('tool calls edited');
  await saveTest(sc.page);
}

/** What the test page shows after a reload: whether it has a simulation, and the expected calls. */
export async function testPageFacts(sc: Scenario, id: string) {
  const page = sc.page;
  await openTest(page, id);
  const simulation = await configTab(page, 'Simulation');
  const none = simulation.getByRole('heading', { name: 'No simulation' });
  await expect(none.or(simulation.getByText('Goal', { exact: true })).first()).toBeVisible({ timeout: 20_000 });
  const has_simulation = !(await none.isVisible());
  const evaluation = await configTab(page, 'Evaluation');
  await page.waitForTimeout(1000);
  // Each call is a badge on its own line: its name, then its arguments when it has some.
  const lines = (await evaluation.innerText()).split('\n').map(clean);
  return { has_simulation, tool_calls_shown: lines.filter(l => /^[a-z]+(_[a-z]+)+(\(|$)/.test(l)).map(l => l.split('(')[0]) };
}

/** Attach a project metric to one test: Evaluation tab, Add metric, pick it in the drawer. Returns
 *  the tab's text once saved. */
export async function attachMetricToTest(sc: Scenario, id: string, metricName: string) {
  const page = sc.page;
  const panel = await editTest(page, id, 'Evaluation');
  await panel.getByRole('button', { name: 'Add metric', exact: true }).click();
  const drawer = page.getByRole('dialog').last();
  await drawer.getByRole('textbox', { name: /search/i }).or(drawer.getByPlaceholder(/search/i)).first().fill(metricName);
  const row = drawer.getByRole('row').filter({ hasText: metricName }).first();
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.getByRole('checkbox').click();
  await sc.checkpoint('metric picked');
  await drawer.getByRole('button', { name: /^(Assign|Add)/ }).last().click();
  await expect(panel.getByRole('heading', { name: metricName })).toBeVisible({ timeout: 20_000 });
  await saveTest(page);
  await sc.checkpoint('metric attached');
  return clean(await (await configTab(page, 'Evaluation')).innerText());
}

/** The caption on a turn of earlier conversation when the picked endpoint can't take it. */
export const HISTORY_REFUSED =
  "This endpoint can't take earlier conversation, so this test will end in an error. Add {{ messages }} to its request mapping, or pick another endpoint.";

/** Open the test page's Run Test drawer and pick each endpoint in turn: per endpoint, whether
 *  Run Test is enabled, how many history messages show the no-history caption, and the button's
 *  tooltip. */
export async function runTestDrawerFacts(sc: Scenario, testId: string, endpoints: string[]) {
  const page = sc.page;
  await openTest(page, testId);
  await page.getByRole('button', { name: 'Run test' }).click();
  const drawer = page.getByRole('dialog').filter({ has: page.getByRole('combobox', { name: /^Endpoint/ }) });
  const run = drawer.getByRole('button', { name: 'Run Test', exact: true });
  await expect(run).toBeVisible({ timeout: 30_000 });
  const out: Record<string, { run_enabled: boolean; captioned: number; tooltip: string | null }> = {};
  for (const endpoint of endpoints) {
    await choose(drawer, /^Endpoint/, new RegExp(`^${endpoint.replace(/[()]/g, '\\$&')}`));
    await expect(drawer.getByRole('combobox', { name: /^Endpoint/ })).toHaveValue(endpoint);
    await expect(drawer.getByRole('heading', { name: 'Turn 1' })).toBeVisible({ timeout: 30_000 });
    const captioned = await configCard(drawer).getByText(HISTORY_REFUSED, { exact: true }).count();
    const enabled = await run.isEnabled();
    let tooltip: string | null = null;
    if (!enabled) {
      // A disabled button takes no hover; the span around it carries the tooltip.
      await run.locator('..').hover();
      const tip = page.getByRole('tooltip').last();
      await expect(tip).toBeVisible({ timeout: 10_000 });
      tooltip = clean(await tip.innerText());
      await page.mouse.move(0, 0);
      await expect(tip).toBeHidden({ timeout: 10_000 });
    }
    await sc.checkpoint(`run drawer ${endpoint}`);
    out[endpoint] = { run_enabled: enabled, captioned, tooltip };
  }
  await drawer.getByRole('button', { name: 'Cancel', exact: true }).click();
  return out;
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
export async function importCsv(sc: Scenario, filename: string, csv: string, setName: string, mapping: Record<string, string> = {}) {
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
  const parsed = await sc.api('POST', `/import/${id}/parse`, { mapping: { ...analyzed.suggested_mapping, ...mapping } });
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

/** Import a CSV in the "Import from File" drawer: set the `skip` columns to "(skip)", read the
 *  preview's row warnings, then import into a set with this name. */
export async function importInDrawer(sc: Scenario, filename: string, csv: string, setName: string, skip: string[] = []) {
  const page = sc.page;
  await page.goto('/test-sets');
  await page.getByRole('button', { name: 'Import from File' }).click();
  const drawer = page.locator('.MuiDrawer-paper').filter({ hasText: 'Import Test Set from File' });
  await drawer.locator('input[type="file"]').setInputFiles({ name: filename, mimeType: 'text/csv', buffer: Buffer.from(csv) });
  const mapping = drawer.getByText('Column Mapping');
  const total = drawer.getByText(/^\d+ total rows$/);
  await expect(mapping.or(total)).toBeVisible({ timeout: 60_000 });
  // A fully matched file skips to the preview; go back to set the columns to skip.
  if (skip.length && await total.isVisible()) {
    await drawer.getByRole('button', { name: 'Back', exact: true }).click();
    await expect(mapping).toBeVisible({ timeout: 30_000 });
  }
  if (await mapping.isVisible()) {
    for (const column of skip) await choose(drawer, `Target field for ${column}`, '(skip)');
    await sc.checkpoint('import mapping');
    await drawer.getByRole('button', { name: 'Next', exact: true }).click();
  }
  await expect(total).toBeVisible({ timeout: 60_000 });
  const warnings: string[] = [];
  // The summary chip has the same icon; only the grid's are per row.
  for (const icon of await drawer.getByRole('grid').getByTestId('WarningAmberIcon').all()) {
    await icon.hover();
    const tip = page.getByRole('tooltip').last();
    await expect(tip).toBeVisible({ timeout: 10_000 });
    warnings.push(clean(await tip.innerText()));
    await page.mouse.move(0, 0);
    await expect(tip).toBeHidden({ timeout: 10_000 });
  }
  await sc.checkpoint('import preview');
  await drawer.getByRole('button', { name: 'Next', exact: true }).click();
  await drawer.getByRole('textbox', { name: /^Test Set Name/ }).fill(setName);
  await drawer.getByRole('button', { name: 'Import', exact: true }).click();
  await expect(drawer.getByText('Import Complete!')).toBeVisible({ timeout: 60_000 });
  await sc.checkpoint('import done');
  return { preview_warnings: warnings, set: await findSet(sc, setName) };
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


/** Shape of a generated set: counts and kinds, never the text. */
export function generatedShape(set: any, tests: any[], asked: number) {
  return {
    set_exists: !!set,
    count_within_asked: tests.length > 0 && tests.length <= asked,
    with_simulation: tests.filter(t => !!t.simulation).length,
    without_simulation: tests.filter(t => !t.simulation).length,
    all_have_message_or_goal: tests.every(t => !!(firstMessage(t) || t.simulation?.goal)),
    all_have_topic: tests.every(t => !!splitTopic(t.topic).topic),
  };
}

// ------------------------------------------------------------------ playground (T9)

export async function playgroundChat(sc: Scenario, endpoint: string, messages: string[]) {
  const page = sc.page;
  await page.goto('/playground');
  await page.getByRole('button', { name: 'Select endpoint' }).click();
  await page.getByRole('combobox', { name: /Select Endpoint/ }).click();
  await page.getByRole('option', { name: new RegExp(endpoint.replace(/[()]/g, '\\$&')) }).first().click();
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

const saveDrawer = (page: Page) => page.getByRole('dialog').filter({ hasText: 'Save as test' }).last();

/** Wait for the model's suggestions (topic and goal). Generation doesn't suggest a requirement, so
 *  pick one when it is empty. Returns whether one was suggested. */
async function waitExtracted(sc: Scenario): Promise<boolean> {
  const page = sc.page;
  const dlg = saveDrawer(page);
  await expect(dlg.getByRole('combobox', { name: 'Topic' })).not.toHaveValue('', { timeout: 120_000 });
  const req = dlg.getByRole('combobox', { name: 'Requirement' });
  const suggested = !!(await req.inputValue().catch(() => ''));
  if (!suggested) {
    await req.click();
    await req.fill('Reliability');
    const opt = page.getByRole('option', { name: 'Reliability', exact: true }).first();
    await opt.waitFor({ timeout: 15_000 }).catch(() => undefined);
    if (await opt.isVisible().catch(() => false)) await opt.click();
    else await req.press('Enter');
    await expect(req).toHaveValue(/Reliability/, { timeout: 10_000 });
  }
  return suggested;
}

const simulationSwitch = (page: Page) => {
  const dlg = saveDrawer(page);
  return dlg.getByRole('switch', { name: /^Simulation/ }).or(dlg.getByRole('checkbox', { name: /^Simulation/ })).first();
};

/** Save the whole conversation as a test whose simulation has this goal. */
export async function playgroundSaveConversation(sc: Scenario, goal: string) {
  const page = sc.page;
  await page.getByRole('button', { name: 'Save the conversation as a test' }).click();
  const dlg = saveDrawer(page);
  await waitExtracted(sc);
  const sim = simulationSwitch(page);
  if (!(await sim.isChecked())) await sim.check();
  await dlg.getByRole('textbox', { name: /^Goal/ }).fill(goal);
  await sc.checkpoint('save conversation drawer');
  await dlg.getByRole('button', { name: 'Create Test' }).click();
  await expect(dlg).toBeHidden({ timeout: 30_000 });
}

const KEEP_AS = { written: /^Send every turn again/, history: /^Send only the last turn/ };

/** How many user messages a test writes, and whether it opens with history. */
const userCount = (t: any) => (t?.messages ?? []).filter((m: any) => m.role === 'user').length;
const opensWithHistory = (t: any) => t?.messages?.[1]?.role === 'assistant';

/** "Save as test, up to this message" on user message n: a test whose last reply is the expected
 *  response. `written` sends every turn again; `history` keeps the earlier ones as history.
 *  Returns that test. */
export async function playgroundSaveUpTo(sc: Scenario, n: number, keep: keyof typeof KEEP_AS = 'written') {
  const page = sc.page;
  const before = new Date(Date.now() - 5_000).toISOString();
  await page.getByRole('button', { name: 'Save as test, up to this message' }).nth(n).click();
  const dlg = saveDrawer(page);
  await waitExtracted(sc);
  await dlg.getByRole('radio', { name: KEEP_AS[keep] }).check();
  const sim = simulationSwitch(page);
  if (await sim.isChecked().catch(() => false)) await sim.uncheck();
  await sc.checkpoint(`save up to this message, ${keep}`);
  await dlg.getByRole('button', { name: 'Create Test' }).click();
  await expect(dlg).toBeHidden({ timeout: 30_000 });
  return rows((await sc.api('GET', '/tests/?limit=20&sort_by=created_at&sort_order=desc')).body)
    .find((t: any) => userCount(t) === n + 1 && !t.simulation && String(t.created_at) >= before && opensWithHistory(t) === (keep === 'history'));
}

/** In a run's result drawer, open the Traces tab's conversation view and "Create a test from
 *  turn N". Returns the messages offered a create button, what the save drawer shows, and the test
 *  it saved (topic filled when no model suggested one). */
export async function createTestFromResultMessage(sc: Scenario, runId: string, row: RegExp, message: number, topic: string) {
  const page = sc.page;
  await openResultRow(sc, runId, row);
  const result = page.getByRole('dialog').filter({ has: page.getByRole('tablist', { name: 'test detail tabs' }) });
  await result.getByRole('tab', { name: 'Traces' }).click();
  const view = result.getByRole('group', { name: 'Trace view' });
  await expect(view).toBeVisible({ timeout: 60_000 });
  await view.getByRole('button', { name: 'Conversation', exact: true }).click();
  const create = result.getByRole('button', { name: /^Create a test from turn \d+$/ });
  await expect(create.first()).toBeVisible({ timeout: 30_000 });
  const offered = (await create.evaluateAll(es => es.map(e => e.getAttribute('aria-label') ?? ''))).map(l => Number(l.match(/\d+$/)?.[0]));
  await sc.checkpoint('result conversation');
  const before = new Date(Date.now() - 5_000).toISOString();
  await result.getByRole('button', { name: `Create a test from turn ${message}`, exact: true }).click();
  const dlg = saveDrawer(page);
  // The button shows once the suggestions are in, or have failed (core has no model).
  const save = dlg.getByRole('button', { name: 'Create Test' });
  await expect(save).toBeEnabled({ timeout: 120_000 });
  const drawer = {
    messages: (await dlg.getByRole('list', { name: 'The chosen turns' }).getByRole('listitem').allInnerTexts()).map(t => clean(t).slice(0, 80)),
    kept_as_history: await dlg.getByRole('radio', { name: KEEP_AS.history }).isChecked(),
  };
  const topicBox = dlg.getByRole('combobox', { name: 'Topic' });
  if (!(await topicBox.inputValue())) await freeSolo(page, topicBox, topic);
  await sc.checkpoint('save from trace message');
  await save.click();
  await expect(dlg).toBeHidden({ timeout: 30_000 });
  const saved = rows((await sc.api('GET', '/tests/?limit=20&sort_by=created_at&sort_order=desc')).body)
    .find((t: any) => userCount(t) === message && String(t.created_at) >= before);
  return { offered, drawer, saved };
}

// ------------------------------------------------------------------ explorer (T8, T8b)

const askOf = (spec: any) =>
  clean(spec?.simulation?.goal ?? firstMessage(spec) ?? '');

/** A session's tests as its tree lists them: what each asks, whether it has a
 *  simulation, who writes its messages and its latest result. */
export async function explorerTests(sc: Scenario, sessionId: string) {
  const nodes = rows((await sc.api('GET', `/explorer/${sessionId}/tree`)).body).filter((n: any) => !n.is_topic_marker);
  return nodes.map((n: any) => {
    return {
      id: n.id as string,
      topic: n.topic as string,
      ask: askOf(n.spec),
      has_simulation: !!n.spec?.simulation,
      roles: messagesOf(n.spec).map(([role]) => role),
      status: (n.result?.status ?? null) as string | null,
      result: (n.result?.id ?? null) as string | null,
      run: (n.result?.test_run_id ?? null) as string | null,
    };
  });
}

/** Import a regular set into a new Explorer session on an endpoint and metrics. Returns the session id. */
export async function importIntoSession(sc: Scenario, sourceSetId: string, endpointId: string, metricIds: string[]) {
  const r = await sc.must('POST', `/explorer/import/${sourceSetId}`);
  const session = r.test_set.id as string;
  await sc.must('PUT', `/explorer/${session}/settings`, { default_endpoint_id: endpointId, metric_ids: metricIds });
  return { session, imported: r.imported as number, skippedFiles: r.skipped_files as number };
}

/** Change what the user says in message n on the test page's Conversation tab. */
export async function editUserMessage(sc: Scenario, testId: string, n: number, text: string) {
  const panel = await editTest(sc.page, testId, 'Conversation');
  await panel.getByRole('textbox', { name: 'What the user says' }).nth(n - 1).fill(text);
  await sc.checkpoint('message edited');
  await saveTest(sc.page);
}

/** Open a session's tree and pick a topic by its last level, as a person clicks it. */
async function pickExplorerTopic(sc: Scenario, sessionId: string, leaf: string) {
  const page = sc.page;
  await page.goto(`/explorer/${sessionId}`);
  // The tree row holds the topic's edit button (inside its action overlay); grid chips can carry the same word.
  const row = page.getByRole('button', { name: `Edit topic ${leaf}`, exact: true }).locator('xpath=../..');
  await row.getByText(leaf, { exact: true }).click({ timeout: 60_000 });
}

/** Pick a topic in the Explorer tree and press Run, which runs it with its subtopics.
 *  Returns the run the banner links and how many rows show as running. */
export async function runTopicInExplorer(sc: Scenario, sessionId: string, leaf: string) {
  const page = sc.page;
  await pickExplorerTopic(sc, sessionId, leaf);
  const run = page.getByRole('button', { name: 'Run', exact: true }).first();
  await expect(run).toBeEnabled({ timeout: 60_000 });
  // Run needs the session endpoint, shown once the settings load.
  await expect(page.getByText('Endpoint:')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('not set')).toHaveCount(0);
  await sc.checkpoint('topic picked');
  await run.click();
  const link = page.getByRole('link', { name: 'View run' });
  await expect(link).toBeVisible({ timeout: 30_000 });
  const href = (await link.getAttribute('href')) ?? '';
  const pending = await page.getByRole('row').filter({ hasText: 'Running…' }).count();
  const banner = clean(await page.getByRole('alert').filter({ has: link }).innerText());
  await sc.checkpoint('rows running');
  return { banner, runId: href.match(/test-runs\/([^?]+)/)?.[1] ?? null, pendingRows: pending };
}

/** Suggest tests for a topic in the Explorer and accept the first one without a simulation that played, through
 *  its Accept button. Returns the run the banner links once the dialog closes. */
export async function acceptSuggestionInExplorer(sc: Scenario, sessionId: string, leaf: string) {
  const page = sc.page;
  await pickExplorerTopic(sc, sessionId, leaf);
  // Suggestions are tried on the session endpoint, shown once the settings load.
  await expect(page.getByText('Endpoint:')).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('not set')).toHaveCount(0);
  await page.getByRole('button', { name: 'Suggest tests', exact: true }).first().click({ timeout: 60_000 });
  await page.getByRole('dialog', { name: 'Suggest tests' }).getByRole('button', { name: 'Generate', exact: true }).click();
  const dialog = page.getByRole('dialog').filter({ hasText: 'Suggested Tests' });
  const played = dialog.getByRole('row')
    .filter({ has: page.getByRole('button', { name: 'Accept, save and run this test' }) })
    .filter({ hasNot: page.getByText('Simulation', { exact: true }) })
    .filter({ hasNot: page.getByText('Running…') });
  await expect(played.first()).toBeVisible({ timeout: 10 * 60_000 });
  await sc.checkpoint('suggestions');
  await played.first().getByRole('button', { name: 'Accept, save and run this test' }).click();
  const close = dialog.getByRole('button', { name: 'Close', exact: true });
  await expect(close).toBeEnabled({ timeout: 10 * 60_000 });
  await close.click();
  await expect(dialog).toBeHidden({ timeout: 30_000 });
  const link = page.getByRole('link', { name: 'View run' });
  await expect(link).toBeVisible({ timeout: 30_000 });
  await sc.checkpoint('accepted and running');
  return { runId: ((await link.getAttribute('href')) ?? '').match(/test-runs\/([^?]+)/)?.[1] ?? null };
}

/** What the Explorer grid's Result column shows for the row asking `ask`, after a reload. */
export async function explorerRowVerdict(sc: Scenario, sessionId: string, ask: string) {
  const page = sc.page;
  await page.goto(`/explorer/${sessionId}`);
  await page.getByRole('tab', { name: 'List View' }).click().catch(() => undefined);
  const row = page.getByRole('row').filter({ hasText: ask.slice(0, 40) }).first();
  await expect(row).toBeVisible({ timeout: 60_000 });
  await sc.checkpoint('explorer grid');
  return clean(await row.getByRole('gridcell').nth(3).innerText()).split(' ')[0];
}

/** The Explorer's suggestions for a topic, through the API stream: whether each suggestion has a simulation and how it played. */
export async function suggestionFacts(sc: Scenario, sessionId: string, endpointId: string, topic: string) {
  const r = await sc.api('POST', `/explorer/${sessionId}/suggestion_pipeline`, {
    endpoint_id: endpointId, topic, num_examples: 5, num_suggestions: 4,
  });
  const text = typeof r.body === 'string' ? r.body : JSON.stringify(r.body ?? '');
  const events = text.split('\n').filter(l => l.trim().startsWith('{')).map(l => JSON.parse(l));
  const suggestions = events.filter(e => e.type === 'suggestion');
  const plays = new Map(events.filter(e => e.type === 'play').map(e => [e.index, e]));
  return {
    status: r.status,
    errors: events.filter(e => e.type === 'error').map(e => e.message),
    suggestions: suggestions.map(e => ({
      spec: e.spec,
      topic: e.topic,
      has_simulation: !!e.spec?.simulation,
      played: !!plays.get(e.index) && !plays.get(e.index).error,
      status: plays.get(e.index)?.status ?? null,
    })),
  };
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
    if (await s.isVisible().catch(() => false)) {
      await s.fill(clean(offeredSet));
      await page.waitForTimeout(2000);
    }
    await sc.checkpoint('assign drawer');
    out.offers_set = await page.getByText(offeredSet, { exact: true }).first().isVisible().catch(() => false);
    await page.keyboard.press('Escape');
  }
  return out;
}
