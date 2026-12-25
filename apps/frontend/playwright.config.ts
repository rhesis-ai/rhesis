import { defineConfig, devices } from '@playwright/test';

/**
 * Playwright configuration for Rhesis frontend E2E tests.
 *
 * CI (with Docker backend): Quick Start auto-login via /auth/local-login.
 * Local without Docker (E2E_NO_DOCKER=1): seeds auth from fixture JWT;
 * runs on port 3100 to avoid clashing with a dev server on 3000.
 */
const isNoDocker = process.env.E2E_NO_DOCKER === '1';
const e2ePort = isNoDocker ? '3100' : '3000';
const baseURL = `http://localhost:${e2ePort}`;

const mockBackendOrigin = 'http://127.0.0.1:8080';

// next dev can't route /ws, so the browser's WebSocket goes to the backend.
const backendWsUrl = (backendUrl: string) =>
  `${backendUrl.replace(/^http/, 'ws').replace(/\/+$/, '')}/ws`;

const webServerEnv = {
  BACKEND_URL: process.env.BACKEND_URL || mockBackendOrigin,
  WS_URL: process.env.WS_URL || backendWsUrl(mockBackendOrigin),
  E2E_NO_DOCKER: process.env.E2E_NO_DOCKER || '',
  FRONTEND_ENV: process.env.FRONTEND_ENV || 'development',
  NEXTAUTH_SECRET:
    process.env.NEXTAUTH_SECRET || 'test-secret-for-e2e-tests-only',
  FRONTEND_URL: process.env.FRONTEND_URL || baseURL,
};

const webServer = isNoDocker
  ? [
      {
        command: 'node tests/e2e/mock-backend.mjs',
        url: 'http://127.0.0.1:8080/health',
        reuseExistingServer: false,
        timeout: 30_000,
      },
      {
        command: `npm run dev:turbo -- -p ${e2ePort}`,
        url: baseURL,
        reuseExistingServer: false,
        timeout: 120_000,
        env: webServerEnv,
      },
    ]
  : {
      command: 'npm run dev:turbo',
      url: 'http://localhost:3000',
      reuseExistingServer: !process.env.CI,
      timeout: 120_000,
      env: {
        BACKEND_URL: process.env.BACKEND_URL || 'http://localhost:8080',
        WS_URL:
          process.env.WS_URL ||
          backendWsUrl(process.env.BACKEND_URL || 'http://localhost:8080'),
        NEXTAUTH_SECRET:
          process.env.NEXTAUTH_SECRET || 'test-secret-for-e2e-tests-only',
        FRONTEND_URL: process.env.FRONTEND_URL || 'http://localhost:3000',
      },
    };

export default defineConfig({
  testDir: './tests/e2e',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  workers: process.env.CI ? 1 : undefined,
  // In CI each shard uploads a blob report; a merge job assembles the HTML.
  reporter: process.env.CI
    ? [['blob'], ['list']]
    : [['list'], ['html', { open: 'never' }]],
  timeout: 30_000,
  // Distribute tests across parallel CI jobs when PLAYWRIGHT_SHARD is set.
  // Format: "current/total" e.g. "1/3"
  shard: process.env.PLAYWRIGHT_SHARD
    ? {
        current: Number(process.env.PLAYWRIGHT_SHARD.split('/')[0]),
        total: Number(process.env.PLAYWRIGHT_SHARD.split('/')[1]),
      }
    : undefined,

  use: {
    baseURL,
    trace: 'on-first-retry',
    screenshot: 'only-on-failure',
  },

  projects: [
    // Auth setup project — runs first to create storageState
    {
      name: 'setup',
      testMatch: /auth\.setup\.ts/,
    },

    // PR suite on Chromium: @sanity + @crud + @mocked only.
    // Excludes @visual and @performance which are run on a nightly schedule.
    {
      name: 'chromium',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      // @garak needs a Celery worker and a target to call, which only the
      // garak profile of the E2E compose starts. See the garak make target.
      // @garak also covers @garak-all and @garak-dynamic, which contain it.
      grepInvert: /@visual|@performance|@garak/,
    },

    // Smoke-only run on Firefox — keeps cross-browser coverage fast
    {
      name: 'firefox',
      use: {
        ...devices['Desktop Firefox'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      grep: /@sanity/,
    },

    // API-mocked state tests — deterministic empty/populated/error scenarios
    {
      name: 'mocked',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      grep: /@mocked/,
    },

    // Visual regression — screenshot baseline comparisons (run nightly)
    {
      name: 'visual',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
        viewport: { width: 1280, height: 800 },
      },
      dependencies: ['setup'],
      grep: /@visual/,
      snapshotPathTemplate:
        'tests/e2e/snapshots/{projectName}/{testFilePath}/{arg}{ext}',
    },

    // The garak journey — import a probe, run the test set it makes, read the
    // verdicts. Serial, because the two tests share one backend and one worker
    // and each queues jobs on it.
    {
      name: 'garak',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      // Not /@garak/: that matches @garak-all and @garak-dynamic too, and this
      // project would quietly become the half-hour sweep.
      grep: /@garak(?!-)/,
      fullyParallel: false,
      workers: 1,
    },

    // Every probe in the catalogue, through the same HTTP the screens call.
    // Run when garak moves, not on a PR: it imports the whole corpus.
    {
      name: 'garak-catalogue',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      grep: /@garak-all/,
      retries: 0,
      // Matched to the worker's own concurrency: more just queues jobs deeper
      // and pushes the big probes past their import timeout.
      workers: 4,
    },

    // The dynamic probes, which have no prompts to import and are synthesised by
    // a model instead. Needs GEMINI_API_KEY on the stack.
    {
      name: 'garak-dynamic',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      grep: /@garak-dynamic/,
      retries: 0,
      // Each test is a chain of model calls; more at once only adds latency.
      workers: 3,
    },

    // Performance threshold tests — LCP, TTFB, Load (run nightly)
    {
      name: 'performance',
      use: {
        ...devices['Desktop Chrome'],
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
      grep: /@performance/,
    },
  ],

  webServer,
});
