import { defineConfig } from '@playwright/test';

/**
 * cold first-load timings (tests/perf). no flask: a node server renders
 * index.html, serves webui/static gzipped and answers /api from the visual
 * fixtures after PERF_API_MS. build first. see tests/perf/coldload.perf.spec.ts.
 */
const chromiumPath = process.env.PLAYWRIGHT_CHROMIUM_PATH;

export default defineConfig({
  testDir: './tests/perf',
  timeout: 180_000,
  workers: 1,
  reporter: [['list']],
  use: {
    browserName: 'chromium',
    launchOptions: chromiumPath ? { executablePath: chromiumPath } : undefined,
    trace: 'off',
  },
});
