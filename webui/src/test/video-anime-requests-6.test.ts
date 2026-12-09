import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * PR 4 (anime requests, R-D6): the video Requests nav button gets an anime
 * badge beside its own, like Watchlist and Wishlist (W-D4). The main badge
 * is the asks waiting that aren't anime, the anime badge is the anime ones;
 * the two add up to everything waiting. With no anime side the server sends
 * no anime count and the main badge counts everything, as it always did.
 * Run for real in jsdom over the nav markup from index.html.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
const JS = read('static/video/video-requests.js');
const HTML = read('index.html');

function navButton(page: string): string {
  const at = HTML.indexOf(`data-video-page="${page}"`);
  const start = HTML.lastIndexOf('<a ', at);
  return HTML.slice(start, HTML.indexOf('</a>', at) + 4);
}

let counts: Record<string, number>;
let rows: Array<Record<string, unknown>>;

function json(data: unknown) {
  return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve(data) } as Response);
}

beforeEach(() => {
  document.body.innerHTML = navButton('video-requests');
  counts = {};
  rows = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string) => {
      if (url === '/api/video/requests/counts') return json({ success: true, ...counts });
      if (url === '/api/video/requests') {
        return json({
          success: true,
          requests: rows,
          pending: rows.filter((r) => r.status === 'pending').length,
        });
      }
      if (url === '/api/video/requests/options') return json({ success: true, modes: {} });
      if (url === '/api/video/downloads/quality/profiles') return json({ profiles: [] });
      return json(null);
    }),
  );
  (globalThis as Record<string, unknown>).currentProfile = { id: 1, is_admin: true };
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete (globalThis as Record<string, unknown>).currentProfile;
  delete (window as unknown as Record<string, unknown>).VideoRequests;
});

const badge = (sel: string) => document.querySelector(sel) as HTMLElement;
const main = () => badge('[data-video-requests-badge]');
const anime = () => badge('[data-video-requests-anime-badge]');
const nav = () => badge('[data-video-page="video-requests"]');

async function poll() {
  // the server said something moved: the badge asks /requests/counts
  window.dispatchEvent(
    new CustomEvent('soulsync:profile-notify', { detail: { link: 'video-requests' } }),
  );
  await vi.waitFor(() => expect(main().textContent).not.toBe('0'));
}

describe('the Requests nav badges', () => {
  it('has the anime badge beside the main one', () => {
    expect(anime()).not.toBeNull();
    expect(anime().classList.contains('dl-nav-badge--anime')).toBe(true);
    expect(main().parentElement?.classList.contains('dl-nav-badges')).toBe(true);
  });

  it('splits what is waiting into anime and the rest', async () => {
    counts = { pending: 5, anime: 2 };
    await poll();
    expect(main().textContent).toBe('3');
    expect(anime().textContent).toBe('2');
    expect(anime().classList.contains('hidden')).toBe(false);
    expect(nav().classList.contains('nav-idle')).toBe(false);
  });

  it('with no anime side the main badge counts everything', async () => {
    counts = { pending: 4 };
    await poll();
    expect(main().textContent).toBe('4');
    expect(anime().classList.contains('hidden')).toBe(true);
  });

  it('only anime waiting: the main badge hides, the button stays', async () => {
    counts = { pending: 2, anime: 2 };
    window.dispatchEvent(
      new CustomEvent('soulsync:profile-notify', { detail: { link: 'video-requests' } }),
    );
    await vi.waitFor(() => expect(anime().textContent).toBe('2'));
    expect(main().classList.contains('hidden')).toBe(true);
    expect(nav().classList.contains('nav-idle')).toBe(false);
  });

  it('nothing waiting but some on the way: no badges, the button stays (#2593)', async () => {
    counts = { pending: 0, active: 3, anime: 0 };
    window.dispatchEvent(
      new CustomEvent('soulsync:profile-notify', { detail: { link: 'video-requests' } }),
    );
    // the button starts idle in the markup: it wakes only once the counts land
    await vi.waitFor(() => expect(nav().classList.contains('nav-idle')).toBe(false));
    expect(main().classList.contains('hidden')).toBe(true);
    expect(anime().classList.contains('hidden')).toBe(true);
  });

  it('asks waiting on you turn the anime outline amber, and only then', async () => {
    counts = { pending: 3, anime: 1, moderator: 1 };
    window.dispatchEvent(
      new CustomEvent('soulsync:profile-notify', { detail: { link: 'video-requests' } }),
    );
    await vi.waitFor(() =>
      expect(anime().classList.contains('dl-nav-badge--attention')).toBe(true),
    );
    expect(anime().classList.contains('dl-nav-badge--anime')).toBe(true);
    counts = { pending: 3, anime: 1 };
    window.dispatchEvent(
      new CustomEvent('soulsync:profile-notify', { detail: { link: 'video-requests' } }),
    );
    await vi.waitFor(() =>
      expect(anime().classList.contains('dl-nav-badge--attention')).toBe(false),
    );
  });

  it('the page’s own load splits the same way', async () => {
    document.body.innerHTML +=
      '<div class="vreq-page"><div class="vreq-head"></div><div data-vreq-toolbar></div>' +
      '<div data-vreq-list></div></div>';
    rows = [
      { id: 1, kind: 'show', tmdb_id: 1, title: 'Frieren', status: 'pending', anime: true },
      { id: 2, kind: 'show', tmdb_id: 2, title: 'Severance', status: 'pending', anime: false },
      { id: 3, kind: 'movie', tmdb_id: 3, title: 'Dune', status: 'pending', anime: false },
    ];
    document.dispatchEvent(
      new CustomEvent('soulsync:video-page-shown', { detail: 'video-requests' }),
    );
    await vi.waitFor(() => expect(anime().textContent).toBe('1'));
    expect(main().textContent).toBe('2');
  });
});
