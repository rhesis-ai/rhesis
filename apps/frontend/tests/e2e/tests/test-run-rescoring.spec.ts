import { test, expect, type Page } from '@playwright/test';
import { TestRunsPage } from '../pages/TestRunsPage';
import { seedCompletedTestRun } from '../helpers/TestRunSeedHelper';
import { openDrawer } from '../helpers/CrudHelper';

/**
 * Test Run re-scoring (re-run with "Reuse Outputs") tests.
 *
 * Covers: D1.12 (open RerunTestRunDrawer, select Reuse Outputs, verify new run created).
 * The stack can't execute a run, so each test seeds a finished one through the API
 * and opens it by name. The spec used to look for whatever happened to be in the
 * list and skip when it found nothing, which left all three passing without running.
 */
test.describe('Test Runs — re-scoring @crud', () => {
  let runName: string;

  test.beforeEach(async ({ page }) => {
    const runsPage = new TestRunsPage(page);
    await runsPage.goto();
    runName = await seedCompletedTestRun(page);
    await page.reload();
    await runsPage.expectLoaded();
  });

  /** Opens the seeded run, then its re-run drawer through Run again's Change settings. */
  async function openRerunDrawer(page: Page) {
    await new TestRunsPage(page).openRun(runName);
    // Exactly the Fab's aria-label: the dialog's own button has the same name.
    await page.getByRole('button', { name: 'Run again', exact: true }).click();
    await page
      .getByRole('dialog')
      .getByRole('button', { name: 'Change settings' })
      .click();
    const drawer = openDrawer(page);
    await expect(drawer).toBeVisible({ timeout: 10_000 });
    return drawer;
  }

  /** "Reuse Outputs" is an option of the Scoring Target select, not a radio. */
  async function chooseReuseOutputs(
    page: Page,
    drawer: ReturnType<typeof openDrawer>
  ) {
    const target = drawer.getByRole('combobox', { name: /scoring target/i });
    await expect(target).toBeVisible({ timeout: 10_000 });
    await target.click();
    await page.getByRole('option', { name: /reuse outputs/i }).click();
    await expect(target).toContainText(/reuse outputs/i);
  }

  test('can open the Re-run drawer on a test run detail page', async ({
    page,
  }) => {
    await openRerunDrawer(page);
    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );
  });

  test('can select "Reuse Outputs" in the re-run drawer', async ({ page }) => {
    const drawer = await openRerunDrawer(page);
    await chooseReuseOutputs(page, drawer);

    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );
    // Close without submitting, so this test leaves no run behind.
    await page.keyboard.press('Escape');
  });

  test('submitting re-run creates a new test run entry', async ({ page }) => {
    // Newest first, so the run just seeded leads the list until this submit
    // puts its own in front of it.
    const firstRow = page.locator('[role="row"]').nth(1);
    await expect(firstRow).toContainText(runName);

    const drawer = await openRerunDrawer(page);

    // Left on fresh outputs. The seeded run has results for two tests while its
    // test set holds more, so the drawer refuses to reuse them. Choosing reuse
    // is covered by the test above.

    // Preflight pings the endpoint and model, which E2E can't reach, so leaving
    // it on stops the drawer on the checks instead of starting the re-run.
    await drawer.getByRole('button', { name: /more options/i }).click();
    await drawer.getByLabel(/run preflight checks/i).uncheck();

    await drawer.getByRole('button', { name: /re.?run tests/i }).click();
    await expect(drawer).toBeHidden({ timeout: 20_000 });

    // The submitted run now leads the list, and it is Queued because nothing
    // executes here. Both assertions are about the first row, so a Queued run
    // another spec left in the shard cannot stand in for this one.
    const runsPage = new TestRunsPage(page);
    await runsPage.goto();
    await runsPage.expectLoaded();
    await expect(firstRow).not.toContainText(runName, { timeout: 15_000 });
    await expect(firstRow).toContainText(/queued/i);
  });
});
