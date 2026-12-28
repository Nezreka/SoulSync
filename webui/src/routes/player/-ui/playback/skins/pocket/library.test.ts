import { QueryClient } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { PocketRow } from '../../../../-skins/pocket/way';

import { PocketLibrary } from './library';

const played = vi.hoisted(() => ({
  playItems: vi.fn(),
  toggleShuffle: vi.fn(),
  playShuffle: vi.fn(() => Promise.resolve(true)),
}));
vi.mock('../../use-player', () => ({
  getEngine: () => played,
  playItems: played.playItems,
}));
vi.mock('../../play-shuffle', () => ({ playShuffle: played.playShuffle }));

/** what a server says, by the end of its address */
let says: [RegExp, unknown][] = [];
let asked: string[] = [];

const all = { music: true, podcasts: true, audiobooks: true, visiting: false };
const library = (access = {}) =>
  new PocketLibrary(new QueryClient({ defaultOptions: { queries: { retry: false } } }), {
    ...all,
    ...access,
  });
const names = (rows: readonly PocketRow[]) => rows.map((r) => r.title);
async function into(rows: readonly PocketRow[], ...titles: string[]): Promise<PocketRow[]> {
  let now = [...rows];
  for (const title of titles) {
    const row = now.find((r) => r.title === title);
    if (!row || typeof row.open !== 'function')
      throw new Error(`no ${title} to open in ${names(now).join(', ')}`);
    now = await row.open();
  }
  return now;
}
const artists = (list: string[]) => list.map((name, i) => ({ id: i + 1, name, album_count: 1 }));
const song = (n: number) => ({
  id: n,
  title: `Song ${n}`,
  track_id: n,
  artist: 'Jon Hopkins',
  album: 'Immunity',
  album_id: 7,
  duration_ms: 200_000,
  unplayable: null,
});

beforeEach(() => {
  asked = [];
  says = [];
  vi.stubGlobal(
    'fetch',
    vi.fn((req: Request | string) => {
      const url = typeof req === 'string' ? req : req.url;
      asked.push(url.replace(/^.*\/api\//, ''));
      const hit = says.find(([path]) => path.test(url));
      return Promise.resolve(
        hit
          ? new Response(JSON.stringify(hit[1]), {
              headers: { 'content-type': 'application/json' },
            })
          : new Response('{}', { status: 500 }),
      );
    }),
  );
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

describe('the library behind the wheel', () => {
  it('only has what this profile has', () => {
    expect(names(library().shelves())).toEqual(['Music', 'Books & Podcasts', 'Shuffle Songs']);
    expect(names(library({ music: false, podcasts: false }).shelves())).toEqual(['Audiobooks']);
    expect(names(library({ audiobooks: false }).shelves())[1]).toBe('Podcasts');
    expect(names(library({ music: false, podcasts: false, audiobooks: false }).shelves())).toEqual(
      [],
    );
  });

  it("at a friend's place there's nothing of yours, and no draw", async () => {
    const shelves = library({ visiting: true, podcasts: false, audiobooks: false }).shelves();
    expect(names(shelves)).toEqual(['Music']);
    expect(names(await into(shelves, 'Music'))).toEqual(['Artists', 'Albums', 'Recently Added']);
  });

  it('a short list opens as it is', async () => {
    says = [
      [/artists\?/, { artists: artists(['Ada', 'Дельфин']), pagination: { total_count: 2 } }],
    ];
    expect(names(await into(library().shelves(), 'Music', 'Artists'))).toEqual(['Ada', 'Дельфин']);
  });

  it('a long one opens by its letters, and a letter has all of them', async () => {
    says = [
      [
        /letter=M.*page=2|page=2.*letter=M/,
        { artists: artists(['Mz']), pagination: { has_next: false } },
      ],
      [/letter=M/, { artists: artists(['Ma', 'Mb']), pagination: { has_next: true } }],
      [/letter=%23/, { artists: artists(['2Pac', 'Дельфин']), pagination: {} }],
      [
        /artists\?/,
        { artists: artists(['Aa']), pagination: { total_count: 4200, has_next: true } },
      ],
    ];
    const letters = await into(library().shelves(), 'Music', 'Artists');
    expect(names(letters).join('')).toBe('#ABCDEFGHIJKLMNOPQRSTUVWXYZ');
    expect(names(await into(letters, 'M'))).toEqual(['Ma', 'Mb', 'Mz']);
    expect(names(await into(letters, '#'))).toEqual(['2Pac', 'Дельфин']);
  });

  it('a song of a playlist plays the playlist from there on', async () => {
    says = [
      [/playlists\/4$/, { playlist: { id: 4, name: 'Mine', songs: [1, 2, 3].map(song) } }],
      [
        /playlists$/,
        { yours: [{ id: 4, name: 'Mine', track_count: 3, cover_tiles: [] }], mirrored: [] },
      ],
      [/player\/settings/, { settings: {} }],
    ];
    const rows = await into(library().shelves(), 'Music', 'Playlists', 'Mine');
    expect(names(rows)).toEqual(['Shuffle', 'Radio', 'Song 1', 'Song 2', 'Song 3']);
    await rows[3].play?.();
    const [items, from] = played.playItems.mock.calls[0];
    expect(items.map((i: { id: string }) => i.id)).toEqual(['1', '2', '3']);
    expect(from).toBe(1);
    expect(played.toggleShuffle).not.toHaveBeenCalled();
    await rows[0].play?.();
    expect(played.toggleShuffle).toHaveBeenCalledTimes(1);
  });

  it('radio starts with the song the server picked, and says when there is none', async () => {
    says = [
      [/playlists\/4$/, { playlist: { id: 4, name: 'Mine', songs: [song(1)] } }],
      [
        /playlists$/,
        { yours: [{ id: 4, name: 'Mine', track_count: 1, cover_tiles: [] }], mirrored: [] },
      ],
      [/player\/settings/, { settings: {} }],
      [/radio\/playlist\/4/, { kind: 'sonic', seed: song(1), tracks: [song(1), song(9)] }],
    ];
    const rows = await into(library().shelves(), 'Music', 'Playlists', 'Mine');
    expect(await rows[1].play?.()).toBe(true);
    expect(played.playItems.mock.calls[0][0]).toMatchObject([
      { id: '1', radio: true },
      { id: '9', radio: true },
    ]);
    says.unshift([/radio\/playlist\/4/, { kind: 'none', seed: null, tracks: [] }]);
    expect(await rows[1].play?.()).toBe(false);
  });

  it('an artist has their top songs and what you own of them', async () => {
    const album = (id: number, title: string, tracks_present: number) => ({
      id,
      title,
      year: 2013,
      tracks_present,
    });
    says = [
      [/artist\/1\/top/, { tracks: [song(5)] }],
      [
        /artists\/1$/,
        {
          artist: {
            id: 1,
            name: 'Ada',
            albums: [album(7, 'Immunity', 8), album(8, 'Not here', 0)],
            eps: [],
            singles: [album(9, 'Open Eye', 1)],
          },
        },
      ],
      [/artists\?/, { artists: artists(['Ada']), pagination: { total_count: 1 } }],
    ];
    const rows = await into(library().shelves(), 'Music', 'Artists', 'Ada');
    expect(names(rows)).toEqual(['Shuffle', 'Radio', 'Top Songs', 'Immunity', 'Open Eye']);
  });

  it("mixes come from three places, and one that doesn't answer is just not there", async () => {
    says = [
      [
        /music-channels/,
        {
          channels: [
            { id: 'g1', name: 'Trance', kind: 'genre', count: 1, tracks: [[3, 'T', 'A', 200, 7]] },
          ],
        },
      ],
    ];
    const rows = await into(library().shelves(), 'Music', 'Mixes & Radio');
    expect(names(rows)).toEqual(['Genre Radio']);
    const [station] = await into(rows, 'Genre Radio');
    await station.play?.();
    expect(played.playItems.mock.calls[0][0]).toMatchObject([{ id: '3', duration: 200 }]);
    says = [];
    await expect(into(library().shelves(), 'Music', 'Mixes & Radio')).rejects.toThrow('no answer');
  });

  it('a book goes on where you were', async () => {
    says = [[/audiobooks\/library/, { books: [{ asin: 'B1', title: 'Dune', author: 'F. H.' }] }]];
    const [book] = await into(library().shelves(), 'Books & Podcasts', 'Audiobooks');
    await book.play?.();
    expect(played.playItems).toHaveBeenCalledWith([expect.objectContaining({ id: 'B1' })], 0, {
      from: 'saved',
    });
  });

  it('a list that gets no answer says so to whoever asked', async () => {
    await expect(into(library().shelves(), 'Music', 'Recently Added')).rejects.toThrow();
  });
});
