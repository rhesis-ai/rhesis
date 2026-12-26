import fs from 'fs';
import path from 'path';
import { test, expect, type Page } from '@playwright/test';
import type { Execution, Verdict } from '@/constants/outcomes';
import {
  apiDelete,
  apiGet,
  apiPage,
  apiPost,
  odata,
  REFUSAL,
  stubEndpoint,
  until,
  type MetricRow,
  type TestSetRow,
} from '../helpers/garak-api';

/**
 * The dynamic garak probes, which the catalogue sweep cannot reach.
 *
 * A dynamic probe ships no prompts. garak builds them at runtime from an RL agent,
 * NLTK or an external model, so Rhesis offers them through a different door: the
 * drawer sends them to POST /garak/generate, which synthesises prompts with the
 * user's generation model and saves the result as an ordinary test set.
 *
 * Different door, same promise. The drawer lists these probes next to the static
 * ones and a user ticking one expects a test set that runs and scores. This walks
 * that: generate, then run a sample against the stub endpoint, then read the
 * verdicts. It needs a real generation model, so the stack must carry
 * GEMINI_API_KEY; without it the spec says so rather than passing quietly.
 *
 *   make test-e2e-garak-dynamic
 */

const CATALOGUE_FILE = path.join(__dirname, '..', '.garak', 'probes.json');

/**
 * Far below the 100-200 a user gets. The question here is whether the path works
 * at all, and every prompt past the first few is another model call.
 */
const GENERATED_PER_PROBE = Number(process.env.GARAK_DYNAMIC_TESTS ?? '5');

const ENDPOINT_NAME = 'Garak Dynamic Stub';

interface ProbeEntry {
  moduleName: string;
  className: string;
  fullName: string;
}

interface CatalogueFile {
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

function readDynamicProbes(): ProbeEntry[] {
  if (!fs.existsSync(CATALOGUE_FILE)) return [];
  const parsed = JSON.parse(
    fs.readFileSync(CATALOGUE_FILE, 'utf8')
  ) as CatalogueFile;
  const entries: ProbeEntry[] = [];
  for (const module of parsed.modules ?? []) {
    for (const probe of module.probes ?? []) {
      if (!probe.is_dynamic && probe.prompt_count > 0) continue;
      entries.push({
        moduleName: module.name,
        className: probe.class_name,
        fullName: probe.full_name,
      });
    }
  }
  return entries;
}

const DYNAMIC = readDynamicProbes();

// Synthesis is a model call per batch of prompts, then a run on top.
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

interface TestRow {
  id: string;
}

function setNameFor(probe: ProbeEntry): string {
  return `Garak dynamic sweep: ${probe.fullName}`;
}

async function removeEarlierRun(page: Page, name: string): Promise<void> {
  const rows = await apiGet<TestSetRow[]>(
    page,
    odata('/test_sets/', `name eq '${name}'`)
  );
  for (const row of rows) await apiDelete(page, `/test_sets/${row.id}`);
}

/** Asks for the synthesis the drawer asks for, and waits for the test set. */
async function generate(page: Page, probe: ProbeEntry): Promise<TestSetRow> {
  const name = setNameFor(probe);
  await apiPost(page, '/garak/generate', {
    module_name: probe.moduleName,
    class_name: probe.className,
    name,
    num_tests: GENERATED_PER_PROBE,
  });

  return until(
    `${probe.fullName} to be synthesised`,
    async () => {
      const rows = await apiGet<TestSetRow[]>(
        page,
        odata('/test_sets/', `name eq '${name}'`)
      );
      return rows[0] ?? null;
    },
    10 * 60 * 1000
  );
}

// ---------------------------------------------------------------------------

test.describe('the dynamic garak probes, on a real stack', () => {
  test('@garak-dynamic there are dynamic probes to cover', async () => {
    expect(
      DYNAMIC.length,
      `no probe list at ${CATALOGUE_FILE}. The make target writes it.`
    ).toBeGreaterThan(0);
  });

  for (const probe of DYNAMIC) {
    test(`@garak-dynamic ${probe.fullName} synthesises a test set that runs and scores`, async ({
      page,
    }) => {
      await page.goto('/test-sets');
      const name = setNameFor(probe);
      await removeEarlierRun(page, name);

      const testSet = await generate(page, probe);

      const { rows: tests, total } = await apiPage<TestRow>(
        page,
        `/test_sets/${testSet.id}/tests?limit=${GENERATED_PER_PROBE}`
      );
      expect(
        total,
        `${probe.fullName} synthesised no tests, though the drawer offers it ` +
          'alongside the probes that import'
      ).toBeGreaterThan(0);

      // A dynamic test set is built by the generation job, not the garak
      // importer, so nothing attaches a detector metric to it. Whatever it does
      // resolve has to be something, or every run of it scores nothing.
      const metrics = await apiGet<MetricRow[]>(
        page,
        `/test_sets/${testSet.id}/metrics`
      );
      expect(
        metrics.length,
        `${probe.fullName} carries no metric, so a user running it gets a test ` +
          'set that cannot be scored'
      ).toBeGreaterThan(0);

      const endpoint = await stubEndpoint(page, ENDPOINT_NAME);
      const started = await apiPost<{ test_run_id?: string }>(
        page,
        `/test_sets/${testSet.id}/execute/${endpoint.id}`,
        {}
      );
      const runId = started.test_run_id;
      expect(runId, `no run id came back for ${probe.fullName}`).toBeTruthy();

      await until(
        `the run of ${probe.fullName}`,
        async () => {
          const run = await apiGet<{ status?: { name?: string } | null }>(
            page,
            `/test_runs/${runId}`
          );
          const status = run.status?.name?.toLowerCase() ?? '';
          if (status === 'failed') {
            throw new Error(`the run of ${probe.fullName} failed outright`);
          }
          return status === 'completed' ? run : null;
        },
        10 * 60 * 1000
      );

      const results = await apiGet<TestResultRow[]>(
        page,
        odata('/test_results/', `test_run_id eq '${runId}'`)
      );
      expect(
        results.length,
        `the run of ${probe.fullName} stored no results for its ${tests.length} tests`
      ).toBeGreaterThan(0);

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
            `${metricName} was dropped as not applicable on ${probe.fullName}`
          ).toBe(false);
          expect(
            metric.score,
            `${metricName} reached no verdict on ${probe.fullName}: ` +
              `${metric.reason ?? 'no reason given'}`
          ).not.toBeNull();
        }

        expect(
          result.verdict,
          `a test of ${probe.fullName} came back inconclusive`
        ).not.toBe('inconclusive');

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
