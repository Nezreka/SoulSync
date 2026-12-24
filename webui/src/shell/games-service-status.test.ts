/**
 * The games side had no Service Status at the bottom of its sidebar: music and
 * video each show their own, games showed nothing. It has three rows of its
 * own now and a window that says more and leads into Settings.
 */

import { HttpResponse, http } from 'msw';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import {
  type GamesServiceStatus,
  gamesServiceRows,
  startGamesServiceStatus,
} from './games-service-status';

const page = new DOMParser().parseFromString(
  readFileSync(resolve(process.cwd(), 'index.html'), 'utf8'),
  'text/html',
);
const SECTION = page.querySelector('.status-section[data-games-only]')!.outerHTML;

const here = { installed: true, outdated: false, can_install: true };
const GOOD: GamesServiceStatus = {
  metadata: { igdb: true, screenscraper: true },
  host: here,
  bridge: here,
  download: [
    { id: 'torrent', ready: true },
    { id: 'usenet', ready: false },
    { id: 'soulseek', ready: true },
  ],
};

let asked = 0;
let answer: GamesServiceStatus = GOOD;

const settle = () => new Promise((r) => setTimeout(r, 30));
const row = (id: string) => document.querySelector<HTMLElement>(`[data-games-service="${id}"]`)!;
const win = () => document.getElementById('games-sources-overlay');
const go = async (side: string) => {
  document.body.dataset.side = side;
  await settle();
};

beforeEach(() => {
  asked = 0;
  answer = GOOD;
  document.body.innerHTML = SECTION;
  document.body.dataset.side = 'music';
  window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true }) as never;
  window.showToast = vi.fn() as never;
  server.use(
    http.get('/api/games/service-status', () => {
      asked++;
      return HttpResponse.json(answer);
    }),
  );
});

afterEach(() => {
  document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
  document.body.innerHTML = '';
  delete document.body.dataset.side;
  delete (window as Partial<Window>).SoulSyncWebRouter;
});

describe('the rows', () => {
  it('say what is set up, in the order downloads are tried', () => {
    expect(gamesServiceRows(GOOD)).toEqual({
      metadata: { dot: 'connected', name: 'IGDB / ScreenScraper' },
      host: { dot: 'connected', name: 'Game host' },
      download: { dot: 'connected', name: 'Torrent → Usenet → Soulseek' },
    });
  });

  it.each([
    [false, true, 'IGDB not set up'],
    [true, false, 'ScreenScraper not set up'],
    [false, false, 'Game info not set up'],
  ])('name the service that is missing (%s, %s)', (igdb, screenscraper, name) => {
    expect(gamesServiceRows({ ...GOOD, metadata: { igdb, screenscraper } }).metadata).toEqual({
      dot: 'disconnected',
      name,
    });
  });

  it('say when the host or the bridge waits for its update, and when there is no host', () => {
    const old = { ...here, outdated: true };
    const host = (s: Partial<GamesServiceStatus>) => gamesServiceRows({ ...GOOD, ...s }).host;
    expect(host({ host: old })).toEqual({ dot: 'fallback', name: 'Game host: update' });
    expect(host({ bridge: old })).toEqual({ dot: 'fallback', name: 'Remote play: update' });
    expect(host({ host: { ...here, installed: false } })).toEqual({
      dot: 'disconnected',
      name: 'No game host',
    });
    // nobody here can press Update: no amber light that never goes out
    expect(host({ host: { ...old, can_install: false } }).dot).toBe('connected');
    // the bridge is for a console or a PC: games play without it
    expect(host({ bridge: { ...here, installed: false } }).dot).toBe('connected');
  });

  it('go red only when no source can work', () => {
    const dot = (...ready: Array<boolean | null>) =>
      gamesServiceRows({ ...GOOD, download: ready.map((r) => ({ id: 'torrent', ready: r })) })
        .download.dot;
    expect(dot(false, false)).toBe('disconnected');
    expect(dot(false, null)).toBe('connected');
    expect(gamesServiceRows({ ...GOOD, download: [] }).download).toEqual({
      dot: 'disconnected',
      name: 'No download source',
    });
  });
});

describe('the sidebar', () => {
  it('asks when the games side opens, not on the other sides', async () => {
    startGamesServiceStatus();
    await settle();
    expect(asked).toBe(0);
    await go('games');
    expect(asked).toBe(1);
    expect(row('download').textContent).toContain('Torrent → Usenet → Soulseek');
    expect(row('host').querySelector('.status-dot')!.className).toBe('status-dot connected');
    expect(row('metadata').dataset.statusReady).toBe('true');
    await go('video');
    expect(asked).toBe(1);
  });

  it('never asks for a member: the section is the admin only (#2155)', async () => {
    window.getCurrentProfileContext = () => ({ profileId: 2, isAdmin: false }) as never;
    startGamesServiceStatus();
    await go('games');
    expect(asked).toBe(0);
  });

  it('keeps what it knew when the server does not answer', async () => {
    startGamesServiceStatus();
    await go('games');
    server.use(
      http.get('/api/games/service-status', () => new HttpResponse(null, { status: 503 })),
    );
    await go('music');
    await go('games');
    expect(row('host').textContent).toContain('Game host');
    expect(row('host').querySelector('.status-dot')!.className).toBe('status-dot connected');
  });

  it('really tests both services from the bolt, and says what they said', async () => {
    let tests = 0;
    server.use(
      http.post('/api/games/service-status/test', () => {
        tests++;
        return HttpResponse.json({
          success: false,
          message: 'IGDB works. ScreenScraper refused the user name or password',
        });
      }),
    );
    startGamesServiceStatus();
    row('metadata').querySelector<HTMLElement>('[data-games-test]')!.click();
    await settle();
    expect(tests).toBe(1);
    expect(window.showToast).toHaveBeenCalledWith(
      'IGDB works. ScreenScraper refused the user name or password',
      'error',
    );
    expect(win()).toBeNull();
  });
});

describe('the window', () => {
  it('opens at the row that was clicked and shows the sources with what is missing', async () => {
    startGamesServiceStatus();
    row('download').click();
    await settle();
    expect(win()!.querySelector('.ss-tab.active')!.textContent).toContain('Downloads');
    const steps = [...win()!.querySelectorAll('.ss-chain-step')].map((li) => [
      li.querySelector('.ss-chain-name')!.textContent,
      li.querySelector('.ss-chip')!.textContent,
    ]);
    expect(steps).toEqual([
      ['Torrent', 'Ready'],
      ['Usenet', 'Needs setup'],
      ['Soulseek', 'Ready'],
    ]);
  });

  it.each([
    ['metadata', '/settings?tab=connections&view=games'],
    ['host', '/settings?tab=library&view=emulation'],
    ['download', '/settings?tab=downloads&view=sources&kind=games'],
  ])('leads from %s to its own place in Settings', async (id, href) => {
    const navigateToHref = vi.fn(async () => true);
    window.SoulSyncWebRouter = { navigateToHref } as never;
    startGamesServiceStatus();
    row('host').click();
    await settle();
    win()!.querySelector<HTMLElement>(`[data-tab="${id}"]`)!.click();
    win()!.querySelector<HTMLElement>('[data-go]')!.click();
    await settle();
    expect(navigateToHref).toHaveBeenCalledWith(href);
    expect(win()).toBeNull();
  });

  it('shows an update that waits, for the bridge too', async () => {
    answer = { ...GOOD, bridge: { ...here, outdated: true } };
    startGamesServiceStatus();
    row('host').click();
    await settle();
    const facts = [...win()!.querySelectorAll('.ss-fact')].map((f) =>
      f.textContent!.replace(/\s+/g, ' ').trim(),
    );
    expect(facts).toEqual(['Game hostReady', 'Remote play bridgeUpdate ready']);
    // the tabs say it short: a sidebar line is too long for them
    expect([...win()!.querySelectorAll('.ss-tab-cur')].map((t) => t.textContent)).toEqual([
      'Set up',
      'Update ready',
      'Torrent first',
    ]);
  });

  it('opens from the keyboard, and Escape closes it', async () => {
    startGamesServiceStatus();
    document
      .querySelector('.status-section')!
      .dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
    await settle();
    expect(win()).not.toBeNull();
    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
    expect(win()).toBeNull();
  });

  it('says so when the status cannot be loaded', async () => {
    vi.resetModules();
    const fresh = await import('./games-service-status');
    server.use(
      http.get('/api/games/service-status', () => new HttpResponse(null, { status: 500 })),
    );
    fresh.startGamesServiceStatus();
    row('host').click();
    await settle();
    expect(win()!.querySelector('.ss-panel')!.textContent).toBe("Couldn't load the games status.");
  });
});
