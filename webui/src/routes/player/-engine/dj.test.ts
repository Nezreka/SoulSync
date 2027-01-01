/** the DJ on the real engine: where its songs go, and which of them go again */

import { afterEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { DjAsk, DjMode } from './dj-book';
import type { EngineDeps } from './engine';
import type { PlayItem } from './types';

import { AWAY, MusicDj, NEEDS_A_SONG, NO_MORE, NO_OTHERS, type DjGot, type DjServer } from './dj';
import { PlayerEngine } from './engine';

const mode = (id: string, holds = false): DjMode => ({ id, name: id, about: '', holds });
const BRIDGE = mode('bridge');
const TWIN = mode('twin');
const DOUBLE = mode('double');
const ARTIST = mode('artist', true);

const track = (id: number | string, more: Partial<PlayItem> = {}): PlayItem => ({
  type: 'track',
  id: `${id}`,
  title: `song ${id}`,
  ...more,
});
const songs = (...ids: number[]) => ids.map((id) => track(id));
/** every promise on its way, and what it set off */
const settle = async () => {
  for (let i = 0; i < 60; i++) await Promise.resolve();
};

function setup(more: Partial<EngineDeps> = {}) {
  let audio!: FakeMedia;
  let fresh = 1000;
  const asks: DjAsk[] = [];
  const engine = new PlayerEngine({
    createMedia: (kind: 'audio' | 'video') =>
      (audio = new FakeMedia(kind)) as unknown as HTMLMediaElement,
    playable: async (item: PlayItem) => ({ url: `/s/${item.id}`, duration: 100 }),
    progress: async () => null,
    tracks: async () => ({ audio: [], subtitles: [] }),
    subtitle: async () => '',
    transcodeStart: async () => ({ start: 0, seek: 0 }),
    save: () => {},
    store: { get: () => null, set: () => {} },
    now: () => 0,
    mediaSession: null,
    setInterval: () => 0,
    clearInterval: () => {},
    ...more,
  } as unknown as EngineDeps);
  const pick = (ask: DjAsk, at: number) => {
    const song = fresh++;
    return { at, mode: ask.mode, song, track: track(song) };
  };
  /** a song after each it was asked about */
  const answer = (ask: DjAsk): DjGot => {
    if (ask.count)
      return { picks: Array.from({ length: ask.count }, () => pick(ask, 0)), planned: 1 };
    const n =
      ask.mode === 'bridge' ? Math.min(ask.rows.length, ask.queue.length - 1) : ask.rows.length;
    return { picks: Array.from({ length: n }, (_, at) => pick(ask, at)), planned: n };
  };
  const server = {
    modes: vi.fn<DjServer['modes']>(async () => [BRIDGE, TWIN, DOUBLE, ARTIST]),
    songs: vi.fn<DjServer['songs']>(async (ask) => {
      asks.push(ask);
      return answer(ask);
    }),
  };
  const dj = new MusicDj(engine, server);
  const queue = () => engine.getState().queue;
  return {
    engine,
    dj,
    server,
    asks,
    answer,
    queue,
    audio: () => audio,
    /** as somebody would write it down: its songs in brackets, the one playing with a star */
    line: () =>
      queue()
        .items.map((x, i) => `${i === queue().index ? '*' : ''}${x.dj ? `(${x.id})` : x.id}`)
        .join(' '),
    play: async (items: PlayItem[], start = 0) => {
      engine.playItems(items, start);
      await settle();
    },
    choose: async (m: DjMode | null) => {
      dj.choose(m);
      await settle();
    },
    next: async () => {
      engine.next();
      await settle();
    },
  };
}

afterEach(() => vi.restoreAllMocks());

describe('in between', () => {
  it('puts a song after each of the next ones, and goes on as they play', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3, 4, 5, 6, 7));
    await t.choose(TWIN);
    expect(t.line()).toBe('*1 (1000) 2 (1001) 3 (1002) 4 (1003) 5 6 7');
    expect(t.dj.getState()).toMatchObject({ mode: TWIN, busy: false, ahead: 4, line: null });
    await t.next();
    await t.next();
    await t.next();
    await t.next();
    expect(t.line()).toBe('1 (1000) 2 (1001) *3 (1002) 4 (1003) 5 (1004) 6 (1005) 7 (1006)');
    expect(t.asks).toHaveLength(2);
    // what's been heard and what's in the queue already, so it doesn't come twice
    expect(t.asks[1].exclude).toEqual(expect.arrayContaining([1, 1000, 2, 1001, 3, 1002]));
    expect(t.asks[1].last).toBe(true);
  });

  it('a bridge needs something to lead to', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(BRIDGE);
    expect(t.line()).toBe('*1 (1000) 2 (1001) 3');
    // a song queued behind them: now the last one leads somewhere
    t.engine.append(songs(4));
    await settle();
    expect(t.line()).toBe('*1 (1000) 2 (1001) 3 (1002) 4');
  });

  it('a bridge to a song that went is no bridge any more', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(BRIDGE);
    t.engine.remove(2); // song 2
    await settle();
    expect(t.line()).toBe('*1 (1002) 3');
    expect(t.asks.at(-1)?.queue).toEqual([1, 3]);
  });

  it('one that only sounds like the song before it stays', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(TWIN);
    t.engine.remove(2);
    await settle();
    // its own pick went with song 2, as nothing stands before it now
    expect(t.line()).toBe('*1 (1000) 3 (1002)');
  });

  it("leaves what isn't a song of this library alone", async () => {
    const t = setup();
    await t.play([track(1), track('x', { missing: true }), track(3)]);
    await t.choose(TWIN);
    expect(t.line()).toBe('*1 (1000) x 3 (1001)');
  });

  it('goes with the songs a shuffle moves', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3, 4, 5, 6));
    await t.choose(TWIN);
    /** the next three each have one after them, and none of its songs stands alone */
    const fits = () => {
      const { items } = t.queue();
      items.slice(0, 6).forEach((x, i) => expect(!!x.dj, t.line()).toBe(i % 2 === 1));
      items.forEach((x, i) => expect(!x.dj || !items[i - 1].dj, t.line()).toBe(true));
    };
    for (let i = 0; i < 4; i++) {
      t.engine.toggleShuffle();
      await settle();
      fits();
    }
    const own = t.queue().items.filter((x) => !x.dj);
    expect(own.map((x) => x.id)).toEqual(['1', '2', '3', '4', '5', '6']);
  });
});

describe('holding on', () => {
  it('its songs play first and the queue waits', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(ARTIST);
    expect(t.line()).toBe('*1 (1000) (1001) (1002) (1003) (1004) 2 3');
    expect(t.asks[0]).toMatchObject({ mode: 'artist', start: 1, count: 5, queue: [1] });
    for (let i = 0; i < 4; i++) await t.next();
    // one left: more of them, by the song it started with
    expect(t.line()).toBe(
      '1 (1000) (1001) (1002) *(1003) (1004) (1005) (1006) (1007) (1008) (1009) 2 3',
    );
    expect(t.asks[1]).toMatchObject({ start: 1, queue: [1003] });
  });

  it('behind what somebody wants to hear next', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    t.engine.playNext(songs(9));
    await settle();
    await t.choose(ARTIST);
    expect(t.line()).toBe('*1 9 (1000) (1001) (1002) (1003) (1004) 2');
  });

  it('ends when there are no more, once the last of them is on', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    t.server.songs.mockImplementationOnce(async (ask) => ({
      picks: [{ at: 0, mode: ask.mode, song: 50, track: track(50) }],
      planned: 1,
    }));
    t.server.songs.mockImplementation(async () => ({ picks: [], planned: 1, message: 'Nothing.' }));
    await t.choose(ARTIST);
    expect(t.line()).toBe('*1 (50) 2');
    await t.next();
    expect(t.dj.getState()).toMatchObject({ mode: null, line: NO_MORE });
    expect(t.queue().items.map((x) => x.id)).toEqual(['1', '50', '2']);
  });
});

describe('what people do meanwhile', () => {
  it("a song taken out doesn't come back, and nothing takes its place", async () => {
    const t = setup();
    await t.play(songs(1, 2, 3, 4, 5, 6));
    await t.choose(TWIN);
    const undo = t.engine.remove(1);
    await settle();
    expect(t.line()).toBe('*1 2 (1001) 3 (1002) 4 (1003) 5 6');
    for (let i = 0; i < 3; i++) await t.next();
    expect(t.asks.at(-1)?.exclude).toContain(1000);
    // the queue has moved on, so it stands somewhere else: theirs now, and it stays
    undo?.();
    await settle();
    expect(t.queue().items.filter((x) => x.id === '1000')).toHaveLength(1);
    await t.choose(null);
    expect(t.queue().items[t.queue().index + 1].id).toBe('1000');
  });

  it('brought back where it was, it is still one of its songs', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(BRIDGE);
    t.engine.remove(1)?.();
    await settle();
    expect(t.line()).toBe('*1 (1000) 2 (1001) 3');
    t.engine.remove(1);
    await settle();
    await t.choose(null);
    expect(t.line()).toBe('*1 2 3');
  });

  it('one they move is theirs', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(TWIN);
    t.engine.move(1, 5); // 1000 to the end
    await settle();
    const moved = t.queue().items.find((x) => x.id === '1000');
    expect(moved?.dj).toBeUndefined();
    await t.choose(null);
    expect(t.queue().items.map((x) => x.id)).toEqual(['1', '2', '3', '1000']);
  });

  it('off takes out what has not played, and no more', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(TWIN);
    await t.next();
    expect(t.queue().items[t.queue().index].id).toBe('1000');
    await t.choose(null);
    expect(t.line()).toBe('1 *(1000) 2 3');
    expect(t.dj.getState()).toMatchObject({ mode: null, ahead: 0 });
  });

  it('another way starts over with its own songs', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    await t.choose(ARTIST);
    await t.choose(TWIN);
    expect(t.line()).toBe('*1 (1005) 2 (1006)');
  });

  it('picked while one of its songs plays: that one is theirs, and gets its own', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    await t.choose(TWIN);
    await t.next();
    expect(t.line()).toBe('1 *(1000) 2 (1001)');
    await t.choose(DOUBLE);
    expect(t.line()).toBe('1 *(1000) (1002) 2 (1003)');
    expect(t.asks.at(-1)?.queue).toEqual([1000, 2]);
  });

  it('other songs: none of the ones that waited', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    await t.choose(TWIN);
    t.dj.others();
    await settle();
    expect(t.line()).toBe('*1 (1002) 2 (1003)');
    expect(t.asks.at(-1)?.exclude).toEqual(expect.arrayContaining([1000, 1001]));
  });

  it('other songs: the same ones stay when there are no others', async () => {
    const t = setup();
    t.server.songs.mockImplementation(async (ask) => {
      const fits = [50, 51, 52].filter((x) => !ask.exclude.includes(x) && !ask.queue.includes(x));
      return {
        picks: fits.map((song) => ({ at: 0, mode: 'artist', song, track: track(song) })),
        planned: 1,
        message: fits.length ? undefined : 'Nothing else fits.',
      };
    });
    await t.play(songs(1, 2));
    await t.choose(ARTIST);
    expect(t.line()).toBe('*1 (50) (51) (52) 2');
    t.dj.others();
    await settle();
    expect(t.line()).toBe('*1 (50) (51) (52) 2');
    expect(t.dj.getState()).toMatchObject({ mode: ARTIST, line: NO_OTHERS });
    // one taken out by hand doesn't come along
    t.engine.remove(2);
    await settle();
    t.dj.others();
    await settle();
    expect(t.line()).toBe('*1 (50) (52) 2');
  });

  it('other songs: the ones sent away stay away once there were others', async () => {
    const t = setup();
    t.server.songs.mockImplementation(async (ask) => {
      const not = [...ask.exclude, ...ask.queue];
      const fits = [50, 51, 52, 53, 54, 55, 56].filter((x) => !not.includes(x));
      return {
        picks: fits
          .slice(0, 5)
          .map((song) => ({ at: 0, mode: 'artist', song, track: track(song) })),
        planned: 1,
      };
    });
    await t.play(songs(1, 2));
    await t.choose(ARTIST);
    t.dj.others();
    await settle();
    expect(t.line()).toBe('*1 (55) (56) 2');
    await t.next();
    await t.next();
    expect(t.line()).toBe('1 (55) *(56) 2');
    expect(t.dj.getState()).toMatchObject({ mode: null, line: NO_MORE });
  });

  it('something else played is the end of it', async () => {
    const t = setup();
    const album = songs(1, 2, 3);
    await t.play(album);
    await t.choose(TWIN);
    await t.play(album, 2);
    expect(t.line()).toBe('1 2 *3');
    expect(t.dj.getState().mode).toBeNull();
  });

  it("so is clearing what's next, or it would only fill up again", async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(TWIN);
    t.engine.clearUpcoming();
    await settle();
    expect(t.line()).toBe('*1');
    expect(t.dj.getState().mode).toBeNull();
  });

  it('and a room, whose songs are everybody’s', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    await t.choose(TWIN);
    t.engine.setRoom(() => true);
    await settle();
    expect(t.dj.getState().mode).toBeNull();
    const asked = t.asks.length;
    await t.choose(TWIN);
    expect(t.dj.getState().mode).toBeNull();
    expect(t.asks).toHaveLength(asked);
  });
});

describe('the server', () => {
  it('an answer for a song that played meanwhile is left out', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    let land!: (got: DjGot) => void;
    t.server.songs.mockImplementationOnce(
      (ask) => new Promise((r) => ((land = r), t.asks.push(ask))),
    );
    t.dj.choose(TWIN);
    await settle();
    expect(t.dj.getState().busy).toBe(true);
    const first = t.answer(t.asks[0]);
    t.engine.next(); // song 2 plays: it's asked again, and the old answer is nobody's
    await settle();
    land(first);
    await settle();
    expect(t.line()).toBe('1 *2 (1003) 3 (1004)');
    expect(t.dj.getState().busy).toBe(false);
  });

  it('a song that is in the queue by now does not come twice', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    t.server.songs.mockImplementationOnce(async (ask) => ({
      picks: [3, 50, 50].map((song, at) => ({ at, mode: ask.mode, song, track: track(song) })),
      planned: 3,
    }));
    await t.choose(TWIN);
    expect(t.line()).toBe('*1 2 (50) 3');
  });

  it('an answer from before they asked for other songs counts for nothing', async () => {
    const t = setup();
    await t.play(songs(1, 2));
    const late: ((got: DjGot) => void)[] = [];
    t.server.songs.mockImplementation(() => new Promise((done) => void late.push(done)));
    await t.choose(TWIN);
    t.dj.others();
    await settle();
    expect(late).toHaveLength(2);
    const got = (song: number): DjGot => ({
      picks: [{ at: 0, mode: 'twin', song, track: track(song) }],
      planned: 2,
    });
    late[0](got(50));
    await settle();
    expect(t.line()).toBe('*1 2');
    expect(t.dj.getState().busy).toBe(true);
    late[1](got(60));
    await settle();
    expect(t.line()).toBe('*1 (60) 2');
  });

  it('that is away is asked again with the next song', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    t.server.songs.mockRejectedValueOnce(new Error('offline'));
    await t.choose(TWIN);
    expect(t.dj.getState()).toMatchObject({ mode: TWIN, busy: false, line: AWAY });
    await t.next();
    expect(t.line()).toBe('1 *2 (1000) 3 (1001)');
    expect(t.dj.getState().line).toBeNull();
  });

  it("that doesn't know it says so, and it's off", async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    t.server.songs.mockRejectedValueOnce({ response: { status: 404 } });
    await t.choose(TWIN);
    expect(t.dj.getState()).toMatchObject({ mode: null, busy: false });
    expect(t.dj.getState().line).toContain('Update it');
  });

  it('says what it can do once, and is asked again after it failed', async () => {
    const t = setup();
    t.server.modes.mockRejectedValueOnce(new Error('offline'));
    await t.dj.offer();
    expect(t.dj.getState()).toMatchObject({ modes: null, line: "Your server didn't answer." });
    await Promise.all([t.dj.offer(), t.dj.offer()]);
    await t.dj.offer();
    expect(t.server.modes).toHaveBeenCalledTimes(2);
    expect(t.dj.getState().modes).toHaveLength(4);
  });

  it('with nothing for a song, it is not asked about it over and over', async () => {
    const t = setup();
    await t.play(songs(1, 2, 3));
    t.server.songs.mockImplementation(async (ask) => {
      t.asks.push(ask);
      return { picks: [], planned: ask.rows.length, message: 'Nothing else fits.' };
    });
    await t.choose(TWIN);
    expect(t.asks).toHaveLength(1);
    expect(t.dj.getState()).toMatchObject({ mode: TWIN, line: 'Nothing else fits.' });
  });
});

it('needs a song of this library', async () => {
  const t = setup();
  await t.play([track('x', { missing: true }), track(2)]);
  await t.choose(ARTIST);
  expect(t.dj.getState()).toMatchObject({ mode: null, line: NEEDS_A_SONG });
  // the others can wait for one that's coming
  await t.choose(TWIN);
  expect(t.line()).toBe('*x 2 (1000)');
});

it('goes on when the queue ran out while it was looking', async () => {
  const t = setup();
  await t.play(songs(1));
  let land!: () => void;
  const wait = new Promise<void>((r) => (land = r));
  t.server.songs.mockImplementationOnce(async (ask) => {
    await wait;
    return t.answer(ask);
  });
  t.dj.choose(ARTIST);
  await settle();
  t.audio().finish();
  await settle();
  expect(t.engine.getState().status).toBe('ended');
  land();
  await settle();
  expect(t.engine.getState().item?.id).toBe('1000');
  expect(t.engine.getState().status).toBe('playing');
});

it('a song of its counts for the playlist it plays in', async () => {
  const t = setup();
  await t.play([track(1, { playlistId: 7, mixKey: 'mix' }), track(2)]);
  await t.choose(TWIN);
  expect(t.queue().items[1]).toMatchObject({ dj: 'twin', playlistId: 7, mixKey: 'mix' });
});

it('whatever is done to the queue: never twice the same, never lost, and only its own go', async () => {
  for (let seed = 1; seed <= 60; seed++) {
    let a = seed * 7919;
    const roll = (n: number) => {
      a = (Math.imul(a, 1103515245) + 12345) >>> 0;
      return (a >>> 8) % n;
    };
    const t = setup();
    const own = Array.from({ length: 3 + roll(9) }, (_, i) => i + 1);
    await t.play(songs(...own));
    const gone = new Set<string>();
    let added = 100;
    for (let step = 0; step < 14; step++) {
      const q = t.queue();
      const ahead = q.items.length - q.index - 1;
      const place = q.index + 1 + (ahead ? roll(ahead) : 0);
      const what = roll(9);
      if (what < 2) t.dj.choose([BRIDGE, TWIN, DOUBLE, ARTIST, null][roll(5)]);
      else if (what < 4) t.engine.next();
      else if (what === 4 && ahead) {
        if (!q.items[place].dj) gone.add(q.items[place].id);
        t.engine.remove(place);
      } else if (what === 5 && ahead > 1) t.engine.move(place, q.index + 1 + roll(ahead));
      else if (what === 6) t.engine.toggleShuffle();
      else if (what === 7) {
        own.push(added);
        t.engine.append(songs(added++));
      } else t.dj.others();
      // now and then something else happens before it's done
      if (roll(3)) await settle();
    }
    await settle();
    const q = t.queue();
    const ids = q.items.map((x) => x.id);
    const say = `seed ${seed}: ${t.line()}`;
    expect(new Set(ids).size, say).toBe(ids.length);
    for (const id of own.map(String)) expect(ids.includes(id), say).toBe(!gone.has(id));
    expect(q.items[q.index], say).toBe(t.engine.getState().item);
    if (!t.dj.getState().mode)
      expect(
        q.items.slice(q.index + 1).some((x) => x.dj),
        say,
      ).toBe(false);
  }
});
