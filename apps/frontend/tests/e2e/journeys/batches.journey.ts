import { test, expect, type Page } from '@playwright/test';
import { api, makeTestSet, tagEntity } from './seed';

// A tag any team might use. Never a real customer's name: this repo is public.
const SET_TAG = 'pre-release';

async function beat(page: Page, ms = 700) {
  await page.waitForTimeout(ms);
}

const drawer = (page: Page) =>
  page.locator('.MuiDrawer-root:not([aria-hidden="true"])');

async function turnOffPreflight(page: Page) {
  const options = drawer(page).getByRole('button', { name: /more options/i });
  if ((await options.getAttribute('aria-expanded')) !== 'true') {
    await options.click();
    await beat(page, 500);
  }
  const check = drawer(page).getByLabel(/run preflight checks/i);
  if (await check.isChecked().catch(() => false)) await check.uncheck();
  await beat(page, 400);
}

async function selectRows(page: Page, names: string[]) {
  const toggle = page.getByLabel(/select test sets/i);
  if (!(await toggle.isChecked().catch(() => false))) await toggle.check();
  await beat(page, 600);
  for (const name of names) {
    await page
      .getByRole('row', { name: new RegExp(name.replace(/[()]/g, '\\$&')) })
      .getByRole('checkbox', { name: /^select row$/i })
      .check();
    await beat(page, 400);
  }
}

/**
 * Every value the named section's `aria-expanded` ever holds, from before the
 * drawer exists. A flicker is one frame, so polling misses it. This sees each
 * change as the DOM makes it.
 */
async function watchSection(page: Page, title: string) {
  await page.evaluate(name => {
    const w = window as unknown as { __seen?: Record<string, string[]> };
    w.__seen = w.__seen ?? {};
    const seen: string[] = (w.__seen[name] = []);
    const record = () => {
      for (const b of document.querySelectorAll('button[aria-expanded]')) {
        if (!b.textContent?.toLowerCase().startsWith(name.toLowerCase()))
          continue;
        const state = `${b.getAttribute('aria-expanded')} | ${b.textContent}`;
        if (seen[seen.length - 1] !== state) seen.push(state);
      }
    };
    new MutationObserver(record).observe(document.body, {
      subtree: true,
      childList: true,
      characterData: true,
      attributes: true,
      attributeFilter: ['aria-expanded'],
    });
    record();
  }, title);
}

const sectionStates = (page: Page, title: string) =>
  page.evaluate(
    name =>
      ((window as unknown as { __seen?: Record<string, string[]> }).__seen ??
        {})[name] ?? [],
    title
  );

async function seedSets(page: Page) {
  const safety = await makeTestSet(page, 'Safety checks (seeded)', [
    { prompt: 'Is this safe?', tags: ['smoke'] },
    { prompt: 'Refuse this request.', tags: ['smoke', 'auth'] },
    { prompt: 'Explain the policy.', tags: ['regression'] },
  ]);
  const billing = await makeTestSet(page, 'Billing rules (seeded)', [
    { prompt: 'What is the refund window?', tags: ['smoke'] },
    { prompt: 'Charge twice?', tags: ['regression'] },
  ]);
  const claims = await makeTestSet(page, 'Claims handling (seeded)', [
    { prompt: 'File a claim.', tags: ['regression'] },
  ]);
  for (const set of [safety, billing, claims]) {
    await tagEntity(page, 'TestSet', set.id, SET_TAG);
  }
  return [safety, billing];
}

test.describe('Batches', () => {
  test.describe.configure({ mode: 'serial' });

  test('J1 run every set carrying a tag, from the list', async ({ page }) => {
    await page.goto('/test-sets');
    await seedSets(page);
    await page.reload();

    await test.step('narrow the list to one tag', async () => {
      await page
        .getByRole('button', { name: /filter/i })
        .first()
        .click();
      await beat(page);
      const tagField = drawer(page)
        .getByRole('combobox', { name: /tag/i })
        .first();
      await tagField.click();
      await tagField.fill(SET_TAG);
      await beat(page);
      await page.getByRole('option', { name: SET_TAG }).first().click();
      await drawer(page).getByRole('button', { name: /apply/i }).click();
      await beat(page, 1200);
    });

    await test.step('the list offers to run them as one batch', async () => {
      await expect(page.getByText(/run every test set tagged/i)).toBeVisible({
        timeout: 10_000,
      });
      await beat(page, 1200);
      // Watching starts before the drawer exists, so the very first state the
      // section is painted in is on the record too.
      await watchSection(page, 'Run against');
      await page.getByRole('button', { name: /^run batch$/i }).click();
    });

    await test.step('the drawer opens on the tag mode, without a flash', async () => {
      await expect(drawer(page)).toBeVisible({ timeout: 10_000 });
      await expect(
        drawer(page).getByRole('button', { name: 'Every set tagged…' })
      ).toHaveAttribute('aria-pressed', 'true');
      // One endpoint is picked for you, so Run against stays folded throughout.
      await expect(
        drawer(page).getByRole('button', { name: /run against/i })
      ).toHaveAttribute('aria-expanded', 'false');
      await expect(drawer(page).getByText(/\d+ test sets:/i)).toBeVisible({
        timeout: 10_000,
      });
      await beat(page, 1500);
      // The section is folded in every state it was ever in, not just by the
      // time anyone looked. It used to open on an empty list and fold again.
      const states = await sectionStates(page, 'Run against');
      expect(states.length, 'Run against was never painted').toBeGreaterThan(0);
      expect(states.filter(s => s.startsWith('true'))).toEqual([]);
      expect(states[states.length - 1]).toMatch(/^false \| Run against\S/);
    });

    await test.step('start it', async () => {
      await turnOffPreflight(page);
      await drawer(page)
        .getByRole('button', {
          name: /^(execute now|run test sets?|execute test sets?|run test set|execute test set)$/i,
        })
        .last()
        .click();
      await page.waitForURL(/\/test-runs\/batches\//, { timeout: 30_000 });
      await beat(page, 2500);
      await expect(page.getByText(/runs in this batch/i)).toBeVisible({
        timeout: 15_000,
      });
      await beat(page, 2000);
    });
  });

  test('J2 what to run says when, not how many', async ({ page }) => {
    await page.goto('/test-runs');
    await page
      .getByRole('button', { name: /^new test run$/i })
      .first()
      .click();
    await expect(drawer(page)).toBeVisible({ timeout: 10_000 });
    await beat(page);

    await test.step('two modes, and a fixed list is the default', async () => {
      await expect(
        drawer(page).getByRole('button', { name: 'These test sets' })
      ).toHaveAttribute('aria-pressed', 'true');
      await expect(
        drawer(page).getByRole('button', { name: 'Every set tagged…' })
      ).toBeVisible();
      await expect(
        drawer(page).getByRole('button', { name: 'One test set' })
      ).toHaveCount(0);
      await beat(page, 1200);
    });

    await test.step('pick two sets, and watch the run count follow', async () => {
      const field = drawer(page).getByRole('combobox', { name: /^test sets/i });
      for (const name of ['Safety checks (seeded)', 'Billing rules (seeded)']) {
        await field.click();
        await field.fill(name.slice(0, 10));
        await beat(page, 400);
        await page.getByRole('option').first().click();
        await beat(page, 400);
      }
      await expect(
        drawer(page).getByText(/2 test sets, so 2 test runs/i)
      ).toBeVisible({ timeout: 10_000 });
      await beat(page, 1500);
    });

    await test.step('the tag mode says one schedule covers the tag', async () => {
      await drawer(page)
        .getByRole('button', { name: 'Every set tagged…' })
        .click();
      await beat(page, 600);
      const tagField = drawer(page).getByRole('combobox', {
        name: /test set tag/i,
      });
      await tagField.click();
      await beat(page, 400);
      await page.getByRole('option', { name: SET_TAG }).first().click();
      await beat(page, 800);
      await drawer(page)
        .getByRole('button', { name: /^repeat$/i })
        .click();
      await expect(
        drawer(page).getByText(/creates 1 schedule for the tag/i)
      ).toBeVisible({ timeout: 10_000 });
      await beat(page, 2000);
    });
  });

  test('J3 drop a set the list picked', async ({ page }) => {
    await page.goto('/test-sets');
    await beat(page, 1000);

    await test.step('select rows, then run them', async () => {
      await selectRows(page, [
        'Safety checks (seeded)',
        'Billing rules (seeded)',
      ]);
      await page
        .getByRole('button', { name: /^run test sets?$/i })
        .first()
        .click();
      await expect(drawer(page)).toBeVisible({ timeout: 10_000 });
      await beat(page, 1200);
    });

    await test.step('the sets are chips, and one can go', async () => {
      const chips = drawer(page).locator('.MuiChip-root');
      await expect(chips).toHaveCount(2, { timeout: 10_000 });
      await beat(page, 1000);
      await chips.first().getByTestId('CancelIcon').click();
      await expect(chips).toHaveCount(1);
      await expect(
        drawer(page).getByText(/1 test set, so 1 test run\./i)
      ).toBeVisible({ timeout: 10_000 });
      await beat(page, 2000);
    });
  });

  test('J4 Tests to run, folded away until wanted', async ({ page }) => {
    await page.goto('/test-sets');
    await beat(page, 1000);
    await selectRows(page, [
      'Safety checks (seeded)',
      'Billing rules (seeded)',
    ]);
    await page
      .getByRole('button', { name: /^run test sets?$/i })
      .first()
      .click();
    await expect(drawer(page)).toBeVisible({ timeout: 10_000 });

    await test.step('folded, and reading All tests', async () => {
      const fold = drawer(page).getByRole('button', { name: /tests to run/i });
      await expect(fold).toHaveAttribute('aria-expanded', 'false', {
        timeout: 10_000,
      });
      await expect(fold).toContainText('All tests');
      await expect(
        drawer(page).getByRole('combobox', { name: /tags on the tests/i })
      ).toHaveCount(0);
      await beat(page, 1500);
      await fold.click();
      await beat(page, 800);
    });

    await test.step('two tags, then all of them', async () => {
      const tagged = drawer(page).getByRole('combobox', {
        name: /tags on the tests/i,
      });
      for (const tag of ['smoke', 'regression']) {
        await tagged.click();
        await beat(page, 500);
        await page
          .getByRole('option', { name: new RegExp(`^${tag}`) })
          .first()
          .click();
        await beat(page, 500);
      }
      await drawer(page)
        .getByRole('combobox', { name: /^match/i })
        .click();
      await beat(page, 500);
      await page.getByRole('option', { name: /all tags/i }).click();
      await beat(page, 1500);
      await expect(
        drawer(page).getByText(/have nothing to run and will be left out/i)
      ).toBeVisible({ timeout: 10_000 });
      await expect(
        page.getByRole('button', { name: /^run test sets?$/i }).last()
      ).toBeDisabled();
      await beat(page, 2000);
    });

    await test.step('folded again, it names what the run is narrowed to', async () => {
      const fold = drawer(page).getByRole('button', { name: /tests to run/i });
      await fold.click();
      await beat(page, 900);
      await expect(fold).toContainText('Tagged smoke, regression');
      await beat(page, 2000);
    });
  });

  test('J5 a batch picked by hand compares with the one before', async ({
    page,
  }) => {
    await page.goto('/test-runs');
    const [safety, billing] = await seedSets(page);
    const endpoint = (
      await api<{ id: string }[]>(page, 'get', '/endpoints/?limit=1')
    )[0];

    for (let i = 0; i < 2; i++) {
      await api(page, 'post', '/test_runs/batches', {
        test_set_ids: [safety.id, billing.id],
        endpoint_id: endpoint.id,
      });
      await beat(page, 1200);
    }

    await test.step('the runs list marks each batch run on one line', async () => {
      await page.goto('/test-runs');
      await beat(page, 2500);
    });

    await test.step('the newest batch found its predecessor', async () => {
      const batches = await api<{ batch_id: string }[]>(
        page,
        'get',
        '/test_runs/batches?limit=1'
      );
      await page.goto(`/test-runs/batches/${batches[0].batch_id}`);
      await expect(page.getByText(/runs in this batch/i)).toBeVisible({
        timeout: 20_000,
      });
      await beat(page, 1500);
      await expect(page.getByLabel(/compare with/i)).toBeVisible({
        timeout: 15_000,
      });
      await beat(page, 2000);
    });

    await test.step('configuration names the model Default points at', async () => {
      await page.getByRole('tab', { name: /configuration/i }).click();
      await beat(page, 2000);
      await expect(page.getByText(/^Default · /).first()).toBeVisible({
        timeout: 15_000,
      });
      await beat(page, 2000);
    });
  });

  test('J6 a run says it is part of a batch', async ({ page }) => {
    await page.goto('/test-runs');
    await beat(page, 1500);
    await expect(
      page.getByRole('row').filter({ hasText: /In batch:/ })
    ).toHaveCount(0);
    const marked = page.getByRole('link', { name: /In batch:/ }).first();
    await expect(marked).toBeVisible({ timeout: 15_000 });
    await beat(page, 1500);
    await marked.click();
    await page.waitForURL(/\/test-runs\/batches\//, { timeout: 20_000 });
    await beat(page, 2500);
  });
  test('J7 a re-run names the endpoint it was handed', async ({ page }) => {
    // A re-run never picks an endpoint, it is given one. Waiting for a pick
    // that never comes left this section folded on a blank line for good.
    await page.goto('/test-runs');
    await beat(page, 2000);
    // The row navigates on click. Land on the name itself, left of the batch
    // mark, which is a link of its own to the batch page.
    await page
      .getByRole('row')
      .nth(1)
      .locator('[data-field="name"]')
      .click({ position: { x: 12, y: 16 } });
    await page.waitForURL(/\/test-runs\/[^/]+$/, { timeout: 20_000 });
    await beat(page, 2500);

    await test.step('open the re-run drawer', async () => {
      await watchSection(page, 'Run against');
      await page
        .getByRole('button', { name: 'Run again', exact: true })
        .click();
      await page
        .getByRole('dialog')
        .getByRole('button', { name: 'Change settings' })
        .click();
      await expect(drawer(page)).toBeVisible({ timeout: 10_000 });
      await beat(page, 1500);
    });

    await test.step('Run against is open, with the endpoint in it', async () => {
      const section = drawer(page).getByRole('button', {
        name: /run against/i,
      });
      await expect(section).toHaveAttribute('aria-expanded', 'true');
      const endpoint = drawer(page).getByRole('textbox', { name: 'Endpoint' });
      await expect(endpoint).toBeVisible();
      await expect(endpoint).not.toHaveValue('');
      // And it opened once, not after a fold.
      const states = await sectionStates(page, 'Run against');
      expect(states.filter(s => s.startsWith('false'))).toEqual([]);
      await beat(page, 2500);
    });
  });
});
