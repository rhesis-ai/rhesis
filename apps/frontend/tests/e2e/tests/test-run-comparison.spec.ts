import { test, expect, type Page } from '@playwright/test';
import { TestRunsPage } from '../pages/TestRunsPage';

/** Opens the comparison of the first run that has one; false when none has. */
async function openComparison(page: Page): Promise<boolean> {
  const runsPage = new TestRunsPage(page);
  await runsPage.goto();
  await runsPage.expectLoaded();
  await runsPage.waitForContent();
  if (!(await runsPage.hasDataGrid())) return false;
  if ((await page.locator('[role="row"]').count()) < 2) return false;
  await runsPage.clickFirstRow();
  await runsPage.expectDetailPageLoaded();

  const compare = page.getByRole('button', { name: /compare runs/i }).first();
  const visible = await compare
    .waitFor({ state: 'visible', timeout: 10_000 })
    .then(() => true)
    .catch(() => false);
  if (!visible || !(await compare.isEnabled())) return false;
  await compare.click();
  await page.waitForURL(/\/compare/);
  return true;
}

/** Needs two runs of one test set; skips itself otherwise. */
test.describe('Test run comparison @interaction', () => {
  test('opens in the same tab and links back to the run', async ({ page }) => {
    test.skip(!(await openComparison(page)), 'No two runs to compare');

    await expect(page.getByRole('combobox', { name: 'Baseline' })).toBeVisible({
      timeout: 30_000,
    });
    await expect(page).toHaveURL(/baseline=/);
    expect(page.context().pages()).toHaveLength(1);

    await page
      .getByRole('navigation', { name: /breadcrumb/i })
      .getByRole('link')
      .last()
      .click();
    await expect(page).not.toHaveURL(/\/compare/);
  });

  test('lists the tests and the numbers of both runs', async ({ page }) => {
    test.skip(!(await openComparison(page)), 'No two runs to compare');

    await expect(page.getByRole('combobox', { name: 'Baseline' })).toBeVisible({
      timeout: 30_000,
    });
    await page.getByRole('tab', { name: /^Tests/ }).click();
    await expect(
      page.getByRole('button', { name: /^\d+ tests? / }).first()
    ).toBeVisible();
    await page.getByRole('tab', { name: 'Run details' }).click();
    await expect(page.getByRole('row', { name: /^Pass rate/ })).toBeVisible();
  });
});
