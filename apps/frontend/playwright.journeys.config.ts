import { defineConfig, devices } from '@playwright/test';

/**
 * Records the batch journeys as video, against the e2e Docker stack.
 * Not part of any suite: `*.journey.ts` is outside what the main config matches.
 *
 *   npx playwright test -c playwright.journeys.config.ts
 *
 * Output lands in the gitignored playground, so the recordings survive the
 * harness being removed again.
 */
// Playwright clears `outputDir` for every run, so two different runs must never
// share one. Set JOURNEY_OUT per run rather than reusing a folder that already
// holds a recording you want to keep.
const OUT = process.env.JOURNEY_OUT ?? '../../playground/journeys-latest';

export default defineConfig({
  testDir: './tests/e2e',
  // One at a time, so the recordings read as journeys rather than a race.
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 180_000,
  outputDir: `${OUT}/takes`,
  reporter: [
    ['list'],
    ['html', { outputFolder: `${OUT}/report`, open: 'never' }],
  ],

  use: {
    baseURL: 'http://localhost:3000',
    trace: 'on',
    video: { mode: 'on', size: { width: 1280, height: 800 } },
    viewport: { width: 1280, height: 800 },
    // Journeys are paced to be watched, so give each step room.
    actionTimeout: 30_000,
  },

  projects: [
    { name: 'setup', testMatch: /auth\.setup\.ts/ },
    {
      name: 'journeys',
      testMatch: /journeys\/.*\.journey\.ts/,
      use: {
        ...devices['Desktop Chrome'],
        viewport: { width: 1280, height: 800 },
        storageState: 'tests/e2e/.auth/user.json',
      },
      dependencies: ['setup'],
    },
  ],

  // The dev server is expected to be up already, pointed at the Docker backend.
  webServer: {
    command: 'npm run dev:turbo',
    url: 'http://localhost:3000',
    reuseExistingServer: true,
    timeout: 180_000,
    env: {
      BACKEND_URL: process.env.BACKEND_URL || 'http://localhost:8080',
      WS_URL: process.env.WS_URL || 'ws://localhost:8080/ws',
      NEXTAUTH_SECRET:
        process.env.NEXTAUTH_SECRET || 'test-secret-for-e2e-tests-only',
      FRONTEND_URL: 'http://localhost:3000',
    },
  },
});
