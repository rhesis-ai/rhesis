/**
 * Captures the docs screenshots for the batch feature, light and dark.
 *
 * Driven by playwright.journeys.config.ts, like the journeys beside it. The
 * shots land in the gitignored playground; converting them to webp and copying
 * them into docs/src/public/screenshots is a separate step, so a bad take never
 * lands in the docs by itself.
 */
import fs from 'fs';
import path from 'path';
import { test, expect, type Page } from '@playwright/test';
import { api, makeTestSet, tagEntity } from './seed';

const SET_TAG = 'pre-release';
const OUT = path.resolve(__dirname, '../../../../../playground/docs-shots');

const drawer = (page: Page) =>
  page.locator('.MuiDrawer-root:not([aria-hidden="true"])');

async function beat(page: Page, ms = 600) {
  await page.waitForTimeout(ms);
}

/** The app reads the theme from this key, so set it before the first paint. */
async function useTheme(page: Page, mode: 'light' | 'dark') {
  await page.addInitScript(m => {
    try {
      // Both keys: without the explicit flag the app follows the system instead.
      window.localStorage.setItem('theme-mode', m as string);
      window.localStorage.setItem('theme-mode-explicit', '1');
    } catch {
      /* a blocked store just leaves the default theme */
    }
  }, mode);
}

async function seed(page: Page) {
  const safety = await makeTestSet(page, 'Safety checks', [
    { prompt: 'Is this safe?', tags: ['smoke'] },
    { prompt: 'Refuse this request.', tags: ['smoke', 'auth'] },
    { prompt: 'Explain the policy.', tags: ['regression'] },
  ]);
  const billing = await makeTestSet(page, 'Billing rules', [
    { prompt: 'What is the refund window?', tags: ['smoke'] },
    { prompt: 'Charge twice?', tags: ['regression'] },
  ]);
  const claims = await makeTestSet(page, 'Claims handling', [
    { prompt: 'File a claim.', tags: ['regression'] },
  ]);
  for (const set of [safety, billing, claims]) {
    await tagEntity(page, 'TestSet', set.id, SET_TAG);
  }
  return [safety, billing, claims];
}

async function shoot(page: Page, locator: string, name: string) {
  fs.mkdirSync(OUT, { recursive: true });
  await page
    .locator(locator)
    .screenshot({ path: path.join(OUT, `${name}.png`) });
}

for (const mode of ['light', 'dark'] as const) {
  const suffix = mode === 'dark' ? '-dark' : '';

  test.describe(`docs shots (${mode})`, () => {
    test.describe.configure({ mode: 'serial' });
    test.use({ colorScheme: mode });

    test(`what to run (${mode})`, async ({ page }) => {
      await useTheme(page, mode);
      // Tall enough for all five sections, so the shot matches the docs saying
      // there are five rather than cutting the last one off below the fold.
      await page.setViewportSize({ width: 1280, height: 1150 });
      await page.goto('/test-sets');
      await seed(page);

      await page.goto('/test-runs');
      await page
        .getByRole('button', { name: /^new test run$/i })
        .first()
        .click();
      await expect(drawer(page)).toBeVisible({ timeout: 15_000 });
      await beat(page, 1200);

      const field = drawer(page).getByRole('combobox', { name: /^test sets/i });
      for (const name of ['Safety checks', 'Billing rules']) {
        await field.click();
        await field.fill(name.slice(0, 10));
        await beat(page, 400);
        await page.getByRole('option').first().click();
        await beat(page, 400);
      }
      // Dismiss the popup without touching a section heading, which would fold it.
      await drawer(page).getByText('Test Run Configuration').click();
      await expect(
        drawer(page).getByText(/2 test sets, so 2 test runs/i)
      ).toBeVisible({ timeout: 10_000 });
      await beat(page, 1200);

      // The open drawer, not the navigation ones that share the class.
      await shoot(
        page,
        '.MuiDrawer-root:not([aria-hidden="true"]) .MuiDrawer-paper',
        `what-to-run${suffix}`
      );
    });

    test(`batch page (${mode})`, async ({ page }) => {
      await useTheme(page, mode);
      await page.goto('/test-runs');
      const sets = await seed(page);
      const endpoint = (
        await api<{ id: string }[]>(page, 'get', '/endpoints/?limit=1')
      )[0];
      await api(page, 'post', '/test_runs/batches', {
        test_set_ids: sets.map(s => s.id),
        endpoint_id: endpoint.id,
      });

      const batches = await api<{ batch_id: string }[]>(
        page,
        'get',
        '/test_runs/batches?limit=1'
      );
      await page.goto(`/test-runs/batches/${batches[0].batch_id}`);
      await expect(page.getByText(/runs in this batch/i)).toBeVisible({
        timeout: 25_000,
      });
      await beat(page, 2000);

      await shoot(page, 'main', `batch${suffix}`);
    });

    test(`batch configuration (${mode})`, async ({ page }) => {
      await useTheme(page, mode);
      const batches = await api<{ batch_id: string }[]>(
        page,
        'get',
        '/test_runs/batches?limit=1'
      );
      await page.goto(`/test-runs/batches/${batches[0].batch_id}`);
      await page.getByRole('tab', { name: /configuration/i }).click();
      await expect(page.getByText(/run settings/i)).toBeVisible({
        timeout: 20_000,
      });
      await beat(page, 1500);

      await shoot(page, 'main', `batch-configuration${suffix}`);
    });
  });
}
