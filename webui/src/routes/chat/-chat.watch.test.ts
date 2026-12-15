import { describe, expect, it } from 'vitest';

import {
  EMPTY_WATCH,
  driftFix,
  episodeNumber,
  nominateEvent,
  ownedItems,
  ownedNeeded,
  posterSrc,
  stageWarning,
  streamUrl,
  watchHeadline,
  watchLabel,
  watchPosition,
  type WatchEntry,
  type WatchNow,
} from './-chat.watch';

const movie: WatchEntry = {
  key: 'm:603',
  id: '603',
  kd: 'm',
  ti: 'The Matrix',
  y: '1999',
  po: '',
  by: 'amy',
};
const ep: WatchEntry = {
  key: 't:1396:1x1',
  id: '1396',
  kd: 't',
  s: 1,
  e: 1,
  ti: 'Breaking Bad',
  y: '',
  po: '',
  by: 'bob',
};

describe('watch together rules', () => {
  it('labels a movie by year and an episode by SxE', () => {
    expect(watchLabel(movie)).toEqual({ title: 'The Matrix', year: '1999', episode: '' });
    expect(watchLabel(ep).episode).toBe('S1E1');
    expect(watchLabel({ ...movie, ti: '' }).title).toBe('#603');
  });

  it('posters: our library art first, then only an https one off the bus', () => {
    expect(posterSrc(movie, { 'm:603': '/api/video/poster/movie/9?w=185' })).toBe(
      '/api/video/poster/movie/9?w=185',
    );
    expect(posterSrc({ ...movie, po: 'https://image.tmdb.org/t/p/w185/x.jpg' }, {})).toBe(
      'https://image.tmdb.org/t/p/w185/x.jpg',
    );
    expect(posterSrc({ ...movie, po: '/library/parts/1?X-Plex-Token=abc' }, {})).toBeNull();
    expect(posterSrc({ ...movie, po: 'javascript:alert(1)' }, {})).toBeNull();
  });

  it('streams and asks for our own copy, an episode by season and number', () => {
    expect(streamUrl(movie)).toBe('/api/video/watch/stream?kd=m&id=603');
    expect(streamUrl(ep)).toBe('/api/video/watch/stream?kd=t&id=1396&s=1&e=1');
  });

  it('asks the library only about titles it has not answered', () => {
    const st = {
      ...EMPTY_WATCH,
      noms: [movie],
      now: { ...ep, at: 0, paused: false, basisAt: 0, offsetMs: 0 },
    };
    expect(ownedNeeded(st, { 'm:603': true }).map((e) => e.key)).toEqual(['t:1396:1x1']);
    expect(ownedItems([movie, ep])).toEqual([
      { kd: 'm', id: '603' },
      { kd: 't', id: '1396', s: 1, e: 1 },
    ]);
  });

  it('a nomination never carries a library url onto the bus', () => {
    const r = { kind: 'movie' as const, tmdb_id: 603, title: 'The Matrix', year: 1999 };
    expect(nominateEvent({ ...r, po: 'https://image.tmdb.org/t/p/w185/m.jpg' })).toEqual({
      p: {
        k: 'watch.nom',
        id: '603',
        kd: 'm',
        ti: 'The Matrix',
        y: '1999',
        po: 'https://image.tmdb.org/t/p/w185/m.jpg',
      },
      key: 'm:603',
    });
    expect(
      nominateEvent({ ...r, po: 'https://plex.example/thumb?X-Plex-Token=abc' }).p,
    ).not.toHaveProperty('po');
    expect(nominateEvent({ ...r, kind: 'show' }, { s: 2, e: 5 })).toMatchObject({
      p: { kd: 't', s: 2, e: 5 },
      key: 't:603:2x5',
    });
  });

  it('season and episode numbers stay in range', () => {
    expect(episodeNumber('3', 999)).toBe(3);
    expect(episodeNumber('-1', 999)).toBeNull();
    expect(episodeNumber('1000', 999)).toBeNull();
    expect(episodeNumber('x', 999)).toBeNull();
  });

  it("the party's position runs with the stream clock, and holds while paused", () => {
    const now: WatchNow = { ...movie, at: 1000, paused: false, basisAt: 1000, offsetMs: 5000 };
    expect(watchPosition(now, 4000)).toBe(8000);
    expect(watchPosition({ ...now, paused: true }, 99_999)).toBe(5000);
    expect(watchPosition(null, 1)).toBeNull();
  });

  it('steers our player: follows play and pause, seeks only past 2s of drift', () => {
    expect(
      driftFix({
        wantMs: 60_000,
        paused: false,
        videoPaused: true,
        currentTime: 59,
        duration: 5000,
      }),
    ).toEqual({
      play: true,
      pause: false,
      seekTo: null,
    });
    expect(
      driftFix({
        wantMs: 60_000,
        paused: false,
        videoPaused: false,
        currentTime: 50,
        duration: 5000,
      }).seekTo,
    ).toBe(60);
    // past the end: just short of it
    expect(
      driftFix({
        wantMs: 9_000_000,
        paused: false,
        videoPaused: false,
        currentTime: 0,
        duration: 100,
      }).seekTo,
    ).toBe(99.5);
    expect(
      driftFix({
        wantMs: 0,
        paused: true,
        videoPaused: false,
        currentTime: 0,
        duration: Number.NaN,
      }),
    ).toEqual({
      play: false,
      pause: true,
      seekTo: null,
    });
  });

  it("a file that won't play says so, the hard case most of all", () => {
    expect(stageWarning({ verdict: 'no', reasons: ['AC3 audio'] }, '')).toEqual({
      text: '⚠ AC3 audio',
      hard: true,
    });
    expect(stageWarning({ verdict: 'maybe', reasons: ['HEVC'] }, '')).toEqual({
      text: 'HEVC',
      hard: false,
    });
    expect(stageWarning({ verdict: 'yes' }, '')).toEqual({ text: '', hard: false });
    expect(stageWarning(null, 'unsupported').text).toMatch(/refused this file/);
  });

  it('the head line counts the ballot', () => {
    expect(watchHeadline({ ...EMPTY_WATCH, noms: [movie], tally: { total: 1 } })).toBe(
      '1 nominated · 1 vote',
    );
  });
});
