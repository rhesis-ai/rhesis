/* Results and analysis (A1-A9): the result drawer, run grid, comparison, annotations, insights,
 * CSV export, the endpoint report, re-score and saved reports. */
import { expect, type Page } from '@playwright/test';
import fs from 'fs';
import { Scenario, clean, seed } from '../fixture';
import { createSet, metric, question } from './common';
import { runDrawerSetup, runSetByApi } from './running';
import { filterBy } from './ui';

export const RULES = () => [metric('M3'), metric('M4')];

/** Run a set on E1 by API with rule metrics only (deterministic), wait, return the run id. */
export async function freshRuleRun(sc: Scenario, testSetId: string, metrics = RULES()): Promise<string> {
  const id = await runSetByApi(sc, testSetId, seed.endpoints.E1, { metrics });
  await sc.waitForRun(id);
  return id;
}

/** Open the Tests tab of a run and the result row whose text matches. */
export async function openResultRow(sc: Scenario, runId: string, text: RegExp) {
  const page = sc.page;
  await page.goto(`/test-runs/${runId}?tab=linked_entities`);
  const grid = page.getByRole('grid');
  await expect(grid).toBeVisible({ timeout: 60_000 });
  const row = grid.getByRole('row').filter({ hasText: text }).first();
  await expect(row).toBeVisible({ timeout: 30_000 });
  await row.click();
  await expect(page.getByRole('tablist', { name: 'test detail tabs' })).toBeVisible();
  await page.waitForTimeout(1500);
}

const drawer = (page: Page) => page.getByRole('dialog').filter({ has: page.getByRole('tablist', { name: 'test detail tabs' }) });

async function panel(page: Page, tab: string) {
  await drawer(page).getByRole('tab', { name: tab }).click();
  await page.waitForTimeout(1200);
  return drawer(page).getByRole('tabpanel', { name: tab });
}

/** What the result drawer shows for one result: tabs, messages, checks and the evaluation panel. */
export async function resultView(sc: Scenario, runId: string, text: RegExp) {
  await openResultRow(sc, runId, text);
  const page = sc.page;
  const tabs = (await drawer(page).getByRole('tab').allInnerTexts()).map(clean);
  const conv = await panel(page, 'Conversation');
  const convText = clean(await conv.innerText());
  const out = {
    tabs,
    messages: await conv.getByRole('heading', { name: /^Turn \d+$/ }).count(),
    checks_line: convText.match(/\d+ of \d+ checks? passed/)?.[0] ?? null,
    listed_metrics: (await conv.getByRole('listitem').allInnerTexts()).map(clean).sort(),
    has_override: await conv.getByRole('button', { name: 'Override' }).isVisible().catch(() => false),
  };
  const ev = await panel(page, 'Evaluation');
  const evText = clean(await ev.innerText());
  await sc.checkpoint('result view');
  return { ...out, evaluation_headings: (await ev.getByRole('heading').allInnerTexts()).map(clean), scores_shown: (evText.match(/Score \d+\.\d+ · threshold \d+\.\d+/g) ?? []).length };
}

/** A5b: the run grid filtered by whether a test has a simulation: rows per choice. */
export async function gridSimulationFilter(sc: Scenario, runId: string) {
  const page = sc.page;
  const out: Record<string, number> = {};
  for (const chip of ['Simulated', 'Scripted']) {
    await page.goto(`/test-runs/${runId}?tab=linked_entities`);
    const grid = page.getByRole('grid');
    await expect(grid.getByRole('row').nth(1)).toBeVisible({ timeout: 60_000 });
    await filterBy(page, 'Tests', chip);
    await page.waitForTimeout(1500);
    out[chip] = await grid.getByRole('rowgroup').last().getByRole('row').count();
  }
  await sc.checkpoint('simulation filter');
  return out;
}

/** A2: run grid status filter and pagination facts. */
export async function gridFacts(sc: Scenario, runId: string) {
  const page = sc.page;
  await page.goto(`/test-runs/${runId}?tab=linked_entities`);
  const grid = page.getByRole('grid');
  await expect(grid).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(1500);
  const bodyRows = async () => grid.getByRole('rowgroup').last().getByRole('row').count();
  const out: Record<string, any> = {};
  for (const f of ['All', 'Passed', 'Failed']) {
    await page.getByRole('button', { name: f, exact: true }).click();
    await page.waitForTimeout(1500);
    out[`filter.${f}.rows`] = await bodyRows();
  }
  await page.getByRole('button', { name: 'All', exact: true }).click();
  await page.waitForTimeout(1000);
  const footer = page.getByText(/^\d+[–-]\d+ of \d+$/).first();
  out['pagination.label'] = clean(await footer.innerText().catch(() => 'none'));
  const next = page.getByRole('button', { name: /next page/i }).first();
  if (await next.isEnabled().catch(() => false)) {
    await next.click();
    await page.waitForTimeout(1500);
    out['pagination.page2.label'] = clean(await footer.innerText().catch(() => 'none'));
    out['pagination.page2.rows'] = await bodyRows();
  }
  await sc.checkpoint('grid');
  return out;
}

/** A2: a 30-test set with one finished rule run. */
export async function paginationRun(sc: Scenario): Promise<string> {
  const tests = Array.from({ length: 30 }, (_, i) => question(`A2 question ${String(i + 1).padStart(2, '0')}: what is your refund policy?`));
  const set = await createSet(sc, `A2 Pagination set ${Date.now().toString(36)}`, tests);
  return freshRuleRun(sc, set, [metric('M3')]);
}

/** A3: the comparison view between two runs. */
export async function compareRuns(sc: Scenario, currentRunId: string, baselineRunId: string) {
  const page = sc.page;
  await page.goto(`/test-runs/${currentRunId}/compare?baseline=${baselineRunId}`);
  await expect(page.getByRole('combobox', { name: 'Select baseline run' })).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(2000);
  const body = clean(await page.locator('body').innerText());
  const count = (label: string) => Number(body.match(new RegExp(`${label} \\((\\d+)\\)`))?.[1] ?? -1);
  await sc.checkpoint('comparison');
  return {
    improved: count('Improved'),
    regressed: count('Regressed'),
    unchanged: count('Unchanged'),
    pass_rates: body.match(/Pass rate: \d+%/g) ?? [],
    verdict_pairs: (body.match(/(Passed|Failed|Error|Pending) \(\d+\/\d+\)/g) ?? []).length,
  };
}

/** A4: override a result's verdict in the drawer (Override opens Add annotation). */
export async function overrideVerdict(sc: Scenario, runId: string, text: RegExp, verdict: 'Pass' | 'Fail', comment: string) {
  await openResultRow(sc, runId, text);
  const page = sc.page;
  await drawer(page).getByRole('button', { name: 'Override' }).click();
  await page.getByRole('button', { name: 'Add annotation' }).click();
  const form = page.getByRole('dialog').filter({ hasText: 'Add Annotation' });
  await form.getByRole('button', { name: verdict, exact: true }).click();
  await form.getByRole('textbox').fill(comment);
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(form).toBeHidden({ timeout: 30_000 });
  await page.waitForTimeout(1500);
  const text2 = clean(await (await panel(page, 'Annotations')).innerText());
  await sc.checkpoint('override saved');
  return { conflict_shown: /Conflict Detected/.test(text2), comment_shown: text2.includes(comment) };
}

/** A4: annotate a result from the grid's Annotate button. Returns the row's cells after. */
export async function annotateFromGrid(sc: Scenario, runId: string, text: RegExp, verdict: 'Pass' | 'Fail', comment: string) {
  const page = sc.page;
  await page.goto(`/test-runs/${runId}?tab=linked_entities`);
  const grid = page.getByRole('grid');
  await expect(grid).toBeVisible({ timeout: 60_000 });
  const row = grid.getByRole('row').filter({ hasText: text }).first();
  // The actions cell reports itself as covering its own button (MUI tooltip clone), so dispatch the click.
  await row.locator('[data-field="actions"]').getByRole('button', { name: 'Annotate', exact: true }).dispatchEvent('click');
  const form = page.getByRole('dialog').filter({ hasText: 'Add Annotation' });
  const add = page.getByRole('button', { name: 'Add annotation' });
  await expect(form.or(add).first()).toBeVisible({ timeout: 20_000 });
  if (!(await form.isVisible().catch(() => false))) await add.click();
  await form.getByRole('button', { name: verdict, exact: true }).click();
  await form.getByRole('textbox').fill(comment);
  await form.getByRole('button', { name: 'Save' }).click();
  await expect(form).toBeHidden({ timeout: 30_000 });
  await page.keyboard.press('Escape');
  await page.goto(`/test-runs/${runId}?tab=linked_entities`);
  await expect(grid).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(1500);
  const cells = await grid.getByRole('row').filter({ hasText: text }).first().getByRole('gridcell').allInnerTexts();
  await sc.checkpoint('annotated');
  return cells.map(clean).filter(Boolean);
}

/** A5: the filters the insights page offers. */
export async function insightsFilterLabels(sc: Scenario) {
  const page = sc.page;
  await page.goto('/insights');
  await page.getByRole('button', { name: /^Filters/ }).click();
  const dlg = page.getByRole('dialog').filter({ hasText: 'Filter' }).last();
  await expect(dlg).toBeVisible();
  const ep = dlg.getByRole('combobox', { name: 'Endpoint' });
  await ep.click();
  await page.getByRole('option', { name: /^Support REST \(full mapping\)/ }).first().click();
  await page.waitForTimeout(2000);
  const sections = (await dlg.getByRole('button').allInnerTexts()).map(clean).filter(t => t && !/^(close|Reset|Apply|Always|1D|7D|1M|3M|Show all|Show less)$/.test(t));
  await sc.checkpoint('insights filters');
  await page.keyboard.press('Escape');
  return sections;
}

/** A5: an insights query through the API. */
export async function insightsQuery(sc: Scenario, q: Record<string, any>) {
  const r = await sc.api('POST', '/insights/query', { q: { entity: 'test_result', measures: ['count', 'passed', 'failed', 'error_count'], ...q } });
  const data = r.body?.q?.rows ?? r.body?.q?.data ?? r.body?.q ?? r.body;
  const list = Array.isArray(data) ? data : data?.rows ?? data?.data ?? [];
  return {
    status: r.status,
    rows: (list as any[]).map(row => Object.fromEntries(Object.entries(row).filter(([k]) => !/(_id|^id|period)$/.test(k)).sort(([a], [b]) => a.localeCompare(b)))),
  };
}

/** A6: export a run as CSV through the page's button; columns and row count. */
export async function exportCsv(sc: Scenario, runId: string) {
  const page = sc.page;
  await page.goto(`/test-runs/${runId}`);
  const [dl] = await Promise.all([page.waitForEvent('download', { timeout: 60_000 }), page.getByRole('button', { name: 'Download results' }).click()]);
  const lines = parseCsv(fs.readFileSync((await dl.path())!, 'utf8'));
  return { filename_ext: (dl.suggestedFilename().split('.').pop() ?? '').toLowerCase(), columns: lines[0] ?? [], rows: Math.max(0, lines.length - 1) };
}

function parseCsv(text: string): string[][] {
  const out: string[][] = [];
  let row: string[] = [];
  let cell = '';
  let q = false;
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (q) {
      if (c === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (c === '"') q = false; else cell += c;
    } else if (c === '"') q = true;
    else if (c === ',') { row.push(cell); cell = ''; } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i++;
      row.push(cell); cell = '';
      if (row.some(x => x !== '')) out.push(row);
      row = [];
    } else cell += c;
  }
  if (cell || row.length) { row.push(cell); out.push(row); }
  return out;
}

/** A7: the endpoint page's "What this endpoint reports" panel. */
export async function endpointReport(sc: Scenario, endpointId: string) {
  const page = sc.page;
  await page.goto(`/endpoints/${endpointId}?tab=overview`);
  await expect(page.getByRole('heading', { name: 'What this endpoint reports' })).toBeVisible({ timeout: 60_000 });
  const table = page.getByRole('table', { name: 'Span kinds in recent traces' });
  // The panel says "Reading recent traces" while it loads, which can take long on a busy machine.
  await expect(page.getByText('Reading recent traces')).toHaveCount(0, { timeout: 120_000 }).catch(() => undefined);
  await page.waitForTimeout(3000);
  await sc.checkpoint('endpoint report');
  if (!(await table.isVisible().catch(() => false))) return { table: false, kinds: [] as string[], reported_keys: [] as string[] };
  const main = clean(await page.locator('main').innerText());
  const reported = main.match(/Reported keys (.*?)(?: [A-Z][a-z]+ [a-z]|$)/)?.[1] ?? '';
  return {
    table: true,
    kinds: (await table.getByRole('rowheader').allInnerTexts()).map(clean).sort(),
    reported_keys: reported.split(' ').filter(k => k.startsWith('rhesis.')).sort(),
  };
}

/** A8: re-score a run from its page: Run again, Change settings, new metrics, reuse outputs. */
export async function rescoreRunInUi(sc: Scenario, runId: string, metrics: string[]): Promise<string> {
  const page = sc.page;
  await page.goto(`/test-runs/${runId}`);
  await page.getByRole('button', { name: 'Run again', exact: true }).click();
  await page.getByRole('dialog', { name: 'Run again' }).getByRole('button', { name: 'Change settings' }).click();
  const dlg = page.getByRole('dialog');
  await expect(dlg.getByText('Re-run Tests').first()).toBeVisible();
  for (const b of await dlg.getByRole('button', { name: /^Remove / }).all()) await b.click();
  await runDrawerSetup(page, { metrics });
  await dlg.getByRole('combobox', { name: 'Scoring Target' }).click();
  await page.getByRole('option', { name: /^Reuse Outputs/ }).click();
  await sc.checkpoint('re-score drawer');
  const before = page.url();
  await dlg.getByRole('button', { name: /^Re-run Tests$|^Re-score/ }).last().click();
  await page.waitForURL(u => u.toString() !== before && /test-runs\/[0-9a-f-]{36}/.test(u.toString()), { timeout: 60_000 }).catch(() => undefined);
  return page.url().match(/test-runs\/([0-9a-f-]{36})/)?.[1] ?? '';
}

/** A9: the saved report page and its API numbers. */
export async function openReport(sc: Scenario, reportId: string) {
  const page = sc.page;
  await page.goto(`/reports/${reportId}`);
  await expect(page.getByRole('heading', { level: 1 })).toBeVisible({ timeout: 60_000 });
  await page.waitForTimeout(2000);
  const main = clean(await page.locator('main').innerText());
  const api = (await sc.api('GET', `/reports/${reportId}`)).body;
  await sc.checkpoint('report');
  return {
    title: clean(api?.title),
    totals: api?.metrics?.totals ?? {},
    runs: (api?.metrics?.runs ?? []).map((r: any) => ({ results: r.results, pass_rate: r.pass_rate, status: r.status })),
    rendered_pass_rate: main.match(/Pass rate (\d+(\.\d+)?%)/)?.[1] ?? null,
    rendered_sections: (await page.locator('main').getByRole('heading', { level: 2 }).allInnerTexts()).map(clean),
  };
}
