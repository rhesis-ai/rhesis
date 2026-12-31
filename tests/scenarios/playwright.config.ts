import { defineConfig } from '@playwright/test';
import path from 'path';

// Run through ./rh scenarios, which sets the URLs for this checkout's stack.
const RUN = process.env.SCENARIO_RUN ?? 'local';
const OUT = path.join(__dirname, 'out');

export default defineConfig({
  testDir: path.join(__dirname, 'scenarios'),
  outputDir: path.join(OUT, '.pw', RUN),
  // Scenarios share one stack and some change shared settings, so they run one at a time.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  timeout: 20 * 60_000,
  expect: { timeout: 60_000 },
  reporter: [['list'], ['json', { outputFile: path.join(OUT, RUN, '_report.json') }]],
  use: {
    baseURL: process.env.FRONTEND_URL,
    viewport: { width: 1440, height: 900 },
    actionTimeout: 60_000,
    navigationTimeout: 180_000,
  },
  projects: [
    { name: 'setup', testMatch: /auth\.setup\.ts/ },
    { name: 'scenarios', testMatch: /.*\.spec\.ts/, dependencies: ['setup'] },
  ],
});
