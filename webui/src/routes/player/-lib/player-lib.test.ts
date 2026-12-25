import { describe, expect, it } from 'vitest';

import type { ProgressRow, VideoCatalog } from '../-player.types';

import { decodeCatalog } from './catalog';
import { autoChannels, decadeOf, isKidSafe, playlistChannel, ruleChannel } from './channels';
import { remaining, runtime } from './format';
import { cleanMeta, progressPayload } from './progress';
import { continueRails, fraction, newestFirst, recentYoutubeCards } from './rails';
import {
  hashSeed,
  nowAiring,
  programsInWindow,
  scheduleDay,
  seededShuffle,
  startOfLocalDay,
  type GuideItem,
} from './schedule';
import { pickNext, type Box } from './spatial';
import { resolutionLabel, sortTitles } from './video';

const HOUR = 3600;

function pool(n: number, seconds = HOUR): GuideItem[] {
  return Array.from({ length: n }, (_, i) => ({ key: `m:${i}`, title: `Item ${i}`, seconds }));
}

describe('schedule', () => {
  const day = new Date(2026, 10, 20, 15, 0);

  it('is the same for the same channel and day', () => {
    const a = scheduleDay('genre-comedy', pool(10), day);
    const b = scheduleDay('genre-comedy', pool(10), new Date(2026, 10, 20, 2, 0));
    expect(a.map((p) => p.key)).toEqual(b.map((p) => p.key));
  });

  it('differs between channels and between days', () => {
    const a = scheduleDay('genre-comedy', pool(12), day).map((p) => p.key);
    const b = scheduleDay('genre-drama', pool(12), day).map((p) => p.key);
    const c = scheduleDay('genre-comedy', pool(12), new Date(2026, 10, 21)).map((p) => p.key);
    expect(a).not.toEqual(b);
    expect(a).not.toEqual(c);
  });

  it('starts at local midnight, runs back to back, and covers the whole day', () => {
    const programs = scheduleDay('x', pool(5, 5400), day);
    const midnight = startOfLocalDay(day.getTime());
    expect(programs[0].start).toBe(midnight);
    for (let i = 1; i < programs.length; i++) expect(programs[i].start).toBe(programs[i - 1].end);
    expect(programs.at(-1)!.end).toBeGreaterThanOrEqual(midnight + 24 * HOUR * 1000);
  });

  it('uses the real runtimes', () => {
    const items: GuideItem[] = [
      { key: 'a', title: 'A', seconds: 1234 },
      { key: 'b', title: 'B', seconds: 4321 },
      { key: 'c', title: 'C', seconds: 999 },
    ];
    for (const p of scheduleDay('x', items, day)) {
      expect(p.end - p.start).toBe(items.find((i) => i.key === p.key)!.seconds * 1000);
    }
  });

  it('drops items with no usable runtime', () => {
    const items: GuideItem[] = [
      { key: 'a', title: 'A', seconds: 0 },
      { key: 'b', title: 'B', seconds: Number.NaN },
      { key: 'c', title: 'C', seconds: 1800 },
    ];
    expect(new Set(scheduleDay('x', items, day).map((p) => p.key))).toEqual(new Set(['c']));
    expect(scheduleDay('x', [], day)).toEqual([]);
  });

  it('an ordered channel keeps episode order', () => {
    const programs = scheduleDay('show', pool(30, 1800), day, { ordered: true });
    const indexes = programs.slice(0, 10).map((p) => Number(p.key.split(':')[1]));
    for (let i = 1; i < indexes.length; i++) expect(indexes[i]).toBe((indexes[i - 1] + 1) % 30);
  });

  it('a window has no gaps or overlaps, across midnight too', () => {
    const from = new Date(2026, 10, 20, 22, 0).getTime();
    const to = new Date(2026, 10, 21, 3, 0).getTime();
    const programs = programsInWindow('x', pool(7, 5000), from, to);
    expect(programs[0].start).toBeLessThanOrEqual(from);
    expect(programs.at(-1)!.end).toBeGreaterThanOrEqual(to);
    for (let i = 1; i < programs.length; i++) expect(programs[i].start).toBe(programs[i - 1].end);
  });

  it('now airing gives the program and the offset into it', () => {
    const now = new Date(2026, 10, 20, 20, 17, 30).getTime();
    const hit = nowAiring('x', pool(9, 2700), now)!;
    expect(hit.program.start).toBeLessThanOrEqual(now);
    expect(hit.program.end).toBeGreaterThan(now);
    expect(hit.offsetSeconds).toBe(Math.floor((now - hit.program.start) / 1000));
  });

  it('shuffle is a permutation and seeded', () => {
    const items = Array.from({ length: 50 }, (_, i) => i);
    const a = seededShuffle(items, hashSeed('s'));
    expect([...a].sort((x, y) => x - y)).toEqual(items);
    expect(seededShuffle(items, hashSeed('s'))).toEqual(a);
    expect(items[0]).toBe(0);
  });
});

const catalog: VideoCatalog = {
  kinds: { movies: true, shows: true, youtube: true },
  movies: [
    {
      id: 1,
      title: 'A',
      year: 1994,
      runtime_seconds: 6000,
      content_rating: 'PG',
      rating: 7,
      genres: ['Comedy'],
      added_at: '2026-01-01',
      has_poster: true,
      has_backdrop: true,
      studio: null,
      tmdb_id: null,
    },
    {
      id: 2,
      title: 'B',
      year: 1996,
      runtime_seconds: 5400,
      content_rating: 'R',
      rating: 7,
      genres: ['Comedy', 'Drama'],
      added_at: '2026-01-03',
      has_poster: true,
      has_backdrop: true,
      studio: null,
      tmdb_id: null,
    },
    {
      id: 3,
      title: 'C',
      year: 1999,
      runtime_seconds: 6600,
      content_rating: 'G',
      rating: 7,
      genres: ['Comedy'],
      added_at: '2026-01-02',
      has_poster: true,
      has_backdrop: true,
      studio: null,
      tmdb_id: null,
    },
    {
      id: 4,
      title: 'D',
      year: 2004,
      runtime_seconds: null,
      content_rating: 'PG',
      rating: 7,
      genres: ['Comedy'],
      added_at: null,
      has_poster: false,
      has_backdrop: false,
      studio: null,
      tmdb_id: null,
    },
  ],
  shows: [
    {
      id: 10,
      title: 'S1',
      year: 2010,
      network: 'HBO',
      content_rating: 'TV-PG',
      rating: 8,
      genres: ['Drama'],
      added_at: null,
      has_poster: true,
      has_backdrop: true,
      episode_count: 2,
      episodes: [
        [100, 1, 1, 3000, 'a'],
        [101, 1, 2, 3000, 'b'],
      ],
      tmdb_id: null,
    },
    {
      id: 11,
      title: 'S2',
      year: 2012,
      network: 'HBO',
      content_rating: 'TV-MA',
      rating: 8,
      genres: ['Drama'],
      added_at: null,
      has_poster: true,
      has_backdrop: true,
      episode_count: 1,
      episodes: [[110, 1, 1, 3000, 'c']],
      tmdb_id: null,
    },
    {
      id: 12,
      title: 'S3',
      year: 2012,
      network: 'NBC',
      content_rating: 'TV-G',
      rating: 8,
      genres: ['Comedy'],
      added_at: null,
      has_poster: true,
      has_backdrop: true,
      episode_count: 1,
      episodes: [[120, 1, 1, 1500, 'd']],
      tmdb_id: null,
    },
  ],
  recent_episodes: [],
  youtube: [],
};

describe('channels with names that make the same id', () => {
  it('keeps one channel per id, the first (Disney+ and Disney are both network-disney)', () => {
    const twin = (id: number, network: string) => ({
      ...catalog.shows[0],
      id,
      network,
      episodes: [
        [id * 10, 1, 1, 3000, 'a'],
        [id * 10 + 1, 1, 2, 3000, 'b'],
      ] as (typeof catalog.shows)[0]['episodes'],
    });
    const twins = {
      ...catalog,
      shows: [twin(50, 'Disney+'), twin(51, 'Disney+'), twin(52, 'Disney'), twin(53, 'Disney')],
    };
    const ids = autoChannels(twins).map((c) => c.id);
    expect(new Set(ids).size).toBe(ids.length);
    expect(ids.filter((id) => id === 'network-disney')).toHaveLength(1);
  });
});

describe('channels', () => {
  const channels = autoChannels(catalog);
  const byId = new Map(channels.map((c) => [c.id, c]));

  it('makes type, genre, network, decade and kids channels from facets', () => {
    expect(byId.has('type-movies')).toBe(true);
    expect(byId.has('type-tv')).toBe(true);
    expect(byId.get('genre-comedy')!.pool.length).toBe(4); // 3 timed films + 1 episode
    expect(byId.has('network-hbo')).toBe(true);
    // one show is not a network channel
    expect(byId.has('network-nbc')).toBe(false);
    expect(byId.has('decade-1990')).toBe(true);
    expect(
      byId
        .get('kids')!
        .pool.map((i) => i.key)
        .sort(),
    ).toEqual(['episode:100', 'episode:101', 'episode:120', 'movie:1', 'movie:3'].sort());
  });

  it('leaves out thin channels and items without a runtime', () => {
    expect(byId.has('type-youtube')).toBe(false);
    expect(byId.has('decade-2000')).toBe(false);
    expect(byId.get('type-movies')!.pool.some((i) => i.key === 'movie:4')).toBe(false);
  });

  it('builds rule and playlist channels', () => {
    const rule = ruleChannel(
      { id: 'r', name: 'Nineties comedy', kinds: ['movies'], genre: 'comedy', decade: 1990 },
      catalog,
    )!;
    expect(rule.pool.map((i) => i.key).sort()).toEqual(['movie:1', 'movie:2', 'movie:3']);
    expect(
      ruleChannel({ id: 'r', name: 'x', kinds: ['movies'], decade: 2010 }, catalog),
    ).toBeNull();
    const pl = playlistChannel({
      id: 7,
      name: 'Mine',
      tracks: [1, 2, 3].map((i) => ({ id: i, title: `t${i}`, seconds: 200 })),
    })!;
    expect(pl.id).toBe('playlist-7');
  });

  it('helpers', () => {
    expect(decadeOf(1987)).toBe(1980);
    expect(decadeOf(null)).toBeNull();
    expect(isKidSafe('tv-pg')).toBe(true);
    expect(isKidSafe('R')).toBe(false);
    expect(isKidSafe(null)).toBe(false);
  });
});

function row(partial: Partial<ProgressRow>): ProgressRow {
  return {
    item_type: 'movie',
    item_id: '1',
    position_seconds: 100,
    duration_seconds: 1000,
    finished: false,
    meta: { title: 'T' },
    updated_at: null,
    ...partial,
  };
}

describe('rails', () => {
  it('splits continue rows into watching and listening, newest order kept', () => {
    const rails = continueRails([
      row({ item_type: 'episode', item_id: 'e' }),
      row({ item_type: 'audiobook', item_id: 'b' }),
      row({ item_type: 'movie', item_id: 'm' }),
      row({ item_type: 'movie', item_id: 'done', finished: true }),
      row({ item_type: 'movie', item_id: 'zero', position_seconds: 0 }),
    ]);
    expect(rails.map((r) => r.id)).toEqual(['watching', 'listening']);
    expect(rails[0].cards.map((c) => c.key)).toEqual(['episode:e', 'movie:m']);
    expect(rails[0].cards[0].progress).toBeCloseTo(0.1);
    expect(rails[0].cards[0].shape).toBe('wide');
    expect(rails[0].cards[0].source).toEqual({ itemType: 'episode', itemId: 'e' });
  });

  it('an empty store makes no rails', () => {
    expect(continueRails([])).toEqual([]);
  });

  it('fraction and newest first', () => {
    expect(fraction(50, 0)).toBeUndefined();
    expect(fraction(150, 100)).toBe(1);
    expect(
      newestFirst([{ d: '2026-01-01' }, { d: null }, { d: '2026-03-01' }], (x) => x.d).map(
        (x) => x.d,
      ),
    ).toEqual(['2026-03-01', '2026-01-01', null]);
  });
});

describe('progress payload', () => {
  it('shapes a good write', () => {
    expect(progressPayload('Movie', 5, 12.345, 100, { title: ' Heat ' })).toEqual({
      item_type: 'movie',
      item_id: '5',
      position_seconds: 12.3,
      duration_seconds: 100,
      meta: { title: 'Heat' },
    });
  });

  it('refuses times a media element reports before it knows', () => {
    expect(progressPayload('movie', 1, Number.NaN)).toBeNull();
    expect(progressPayload('movie', 1, -2)).toBeNull();
    expect(progressPayload('movie', 1, 10, Number.POSITIVE_INFINITY)).toEqual({
      item_type: 'movie',
      item_id: '1',
      position_seconds: 10,
    });
  });

  it('clamps to the duration and drops expiring artwork', () => {
    expect(progressPayload('track', 'x', 500, 200)!.position_seconds).toBe(200);
    expect(cleanMeta({ artwork: '/api/image-cache/abc', title: 'x' })).toEqual({ title: 'x' });
    expect(progressPayload('bad type!', 1, 5)).toBeNull();
    expect(progressPayload('movie', '', 5)).toBeNull();
  });
});

describe('format', () => {
  it('runtimes and remaining time', () => {
    expect(runtime(6720)).toBe('1h 52m');
    expect(runtime(205)).toBe('3:25');
    expect(runtime(2820)).toBe('47m');
    expect(runtime(null)).toBe('');
    expect(remaining(100, 3700)).toBe('1h left');
    expect(remaining(95, 100)).toBe('almost done');
  });
});

describe('spatial focus', () => {
  const box = (left: number, top: number, w = 100, h = 100): Box => ({
    left,
    top,
    right: left + w,
    bottom: top + h,
  });
  //  [a][b][c]
  //  [d]   [e]
  const a = box(0, 0);
  const b = box(110, 0);
  const c = box(220, 0);
  const d = box(0, 110);
  const e = box(220, 110);
  const all = [a, b, c, d, e];

  it('moves to the nearest neighbour in the direction pressed', () => {
    expect(pickNext(a, all, 'right')).toBe(1);
    expect(pickNext(b, all, 'right')).toBe(2);
    expect(pickNext(a, all, 'down')).toBe(3);
    expect(pickNext(e, all, 'up')).toBe(2);
    expect(pickNext(d, all, 'right')).toBe(4);
  });

  it('prefers the one in line over a diagonal at the same distance', () => {
    const below = box(0, 330);
    const diagonal = box(110, 330);
    expect(pickNext(a, [a, diagonal, below], 'down')).toBe(2);
    expect(pickNext(c, all, 'down')).toBe(4);
  });

  it('nothing that way is -1', () => {
    expect(pickNext(a, all, 'left')).toBe(-1);
    expect(pickNext(a, all, 'up')).toBe(-1);
  });
});

describe('catalog decoding', () => {
  it('reads rows by the field names the server sends', () => {
    const out = decodeCatalog({
      fields: {
        movie: ['title', 'id', 'genre_ids', 'runtime_seconds', 'has_poster'],
        show: ['id', 'title', 'episode_count', 'episodes'],
      },
      genres: { '3': 'Drama' },
      movies: [['Heat', 7, [3, 99], 6000, 1]],
      shows: [[5, 'S', 40, [[1, 1, 1, 1800, 'Pilot']]]],
    });
    expect(out.movies[0]).toMatchObject({
      id: 7,
      title: 'Heat',
      genres: ['Drama'],
      runtime_seconds: 6000,
      has_poster: true,
      year: null,
    });
    expect(out.shows[0]).toMatchObject({
      id: 5,
      episode_count: 40,
      episodes: [[1, 1, 1, 1800, 'Pilot']],
      tmdb_id: null,
    });
    expect(out.kinds).toEqual({ movies: false, shows: false, youtube: false });
  });
});

describe('video labels and sorting', () => {
  it('names resolutions the way people say them', () => {
    expect(resolutionLabel('720')).toBe('720p');
    expect(resolutionLabel('1080p')).toBe('1080p');
    expect(resolutionLabel('2160p')).toBe('4K');
    expect(resolutionLabel(null)).toBe('');
    expect(resolutionLabel('sd')).toBe('SD');
  });

  it('sorts titles like a shelf, ignoring a leading the', () => {
    const items = ['The Zoo', 'Alpha', 'a Beta'].map((title) => ({
      title,
      year: null,
      rating: null,
      added_at: null,
    }));
    expect(sortTitles(items, 'title').map((x) => x.title)).toEqual(['Alpha', 'a Beta', 'The Zoo']);
  });
});

describe('round two helpers', () => {
  it('counts and durations read like youtube', async () => {
    const { compactCount, clockDuration, ago } = await import('./format');
    expect(compactCount(527_000_000)).toBe('527M');
    expect(compactCount(1_250_000)).toBe('1.3M');
    expect(compactCount(34_000)).toBe('34K');
    expect(compactCount(950)).toBe('950');
    expect(compactCount(null)).toBe('');
    expect(clockDuration(1928)).toBe('32:08');
    expect(clockDuration(3723)).toBe('1:02:03');
    const now = new Date('2026-11-20T12:00:00Z').getTime();
    expect(ago('2026-11-20T08:00:00Z', now)).toBe('today');
    expect(ago('2026-11-17T12:00:00Z', now)).toBe('3 days ago');
    expect(ago('2024-11-01T12:00:00Z', now)).toBe('2 years ago');
    // SQLite's own way of writing UTC
    expect(ago('2026-11-17 12:00:00', now)).toBe(ago('2026-11-17T12:00:00Z', now));
  });

  it('more like this ranks shared genres, then rating, never itself', async () => {
    const { moreLikeThis } = await import('./rails');
    const items = [
      { id: 1, genres: ['Drama', 'Crime'], rating: 9 },
      { id: 2, genres: ['Drama', 'Crime'], rating: 6 },
      { id: 3, genres: ['Drama'], rating: 9.5 },
      { id: 4, genres: ['Comedy'], rating: 10 },
    ];
    expect(moreLikeThis(items, { id: 1, genres: ['drama', 'crime'] }).map((x) => x.id)).toEqual([
      2, 3,
    ]);
    expect(moreLikeThis(items, { id: 9, genres: [] })).toEqual([]);
  });

  it('a youtube card says whether it is on disk', async () => {
    const { ytVideoCard } = await import('./rails');
    const card = ytVideoCard({
      id: 'abc',
      title: 'T',
      channel_id: 'UC1',
      channel_title: 'Chan',
      thumbnail: 'https://i.ytimg.com/vi/abc/mqdefault.jpg',
      duration_seconds: 600,
      published_at: null,
      views: 2_000_000,
      downloaded: false,
    });
    expect(card.have).toBeUndefined();
    expect(card.badge).toBe('10:00');
    expect(card.subtitle).toBe('Chan · 2M views');
    expect(card.href).toBe('/player/youtube/UC1?video=abc');
  });
});

describe('preview placement and languages', () => {
  it('grows out of the card, inside the page column, clear of header and bar', async () => {
    const { placePanel } = await import('../-ui/preview');
    const page = { left: 200, top: 70, right: 1200, bottom: 820 };
    const mid = placePanel({ left: 600, top: 300, width: 150, height: 225 }, page, 300, 400);
    expect(mid.width).toBeGreaterThanOrEqual(300);
    expect(mid.left + mid.width / 2).toBeCloseTo(675, 0);
    // the first card of a row grows rightward, never over the sidebar
    const first = placePanel({ left: 210, top: 300, width: 150, height: 225 }, page, 300, 400);
    expect(first.left).toBe(212);
    expect(first.origin.startsWith('2')).toBe(true);
    // the last grows leftward
    const last = placePanel({ left: 1040, top: 300, width: 150, height: 225 }, page, 300, 400);
    expect(last.left + last.width).toBe(1188);
    // near the top it stays under the header, near the bottom above the bar
    expect(placePanel({ left: 600, top: 40, width: 150, height: 225 }, page, 300, 400).top).toBe(
      82,
    );
    const low = placePanel({ left: 600, top: 760, width: 150, height: 225 }, page, 300, 400);
    expect(low.top + 400).toBeLessThanOrEqual(808);
  });

  it('names languages from codes in any shape', async () => {
    const { languageList } = await import('../-ui/video-facts');
    expect(languageList('en,ja')).toBe('English, Japanese');
    expect(languageList('["eng","spa","eng"]')).toBe('English, Spanish');
    expect(languageList(['xx'])).toBe('XX');
    expect(languageList(null)).toBe('');
  });

  it('plain text survives a bio that is not a string', async () => {
    const { plainText } = await import('./format');
    expect(plainText({ bio: 'x' })).toBe('');
    expect(plainText('<p>a</p><p>b</p>')).toBe('a\n\nb');
  });
});

describe('trailers', () => {
  it('follows this device, else the video side, and less motion means off', async () => {
    const { trailersOn } = await import('../-ui/trailer');
    expect(trailersOn('on', false, true)).toBe(true);
    expect(trailersOn('off', true, false)).toBe(false);
    expect(trailersOn(null, false, false)).toBe(false);
    expect(trailersOn(null, undefined, false)).toBe(true);
    expect(trailersOn(null, true, true)).toBe(false);
  });

  it('embeds muted and chromeless in the background, full with sound on demand', async () => {
    const { embedUrl } = await import('../-ui/trailer');
    const bg = new URL(embedUrl('abc', true));
    expect(bg.pathname).toBe('/embed/abc');
    expect(bg.searchParams.get('mute')).toBe('1');
    expect(bg.searchParams.get('controls')).toBe('0');
    const full = new URL(embedUrl('abc', false));
    expect(full.searchParams.get('mute')).toBeNull();
    expect(full.searchParams.get('autoplay')).toBe('1');
  });

  it('reads youtube player states from either message shape', async () => {
    const { playerState } = await import('../-ui/trailer');
    expect(playerState('{"event":"onStateChange","info":1}')).toBe(1);
    expect(playerState('{"event":"infoDelivery","info":{"playerState":0}}')).toBe(0);
    expect(playerState('not json')).toBeNull();
    expect(playerState({ event: 'x' })).toBeNull();
  });
});

describe('the guide, round two', () => {
  const song = (i: number, artist: string): GuideItem => ({
    key: `t:${i}`,
    title: `Song ${i}`,
    subtitle: artist,
    seconds: 200,
  });

  it('music airs in blocks of at least half an hour, back to back', async () => {
    const { mergeIntoBlocks, blockArtists } = await import('./schedule');
    const programs = scheduleDay(
      'vibes',
      Array.from({ length: 40 }, (_, i) => song(i, `A${i % 5}`)),
      new Date(2026, 10, 20),
    );
    const blocks = mergeIntoBlocks(programs);
    for (const b of blocks.slice(0, -1))
      expect(b.end - b.start).toBeGreaterThanOrEqual(1800 * 1000);
    for (let i = 1; i < blocks.length; i++) expect(blocks[i].start).toBe(blocks[i - 1].end);
    expect(blocks.flatMap((b) => b.items)).toHaveLength(programs.length);
    expect(blockArtists({ start: 0, end: 1, items: programs.slice(0, 6) }, 2)).toMatch(
      / and \d+ more$/,
    );
  });

  it('numbers channels in guide order from 101 and filters them', async () => {
    const { numberChannels, matchesFilter } = await import('./channels');
    const base = { blurb: '', pool: [] as GuideItem[] };
    const numbered = numberChannels([
      { ...base, id: 'genre-drama', name: 'Drama', kind: 'genre' },
      { ...base, id: 'type-movies', name: 'Movies', kind: 'type' },
      { ...base, id: 'music-vibe-chill', name: 'Chill', kind: 'vibe', music: true },
    ]);
    expect(numbered.map((c) => [c.id, c.number])).toEqual([
      ['type-movies', 101],
      ['genre-drama', 102],
      ['music-vibe-chill', 103],
    ]);
    const favs = new Set(['genre-drama']);
    expect(numbered.filter((c) => matchesFilter(c, 'music', favs)).map((c) => c.id)).toEqual([
      'music-vibe-chill',
    ]);
    expect(numbered.filter((c) => matchesFilter(c, 'favorites', favs)).map((c) => c.id)).toEqual([
      'genre-drama',
    ]);
    expect(numbered.filter((c) => matchesFilter(c, 'video', favs))).toHaveLength(2);
  });

  it('puts the seasonal channels first and moves no other number', async () => {
    const { numberChannels, matchesFilter } = await import('./channels');
    const base = { blurb: '', pool: [] as GuideItem[] };
    const numbered = numberChannels([
      { ...base, id: 'genre-drama', name: 'Drama', kind: 'genre' },
      { ...base, id: 'season-christmas-movies', name: 'Christmas movies', kind: 'season' },
      { ...base, id: 'season-christmas-kids', name: 'Christmas for kids', kind: 'season' },
      {
        ...base,
        id: 'season-christmas-movies-kids',
        name: 'Christmas movies for kids',
        kind: 'season',
      },
      {
        ...base,
        id: 'music-season-christmas',
        name: 'Christmas music',
        kind: 'season',
        music: true,
      },
    ]);
    expect(numbered.map((c) => [c.id, c.number])).toEqual([
      ['season-christmas-movies', 11],
      ['season-christmas-kids', 12],
      ['season-christmas-movies-kids', 13],
      ['music-season-christmas', 14],
      ['genre-drama', 101],
    ]);
    const shown = (filter: 'kids' | 'music') =>
      numbered.filter((c) => matchesFilter(c, filter, new Set())).map((c) => c.id);
    expect(shown('kids')).toEqual(['season-christmas-kids', 'season-christmas-movies-kids']);
    expect(shown('music')).toEqual(['music-season-christmas']);
  });

  it("puts a holiday's songs beside its films, as music", async () => {
    const { serverMusicChannel } = await import('./channels');
    const tracks = [1, 2, 3].map((i): [number, string, string, number, number] => [
      i,
      `Carol ${i}`,
      'Bing Crosby',
      200,
      9,
    ]);
    const at = (kind: 'genre' | 'vibe' | 'season') =>
      serverMusicChannel({ id: 'x', name: 'X', kind, count: 2001, tracks })!;
    expect(at('season')).toMatchObject({ kind: 'season', music: true, blurb: '2,001 songs' });
    expect([at('genre').kind, at('vibe').kind]).toEqual(['music', 'vibe']);
  });

  it('turns a server music channel into a music channel with album art', async () => {
    const { serverMusicChannel } = await import('./channels');
    const ch = serverMusicChannel({
      id: 'music-genre-jazz',
      name: 'Jazz',
      kind: 'genre',
      count: 3,
      tracks: [
        [1, 'So What', 'Miles Davis', 545, 9],
        [2, 'Blue in Green', 'Miles Davis', 337, 9],
        [3, 'Naima', 'Coltrane', 261, 10],
      ],
    })!;
    expect(ch.kind).toBe('music');
    expect(ch.music).toBe(true);
    expect(ch.pool[0]).toMatchObject({
      key: 'track:1',
      subtitle: 'Miles Davis',
      href: '/player/music/album/9',
    });
    expect(ch.pool[0].art).toContain('/api/library/v2/artwork/album/9');
  });

  it('names the window day and moves the window by hours', async () => {
    const { dayLabel, guideWindow } = await import('./guide');
    const now = new Date(2026, 10, 20, 20, 10).getTime();
    expect(dayLabel(now, now)).toBe('Tonight');
    expect(dayLabel(new Date(2026, 10, 21, 9).getTime(), now)).toBe('Tomorrow');
    const a = guideWindow(now);
    const b = guideWindow(now, 2);
    expect(b.from - a.from).toBe(2 * 3_600_000);
  });
});

describe('image sizes', () => {
  it('asks each cdn for a card-sized copy', async () => {
    const { remoteImage, youtubeThumb, libraryThumb, posterSet } = await import('./images');
    expect(remoteImage('https://image.tmdb.org/t/p/original/a.jpg')).toContain(
      encodeURIComponent('/t/p/w342/a.jpg'),
    );
    expect(remoteImage('https://image.tmdb.org/t/p/original/a.jpg', 'hero')).toContain(
      encodeURIComponent('/t/p/w1280/'),
    );
    expect(
      remoteImage('https://cdn-images.dzcdn.net/images/cover/x/1000x1000-000000-80-0-0.jpg'),
    ).toContain('/250x250-');
    expect(remoteImage('https://is1-ssl.mzstatic.com/image/thumb/a/3000x3000bb.jpg')).toContain(
      '/300x300bb.',
    );
    expect(remoteImage('https://m.media-amazon.com/images/I/abc._SL500_.jpg')).toContain(
      '._SL300_.',
    );
    expect(remoteImage('https://yt3.googleusercontent.com/abc=s0')).toContain(
      encodeURIComponent('abc=s240'),
    );
    expect(remoteImage('https://coverartarchive.org/release/x/front')).toBe(
      'https://coverartarchive.org/release/x/front-250',
    );
    expect(remoteImage('https://example.com/huge.jpg')).toBe(
      `/api/image-proxy?url=${encodeURIComponent('https://example.com/huge.jpg')}&v=rail`,
    );
    expect(remoteImage(null)).toBeNull();
    expect(youtubeThumb('https://i.ytimg.com/vi/abc123/hq720.jpg?sqp=x', 'card')).toContain(
      encodeURIComponent('https://i.ytimg.com/vi/abc123/mqdefault.jpg'),
    );
    expect(youtubeThumb('https://i.ytimg.com/vi/abc123/hq720.jpg', 'hero')).toContain(
      encodeURIComponent('hq720'),
    );
    expect(libraryThumb('/api/library/v2/artwork/album/5?v=1')).toBe(
      '/api/library/v2/artwork/album/5?v=1&size=thumb',
    );
    const set = posterSet('movie', 7);
    expect(set.srcSet.split(', ')).toEqual([
      '/api/video/poster/movie/7?w=185 185w',
      '/api/video/poster/movie/7?w=342 342w',
      '/api/video/poster/movie/7?w=500 500w',
    ]);
  });
});

describe('lazy seeded order', () => {
  it('is a full permutation, seeded, and cheap to take a few from', async () => {
    const { seededOrder } = await import('./schedule');
    const items = Array.from({ length: 1000 }, (_, i) => i);
    const all = [...seededOrder(items, 42)];
    expect([...all].sort((a, b) => a - b)).toEqual(items);
    expect([...seededOrder(items, 42)]).toEqual(all);
    expect([...seededOrder(items, 43)]).not.toEqual(all);
    const it = seededOrder(items, 42);
    expect([it.next().value, it.next().value]).toEqual(all.slice(0, 2));
  });

  it('a huge pool schedules a day quickly', () => {
    const big = pool(40_000, 2400);
    const t0 = performance.now();
    scheduleDay('huge', big, new Date(2026, 10, 20));
    expect(performance.now() - t0).toBeLessThan(80);
  });
});

describe('continue watching joins the media server resume list', () => {
  it('merges, dedupes in favour of the player row, and sorts newest first', async () => {
    const { continueRails, whenMs } = await import('./rails');
    const rows = [
      {
        item_type: 'movie',
        item_id: '5',
        position_seconds: 600,
        duration_seconds: 6000,
        finished: false,
        meta: { title: 'Mine' },
        updated_at: '2026-11-20T10:00:00Z',
      },
    ];
    const server = [
      { kind: 'movie' as const, id: 5, title: 'Dupe', last_viewed_at: '2026-11-20 12:00:00' },
      {
        kind: 'show' as const,
        id: 77,
        show_id: 9,
        reason: 'up_next' as const,
        title: 'Show',
        last_viewed_at: Date.parse('2026-11-20T11:00:00Z') / 1000,
      },
      { kind: 'movie' as const, id: null, title: 'No id' },
    ];
    const [watching] = continueRails(rows, server);
    expect(watching.cards.map((c) => c.title)).toEqual(['Show', 'Mine']);
    expect(watching.cards[0].badge).toBe('Up next');
    expect(watching.cards[0].href).toBe('/player/tv/9');
    expect(whenMs('2026-11-20 12:00:00')).toBe(Date.parse('2026-11-20T12:00:00Z'));
    expect(whenMs(null)).toBe(0);
  });
});

describe('recently added youtube', () => {
  it('opens the channel on the video, like an episode opens its season', () => {
    const [card] = recentYoutubeCards([
      {
        id: 'abc123',
        title: 'Frozen vs. Fast',
        channel_id: 'UC1',
        channel_title: 'Good Mythical Morning',
        thumbnail_url: null,
        duration_seconds: 900,
      } as never,
    ]);
    expect(card.href).toBe('/player/youtube/UC1?video=abc123');
  });
});

it('targets server-only resume actions at the movie or playable episode', () => {
  const cards = continueRails(
    [],
    [
      { kind: 'movie', id: 9230, title: 'Movie' },
      { kind: 'show', id: 44, show_id: 7, title: 'Show', reason: 'up_next' },
    ],
  )[0].cards;
  expect(cards.map((c) => c.source)).toEqual([
    { itemType: 'movie', itemId: '9230' },
    { itemType: 'episode', itemId: '44' },
  ]);
});
