import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * The video Watchlist and Wishlist nav badges (static/video/video-watchlist.js
 * and video-wishlist.js, run for real in jsdom over the nav markup from
 * index.html). While an anime library is usable anime gets a badge of its
 * own beside each: the main badge is everything but anime, the anime badge
 * is anime, and the two add up to the whole list. With no anime library the
 * anime badges stay hidden and the main ones count what they always did.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
const WATCHLIST = read('static/video/video-watchlist.js');
const WISHLIST = read('static/video/video-wishlist.js');
const HTML = read('index.html');
const CSS = read('static/style.css');

function navButton(page: string): string {
  const at = HTML.indexOf(`<a class="nav-button" data-video-page="${page}"`);
  return HTML.slice(at, HTML.indexOf('</a>', at) + 4);
}

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
let watch: Record<string, number>;
let wish: Record<string, number>;

function json(data: unknown) {
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(data) } as Response);
}

beforeEach(() => {
  document.body.innerHTML = navButton('video-watchlist') + navButton('video-wishlist');
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/api/video/watchlist/counts') return json({ success: true, ...watch });
      if (url === '/api/video/wishlist/counts') return json({ success: true, ...wish });
      if (url === '/api/video/youtube/channels') return json({ channels: [] });
      return json(null);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

function run() {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(WATCHLIST)();
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(WISHLIST)();
}

const badge = (sel: string) => document.querySelector(sel) as HTMLElement;
const shown = (sel: string) => {
  const b = badge(sel);
  return b.classList.contains('hidden') ? null : b.textContent;
};

describe('with an anime library', () => {
  it('each list has an anime badge beside the main one, and the two add up', async () => {
    watch = { show: 12, anime: 5, person: 2, studio: 1, total: 20 };
    wish = { movie: 3, show: 2, episode: 9, anime: 1, anime_episode: 4, total: 18, video: 2 };
    run();
    await vi.waitFor(() => expect(shown('[data-video-wishlist-badge]')).toBe('14'));
    expect(shown('[data-video-wishlist-anime-badge]')).toBe('4');
    expect(shown('[data-video-watchlist-badge]')).toBe('15');
    expect(shown('[data-video-watchlist-anime-badge]')).toBe('5');
    // anime sits after the main badge (its non-anime twin first), where one badge used to be
    const pair = badge('[data-video-watchlist-badge]').parentElement as HTMLElement;
    expect(pair.className).toBe('dl-nav-badges');
    expect(pair.firstElementChild).toBe(badge('[data-video-watchlist-badge]'));
    expect(pair.lastElementChild).toBe(badge('[data-video-watchlist-anime-badge]'));
  });

  it('an empty anime list hides only its own badge', async () => {
    watch = { show: 3, anime: 0, person: 0, studio: 0, total: 3 };
    wish = { movie: 0, show: 0, episode: 0, anime: 0, anime_episode: 0, total: 0, video: 0 };
    run();
    await vi.waitFor(() => expect(shown('[data-video-watchlist-badge]')).toBe('3'));
    expect(shown('[data-video-watchlist-anime-badge]')).toBeNull();
    expect(shown('[data-video-wishlist-badge]')).toBeNull();
    expect(shown('[data-video-wishlist-anime-badge]')).toBeNull();
  });
});

describe('with no anime library', () => {
  it('the anime badges stay hidden and the main ones are the whole list', async () => {
    watch = { show: 12, person: 2, studio: 1, total: 15 };
    wish = { movie: 3, show: 2, episode: 9, total: 14, video: 2 };
    run();
    await vi.waitFor(() => expect(shown('[data-video-wishlist-badge]')).toBe('14'));
    expect(shown('[data-video-watchlist-badge]')).toBe('15');
    expect(shown('[data-video-wishlist-anime-badge]')).toBeNull();
    expect(shown('[data-video-watchlist-anime-badge]')).toBeNull();
  });
});

describe('the pair is styled to sit where one badge did', () => {
  it('places the pair like a badge and lays the two side by side', () => {
    expect(CSS).toContain('.dl-nav-badges {');
    expect(CSS).toContain('.dl-nav-badges > .dl-nav-badge {');
    expect(CSS).toContain('.dl-nav-badge.dl-nav-badge--anime {');
  });

  it('keeps the old hooks, so nothing else that writes a badge breaks', () => {
    expect(win.document.querySelectorAll('[data-video-watchlist-badge]')).toHaveLength(1);
    expect(win.document.querySelectorAll('[data-video-wishlist-badge]')).toHaveLength(1);
  });
});
