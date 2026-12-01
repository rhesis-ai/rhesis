import { test, expect, type Page } from '@playwright/test';
import { TestRunsPage } from '../pages/TestRunsPage';
import { expectOpenDrawerTitle, openDrawer } from '../helpers/CrudHelper';

/**
 * Test Run creation flow tests.
 *
 * Covers: D1.2 (create test run drawer) and the new Queued status chip (#1415).
 * Quick Start seeds one test set and one endpoint, which is all the drawer needs.
 * UI lookups assert rather than skip: `isVisible({ timeout })` doesn't wait, so
 * the old checks skipped whenever the drawer hadn't finished rendering.
 */

/** Selects the first option of a labeled combobox inside the drawer. */
async function selectDrawerCombo(page: Page, labelPattern: RegExp) {
  const combo = openDrawer(page).getByRole('combobox', { name: labelPattern });
  await combo.click();
  await page.getByRole('option').first().click();
}

/**
 * Quick Start seeds a single endpoint, so the drawer picks it and folds the
 * "Run against" section; there is no endpoint to choose.
 */
async function expectEndpointPicked(page: Page) {
  await expect(
    openDrawer(page).getByRole('button', { name: /run against/i })
  ).toHaveAttribute('aria-expanded', 'false', { timeout: 10_000 });
}

/**
 * Opens the Create Test Run drawer, picks the seeded test set and checks the endpoint.
 *
 * Preflight pings the endpoint and model, which E2E can't reach, so a run that
 * keeps it on stops on the checks instead of starting. Tests that want the run
 * itself turn it off, which is the drawer's own option for that case; the
 * preflight tests below pass `preflight: true` to stop there on purpose.
 */
async function openAndFillCreateTestRunDrawer(
  page: Page,
  { preflight = false }: { preflight?: boolean } = {}
) {
  const runsPage = new TestRunsPage(page);
  await runsPage.goto();
  await runsPage.expectLoaded();

  await page
    .getByRole('button', { name: /^new test run$/i })
    .first()
    .click();
  const drawer = openDrawer(page);
  await expect(drawer).toBeVisible({ timeout: 10_000 });

  await selectDrawerCombo(page, /test set/i);
  await expectEndpointPicked(page);

  if (!preflight) {
    await drawer.getByRole('button', { name: /more options/i }).click();
    await drawer.getByLabel(/run preflight checks/i).uncheck();
  }
  return drawer;
}

test.describe('Test Runs — creation @crud', () => {
  test('can open the Create Test Run drawer', async ({ page }) => {
    const runsPage = new TestRunsPage(page);
    await runsPage.goto();
    await runsPage.expectLoaded();

    await page
      .getByRole('button', { name: /^new test run$/i })
      .first()
      .click();

    const drawer = openDrawer(page);
    await expect(drawer).toBeVisible({ timeout: 10_000 });
    await expect(
      drawer.getByRole('combobox', { name: /test set/i })
    ).toBeVisible();
    await expectEndpointPicked(page);
    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );
  });

  test('can fill and submit the Create Test Run drawer', async ({ page }) => {
    const drawer = await openAndFillCreateTestRunDrawer(page);

    const submitBtn = drawer.getByRole('button', { name: /^execute now$/i });
    await expect(submitBtn).toBeEnabled({ timeout: 10_000 });
    await submitBtn.click();

    // The drawer closing means the API accepted the run.
    await expect(drawer).toBeHidden({ timeout: 20_000 });
    await expect(page.locator('[role="row"]').nth(1)).toBeVisible({
      timeout: 15_000,
    });
  });

  test('newly created test run shows a valid status chip', async ({ page }) => {
    const drawer = await openAndFillCreateTestRunDrawer(page);

    const submitBtn = drawer.getByRole('button', { name: /^execute now$/i });
    await expect(submitBtn).toBeEnabled({ timeout: 10_000 });
    await submitBtn.click();
    await expect(drawer).toBeHidden({ timeout: 20_000 });

    // No worker runs in E2E, so the run stays queued; any lifecycle status is valid.
    const firstDataRow = page.locator('[role="row"]').nth(1);
    await expect(firstDataRow).toContainText(
      /queued|in progress|running|completed|failed|pending/i,
      { timeout: 15_000 }
    );
  });
});

test.describe('Test Runs — preflight @crud', () => {
  /** Presses Run with preflight left on, which hands the drawer to the checks. */
  async function startChecks(page: Page) {
    const drawer = await openAndFillCreateTestRunDrawer(page, {
      preflight: true,
    });
    const submitBtn = drawer.getByRole('button', { name: /^execute now$/i });
    await expect(submitBtn).toBeEnabled({ timeout: 10_000 });
    await submitBtn.click();
    return drawer;
  }

  test('Run hands the drawer over to the checks', async ({ page }) => {
    const drawer = await startChecks(page);

    await expectOpenDrawerTitle(page, /preflight checks/i);
    // The form gives way to the results rather than being covered by a dialog.
    await expect(
      drawer.getByRole('button', { name: /what to run/i })
    ).toBeHidden();
    await expect(drawer.getByRole('progressbar')).toBeVisible({
      timeout: 10_000,
    });
  });

  test('Back returns to the form with the test set still chosen', async ({
    page,
  }) => {
    const drawer = await startChecks(page);
    await expectOpenDrawerTitle(page, /preflight checks/i);

    await drawer.getByRole('button', { name: /^back$/i }).click();

    await expect(
      drawer.getByRole('button', { name: /what to run/i })
    ).toBeVisible({ timeout: 10_000 });
    // Enabled only once a test set and an endpoint are resolved, so the form
    // came back filled in rather than reset.
    await expect(
      drawer.getByRole('button', { name: /^execute now$/i })
    ).toBeEnabled();
  });

  test('the checks settle and offer a way on', async ({ page }) => {
    // The checks call out to the endpoint and the model before giving up, which
    // takes longer than the 30s this project allows a test by default.
    test.setTimeout(60_000);
    const drawer = await startChecks(page);

    // Nothing here can reach the endpoint or the model, so the checks report
    // trouble. Either verdict leaves the drawer open with the way on named.
    await expect(
      drawer.getByRole('button', {
        name: /^(run checks again|execute anyway|execute)$/i,
      })
    ).toBeVisible({ timeout: 45_000 });
    // The bar fills instead of unmounting, so the panel keeps its height.
    await expect(drawer.getByRole('progressbar')).toHaveAttribute(
      'aria-valuenow',
      '100',
      { timeout: 10_000 }
    );
  });
});
