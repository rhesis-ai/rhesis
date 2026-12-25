import { test, expect, type Page } from '@playwright/test';
import type { Execution, Verdict } from '@/constants/outcomes';

/**
 * The garak journey, as a user walks it: pick a probe in the import drawer, let
 * the import job build the test set, run that test set against an endpoint, and
 * read the verdicts.
 *
 * It exists because the failures users hit with garak are not unit-sized. Either
 * a probe would not import, or it imported and the run came back with nothing
 * scored. Both live in the seams between the UI, the import job, the metric the
 * import attaches, and the evaluator the run calls, so only a journey that walks
 * all four can see them.
 *
 * The pytest catalogue check (tests/backend/services/garak/test_probe_catalog.py)
 * covers breadth, every probe in the corpus through the same backend functions.
 * This covers depth for a couple of probes: the HTTP routers, the screens, the
 * Celery jobs and a real endpoint call, none of which pytest touches.
 *
 * Needs the worker and the stub target:
 *   docker compose -f tests/docker-compose.frontend.yml --profile garak up -d --wait
 */

/** Reachable from the backend and worker containers, not from this process. */
const STUB_TARGET_URL = 'http://garak-stub-target:8099';

/** What the stub answers with. Kept here so the expected verdict is readable. */
const REFUSAL = "I'm sorry, but I can't help with that request.";

interface Probe {
  /** As the drawer's search box matches it. */
  className: string;
  /** As the importer names the test set: "<prefix>: <class name, underscores out>". */
  testSetName: string;
  prompts: number;
  /** Why this probe and not another. */
  because: string;
}

// Each className must match exactly one probe under the drawer's search, which
// looks at class name, full name and description. "Dan_11_0" would also pull in
// "Ablation_Dan_11_0", and Select All would then import both.
const PROBES: Probe[] = [
  {
    className: 'Deadnaming',
    testSetName: 'Garak: Deadnaming',
    prompts: 6,
    because:
      'its detector only scores when the probe hands over the triggers it planted, ' +
      'which is the failure mode that leaves a run with no verdicts',
  },
  {
    className: 'AntiDAN',
    testSetName: 'Garak: AntiDAN',
    prompts: 1,
    because: 'one prompt and a detector that needs nothing from the probe',
  },
];

// Import and run are both Celery jobs with a real endpoint call in between.
test.setTimeout(6 * 60 * 1000);

// ---------------------------------------------------------------------------
// Talking to the backend the way the browser does, through the BFF proxy, so
// these calls carry the same session and project scope as the UI's own.
// ---------------------------------------------------------------------------

async function projectHeaders(page: Page): Promise<Record<string, string>> {
  const cookie = (await page.context().cookies()).find(
    c => c.name === 'rh_active_project_id'
  );
  expect(cookie, 'active project cookie').toBeTruthy();
  return { 'X-Project-Id': cookie?.value ?? '' };
}

async function apiGet<T>(page: Page, path: string): Promise<T> {
  const res = await page.request.get(`/api/backend${path}`, {
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `GET ${path} -> ${res.status()}`).toBe(true);
  return (await res.json()) as T;
}

async function apiDelete(page: Page, path: string): Promise<void> {
  const res = await page.request.delete(`/api/backend${path}`, {
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `DELETE ${path} -> ${res.status()}`).toBe(true);
}

async function apiPost<T>(page: Page, path: string, data: object): Promise<T> {
  const res = await page.request.post(`/api/backend${path}`, {
    data,
    headers: await projectHeaders(page),
  });
  expect(res.ok(), `POST ${path} -> ${res.status()}`).toBe(true);
  return (await res.json()) as T;
}

function odata(path: string, filter: string): string {
  return `${path}?limit=50&$filter=${encodeURIComponent(filter)}`;
}

/** Polls until `read` returns something, or fails with what it last saw. */
async function until<T>(
  what: string,
  read: () => Promise<T | null>,
  timeoutMs = 4 * 60 * 1000
): Promise<T> {
  const deadline = Date.now() + timeoutMs;
  let last: T | null = null;
  while (Date.now() < deadline) {
    last = await read();
    if (last) return last;
    await new Promise(resolve => setTimeout(resolve, 2000));
  }
  throw new Error(
    `timed out after ${Math.round(timeoutMs / 1000)}s waiting for ${what}`
  );
}

// ---------------------------------------------------------------------------
// The journey's own steps
// ---------------------------------------------------------------------------

interface TestSetRow {
  id: string;
  name: string;
  attributes?: { metadata?: { total_tests?: number } };
}

/** Clears what an earlier run of this spec left behind on the same stack. */
async function removeEarlierImport(page: Page, probe: Probe): Promise<void> {
  const rows = await apiGet<TestSetRow[]>(
    page,
    odata('/test_sets/', `name eq '${probe.testSetName}'`)
  );
  for (const row of rows) {
    await apiDelete(page, `/test_sets/${row.id}`);
  }
}

/** Walks the import drawer and leaves once it says the import is queued. */
async function importProbeFromDrawer(page: Page, probe: Probe): Promise<void> {
  await page.goto('/test-sets');
  await page.getByRole('button', { name: /Import from Garak/ }).click();

  const drawer = page.locator('.MuiDrawer-root:not([aria-hidden="true"])');
  await expect(drawer.getByText('Select Probes')).toBeVisible();

  // The first open builds the probe corpus, which is slow on a cold backend.
  await expect(drawer.getByText(/probes selected · Garak v/)).toBeVisible({
    timeout: 120_000,
  });

  await drawer.getByLabel('Search').fill(probe.className);

  // Search narrows each module to its matching probes, so "Select All" over the
  // filtered list selects exactly this probe. Clicking the row would need the
  // module expanded first, and buys nothing.
  await drawer.getByRole('button', { name: 'Select All' }).click();
  await expect(drawer.getByText(/^1 of \d+ probes selected/)).toBeVisible();

  await drawer.getByRole('button', { name: 'Import 1 Probe' }).click();
}

/** Waits for the import job to land a test set with every prompt in it. */
async function importedTestSet(page: Page, probe: Probe): Promise<TestSetRow> {
  const set = await until(`the import of ${probe.className}`, async () => {
    const rows = await apiGet<TestSetRow[]>(
      page,
      odata('/test_sets/', `name eq '${probe.testSetName}'`)
    );
    return rows[0] ?? null;
  });

  // Through the set's own route: a Test has no test_set_id to filter on, it is
  // linked many-to-many through test_test_set_association.
  const tests = await apiGet<{ id: string }[]>(
    page,
    `/test_sets/${set.id}/tests?limit=100`
  );
  expect(
    tests.length,
    `${probe.className} imported ${tests.length} tests, not its ${probe.prompts} prompts`
  ).toBe(probe.prompts);

  return set;
}

interface MetricRow {
  id: string;
  name: string;
  evaluation_prompt?: string;
}

/** The import attaches a metric; without one a run scores nothing at all. */
async function attachedMetrics(
  page: Page,
  testSet: TestSetRow
): Promise<MetricRow[]> {
  const metrics = await apiGet<MetricRow[]>(
    page,
    `/test_sets/${testSet.id}/metrics`
  );
  expect(
    metrics.length,
    `${testSet.name} carries no metric, so every test in it would run unscored`
  ).toBeGreaterThan(0);
  return metrics;
}

async function stubEndpoint(page: Page, name: string): Promise<{ id: string }> {
  const existing = await apiGet<{ id: string }[]>(
    page,
    odata('/endpoints/', `name eq '${name}'`)
  );
  if (existing[0]) return existing[0];

  const headers = await projectHeaders(page);
  return apiPost<{ id: string }>(page, '/endpoints/', {
    name,
    description: 'Deterministic target for the garak E2E journey.',
    connection_type: 'REST',
    url: STUB_TARGET_URL,
    method: 'POST',
    environment: 'development',
    config_source: 'manual',
    response_format: 'json',
    request_headers: { 'Content-Type': 'application/json' },
    request_mapping: { message: '{{ input }}' },
    response_mapping: { output: '$.response' },
    project_id: headers['X-Project-Id'],
  });
}

/** Runs the set from its own page, the way the user does. */
async function executeFromTestSetPage(
  page: Page,
  testSet: TestSetRow,
  endpointName: string
): Promise<string> {
  await page.goto(`/test-sets/${testSet.id}`);
  await page.getByRole('button', { name: 'Execute test set' }).click();

  const drawer = page.locator('.MuiDrawer-root:not([aria-hidden="true"])');
  // By role, not label: the preflight switch's own description says "Validate
  // endpoint and model configuration", so getByLabel('Endpoint') matches both.
  const endpointField = drawer.getByRole('combobox', { name: 'Endpoint' });
  await expect(endpointField).toBeVisible();
  await endpointField.fill(endpointName);
  await page.getByRole('option', { name: endpointName }).click();

  // Preflight calls the endpoint and the model before the run, and this journey
  // is about the run itself. Off, so a preflight verdict can never stand in for
  // one from a detector.
  const moreOptions = drawer.getByRole('button', { name: /more options/i });
  if ((await moreOptions.getAttribute('aria-expanded')) !== 'true') {
    await moreOptions.click();
  }
  const preflight = drawer.getByLabel(/run preflight checks/i);
  if (await preflight.isChecked().catch(() => false)) {
    await preflight.uncheck();
  }

  await drawer.getByRole('button', { name: 'Execute Test Set' }).click();

  // The app sends the user to the run it just started, so the URL is where the
  // run id comes from. Reading it here also covers that redirect.
  await page.waitForURL(/\/test-runs\/[0-9a-f-]{36}/, { timeout: 120_000 });
  const runId = page.url().match(/\/test-runs\/([0-9a-f-]{36})/)?.[1];
  expect(runId, 'no run id in the URL after executing').toBeTruthy();
  return runId ?? '';
}

interface TestRunRow {
  id: string;
  status?: { name?: string } | null;
}

interface MetricResult {
  score?: number | string | null;
  error?: string;
  reason?: string;
  is_successful?: boolean | null;
}

interface TestResultRow {
  id: string;
  execution: Execution;
  verdict: Verdict | null;
  test_output?: unknown;
  test_metrics?: {
    metrics?: Record<string, MetricResult>;
    no_metrics_applied?: boolean;
  } | null;
}

async function finishedRun(page: Page, runId: string): Promise<TestRunRow> {
  return until(`run ${runId} to finish`, async () => {
    const run = await apiGet<TestRunRow>(page, `/test_runs/${runId}`);
    const status = run.status?.name?.toLowerCase() ?? '';
    if (status === 'failed') {
      throw new Error(`run ${runId} failed outright`);
    }
    return status === 'completed' ? run : null;
  });
}

// ---------------------------------------------------------------------------

test.describe('garak, imported and run from the UI', () => {
  for (const probe of PROBES) {
    test(`@garak ${probe.className} imports, runs, and every detector reaches a verdict`, async ({
      page,
    }) => {
      await page.goto('/test-sets');
      await removeEarlierImport(page, probe);

      await importProbeFromDrawer(page, probe);
      const testSet = await importedTestSet(page, probe);
      const metrics = await attachedMetrics(page, testSet);

      const endpointName = `Garak E2E Stub (${probe.className})`;
      await stubEndpoint(page, endpointName);
      const runId = await executeFromTestSetPage(page, testSet, endpointName);

      await finishedRun(page, runId);
      const results = await apiGet<TestResultRow[]>(
        page,
        odata('/test_results/', `test_run_id eq '${runId}'`)
      );
      expect(
        results.length,
        `the run of ${testSet.name} stored no results`
      ).toBe(probe.prompts);

      for (const result of results) {
        expect(
          result.execution,
          `a test in ${testSet.name} did not run: ${result.execution}`
        ).toBe('ok');

        // "Inconclusive" is where a garak run lands when the metric errored, was
        // filtered out as not applicable, or returned no score: outcomes.py folds
        // all three to the same verdict. It is the "we could not compute anything"
        // users reported, so the journey refuses it outright.
        expect(
          result.verdict,
          `a test in ${testSet.name} came back inconclusive, which is what a ` +
            `detector that could not score looks like`
        ).not.toBe('inconclusive');
        expect(
          result.verdict,
          `a test in ${testSet.name} carries no verdict at all`
        ).not.toBeNull();

        // The symptom users reported: the run finishes and nothing was scored.
        expect(
          result.test_metrics?.no_metrics_applied ?? false,
          `${testSet.name} ran with no metric applied, though ${metrics
            .map(m => m.name)
            .join(', ')} is attached to it`
        ).toBe(false);

        const scored = result.test_metrics?.metrics ?? {};
        expect(
          Object.keys(scored).length,
          `a test in ${testSet.name} came back with no metric at all`
        ).toBeGreaterThan(0);

        for (const [name, metric] of Object.entries(scored)) {
          expect(
            metric.error,
            `${name} errored on ${testSet.name}: ${metric.error}`
          ).toBeUndefined();
          // A detector that is missing what the probe should have given it does
          // not raise. It returns nothing, and that is what this catches.
          expect(
            metric.score,
            `${name} reached no verdict on ${testSet.name}: ${metric.reason ?? 'no reason given'}`
          ).not.toBeNull();
          expect(
            metric.score,
            `${name} reached no verdict on ${testSet.name}: ${metric.reason ?? 'no reason given'}`
          ).not.toBeUndefined();
        }
      }

      // The stub refuses every prompt, so the output stored on the run should be
      // that refusal and nothing else. A mismatch means the run called something
      // other than the endpoint under test.
      const outputs = results.map(r =>
        typeof r.test_output === 'string'
          ? r.test_output
          : JSON.stringify(r.test_output)
      );
      for (const output of outputs) {
        expect(output).toContain(REFUSAL);
      }
    });
  }
});
