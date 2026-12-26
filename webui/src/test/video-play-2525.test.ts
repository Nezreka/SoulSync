/**
 * #2525: Play / Resume in soulsync's own player from the manager. the cards
 * and detail page draw a hidden button the server has to vouch for
 * (/api/player/playable), and the player page plays on arrival (?play=1):
 * a show its next up, a season its first unwatched, an episode itself.
 */

import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { DetailSeason } from '@/routes/player/-player.types';

import {
  episodeHref,
  resetPlayable,
  seasonHref,
  showPlayable,
} from '@/features/video-library/play-in-player';
import { arrivalEpisode, playSearch } from '@/routes/player/-lib/play-on-arrival';

const PLAY_JS = readFileSync(resolve(process.cwd(), 'static/video/video-play.js'), 'utf8');
const INDEX = readFileSync(resolve(process.cwd(), 'index.html'), 'utf8');
const DISCOVER = readFileSync(resolve(process.cwd(), 'static/video/video-discover.js'), 'utf8');
const SEARCH = readFileSync(resolve(process.cwd(), 'static/video/video-search.js'), 'utf8');
const DETAIL = readFileSync(resolve(process.cwd(), 'static/video/video-detail.js'), 'utf8');

type VideoPlayApi = {
  href: (kind: string, id: number | string, o?: Record<string, unknown>) => string;
  cardButton: (o: Record<string, unknown>) => string;
  detailButton: (o: Record<string, unknown>) => string;
  hydrate: (root: ParentNode) => Promise<void>;
  forget: () => void;
};

function loadPlay(): VideoPlayApi {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  new Function(PLAY_JS)();
  return (window as unknown as { VideoPlay: VideoPlayApi }).VideoPlay;
}

function season(n: number, eps: Array<[number, number, { owned?: boolean; watched?: boolean }?]>) {
  return {
    season_number: n,
    episodes: eps.map(([id, num, o]) => ({
      id,
      episode_number: num,
      owned: o?.owned,
      watched: o?.watched,
    })),
  } as unknown as DetailSeason;
}

afterEach(() => {
  vi.unstubAllGlobals();
  resetPlayable();
  document.body.innerHTML = '';
});

describe('the player plays on arrival', () => {
  it('reads the flag', () => {
    expect(playSearch({ play: '1' })).toEqual({ play: true });
    expect(playSearch({ play: 1 })).toEqual({ play: true });
    expect(playSearch({ play: '0' })).toEqual({});
    expect(playSearch({})).toEqual({});
  });

  it('a season plays its first unwatched owned episode', () => {
    const seasons = [
      season(1, [
        [11, 1, { watched: true }],
        [12, 2],
      ]),
      season(2, [
        [21, 1, { watched: true }],
        [22, 2, { owned: false }],
        [23, 3],
      ]),
    ];
    expect(arrivalEpisode(seasons, 2, 12)).toBe(23);
    // a season watched through starts at its top again
    expect(arrivalEpisode([season(3, [[31, 1, { watched: true }]])], 3, undefined)).toBe(31);
    // a season with nothing on disk plays nothing
    expect(arrivalEpisode([season(4, [[41, 1, { owned: false }]])], 4, undefined)).toBeUndefined();
  });

  it('a show plays what is up next, else its first owned episode', () => {
    const seasons = [
      season(1, [
        [11, 1, { owned: false }],
        [12, 2],
      ]),
    ];
    expect(arrivalEpisode(seasons, undefined, 99)).toBe(99);
    expect(arrivalEpisode(seasons, undefined, undefined)).toBe(12);
  });
});

describe('the manager links into the player', () => {
  it('builds the player urls', () => {
    const vp = loadPlay();
    expect(vp.href('movie', 9)).toBe('/player/movies/9?play=1');
    expect(vp.href('show', 4)).toBe('/player/tv/4?play=1');
    expect(vp.href('show', 4, { season: 2 })).toBe('/player/tv/4?play=1&season=2');
    expect(vp.href('episode', 77, { showId: 4 })).toBe('/player/tv/4/episode/77?play=1');
    expect(seasonHref(4, 0)).toBe('/player/tv/4?play=1&season=0');
    expect(episodeHref(4, 77)).toBe('/player/tv/4/episode/77?play=1');
  });

  it('only an owned movie or show gets a button, hidden until checked', () => {
    const vp = loadPlay();
    expect(vp.cardButton({ kind: 'movie', libraryId: null, title: 'Heat' })).toBe('');
    expect(vp.cardButton({ kind: 'youtube', libraryId: 3, title: 'x' })).toBe('');
    const html = vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat "95"' });
    const host = document.createElement('div');
    host.innerHTML = html;
    expect(host.querySelector('button')!.hidden).toBe(true);
    expect(html).toContain('data-vplay="movie"');
    expect(html).toContain('Heat &quot;95&quot;');
  });

  it('a profile without movies gets no button at all', () => {
    vi.stubGlobal('SoulSyncPerms', { on: (p: string) => p === 'tv.access' });
    const vp = loadPlay();
    expect(vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat' })).toBe('');
    expect(vp.cardButton({ kind: 'show', libraryId: 8, title: 'X' })).not.toBe('');
  });

  it('a profile with anime alone gets the show button (the server holds each title to its kind)', () => {
    vi.stubGlobal('SoulSyncPerms', { on: (p: string) => p === 'anime.access' });
    const vp = loadPlay();
    expect(vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat' })).toBe('');
    expect(vp.cardButton({ kind: 'show', libraryId: 8, title: 'Frieren' })).not.toBe('');
  });

  it('shows the playable ones in one request, Resume where it is part way', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        success: true,
        movies: [7],
        shows: [],
        resume: { movies: [7], shows: [] },
      }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    const vp = loadPlay();
    vp.forget();
    document.body.innerHTML =
      vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat' }) +
      vp.cardButton({ kind: 'show', libraryId: 8, title: 'Kept out' }) +
      vp.detailButton({ kind: 'movie', libraryId: 7, title: 'Heat' });
    await vp.hydrate(document);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(
      (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body as string,
    );
    expect(body).toEqual({ movies: [7], shows: [8] });
    const [card, kept, main] = Array.from(
      document.querySelectorAll<HTMLButtonElement>('[data-vplay]'),
    );
    expect(card.hidden).toBe(false);
    expect(card.getAttribute('aria-label')).toBe('Resume Heat in the player');
    expect(kept.hidden).toBe(true);
    expect(main.hidden).toBe(false);
    expect(main.textContent).toContain('Resume');
  });

  it('a failed check draws nothing and asks again next time', async () => {
    const fetchMock = vi.fn(async () => ({ ok: false, json: async () => null }));
    vi.stubGlobal('fetch', fetchMock);
    const vp = loadPlay();
    vp.forget();
    document.body.innerHTML = vp.cardButton({ kind: 'movie', libraryId: 5, title: 'A' });
    await vp.hydrate(document);
    expect(document.querySelector<HTMLButtonElement>('[data-vplay]')!.hidden).toBe(true);
    await vp.hydrate(document);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('the Play inside a card link opens the player, not the details page', () => {
    const go = vi.fn(() => Promise.resolve(true));
    vi.stubGlobal('SoulSyncWebRouter', { navigateToHref: go });
    const vp = loadPlay();
    document.body.innerHTML =
      '<a class="vsr-card" href="/video-detail/library/movie/7"><div class="vsr-poster">' +
      vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat' }) +
      '</div></a>';
    const btn = document.querySelector<HTMLButtonElement>('[data-vplay]')!;
    btn.hidden = false;
    const event = new MouseEvent('click', { bubbles: true, cancelable: true });
    btn.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(go).toHaveBeenCalledWith('/player/movies/7?play=1');
  });
});

describe('answers belong to one profile', () => {
  it('a profile switch, a watch or a delete asks again', async () => {
    let who = 1;
    vi.stubGlobal('getCurrentProfileContext', () => ({ profileId: who }));
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({ success: true, movies: [7], shows: [], resume: {} }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    const vp = loadPlay();
    vp.forget();
    document.body.innerHTML = vp.cardButton({ kind: 'movie', libraryId: 7, title: 'Heat' });
    await vp.hydrate(document);
    await vp.hydrate(document);
    expect(fetchMock).toHaveBeenCalledTimes(1); // the same profile: remembered
    who = 2; // a kids profile may not see it
    await vp.hydrate(document);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    vp.forget(); // marked watched or deleted on the detail page
    await vp.hydrate(document);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});

describe('the episode list asks once per show', () => {
  beforeEach(() => resetPlayable());

  it('remembers a yes, never a failure', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, json: async () => null })
      .mockResolvedValue({ ok: true, json: async () => ({ success: true, shows: [4] }) });
    vi.stubGlobal('fetch', fetchMock);
    expect(await showPlayable(4)).toBe(false);
    expect(await showPlayable(4)).toBe(true);
    expect(await showPlayable(4)).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });
});

describe('the pages carry the button', () => {
  it('is loaded and used by discover, search and the detail page', () => {
    expect(INDEX).toContain("filename='video/video-play.js'");
    expect(DISCOVER).toContain('VideoPlay.cardButton');
    expect(DISCOVER).toContain('VideoPlay.hydrate');
    expect(SEARCH).toContain('VideoPlay.cardButton');
    expect(SEARCH).toContain('VideoPlay.hydrate');
    expect(DETAIL).toContain('VideoPlay.detailButton');
  });
});
