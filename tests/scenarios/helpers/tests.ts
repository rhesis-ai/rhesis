/* Tests and sets (T1-T12): the Manual Test Writer, the test page editors, import, generation,
 * the playground's "Save as test", the Explorer and the tests list. */
import { expect, type Page } from '@playwright/test';
import { execFileSync } from 'child_process';
import path from 'path';
import { Scenario, rows, clean, sleep, BACKEND, ADMIN_TOKEN, REPO } from '../fixture';
import { SEP, findSet, splitTopic, testsInSet } from './common';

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
  else await box.press('Enter');
  await page.keyboard.press('Tab').catch(() => undefined);
}

/** Write one test in the Manual Test Writer and save it into a new set. A question is a row with
 *  what the user says; a conversation is a row with a goal and the Simulation switch on. The
 *  writer has no minimum turns, so that is set on the test page afterwards. */
export async function writeTestInManualWriter(sc: Scenario, kind: 'question' | 'conversation', spec: QuestionSpec | ConversationSpec, setName: string) {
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
    await page.getByRole('textbox', { name: `Goal, ${r}` }).fill(m.goal);
    if (m.restrictions) await page.getByRole('textbox', { name: `Restrictions, ${r}` }).fill(m.restrictions);
    await page.getByRole('checkbox', { name: `Simulation, ${r}` }).check();
    if (m.instructions) await page.getByRole('textbox', { name: `How the user behaves, ${r}` }).fill(m.instructions);
    if (m.scenario) await page.getByRole('textbox', { name: `Scenario, ${r}` }).fill(m.scenario);
    if (m.maxTurns) await page.getByRole('spinbutton', { name: 'Maximum turns' }).fill(String(m.maxTurns));
  }
  await freeSolo(page, page.getByRole('combobox', { name: `Topic *, ${r}` }), `${spec.category}${SEP}${spec.topic}`);
  await freeSolo(page, page.getByRole('combobox', { name: `Requirement *, ${r}` }), spec.requirement);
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
  if (kind === 'conversation' && m.minTurns) {
    const setId = page.url().match(/test-sets\/([0-9a-f-]{36})/)![1];
    const tests = await testsInSet(sc, setId);
    if (tests[0]) await setMinTurns(sc, tests[0].id, m.minTurns);
  }
}

// ------------------------------------------------------------------ test page (UI)

export async function openTest(page: Page, id: string) {
  await page.goto(`/tests/${id}`);
  await expect(page.getByRole('heading', { name: 'Conversation', level: 2 })).toBeVisible({ timeout: 60_000 });
}

/** Open the Conversation section's editor (the second Edit: Test details, Conversation, parameters). */
export async function editConversation(page: Page) {
  await page.getByRole('button', { name: 'Edit', exact: true }).nth(1).click();
  await expect(page.getByRole('button', { name: 'Add a turn' })).toBeVisible({ timeout: 20_000 });
}

export async function saveConversation(page: Page) {
  await page.getByRole('button', { name: 'Save', exact: true }).first().click();
  await expect(page.getByRole('button', { name: 'Add a turn' })).toBeHidden({ timeout: 20_000 });
  await page.waitForLoadState('networkidle').catch(() => undefined);
}

async function setSlider(page: Page, name: string, value: number) {
  const s = page.getByRole('slider', { name });
  await s.focus();
  for (let i = 0; i < 40; i++) {
    const now = Number(await s.getAttribute('aria-valuenow'));
    if (now === value) return;
    await page.keyboard.press(now < value ? 'ArrowRight' : 'ArrowLeft');
  }
}

async function setMinTurns(sc: Scenario, id: string, minTurns: number) {
  await openTest(sc.page, id);
  await editConversation(sc.page);
  await setSlider(sc.page, 'Minimum turns', minTurns);
  await sc.checkpoint('min turns set');
  await saveConversation(sc.page);
}

/** Edit the expected response of turn 1 in the Conversation editor. */
export async function editExpectedResponse(sc: Scenario, id: string, text: string) {
  const page = sc.page;
  await openTest(page, id);
  await editConversation(page);
  const turn = page.getByRole('region', { name: 'Turn 1' });
  const box = turn.getByRole('textbox', { name: 'Expected response' });
  if (!(await box.isVisible().catch(() => false))) await turn.getByRole('button', { name: 'Expected' }).click();
  await box.fill(text);
  await saveConversation(page);
}

/** Replace turn 1's expected tool calls in the Conversation editor. */
export async function editExpectedToolCalls(sc: Scenario, id: string, names: string[]) {
  const page = sc.page;
  await openTest(page, id);
  await editConversation(page);
  const turn = page.getByRole('region', { name: 'Turn 1' });
  const list = 'Expected tool calls, Turn 1';
  if (!(await turn.getByRole('button', { name: `Add a call to ${list}` }).isVisible().catch(() => false))) {
    await turn.getByRole('button', { name: 'Expected' }).click();
  }
  const clearBtn = turn.getByRole('button', { name: `Clear ${list}` });
  if (await clearBtn.isVisible().catch(() => false)) await clearBtn.click();
  for (let i = 0; i < names.length; i++) {
    await turn.getByRole('button', { name: `Add a call to ${list}` }).click();
    await turn.getByRole('textbox', { name: `Tool name (call ${i + 1})` }).fill(names[i]);
  }
  await sc.checkpoint('tool calls edited');
  await saveConversation(page);
}

/** What the test page shows: "Runs as" and the tool calls listed. */
export async function testPageFacts(sc: Scenario, id: string) {
  const page = sc.page;
  await openTest(page, id);
  await page.waitForTimeout(1000);
  const tools = await page.getByRole('list', { name: /^(Expected tool calls|Tool calls anywhere)/ }).getByRole('listitem').allInnerTexts().catch(() => []);
  const main = clean(await page.getByRole('tabpanel', { name: 'Overview' }).innerText());
  return { runs_as: main.match(/Runs as (Scripted|Simulated)/)?.[1] ?? null, tool_calls_shown: tools.map(t => clean(t).replace(/any arguments$/, '')) };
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

export async function importCsv(sc: Scenario, filename: string, csv: string, setName: string) {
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
  const parsed = await sc.api('POST', `/import/${id}/parse`, { mapping: analyzed.suggested_mapping });
  const summary = parsed.body?.validation_summary ?? parsed.body?.summary ?? null;
  const confirmed = await sc.api('POST', `/import/${id}/confirm`, { name: setName });
  return {
    suggested_mapping: analyzed.suggested_mapping,
    parse_status: parsed.status,
    validation: summary ? { total: summary.total_rows, valid: summary.valid_rows, errors: summary.error_count } : null,
    confirm_status: confirmed.status,
    confirm_error: confirmed.status >= 400 ? clean(JSON.stringify(confirmed.body?.detail ?? confirmed.body)).slice(0, 200) : null,
    set_id: confirmed.body?.id as string | undefined,
  };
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
    simulated: tests.filter(t => !!t.simulation).length,
    scripted: tests.filter(t => !t.simulation).length,
    all_have_input_or_goal: tests.every(t => !!(t.turns?.[0]?.input || t.expect?.goal)),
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

/** Save the whole conversation as a simulated test with this goal. */
export async function playgroundSaveConversation(sc: Scenario, goal: string) {
  const page = sc.page;
  await page.getByRole('button', { name: 'Save the conversation as a test' }).click();
  const dlg = saveDrawer(page);
  await waitExtracted(sc);
  await dlg.getByRole('textbox', { name: /^Goal/ }).fill(goal);
  const sim = simulationSwitch(page);
  if (!(await sim.isChecked())) await sim.check();
  await sc.checkpoint('save conversation drawer');
  await dlg.getByRole('button', { name: 'Create Test' }).click();
  await expect(dlg).toBeHidden({ timeout: 30_000 });
}

/** "Save as test, up to this turn" on user message n, every turn sent again: a scripted test whose
 *  last reply is the expected response. Returns that test. */
export async function playgroundSaveUpToTurn(sc: Scenario, n: number) {
  const page = sc.page;
  const before = new Date(Date.now() - 5_000).toISOString();
  await page.getByRole('button', { name: 'Save as test, up to this turn' }).nth(n).click();
  const dlg = saveDrawer(page);
  await waitExtracted(sc);
  await dlg.getByRole('radio', { name: /^Send every turn again/ }).check();
  const sim = simulationSwitch(page);
  if (await sim.isChecked().catch(() => false)) await sim.uncheck();
  await sc.checkpoint('save up to this turn');
  await dlg.getByRole('button', { name: 'Create Test' }).click();
  await expect(dlg).toBeHidden({ timeout: 30_000 });
  return rows((await sc.api('GET', '/tests/?limit=20&sort_by=created_at&sort_order=desc')).body)
    .find((t: any) => (t.turns ?? []).length === n + 1 && !t.simulation && String(t.created_at) >= before);
}

// ------------------------------------------------------------------ explorer (T8)

export async function explorerPageFacts(sc: Scenario, testSetId: string, inputs: string[]) {
  const page = sc.page;
  await page.goto(`/explorer/${testSetId}`);
  await page.waitForLoadState('networkidle').catch(() => undefined);
  await page.waitForTimeout(3000);
  await sc.checkpoint('explorer');
  const body = await page.getByRole('main').innerText().catch(() => '');
  return Object.fromEntries(inputs.map(i => [clean(i).slice(0, 60), body.includes(i.slice(0, 40))]));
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

/** In the tests list, select one row per "Runs as" value; report whether "Assign to Test Set" is
 *  allowed and, when `offeredSet` is given, whether the assign drawer offers that set. */
export async function assignAllowedForSelection(sc: Scenario, runsAs: ('Scripted' | 'Simulated')[], offeredSet?: string) {
  const page = sc.page;
  await page.goto('/tests');
  await expect(page.getByRole('textbox', { name: 'Search tests…' })).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(2500);
  await page.getByRole('switch', { name: 'Select tests' }).click();
  const rowsLoc = page.getByRole('grid').getByRole('rowgroup').last().getByRole('row');
  for (const t of runsAs) {
    await rowsLoc.filter({ has: page.getByRole('gridcell', { name: t, exact: true }) }).first().getByRole('checkbox').first().click();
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
