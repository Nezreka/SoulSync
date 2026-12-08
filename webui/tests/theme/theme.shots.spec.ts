import type { RequestHandler } from 'msw';

import { expect, test, type Page } from '@playwright/test';
import { mkdirSync, writeFileSync } from 'node:fs';

import { routeHandlers, shellHandlers } from '../visual/fixtures';
import { ORIGIN } from '../visual/harness';
import { findLowContrast } from './contrast-probe';
import { extraHandlers } from './theme-fixtures';
import { installThemeShell, local } from './theme-harness';

/**
 * Light-mode design shots: every key page in each theme (the project name),
 * desktop and phone, written to scrap/light-mode/shots/<theme>/ for review.
 * Not a baseline: nothing is compared.
 */

interface Shot {
  name: string;
  path: string;
  handlers?: RequestHandler[];
  act?: (page: Page) => Promise<unknown>;
  /** runs before the page loads */
  init?: (page: Page) => Promise<unknown>;
  /** also shoot the whole scrolled page */
  full?: boolean;
}

const SHOTS: Shot[] = [
  { name: 'dashboard', path: '/dashboard', full: true },
  { name: 'library', path: '/library', handlers: routeHandlers.library },
  {
    name: 'artist',
    path: '/artist-detail/library/42',
    handlers: routeHandlers['artist-detail'],
    full: true,
  },
  { name: 'discover', path: '/discover', handlers: routeHandlers.discover, full: true },
  {
    name: 'settings-devices',
    path: '/settings',
    handlers: routeHandlers.settings,
    act: async (page) => {
      await page.evaluate(() =>
        (window as unknown as { switchSettingsTab?: (t: string) => void }).switchSettingsTab?.(
          'devices',
        ),
      );
      await page.waitForTimeout(600);
    },
  },
  { name: 'downloads', path: '/active-downloads' },
  // the version button's release notes: the big version number in the corner
  // was a white outline and vanished on light
  {
    name: 'release-modal',
    path: '/dashboard',
    act: async (page) => {
      await page.evaluate(() =>
        (
          window as unknown as { SoulSyncReleaseModal?: { open: (o?: unknown) => void } }
        ).SoulSyncReleaseModal?.open({ version: '3.7.2' }),
      );
      await page.waitForTimeout(800);
    },
  },
  { name: 'player-home', path: '/player' },
  { name: 'player-album', path: '/player/music/album/7' },
  { name: 'video-title', path: '/player/title/movie/603' },
  // another accent: the light theme's accent-ink is worked out from it
  {
    name: 'artist-purple',
    path: '/artist-detail/library/42',
    handlers: routeHandlers['artist-detail'],
    init: (page) => page.addInitScript(() => localStorage.setItem('soulsync-accent', '#8b5cf6')),
  },
];

const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'phone', width: 390, height: 844 },
];

const FROZEN_NOW = new Date('2025-01-13T10:00:00Z');

async function stabilise(page: Page) {
  await page.clock.setFixedTime(FROZEN_NOW);
  await page.addInitScript(() => {
    localStorage.setItem('soulsync_setup_welcome_dismissed', '1');
    localStorage.setItem('soulsync_helper_discovered', '1');
    let seed = 0x2f6b1d3a;
    Math.random = () => {
      seed = (seed + 0x6d2b79f5) | 0;
      let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  });
}

async function freeze(page: Page) {
  await page.evaluate(async () => {
    for (const a of document.getAnimations()) {
      if (a.effect?.getComputedTiming().iterations === Infinity) a.cancel();
      else a.finish();
    }
    await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
  });
}

const OUT = local.out ?? '../scrap/light-mode/shots';

for (const vp of VIEWPORTS) {
  test.describe(vp.name, () => {
    test.use({
      viewport: { width: vp.width, height: vp.height },
      isMobile: vp.name === 'phone',
      hasTouch: vp.name === 'phone',
    });
    for (const shot of SHOTS) {
      test(shot.name, async ({ page }, info) => {
        const theme = info.project.name;
        const unmatched: string[] = [];
        await stabilise(page);
        await shot.init?.(page);
        await installThemeShell(
          page,
          [
            ...(extraHandlers[shot.name] ?? []),
            ...(shot.handlers ?? []),
            ...extraHandlers.shell,
            ...shellHandlers,
          ],
          unmatched,
          { theme },
        );
        const errors: string[] = [];
        page.on('pageerror', (e) => errors.push(String(e)));
        await page.goto(`${ORIGIN}${shot.path}`);
        await page.waitForLoadState('networkidle');
        await page.waitForTimeout(1200);
        await shot.act?.(page);
        await page.evaluate(() => document.fonts.ready);
        await freeze(page);
        mkdirSync(`${OUT}/${theme}`, { recursive: true });
        await page.screenshot({ path: `${OUT}/${theme}/${vp.name}-${shot.name}.png` });
        mkdirSync(`${OUT}/_contrast/${theme}`, { recursive: true });
        writeFileSync(
          `${OUT}/_contrast/${theme}/${vp.name}-${shot.name}.json`,
          JSON.stringify(await findLowContrast(page), null, 1),
        );
        if (shot.full && vp.name === 'desktop') {
          const main = page.locator('.main-content');
          if (await main.count()) {
            const overflow = await main.evaluate((el) => el.scrollHeight - el.clientHeight);
            if (overflow > 0) {
              await page.setViewportSize({
                width: vp.width,
                height: Math.min(vp.height + overflow, 4000),
              });
              await page.waitForTimeout(500);
              await freeze(page);
              await page.screenshot({ path: `${OUT}/${theme}/${vp.name}-${shot.name}-full.png` });
            }
          }
        }
        if (theme === 'dark') {
          mkdirSync(`${OUT}/_log`, { recursive: true });
          writeFileSync(
            `${OUT}/_log/${vp.name}-${shot.name}.json`,
            JSON.stringify({ unmatched: [...new Set(unmatched)], errors }, null, 1),
          );
        }
        expect(true).toBe(true);
      });
    }
  });
}
