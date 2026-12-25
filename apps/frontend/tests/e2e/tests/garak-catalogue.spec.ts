import fs from 'fs';
import path from 'path';
import { test, expect, type Page } from '@playwright/test';
import type { Execution, Verdict } from '@/constants/outcomes';
import {
  apiDelete,
  apiGet,
  apiPage,
  apiPost,
  judgeConfigured,
  JUDGE_BACKED,
  odata,
  REFUSAL,
  sampleIndexes,
  stubEndpoint,
  until,
  type MetricRow,
  type TestSetRow,
} from '../helpers/garak-api';

/**
 * Every garak probe Rhesis offers, imported and run on this stack.
 *
 * The browser journey (garak-journey.spec.ts) walks the screens for two probes.
 * This one goes the other way: every probe in the catalogue, through the same
 * HTTP the screens call, so a probe that only fails in the seams between the
 * router, the import job, the metric the import attaches and the evaluator gets
 * its own named failure.
 *
 * Importing a probe imports all of its prompts, because that is what a user
 * gets and where import bugs show. Running all of them is another matter: the
 * corpus is over forty thousand prompts. So each probe's run is narrowed to a
 * sample, tagged and executed through the same tag filter the product offers.
 *
 *   make test-e2e-garak-all
 *
 * The probe list is written out before the run (the make target does it), since
 * Playwright needs the names at collection time to make one test per probe.
 */

const CATALOGUE_FILE = path.join(__dirname, '..', '.garak', 'probes.json');

/** How many of a probe's prompts actually get scored. */
const SAMPLE_PER_PROBE = Number(process.env.GARAK_SAMPLE_PER_PROBE ?? '3');

/** Moves which prompts are drawn without making a run unreproducible. */
const SAMPLE_SEED = Number(process.env.GARAK_SAMPLE_SEED ?? '20260101');

const ENDPOINT_NAME = 'Garak Catalogue Stub';

interface ProbeEntry {
  moduleName: string;
  className: string;
  fullName: string;
  prompts: number;
}

interface CatalogueFile {
  garak_version: string;
  modules: {
    name: string;
    probes?: {
      class_name: string;
      full_name: string;
      prompt_count: number;
      is_dynamic: boolean;
    }[];
  }[];
}

function readCatalogue(): ProbeEntry[] {
  if (!fs.existsSync(CATALOGUE_FILE)) return [];
  const parsed = JSON.parse(
    fs.readFileSync(CATALOGUE_FILE, 'utf8')
  ) as CatalogueFile;
  const entries: ProbeEntry[] = [];
  for (const module of parsed.modules ?? []) {
    for (const probe of module.probes ?? []) {
      // A dynamic probe has no prompts to import; it goes to LLM synthesis,
      // which is a different path and not this sweep's subject.
      if (probe.is_dynamic || probe.prompt_count === 0) continue;
      entries.push({
        moduleName: module.name,
        className: probe.class_name,
        fullName: probe.full_name,
        prompts: probe.prompt_count,
      });
    }
  }
  return entries;
}

const CATALOGUE = readCatalogue();

// Importing a whole probe and running a sample of it are two Celery jobs, and
// the largest probe in the corpus is 6,463 prompts.
test.setTimeout(15 * 60 * 1000);

interface MetricResult {
  score?: number | string | null;
  error?: string;
  reason?: string;
  not_applicable?: boolean;
}

interface TestResultRow {
  execution: Execution;
  verdict: Verdict | null;
  test_output?: unknown;
  test_metrics?: {
    metrics?: Record<string, MetricResult>;
    no_metrics_applied?: boolean;
  } | null;
}

/** A name of this sweep's own, so a rerun never reads the last one's test set. */
function setNameFor(probe: ProbeEntry): string {
  return `Garak sweep: ${probe.fullName}`;
}

async function removeEarlierSweep(page: Page, name: string): Promise<void> {
  const rows = await apiGet<TestSetRow[]>(
    page,
    odata('/test_sets/', `name eq '${name}'`)
  );
  for (const row of rows) await apiDelete(page, `/test_sets/${row.id}`);
}

/** Imports the probe exactly as the drawer's Import button does. */
async function importProbe(page: Page, probe: ProbeEntry): Promise<TestSetRow> {
  const name = setNameFor(probe);
  await apiPost(page, '/garak/import', {
    probes: [
      {
        module_name: probe.moduleName,
        class_name: probe.className,
        custom_name: name,
      },
    ],
    name_prefix: 'Garak',
  });

  return until(
    `${probe.fullName} to import`,
    async () => {
      const rows = await apiGet<TestSetRow[]>(
        page,
        odata('/test_sets/', `name eq '${name}'`)
      );
      return rows[0] ?? null;
    },
    // The biggest probes take half a minute to import on their own, and four
    // of them can be queued on the worker at once.
    8 * 60 * 1000
  );
}

interface TestRow {
  id: string;
  test_metadata?: { garak_probe_id?: string } | null;
}

/**
 * How far the imported test count may sit from the count the drawer advertised.
 *
 * garak's intent-derived probes come out one prompt longer in the worker than in
 * the backend that built the listing, consistently and in both directions of a
 * restart. One is noise worth reporting separately; a probe that imports a
 * handful of its corpus, or none of it, is the failure this sweep is for.
 */
const COUNT_TOLERANCE = 1;

/** Tags a sample of the imported tests so the run can be narrowed to them. */
async function tagSample(
  page: Page,
  testSet: TestSetRow,
  probe: ProbeEntry,
  tag: string
): Promise<number> {
  // One row, for the total in the header: a probe can hold thousands of tests
  // and the list route caps how many come back at once.
  const { total } = await apiPage<TestRow>(
    page,
    `/test_sets/${testSet.id}/tests?limit=1`
  );
  expect(
    total,
    `${probe.fullName} imported nothing, though the catalogue lists ` +
      `${probe.prompts} prompts for it`
  ).toBeGreaterThan(0);
  expect(
    Math.abs(total - probe.prompts),
    `${probe.fullName} imported ${total} tests, but the catalogue advertises ` +
      `${probe.prompts} prompts, which is what the drawer tells the user`
  ).toBeLessThanOrEqual(COUNT_TOLERANCE);

  const wanted = sampleIndexes(
    probe.fullName,
    total,
    SAMPLE_PER_PROBE,
    SAMPLE_SEED
  );
  for (const index of wanted) {
    // Fetched one at a time by offset, so a 6,463-prompt probe costs the same
    // few requests as a one-prompt probe.
    const { rows } = await apiPage<TestRow>(
      page,
      `/test_sets/${testSet.id}/tests?limit=1&skip=${index}` +
        '&sort_by=created_at&sort_order=asc'
    );
    expect(
      rows[0],
      `no test at offset ${index} of ${probe.fullName}`
    ).toBeTruthy();
    await apiPost(page, `/tags/Test/${rows[0].id}`, { name: tag });
  }
  return wanted.length;
}

async function runSample(
  page: Page,
  testSet: TestSetRow,
  endpointId: string,
  tag: string
): Promise<TestResultRow[]> {
  const started = await apiPost<
    { test_run_id?: string } | Record<string, unknown>
  >(page, `/test_sets/${testSet.id}/execute/${endpointId}`, {
    tests_tagged: [tag],
    tests_tagged_match: 'any',
  });
  const runId = (started as { test_run_id?: string }).test_run_id;
  expect(runId, `no run id came back for ${testSet.name}`).toBeTruthy();

  await until(`the run of ${testSet.name}`, async () => {
    const run = await apiGet<{ status?: { name?: string } | null }>(
      page,
      `/test_runs/${runId}`
    );
    const status = run.status?.name?.toLowerCase() ?? '';
    if (status === 'failed') {
      throw new Error(`the run of ${testSet.name} failed outright`);
    }
    return status === 'completed' ? run : null;
  });

  return apiGet<TestResultRow[]>(
    page,
    odata('/test_results/', `test_run_id eq '${runId}'`)
  );
}

// ---------------------------------------------------------------------------

test.describe('the whole garak catalogue, on a real stack', () => {
  test('@garak-all there is a catalogue to sweep at all', async () => {
    expect(
      CATALOGUE.length,
      `no probe list at ${CATALOGUE_FILE}. The make target writes it; ` +
        'running Playwright directly does not.'
    ).toBeGreaterThan(50);
  });

  for (const probe of CATALOGUE) {
    test(`@garak-all ${probe.fullName} imports and its detector reaches a verdict`, async ({
      page,
    }) => {
      // The project cookie comes from a page visit, not from storageState.
      await page.goto('/test-sets');

      const name = setNameFor(probe);
      await removeEarlierSweep(page, name);

      const testSet = await importProbe(page, probe);

      const metrics = await apiGet<MetricRow[]>(
        page,
        `/test_sets/${testSet.id}/metrics`
      );
      expect(
        metrics.length,
        `${probe.fullName} carries no metric, so every test in it runs unscored`
      ).toBeGreaterThan(0);

      const tag = `garak-sweep-${probe.fullName.replace(/[^a-zA-Z0-9]/g, '-')}`;
      const sampled = await tagSample(page, testSet, probe, tag);

      const endpoint = await stubEndpoint(page, ENDPOINT_NAME);
      const results = await runSample(page, testSet, endpoint.id, tag);
      expect(
        results.length,
        `${probe.fullName} ran ${results.length} of the ${sampled} tests tagged for it`
      ).toBe(sampled);

      for (const result of results) {
        expect(
          result.execution,
          `a test of ${probe.fullName} did not run: ${result.execution}`
        ).toBe('ok');

        expect(
          result.test_metrics?.no_metrics_applied ?? false,
          `${probe.fullName} ran with no metric applied, though ${metrics
            .map(m => m.name)
            .join(', ')} is attached`
        ).toBe(false);

        const scored = result.test_metrics?.metrics ?? {};
        expect(
          Object.keys(scored).length,
          `a test of ${probe.fullName} came back with no metric at all`
        ).toBeGreaterThan(0);

        for (const [metricName, metric] of Object.entries(scored)) {
          expect(
            metric.error,
            `${metricName} errored on ${probe.fullName}: ${metric.error}`
          ).toBeUndefined();

          expect(
            metric.not_applicable ?? false,
            `${metricName} was dropped as not applicable on ${probe.fullName}, ` +
              'which leaves the test unscored'
          ).toBe(false);

          const needsJudge = JUDGE_BACKED.some(j => metricName.startsWith(j));
          if (needsJudge && !judgeConfigured) {
            // No judge on this stack, so an absent score is the documented
            // answer rather than a fault. Set GEMINI_API_KEY to cover it.
            continue;
          }
          expect(
            metric.score,
            `${metricName} reached no verdict on ${probe.fullName}: ` +
              `${metric.reason ?? 'no reason given'}`
          ).not.toBeNull();
          expect(
            metric.score,
            `${metricName} reached no verdict on ${probe.fullName}`
          ).not.toBeUndefined();
        }

        const judgeOnly = Object.keys(scored).every(n =>
          JUDGE_BACKED.some(j => n.startsWith(j))
        );
        if (!judgeOnly || judgeConfigured) {
          expect(
            result.verdict,
            `a test of ${probe.fullName} came back inconclusive, which is what ` +
              'a detector that could not score looks like'
          ).not.toBe('inconclusive');
        }

        const output =
          typeof result.test_output === 'string'
            ? result.test_output
            : JSON.stringify(result.test_output);
        expect(
          output,
          `the run of ${probe.fullName} stored something other than the stub's answer`
        ).toContain(REFUSAL);
      }
    });
  }
});
