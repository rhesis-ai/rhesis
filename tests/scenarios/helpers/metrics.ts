/* Metrics (X1-X6): the metric editor, cards and attaching metrics. */
import { expect } from '@playwright/test';
import { Scenario, clean, rows } from '../fixture';
import { choose, nameBox, previewText, startFrom, toast } from './ui';

export type RuleMetricSpec = { name: string; field: string; operator: string; value: string; target: string };
export type JudgeMetricSpec = { name: string; prompt: string; compareWith?: string; min: string; max: string; threshold: string; target: string };

export async function findMetric(sc: Scenario, name: string) {
  const m = rows((await sc.api('GET', `/metrics/?$filter=name eq '${name.replace(/'/g, "''")}'&limit=5`)).body)[0];
  return m ? (await sc.api('GET', `/metrics/${m.id}`)).body : undefined;
}

/** What the stored metric says. */
export function storedMetricFacts(m: any) {
  if (!m) return null;
  return {
    class_name: m.class_name ?? null,
    score_type: m.score_type ?? null,
    threshold: m.threshold ?? null,
    threshold_operator: m.threshold_operator ?? null,
    config: { ...(m.config ?? {}) },
    target_summary: clean(m.target_summary),
  };
}

/** The preview's text depends on recent traffic; only record that it rendered. */
async function previewShown(sc: Scenario) {
  return previewText(sc.page, 45_000).then(t => t.length > 0, () => false);
}

/** New rule metric on the metrics page: Create metric > Rule-based check > Field rule, a target, Create. */
export async function createRuleMetricInUI(sc: Scenario, spec: RuleMetricSpec) {
  const page = sc.page;
  await page.goto('/metrics');
  await page.getByRole('button', { name: 'Create metric', exact: true }).first().click();
  await page.getByRole('menuitem', { name: 'Rule-based check' }).click();
  await expect(page.getByRole('radiogroup', { name: 'Rule' })).toBeVisible();
  await nameBox(page).fill(spec.name);
  await page.getByRole('radio', { name: 'Field rule' }).click();
  await choose(page, 'Field', spec.field);
  await choose(page, 'Operator', spec.operator);
  await page.getByRole('textbox', { name: 'Value', exact: true }).first().fill(spec.value);
  const rule = clean(await page.getByText(/^Passes when /).first().innerText().catch(() => ''));
  await startFrom(page, spec.target);
  const preview = await previewShown(sc);
  await sc.checkpoint('rule metric filled');
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Passes when' }).first()).toBeVisible();
  await page.getByRole('button', { name: 'Create Metric' }).click();
  return { rule_sentence: rule, preview_shown: preview, toast: clean(await toast(page, /Metric created/)) };
}

/** New judge metric on /metrics/new?type=custom-prompt: numeric, a target, Create. */
export async function createJudgeMetricInUI(sc: Scenario, spec: JudgeMetricSpec) {
  const page = sc.page;
  await page.goto('/metrics/new?type=custom-prompt');
  await expect(page.getByRole('textbox', { name: 'Evaluation Prompt' })).toBeVisible({ timeout: 60_000 });
  await nameBox(page).fill(spec.name);
  const prompt = page.getByRole('textbox', { name: 'Evaluation Prompt' });
  await prompt.fill(spec.prompt);
  if (spec.compareWith) {
    // Typed, not filled: the list of values opens on the key press.
    await prompt.press('End');
    await prompt.pressSequentially(` @${spec.compareWith}`, { delay: 30 });
    await page.getByRole('option', { name: spec.compareWith }).first().click();
    await expect(prompt).toHaveValue(new RegExp(`@${spec.compareWith}`));
  }
  await page.getByRole('button', { name: 'Numeric', exact: true }).click();
  await page.getByRole('spinbutton', { name: 'Minimum Score' }).fill(spec.min);
  await page.getByRole('spinbutton', { name: 'Maximum Score' }).fill(spec.max);
  await page.getByRole('spinbutton', { name: 'Threshold Value' }).fill(spec.threshold);
  await startFrom(page, spec.target);
  const preview = await previewShown(sc);
  await sc.checkpoint('judge metric filled');
  await page.getByRole('button', { name: 'Next', exact: true }).click();
  await page.getByRole('button', { name: 'Create Metric' }).click();
  return { preview_shown: preview, toast: clean(await toast(page, /Metric created/)) };
}

/** The metric card on the metrics list: its subtitle line. */
export async function metricCardLine(sc: Scenario, name: string) {
  const page = sc.page;
  await page.goto('/metrics');
  await page.getByPlaceholder('Search metrics...').fill(name);
  const card = page.getByTestId('entity-card').filter({ hasText: name }).first();
  await expect(card).toBeVisible({ timeout: 30_000 });
  return clean(await card.getByTestId('entity-card-subtitle').innerText().catch(() => ''));
}

/** Add a metric to a test set from the set page's Metrics section. Returns the section text. */
export async function addMetricToSetInUI(sc: Scenario, testSetId: string, metric: string) {
  const page = sc.page;
  await page.goto(`/test-sets/${testSetId}`);
  const section = page.locator('.MuiPaper-root', { has: page.getByRole('heading', { name: 'Metrics', exact: true }) }).first();
  await expect(section).toBeVisible({ timeout: 60_000 });
  await section.getByRole('button', { name: 'Add Metric' }).click();
  await page.getByPlaceholder('Search metrics...').last().fill(metric);
  await page.getByText(metric, { exact: true }).last().click();
  await expect(section.getByText(metric, { exact: true }).first()).toBeVisible({ timeout: 20_000 });
  return clean(await section.innerText());
}
