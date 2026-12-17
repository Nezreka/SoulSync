import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * The games sidebar never showed a count. refreshGamesBadges asked a BADGE
 * whether the sidebar was on screen, and a badge with nothing to show is
 * display:none (offsetParent null), so with every badge at 0 the counts were
 * never fetched and every badge stayed at 0 for good. It asks the nav now.
 *
 * Runs the REAL gamesNavShown/refreshGamesBadges lifted out of video-side.js.
 * jsdom has no layout, so "on screen" is the nav's offsetParent, stubbed.
 */

const SIDE = readFileSync(resolve(process.cwd(), 'static/video/video-side.js'), 'utf8').replace(
  /\r\n/g,
  '\n',
);

function load(): () => void {
  const src = [
    extractFunction('gamesNavShown', SIDE),
    extractFunction('refreshGamesBadges', SIDE),
    'return refreshGamesBadges;',
  ].join('\n');
  return new Function(src)() as () => void;
}

function mountNav(shown: boolean) {
  document.body.innerHTML = `
    <nav class="sidebar-nav games-nav">
      <a class="nav-button"><span class="dl-nav-badge hidden" data-games-badge="wishlist">0</span></a>
      <a class="nav-button"><span class="dl-nav-badge hidden" data-games-badge="downloads">0</span></a>
      <a class="nav-button"><span class="dl-nav-badge hidden" data-games-badge="watchlist">0</span></a>
    </nav>`;
  const nav = document.querySelector('.games-nav')!;
  Object.defineProperty(nav, 'offsetParent', { get: () => (shown ? document.body : null) });
}

const flush = () => new Promise((r) => setTimeout(r, 0));

describe('games sidebar counts', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    document.body.innerHTML = '';
  });

  it('fetches while every badge is still hidden at 0, and shows the nonzero ones', async () => {
    mountNav(true);
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: () => Promise.resolve({ wishlist: 28, downloads: 2, watchlist: 0 }),
    });
    vi.stubGlobal('fetch', fetchMock);

    load()();
    await flush();
    await flush();

    expect(fetchMock).toHaveBeenCalledWith('/api/games/nav-counts', expect.anything());
    const badge = (k: string) => document.querySelector(`[data-games-badge="${k}"]`)!;
    expect(badge('wishlist').textContent).toBe('28');
    expect(badge('wishlist').classList.contains('hidden')).toBe(false);
    expect(badge('downloads').textContent).toBe('2');
    // zero stays hidden, like the music and video sides
    expect(badge('watchlist').classList.contains('hidden')).toBe(true);
  });

  it('asks nothing while the games sidebar is not the one on screen', async () => {
    mountNav(false);
    const fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
    load()();
    await flush();
    expect(fetchMock).not.toHaveBeenCalled();
  });
});
