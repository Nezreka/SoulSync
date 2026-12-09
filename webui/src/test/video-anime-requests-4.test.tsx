import { render, screen } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { EpisodeListProps } from '@/features/video-library/types';

import { EpisodeList } from '@/features/video-library/episode-list';

/**
 * PR 4 (anime requests, R-D5): the Request / Get buttons and the ask dialog
 * go by anime's own mode for an anime show. A card or a page that carries
 * the server's anime mark asks /requests/options?kind=anime; an unmarked
 * show asks by its title (?kind=show&tmdb_id=), the server places it and
 * says so (``anime``), and the dialog words itself from that. What is
 * posted is still a show or an episode (anime is placed, never stored).
 */

const JS = readFileSync(resolve(process.cwd(), 'static/video/video-requests.js'), 'utf8');
const GET = readFileSync(resolve(process.cwd(), 'static/video/video-get-modal.js'), 'utf8');

type Win = Window & Record<string, unknown>;
const win = window as unknown as Win;
let posts: Array<Record<string, unknown>>;
let optionUrls: string[];
let options: Record<string, unknown>;
let modes: Record<string, string>;
let quotas: Record<string, unknown> | null;
const toasts: Array<[string, string]> = [];

function json(data: unknown, status = 200) {
  return Promise.resolve({
    ok: status < 400,
    status,
    json: () => Promise.resolve(data),
  } as Response);
}

beforeEach(() => {
  document.body.innerHTML = '';
  posts = [];
  optionUrls = [];
  toasts.length = 0;
  // tv can't be asked for, anime can: the split R-D5 is about
  modes = { movie: 'ask', show: 'none', anime: 'ask', youtube: 'none' };
  options = {};
  quotas = null;
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      if (method === 'POST' && url === '/api/video/requests') {
        posts.push(JSON.parse(init?.body as string) as Record<string, unknown>);
        return json({ success: true, id: 9, asked: true });
      }
      if (url === '/api/video/requests') {
        return json({ success: true, requests: [], quota: null, quotas });
      }
      if (url === '/api/video/requests/options') return json({ success: true, modes });
      if (url.startsWith('/api/video/requests/options?')) {
        optionUrls.push(url);
        return json(options);
      }
      if (url === '/api/video/requests/counts') return json({ success: true, pending: 0 });
      return json(null, 404);
    }),
  );
  (globalThis as Record<string, unknown>).currentProfile = { id: 5, is_admin: false };
  win.showToast = (m: string, t?: string) => {
    toasts.push([m, t || '']);
  };
  vi.stubGlobal('requestAnimationFrame', (cb: () => void) => setTimeout(cb, 0));
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(JS)();
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete (globalThis as Record<string, unknown>).currentProfile;
  delete win.showToast;
  delete win.VideoRequests;
  delete win.VideoGet;
});

interface VR {
  request: (i: unknown) => Promise<unknown>;
  access: (force?: boolean) => Promise<unknown>;
  canGet: (k: string, anime?: boolean) => boolean;
  mayAsk: (k: string, anime?: boolean) => boolean;
  cardButton: (o: Record<string, unknown>) => string;
}
const vr = () => win.VideoRequests as unknown as VR;
const sheet = () => document.querySelector('.vreq-sheet--ask') as HTMLElement;
const settle = () => new Promise((r) => setTimeout(r, 0));
async function ready() {
  await vr().access(true);
}

describe('the buttons go by anime’s mode for a marked show', () => {
  it('asks and gets per the mark', async () => {
    await ready();
    expect(vr().mayAsk('show')).toBe(false);
    expect(vr().mayAsk('show', true)).toBe(true);
    expect(vr().mayAsk('episode', true)).toBe(true);
    expect(vr().mayAsk('movie', true)).toBe(true);
    modes.show = 'download';
    await vr().access(true);
    expect(vr().canGet('show')).toBe(true);
    expect(vr().canGet('show', true)).toBe(false);
  });

  it('draws a card button for an anime show a tv-less member may ask for', async () => {
    await ready();
    expect(vr().cardButton({ kind: 'show', tmdbId: 1, title: 'TV show' })).toBe('');
    const html = vr().cardButton({ kind: 'show', tmdbId: 2, title: 'Frieren', anime: true });
    expect(html).toContain('data-vreq-card');
    expect(html).toContain('data-anime="1"');
  });

  it('a search / discover card for an anime show asks instead of getting', async () => {
    modes = { movie: 'download', show: 'download', anime: 'ask', youtube: 'none' };
    await ready();
    // eslint-disable-next-line @typescript-eslint/no-implied-eval
    new Function(GET)();
    const get = win.VideoGet as unknown as { cardButton: (o: Record<string, unknown>) => string };
    const tv = get.cardButton({ kind: 'show', tmdbId: 1, title: 'TV show', source: 'tmdb' });
    expect(tv).toContain('vget-btn');
    const anime = get.cardButton({
      kind: 'show',
      tmdbId: 2,
      title: 'Frieren',
      source: 'tmdb',
      anime: true,
    });
    expect(anime).not.toContain('vget-btn');
    expect(anime).toContain('data-anime="1"');
  });
});

describe('the ask', () => {
  it('a marked show asks as anime and posts a show', async () => {
    await ready();
    options = { success: true, kind: 'show', anime: true, mode: 'ask', qualities: [] };
    const done = vr().request({ kind: 'show', tmdb_id: 2, title: 'Frieren', anime: true });
    await vi.waitFor(() => expect(sheet()).not.toBeNull());
    expect(optionUrls).toEqual(['/api/video/requests/options?kind=anime&tmdb_id=2']);
    expect(sheet().textContent).toContain('Anime');
    (sheet().querySelector('[data-vreq-sheet-go]') as HTMLButtonElement).click();
    await done;
    expect(posts[0]).toMatchObject({ kind: 'show', tmdb_id: 2 });
  });

  it('an unmarked show asks by title and words itself from the server’s answer', async () => {
    modes.show = 'ask';
    await ready();
    options = { success: true, kind: 'show', anime: true, mode: 'ask', qualities: [] };
    const done = vr().request({ kind: 'episode', tmdb_id: 3, season: 1, episode: 2, title: 'X' });
    await vi.waitFor(() => expect(sheet()).not.toBeNull());
    expect(optionUrls).toEqual(['/api/video/requests/options?kind=show&tmdb_id=3']);
    expect(sheet().textContent).toContain('Anime episode');
    (sheet().querySelector('[data-vreq-sheet-go]') as HTMLButtonElement).click();
    await done;
    expect(posts[0]).toMatchObject({ kind: 'episode', tmdb_id: 3, season: 1, episode: 2 });
  });

  it('says anime when anime is not part of the profile', async () => {
    await ready();
    options = { success: true, kind: 'show', anime: true, mode: 'none', qualities: [] };
    await vr().request({ kind: 'show', tmdb_id: 2, title: 'Frieren', anime: true });
    expect(toasts.some(([m]) => m.startsWith('Anime isn’t part of your profile'))).toBe(true);
    expect(posts).toEqual([]);
  });

  it('an anime ask spends the anime limit', async () => {
    quotas = {
      tv: { kind: 'tv', limit: 5, used: 0, remaining: 5, days: 7 },
      anime: { kind: 'anime', limit: 2, used: 2, remaining: 0, days: 7 },
    };
    await ready();
    options = { success: true, kind: 'show', anime: true, mode: 'ask', qualities: [] };
    await vr().request({ kind: 'show', tmdb_id: 2, title: 'Frieren', anime: true });
    expect(toasts.some(([m]) => m.includes('anime requests'))).toBe(true);
    expect(posts).toEqual([]);
  });

  it('a card click carries the mark', async () => {
    await ready();
    options = { success: true, kind: 'show', anime: true, mode: 'ask', qualities: [] };
    document.body.innerHTML = vr().cardButton({
      kind: 'show',
      tmdbId: 2,
      title: 'Frieren',
      anime: true,
    });
    (document.querySelector('[data-vreq-card]') as HTMLButtonElement).click();
    await vi.waitFor(() => expect(optionUrls.length).toBe(1));
    expect(optionUrls[0]).toBe('/api/video/requests/options?kind=anime&tmdb_id=2');
    await settle();
  });
});

describe('the show page and its episodes', () => {
  it('the page passes its anime mark to the buttons and the ask', () => {
    const DETAIL = readFileSync(resolve(process.cwd(), 'static/video/video-detail.js'), 'utf8');
    expect(DETAIL).toContain('_vr.mayAsk(d.kind, d.is_anime)');
    expect(DETAIL).toContain('anime: !!d.is_anime })');
    expect(DETAIL).toContain("source: lib ? 'library' : 'tmdb', anime: !!data.is_anime }");
  });

  it('an anime show’s episode row asks with the mark', () => {
    const seen: Array<Record<string, unknown>> = [];
    win.VideoRequests = {
      cardButton: (o: Record<string, unknown>) => {
        seen.push(o);
        return `<button type="button" data-vreq-card>Request E${String(o.episode)}</button>`;
      },
    };
    const props: EpisodeListProps = {
      show: { id: 7, title: 'Frieren', year: 2023, tmdbId: 209867, source: 'tmdb', anime: true },
      season: {
        id: 1,
        season_number: 1,
        episode_monitored: 0,
        episodes: [{ episode_number: 2, title: 'Two', air_date: '2023-10-06', owned: false }],
      },
      missingOnly: false,
      nextUp: null,
      canDownload: false,
      canGrab: true,
      downloads: {},
      finished: {},
    };
    render(<EpisodeList {...props} />);
    expect(screen.getByText('Request E2')).toBeTruthy();
    expect(seen[0]).toMatchObject({ kind: 'episode', tmdbId: 209867, anime: true });
  });
});
