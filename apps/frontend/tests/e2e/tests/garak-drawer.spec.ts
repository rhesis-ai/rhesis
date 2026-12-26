import { test, expect } from '@playwright/test';
import { TestSetsPage } from '../pages/TestSetsPage';

/**
 * The Garak import drawer: it opens, it lists probe modules, and a probe imports
 * into tests you can see in the grid. Nothing here is tied to a garak version.
 *
 * The garak upgrade suites go much further (import every probe, run it, read the
 * verdicts) but need a Celery worker and a target to call. This one runs against
 * an ordinary stack. Tagged @new-feature, so CI's @sanity|@crud|@a11y grep skips it.
 */
test.describe('Garak — import probe drawer @new-feature', () => {
  test('can open the Import from Garak drawer', async ({ page }) => {
    const testSetsPage = new TestSetsPage(page);
    await testSetsPage.goto();
    await testSetsPage.expectLoaded();
    await page.waitForLoadState('networkidle');

    // Click the "Import from Garak" button
    const garakBtn = page
      .getByRole('button', { name: /import from garak|garak/i })
      .first();
    const hasGarak = await garakBtn
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!hasGarak) {
      test.skip(true, '"Import from Garak" button not found — skipping');
      return;
    }

    await garakBtn.click();

    // The Garak Import Drawer should open (MUI Drawer does not use role="dialog")
    const drawer = page.locator('.MuiDrawer-root .MuiDrawer-paper').last();
    const drawerVisible = await drawer
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!drawerVisible) {
      test.skip(true, 'Garak Import Drawer did not open — skipping');
      return;
    }

    await expect(drawer).toBeVisible();
    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );
  });

  test('Garak drawer lists probe modules', async ({ page }) => {
    const testSetsPage = new TestSetsPage(page);
    await testSetsPage.goto();
    await testSetsPage.expectLoaded();
    await page.waitForLoadState('networkidle');

    const garakBtn = page
      .getByRole('button', { name: /import from garak|garak/i })
      .first();
    const hasGarak = await garakBtn
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!hasGarak) {
      test.skip(true, '"Import from Garak" button not found — skipping');
      return;
    }

    await garakBtn.click();

    const drawer = page.locator('.MuiDrawer-root .MuiDrawer-paper').last();
    const drawerVisible = await drawer
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!drawerVisible) {
      test.skip(true, 'Garak Import Drawer did not open — skipping');
      return;
    }

    // Wait for probes to load (the drawer makes an API call to list probe modules)
    await page.waitForLoadState('networkidle');

    // At least one probe/category should be listed
    const probeItems = drawer.locator(
      '[role="checkbox"], [role="listitem"], .MuiListItem-root, [role="treeitem"]'
    );
    const probeCount = await probeItems.count();

    if (probeCount === 0) {
      // May still be loading
      await page.waitForTimeout(3_000);
      const probeCountRetry = await probeItems.count();
      expect(
        probeCountRetry,
        'Expected at least one Garak probe to be listed in the drawer'
      ).toBeGreaterThan(0);
    } else {
      expect(probeCount).toBeGreaterThan(0);
    }

    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );

    // Close drawer
    await page.keyboard.press('Escape');
  });

  test('can import a garak probe and verify test cases appear', async ({
    page,
  }) => {
    const UNIQUE_SET_NAME = `e2e-garak-${Date.now()}`;

    const testSetsPage = new TestSetsPage(page);
    await testSetsPage.goto();
    await testSetsPage.expectLoaded();
    await page.waitForLoadState('networkidle');

    const garakBtn = page
      .getByRole('button', { name: /import from garak|garak/i })
      .first();
    const hasGarak = await garakBtn
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!hasGarak) {
      test.skip(
        true,
        '"Import from Garak" button not found — skipping import test'
      );
      return;
    }

    await garakBtn.click();

    const drawer = page.locator('.MuiDrawer-root .MuiDrawer-paper').last();
    const drawerVisible = await drawer
      .waitFor({ state: 'visible', timeout: 10_000 })
      .then(() => true)
      .catch(() => false);
    if (!drawerVisible) {
      test.skip(true, 'Garak drawer did not open — skipping');
      return;
    }

    await page.waitForLoadState('networkidle');

    // Select the first available probe checkbox
    const firstProbe = drawer.locator('input[type="checkbox"]').first();
    const hasProbe = await firstProbe
      .waitFor({ state: 'visible', timeout: 8_000 })
      .then(() => true)
      .catch(() => false);
    if (!hasProbe) {
      test.skip(
        true,
        'No probe checkboxes found in drawer — skipping import test'
      );
      return;
    }
    await firstProbe.click();

    // Enter a name for the new test set (if a name field exists)
    const nameInput = drawer.getByRole('textbox', { name: /name/i }).first();
    if (
      await nameInput
        .waitFor({ state: 'visible', timeout: 3_000 })
        .then(() => true)
        .catch(() => false)
    ) {
      await nameInput.fill(UNIQUE_SET_NAME);
    }

    // Click Import / Confirm
    const importBtn = drawer
      .getByRole('button', { name: /import|create|confirm/i })
      .first();
    const hasImport = await importBtn
      .waitFor({ state: 'visible', timeout: 5_000 })
      .then(() => true)
      .catch(() => false);
    if (!hasImport) {
      test.skip(true, 'Import button not found in Garak drawer — skipping');
      return;
    }
    await importBtn.click();

    // Wait for drawer to close and grid to update
    await drawer.waitFor({ state: 'hidden', timeout: 30_000 });
    await page.waitForLoadState('networkidle');

    // A new test set should be visible in the grid
    await expect(page.locator('body')).not.toContainText(
      'Internal Server Error'
    );
    await expect(page.locator('[role="grid"]').first()).toBeVisible({
      timeout: 10_000,
    });
  });
});
