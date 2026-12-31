/* MUI and metric-editor helpers shared by the metric scenarios. */
import { expect, type Locator, type Page } from '@playwright/test';

/** A MUI Select or Autocomplete combobox: open it and pick an option. */
export async function choose(scope: Page | Locator, combobox: string | RegExp, option: string | RegExp) {
  const page = 'page' in scope ? (scope as Locator).page() : (scope as Page);
  await scope.getByRole('combobox', { name: combobox, exact: typeof combobox === 'string' }).first().click();
  await page.getByRole('option', { name: option, exact: typeof option === 'string' }).first().click();
}

export const builder = (page: Page) => page.getByTestId('metric-target-builder');

/** The Target section: "What should this metric judge?" is a segmented control (Each turn | The
 *  whole conversation | A step inside your agent); a step then asks its kind (Tool call | ...). */
const MAIN_SEGMENTS: Record<string, string> = { 'Each turn': 'Each turn', 'The whole conversation': 'The whole conversation' };
const STEP_KINDS: Record<string, string> = {
  'Each tool call': 'Tool call',
  'Each retrieval': 'Retrieval',
  'Each model call': 'Model call',
};

const pressed = async (button: Locator) => (await button.getAttribute('aria-pressed')) === 'true';

export async function startFrom(page: Page, target: string) {
  const choice = builder(page).getByTestId('target-choice');
  if (MAIN_SEGMENTS[target]) {
    const seg = choice.getByRole('button', { name: MAIN_SEGMENTS[target], exact: true });
    if (!(await pressed(seg))) await seg.click();
    return;
  }
  const kind = STEP_KINDS[target];
  if (!kind) throw new Error(`startFrom: unknown target ${target}`);
  const step = choice.getByRole('button', { name: 'A step inside your agent', exact: true });
  if (!(await pressed(step))) await step.click();
  const seg = builder(page).getByTestId('target-step-kind').getByRole('button', { name: kind, exact: true });
  if (!(await pressed(seg))) await seg.click();
}

/** Open "Check against recent traces", wait for the preview to settle, return its text. */
export async function previewText(page: Page, timeout = 30_000) {
  const toggle = page.getByTestId('target-matches-toggle');
  if ((await toggle.getAttribute('aria-expanded')) !== 'true') await toggle.click();
  const panel = page.getByTestId('target-preview');
  await expect(panel).toBeVisible({ timeout });
  await expect(panel).not.toHaveAttribute('aria-busy', 'true', { timeout });
  return (await panel.innerText()).replace(/\s+/g, ' ');
}

export async function toast(page: Page, text: string | RegExp, timeout = 20_000) {
  const t = page.getByText(text).first();
  await expect(t).toBeVisible({ timeout });
  return (await t.innerText()).replace(/\s+/g, ' ');
}

/** One chip in a section of an open filter drawer. Sections can share chip names. */
export const filterChip = (drawer: Locator, section: string, chip: string) =>
  drawer.getByRole('button', { name: section, exact: true }).locator('..').getByRole('button', { name: chip, exact: true });

/** Open a list's filter drawer, press one chip and apply it. */
export async function filterBy(page: Page, section: string, chip: string) {
  await page.getByRole('button', { name: /^Filters/ }).first().click();
  const drawer = page.getByRole('dialog', { name: 'Filter' });
  await filterChip(drawer, section, chip).click();
  await drawer.getByRole('button', { name: 'Apply', exact: true }).click();
  await expect(drawer).toBeHidden();
}

/** Name textbox on the new-metric form (the first one; the builder has its own). */
export const nameBox = (page: Page) => page.getByRole('textbox', { name: 'Name', exact: true }).first();

/** `text` for a RegExp that matches it as written. */
export const escaped = (text: string) => text.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
