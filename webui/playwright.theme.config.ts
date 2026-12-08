import { defineConfig } from '@playwright/test';

/**
 * Light-mode design shots (branch light-mode-design, sandbox only). Same
 * no-server harness as the visual baselines, but run on the host and written
 * to scrap/light-mode/shots for review, not compared. One project per theme.
 *   npx playwright test -c playwright.theme.config.ts
 */
const THEMES = ['dark', 'light', 'oled', 'dim'];

export default defineConfig({
  testDir: './tests/theme',
  timeout: 90_000,
  fullyParallel: true,
  workers: 4,
  reporter: [['list']],
  projects: THEMES.map((name) => ({ name })),
  use: {
    browserName: 'chromium',
    serviceWorkers: 'block',
    contextOptions: { reducedMotion: 'reduce' },
    locale: 'en-US',
    timezoneId: 'UTC',
    deviceScaleFactor: 1,
    trace: 'off',
  },
});
