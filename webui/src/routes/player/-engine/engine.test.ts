import { afterEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { EngineDeps, Playable, SavedPosition, TrackPick } from './engine';
import type { Tracks } from './tracks';
import type { MediaKind, PlayItem } from './types';

import { PlayerEngine, STILL_WATCHING_AFTER } from './engine';

function setup(opts: {
  playable?: (item: PlayItem, q?: string, pick?: TrackPick) => Playable;
  /** a lookup that answers when the test says so (a sleeping drive) */
  slowPlayable?: (item: PlayItem) => Promise<Playable> | null;
  saved?: SavedPosition | null;
  tracks?: Tracks;
  /** per copy: a file of its own languages */
  tracksOf?: (item: PlayItem) => Tracks;
  listened?: EngineDeps['listened'];
  counted?: EngineDeps['counted'];
  level?: EngineDeps['level'];
  moreLike?: EngineDeps['moreLike'];
  moreShuffled?: EngineDeps['moreShuffled'];
  prepare?: EngineDeps['prepare'];
  passedOver?: EngineDeps['passedOver'];
  mediaSession?: MediaSession;
  iosPlays?: () => void;
}) {
  const media: Partial<Record<MediaKind, FakeMedia>> = {};
  const saves: { id: string; position: number; finished: boolean }[] = [];
  const intervals: (() => void)[] = [];
  const store = new Map<string, string>();
  let now = 1_000_000;
  const deps: EngineDeps = {
    createMedia: (kind) => (media[kind] = new FakeMedia(kind)) as unknown as HTMLMediaElement,
    playable: async (item, q, pick) =>
      (await opts.slowPlayable?.(item)) ??
      opts.playable?.(item, q, pick) ?? { url: `/s/${item.type}/${item.id}`, duration: 100 },
    progress: async () => opts.saved ?? null,
    tracks: async (item) => opts.tracksOf?.(item) ?? opts.tracks ?? { audio: [], subtitles: [] },
    subtitle: async () => 'WEBVTT\n\n00:00:01.000 --> 00:00:02.000\nhi',
    // copied video starts at the keyframe before: here, the whole second below
    transcodeStart: async (_url, t) => ({ start: Math.floor(t), seek: Math.floor(t) + 0.3 }),
    save: (item, position, _d, finished) => saves.push({ id: item.id, position, finished }),
    listened: opts.listened,
    counted: opts.counted,
    level: opts.level,
    moreLike: opts.moreLike,
    moreShuffled: opts.moreShuffled,
    prepare: opts.prepare,
    passedOver: opts.passedOver,
    store: { get: (k) => store.get(k) ?? null, set: (k, v) => void store.set(k, v) },
    now: () => now,
    mediaSession: opts.mediaSession ?? null,
    iosPlays: opts.iosPlays,
    setInterval: (fn) => intervals.push(fn),
    clearInterval: () => undefined,
  };
  const engine = new PlayerEngine(deps);
  return {
    engine,
    media,
    saves,
    store,
    flush: () => new Promise((r) => setTimeout(r, 0)),
    every10s: () => intervals.forEach((fn) => fn()),
    advance: (ms: number) => (now += ms),
  };
}

const movie = (id: string): PlayItem => ({ type: 'movie', id, title: id });
const track = (id: string): PlayItem => ({ type: 'track', id, title: id });

describe('player engine', () => {
  it('loads, resumes where it was left, and saves as it plays', async () => {
    const t = setup({ saved: { position: 42, finished: false } });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    expect(el.src).toBe('/s/movie/1');
    expect(el.currentTime).toBe(42);
    expect(t.engine.getState().status).toBe('playing');
    el.tick(55);
    t.every10s();
    expect(t.saves).toEqual([{ id: '1', position: 55, finished: false }]);
    t.every10s(); // nothing new: no save
    expect(t.saves.length).toBe(1);
    el.pause();
    el.tick(60);
    t.engine.saveNow();
    expect(t.saves.at(-1)).toEqual({ id: '1', position: 60, finished: false });
  });

  it('a finished item starts over, and an item barely begun starts at 0', async () => {
    const t = setup({ saved: { position: 90, finished: true } });
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.media.video!.currentTime).toBe(0);
  });

  it('marks the end finished and plays the next', async () => {
    const t = setup({});
    t.engine.playItems([movie('1'), movie('2')]);
    await t.flush();
    t.media.video!.finish();
    await t.flush();
    expect(t.saves).toContainEqual({ id: '1', position: 0, finished: true });
    expect(t.engine.getState().item?.id).toBe('2');
    t.media.video!.finish();
    await t.flush();
    expect(t.engine.getState().status).toBe('ended');
  });

  it('music never fills continue watching', async () => {
    const t = setup({});
    t.engine.playItems([track('1')]);
    await t.flush();
    t.media.audio!.tick(50);
    t.every10s();
    t.media.audio!.finish();
    expect(t.saves).toEqual([]);
  });

  it('a guide channel joined mid-way saves nothing of its own, even when advancing to the next item', async () => {
    const marked: string[] = [];
    const t = setup({
      saved: { position: 10, finished: false },
      playable: (item) => ({ url: `/s/${item.type}/${item.id}`, duration: 5400 }),
    });
    (t.engine as unknown as { deps: EngineDeps }).deps.watched = (i) =>
      marked.push(`${i.type}:${i.id}`);
    const ep1: PlayItem = { type: 'episode', id: '101', title: 'Ep 1' };
    const mov2: PlayItem = movie('202');
    t.engine.playItems([ep1, mov2], 0, { startAt: 600, live: true });
    await t.flush();
    expect(t.media.video!.currentTime).toBe(600);
    t.media.video!.duration = 5400;
    t.media.video!.tick(5100); // >92% of episode on live guide: should NOT mark episode watched
    t.every10s();
    expect(t.saves).toEqual([]);
    expect(marked).toEqual([]);
    // Advance to next item in guide queue: live flag must stay true
    t.media.video!.finish();
    await t.flush();
    expect(t.engine.getState().live).toBe(true);
    t.media.video!.duration = 5400;
    t.media.video!.tick(700);
    t.every10s();
    expect(t.saves).toEqual([]);
    t.media.video!.tick(5100); // >92% of movie on live guide: DOES mark movie watched
    expect(marked).toEqual(['movie:202']);
  });

  it('a file a browser cannot play says so instead of playing', async () => {
    const t = setup({
      playable: () => ({ url: '/s', verdict: { verdict: 'no', reasons: ['hevc'] } }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const s = t.engine.getState();
    expect(s.status).toBe('error');
    expect(s.error).toMatch(/can't play in a browser/);
    expect(s.error).not.toMatch(/transcoder lands/);
    expect(t.media.video?.src ?? '').toBe('');
  });

  it("plays an audiobook's parts back to back on the book's clock", async () => {
    const parts = [
      { index: 0, start: 0, duration: 100 },
      { index: 1, start: 100, duration: 50 },
    ];
    const t = setup({
      saved: { position: 120, finished: false },
      playable: () => ({
        url: '/s/audiobook/B0X?part=0',
        duration: 150,
        parts,
        chapters: [
          { start: 0, title: 'One' },
          { start: 100, title: 'Two' },
        ],
      }),
    });
    t.engine.playItems([{ type: 'audiobook', id: 'B0X', title: 'Book' }]);
    await t.flush();
    const el = t.media.audio!;
    expect(el.src).toBe('/s/audiobook/B0X?part=1'); // resumed into the second file
    expect(el.currentTime).toBe(20);
    el.tick(30);
    expect(t.engine.getState().position).toBe(130);
    t.engine.seek(10); // back into the first file
    await t.flush();
    expect(el.src).toBe('/s/audiobook/B0X?part=0');
    t.engine.nextChapter();
    await t.flush();
    expect(el.src).toBe('/s/audiobook/B0X?part=1');
    // the first part ending moves to the second, not to the next item
    t.engine.seek(50);
    await t.flush();
    el.finish();
    await t.flush();
    expect(el.src).toBe('/s/audiobook/B0X?part=1');
    expect(t.engine.getState().item?.id).toBe('B0X');
  });

  it('remembers speed per kind and volume across items', async () => {
    const t = setup({});
    t.engine.playItems([{ type: 'audiobook', id: 'B', title: 'B' }]);
    await t.flush();
    t.engine.setRate(1.5);
    t.engine.setVolume(0.4);
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.engine.getState().rate).toBe(1);
    expect(t.media.video!.volume).toBe(0.4);
    t.engine.playItems([{ type: 'audiobook', id: 'C', title: 'C' }]);
    await t.flush();
    expect(t.engine.getState().rate).toBe(1.5);
    expect(t.media.audio!.playbackRate).toBe(1.5);
  });

  it('the sleep timer pauses when its time is up', async () => {
    const t = setup({});
    t.engine.playItems([{ type: 'podcast_episode', id: 'e', title: 'E', url: 'https://x/e.mp3' }]);
    await t.flush();
    t.engine.setSleep(15);
    t.media.audio!.tick(5);
    expect(t.media.audio!.paused).toBe(false);
    t.advance(15 * 60_000);
    t.media.audio!.tick(6);
    expect(t.media.audio!.paused).toBe(true);
    expect(t.engine.getState().sleep).toBeNull();
  });

  it('gets quieter in the last half minute, and is back at its volume once it stopped', async () => {
    const t = setup({});
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    t.engine.setVolume(0.8);
    t.engine.setSleep(15);
    t.advance(14.5 * 60_000);
    el.tick(5);
    expect(el.volume).toBeCloseTo(0.8);
    t.advance(15_000);
    el.tick(6);
    // half the way there sounds half as loud
    expect(el.volume).toBeCloseTo(0.2);
    expect(t.engine.getState().volume).toBe(0.8);
    t.advance(10_000);
    el.tick(7);
    expect(el.volume).toBeLessThan(0.03);
    // the slider still works, and turning the timer off is heard at once
    t.engine.setVolume(0.4);
    expect(el.volume).toBeLessThan(0.02);
    t.engine.setSleep(null);
    expect(el.volume).toBeCloseTo(0.4);
    t.engine.setSleep(5);
    t.advance(5 * 60_000);
    el.tick(8);
    expect(el.paused).toBe(true);
    expect(el.volume).toBeCloseTo(0.4);
  });

  it('a newer play wins over a slow older one', async () => {
    let release: (p: Playable) => void = () => undefined;
    const t = setup({});
    const slow = new Promise<Playable>((r) => (release = r));
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    const fast = deps.playable;
    deps.playable = (item, q, pick) => (item.id === 'slow' ? slow : fast(item, q, pick));
    t.engine.playItems([movie('slow')]);
    t.engine.playItems([movie('fast')]);
    await t.flush();
    release({ url: '/s/slow' });
    await t.flush();
    expect(t.media.video!.src).toBe('/s/movie/fast');
    expect(t.engine.getState().item?.id).toBe('fast');
  });
});

describe('what loading is doing', () => {
  it('locates, then opens or resumes, then plays; and says where it came from', async () => {
    const t = setup({
      saved: { position: 300, finished: false },
      playable: () => ({ url: '/s', duration: 1000, via: 'plex', took_ms: 24_000 }),
    });
    const phases: (string | null)[] = [t.engine.getState().phase];
    t.engine.subscribe(() => {
      const p = t.engine.getState().phase;
      if (phases.at(-1) !== p) phases.push(p);
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(phases).toEqual([null, 'locating', 'resuming', null]);
    expect(t.engine.getState().source).toMatchObject({ via: 'plex', tookMs: 24_000 });
  });

  it('a timed out lookup says the drive did not answer', async () => {
    let fail: (e: Error) => void = () => undefined;
    const t = setup({});
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.playable = () => new Promise((_r, reject) => (fail = reject));
    t.engine.playItems([movie('1')]);
    expect(t.engine.getState().phase).toBe('locating');
    await t.flush(); // the tracks first, then the lookup
    const timeout = new Error('Request timed out');
    timeout.name = 'TimeoutError';
    fail(timeout);
    await t.flush();
    const s = t.engine.getState();
    expect(s.status).toBe('error');
    expect(s.phase).toBeNull();
    expect(s.error).toMatch(/didn't answer in time/);
  });
});

describe('converted video', () => {
  const converted = {
    url: '/t/movie/1?q=original&part=7',
    duration: 6000,
    verdict: { verdict: 'no' as const },
    transcode: { video: 'copy' as const, audio: 'aac' as const, reasons: ['AC3 audio to AAC'] },
  };

  it('starts the converted stream where it resumes, and keeps the clock right', async () => {
    const t = setup({ saved: { position: 1200, finished: false }, playable: () => converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    expect(el.src).toBe('/t/movie/1?q=original&part=7&t=1200.30');
    el.tick(5);
    expect(t.engine.getState().position).toBe(1205);
    expect(t.engine.getState().transcode?.reasons).toEqual(['AC3 audio to AAC']);
  });

  it('seeks inside what has arrived, and restarts the stream past it', async () => {
    const t = setup({ playable: () => converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.buffered = { length: 1, end: () => 120 };
    el.emit('progress');
    t.engine.seek(60);
    expect(el.src).toBe('/t/movie/1?q=original&part=7');
    expect(el.currentTime).toBe(60);
    t.engine.seek(3000.6);
    await settle();
    await t.flush();
    // the stream starts at the keyframe (3000) and the clock knows it
    expect(el.src).toBe('/t/movie/1?q=original&part=7&t=3000.30');
    el.tick(1);
    expect(t.engine.getState().position).toBe(3001);
  });

  it('two quick skips past what has arrived are two skips', async () => {
    const t = setup({ playable: () => converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(1200);
    t.engine.skip(30);
    el.tick(1200.2); // the old stream plays until the new one is there
    expect(t.engine.getState().position).toBe(1230);
    t.engine.skip(30);
    await settle();
    await t.flush();
    expect(el.src).toBe('/t/movie/1?q=original&part=7&t=1260.30');
    el.tick(1);
    expect(t.engine.getState().position).toBe(1261);
  });

  const inPieces: Playable = {
    ...converted,
    url: '/t/movie/1/index.m3u8?q=original&part=7&ct=a',
  };

  it('in pieces (safari): resumed and skipped inside the one list, never a new stream', async () => {
    const t = setup({ saved: { position: 600, finished: false }, playable: () => inPieces });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    expect(el.src).toBe(inPieces.url);
    expect(el.currentTime).toBe(600);
    el.tick(601);
    expect(t.engine.getState().position).toBe(601);
    t.engine.seek(5000);
    await settle();
    expect(el.src).toBe(inPieces.url);
    expect(el.currentTime).toBe(5000);
    el.tick(5001);
    expect(t.engine.getState().position).toBe(5001);
  });

  it('in pieces: one that never came is asked for again once, then it says so', async () => {
    let asked = 0;
    const t = setup({
      playable: () => ({ ...inPieces, url: `/t/movie/1/index.m3u8?ct=${++asked}` }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(900);
    el.emit('error');
    await t.flush();
    expect(asked).toBe(2);
    expect(el.src).toBe('/t/movie/1/index.m3u8?ct=2');
    expect(el.currentTime).toBe(900);
    expect(t.engine.getState().status).toBe('playing');
    el.emit('error');
    await t.flush();
    expect(asked).toBe(2);
    const s = t.engine.getState();
    expect(s.status).toBe('error');
    // the words for what it was doing don't stay under the error
    expect(s.phase).toBeNull();
  });

  it('a skip counts from the spot that was asked for, not from the keyframe before it', async () => {
    const t = setup({ playable: () => converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    // keyframes every twelve seconds
    const { deps } = t.engine as unknown as { deps: EngineDeps };
    deps.transcodeStart = async (_url, at) => {
      const key = Math.floor(at / 12) * 12;
      return { start: key, seek: key };
    };
    const el = t.media.video!;
    el.tick(1198);
    t.engine.skip(10);
    await settle();
    await t.flush();
    expect(el.src).toBe('/t/movie/1?q=original&part=7&t=1200.00');
    el.tick(0.5); // asked for 1208, it began at 1200: ten more from there is 1200 again
    t.engine.skip(10);
    await settle();
    await t.flush();
    expect(el.src).toBe('/t/movie/1?q=original&part=7&t=1212.00');
    el.tick(8); // past the asked 1218: its own clock counts again
    t.engine.skip(10);
    expect(t.engine.getState().position).toBe(1230);
  });

  it('back to what has arrived before the restart: it stays with the stream it has', async () => {
    const t = setup({ playable: () => converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.buffered = { length: 1, end: () => 120 };
    el.emit('progress');
    t.engine.seek(3000);
    t.engine.seek(60);
    await settle();
    await t.flush();
    expect(el.src).toBe('/t/movie/1?q=original&part=7');
    el.tick(61);
    expect(t.engine.getState().position).toBe(61);
  });

  it('a skip just before the next item does not move the next item', async () => {
    const t = setup({ playable: (item) => ({ ...converted, url: `/t/movie/${item.id}` }) });
    t.engine.playItems([movie('1'), movie('2')]);
    await t.flush();
    t.engine.seek(3000);
    t.engine.next();
    await t.flush();
    await settle();
    await t.flush();
    expect(t.media.video!.src).toBe('/t/movie/2');
  });

  it('a maybe file the browser cannot play switches to the converted stream at the same spot', async () => {
    const t = setup({
      playable: () => ({
        url: '/s/movie/1',
        duration: 6000,
        fallback_url: '/t/movie/1?q=original',
      }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(300);
    el.emit('error');
    await t.flush();
    // the fallback converts both streams: frame exact, no keyframe to find
    expect(el.src).toBe('/t/movie/1?q=original&t=300.00');
    expect(t.engine.getState().status).not.toBe('error');
    expect(t.engine.getState().transcode?.reasons[0]).toMatch(/couldn't play it as it is/);
  });

  it('a remux-primary playable carrying a transcode block swaps to its full-convert fallback on media error', async () => {
    const t = setup({
      playable: () => ({
        url: '/t/movie/1?q=original&codecs=h264,hevc',
        duration: 6000,
        transcode: { video: 'copy', audio: 'copy', reasons: [] },
        fallback_url: '/t/movie/1?q=original&vcopy=0',
        fallback_transcode: {
          video: 'h264',
          audio: 'aac',
          reasons: ['HEVC video to H.264'],
        },
      }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(240);
    el.emit('error');
    await t.flush();
    expect(el.src).toBe('/t/movie/1?q=original&vcopy=0&t=240.00');
    expect(t.engine.getState().status).not.toBe('error');
    expect(t.engine.getState().transcode).toEqual({
      video: 'h264',
      audio: 'aac',
      reasons: ['HEVC video to H.264'],
    });
    // a second failure on the fallback itself lands on error instead of looping
    el.emit('error');
    await t.flush();
    expect(t.engine.getState().status).toBe('error');
  });

  it('a file that needs converting but cannot be says why', async () => {
    const t = setup({
      playable: () => ({
        url: '/s',
        verdict: { verdict: 'no' },
        transcode_unavailable: "SoulSync can't find ffmpeg",
      }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.engine.getState().error).toBe("SoulSync can't find ffmpeg");
  });

  it('a quality change reloads at the same spot and is remembered', async () => {
    const asked: string[] = [];
    const t = setup({ playable: () => converted });
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.playable = async (item, q) => {
      asked.push(q);
      return { ...converted, url: `/t/movie/${item.id}?q=${q}` };
    };
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(100);
    t.engine.setQuality('720p');
    await t.flush();
    expect(asked).toEqual(['auto', '720p']);
    expect(t.media.video!.src).toBe('/t/movie/1?q=720p&t=100.30');
    expect(t.store.get('quality')).toBe('720p');
  });
});

describe('auto quality', () => {
  const stall = (t: ReturnType<typeof setup>) => {
    t.media.video!.emit('waiting');
    t.media.video!.emit('playing');
  };

  it('two real stalls within a minute step one rung down at the same spot', async () => {
    const caps: (string | undefined)[] = [];
    const t = setup({
      playable: (_item, _q, pick) => {
        caps.push(pick?.cap);
        return {
          url: '/s/movie/1',
          duration: 6000,
          auto: { quality: 'original', height: 1080, converts: false, why: 'plays as it is' },
        };
      },
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    expect(caps).toEqual([undefined]);
    t.advance(20_000);
    stall(t);
    await t.flush();
    expect(caps).toEqual([undefined, '720p']);
    // a stall a long while later doesn't count with the old ones
    t.advance(120_000);
    stall(t);
    await t.flush();
    expect(caps).toEqual([undefined, '720p']);
    t.advance(10_000);
    stall(t);
    await t.flush();
    expect(caps).toEqual([undefined, '720p', '480p']);
  });

  it('a step-down keeps the copy that was playing, for that item only', async () => {
    const pins: unknown[] = [];
    const t = setup({
      playable: (_item, _q, pick) => {
        pins.push(pick?.pin);
        return {
          url: '/s/movie/1',
          duration: 6000,
          file_id: 77,
          // auto picked another library's copy (its own item id)
          auto: {
            file_id: 77,
            item_id: 9,
            quality: 'original',
            height: 2160,
            converts: false,
            why: 'plays as it is',
          },
        };
      },
    });
    t.engine.playItems([movie('1'), movie('2')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    t.advance(5_000);
    stall(t);
    await t.flush();
    expect(pins).toEqual([undefined, { item: '9', part: '77' }]);
    // the next item picks afresh (the cap stays, the pin doesn't)
    t.engine.next();
    await t.flush();
    expect(pins.at(-1)).toBeUndefined();
  });

  it("a 4K original's first step is 1080p, not 720p", async () => {
    const caps: (string | undefined)[] = [];
    const t = setup({
      playable: (_item, _q, pick) => {
        caps.push(pick?.cap);
        return {
          url: '/s/movie/1',
          duration: 6000,
          auto: { quality: 'original', height: 2160, converts: false, why: 'plays as it is' },
        };
      },
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    t.advance(5_000);
    stall(t);
    await t.flush();
    expect(caps).toEqual([undefined, '1080p']);
  });

  it("the item's 4K answer goes with every reload, and after 'original' a step-down converts", async () => {
    const picks: TrackPick[] = [];
    const t = setup({
      playable: (item, _q, pick) => {
        picks.push(pick!);
        return {
          url: `/s/movie/${item.id}`,
          duration: 6000,
          auto: { quality: 'original', height: 2160, converts: false, why: 'as asked' },
          // the browser reports the answer it went with (asked once, not remembered)
          ...(picks.length === 1 ? { fourK: { answer: 'original' as const } } : {}),
        };
      },
    });
    t.engine.playItems([movie('1'), movie('2')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    t.advance(5_000);
    stall(t);
    await t.flush();
    expect(picks[1]).toMatchObject({ cap: '1080p', confirm4k: 'convert' });
    // another item asks afresh
    t.engine.next();
    await t.flush();
    expect(picks.at(-1)?.confirm4k).toBeUndefined();
  });

  it('a 4K original the server will not convert stops stepping', async () => {
    const picks: TrackPick[] = [];
    const t = setup({
      playable: (_item, _q, pick) => {
        picks.push(pick!);
        return {
          url: '/s/movie/1',
          duration: 6000,
          auto: { quality: 'original', height: 2160, converts: false, why: 'as asked' },
          fourK: { answer: 'original' as const, canConvert: false },
        };
      },
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    t.advance(5_000);
    stall(t);
    await t.flush();
    expect(picks).toHaveLength(1);
  });

  it('a quality picked by hand never moves', async () => {
    const caps: (string | undefined)[] = [];
    const t = setup({
      playable: (_item, _q, pick) => {
        caps.push(pick?.cap);
        return { url: '/s/movie/1', duration: 6000 };
      },
    });
    t.engine.setQuality('1080p');
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(300);
    stall(t);
    t.advance(5_000);
    stall(t);
    await t.flush();
    expect(caps).toEqual([undefined]);
  });
});

describe('tracks', () => {
  const tracks: Tracks = {
    audio: [
      {
        index: 0,
        language: 'eng',
        title: null,
        codec: 'aac',
        channels: 2,
        layout: null,
        default: true,
        plays: true,
      },
      {
        index: 1,
        language: 'jpn',
        title: null,
        codec: 'ac3',
        channels: 6,
        layout: null,
        default: false,
        plays: false,
      },
    ],
    subtitles: [
      {
        id: 's0',
        language: 'eng',
        title: null,
        codec: 'subrip',
        kind: 'text',
        forced: false,
        default: false,
        external: false,
      },
      {
        id: 's1',
        language: 'eng',
        title: null,
        codec: 'hdmv_pgs_subtitle',
        kind: 'image',
        forced: false,
        default: false,
        external: false,
      },
    ],
  };
  const playable = (_i: PlayItem, _q?: string, pick?: TrackPick) => ({
    url: `/s?audio=${pick?.audio ?? 0}&burn=${pick?.burn ?? ''}`,
    duration: 100,
  });

  it("starts with the server's pick, and tells it what somebody picks", async () => {
    const said: unknown[] = [];
    const t = setup({
      tracks: { ...tracks, pick: { audio: 1, subtitle: 's1', by_hand: false } },
      playable,
    });
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.saveTrackPick = async (item, pick) => void said.push([item.id, pick]);
    // what this browser picked once, for some other film
    t.store.set('audioLang', 'en');
    t.engine.playItems([movie('1')]);
    await t.flush();
    await t.flush();
    expect(t.media.video!.src).toBe('/s?audio=1&burn=1');
    expect(t.engine.getState().subtitle).toBe('s1');
    t.engine.setAudioTrack(0);
    t.engine.setSubtitle(null);
    await t.flush();
    expect(said).toEqual([
      ['1', { audio: 0 }],
      ['1', { subtitle: null }],
    ]);
    expect(t.media.video!.src).toBe('/s?audio=0&burn=');
    expect([t.store.get('audioLang'), t.store.get('subLang')]).toEqual(['', '']);
  });

  it('starts on the saved language and draws text subtitles itself', async () => {
    const t = setup({ tracks, playable });
    t.store.set('audioLang', 'ja');
    t.store.set('subLang', 'en');
    t.engine.playItems([movie('1')]);
    await t.flush();
    await t.flush();
    const s = t.engine.getState();
    expect(s.audioTrack).toBe(1);
    expect(t.media.video!.src).toBe('/s?audio=1&burn=');
    expect(s.subtitle).toBe('s0');
    expect(s.cues).toEqual([{ start: 1, end: 2, text: 'hi' }]);
  });

  it("the languages and subtitles are the picked copy's, not the clicked one's", async () => {
    // file 10 is what the movie opens with: japanese first. auto plays file 77 of
    // the 4k library's item, which has english first and one more subtitle
    const [en, ja] = tracks.audio;
    const first: Tracks = {
      audio: [
        { ...ja, index: 0, default: true },
        { ...en, index: 1, default: false },
      ],
      subtitles: [],
      file_id: 10,
    };
    const asked: unknown[] = [];
    const read: unknown[] = [];
    const subs: unknown[] = [];
    const t = setup({
      tracksOf: (i) => (
        read.push([i.id, i.part]), i.part === '77' ? { ...tracks, file_id: 77 } : first
      ),
      playable: (_i, _q, pick) => (
        asked.push({ audio: pick?.audio, pin: pick?.pin }),
        {
          url: `/s?audio=${pick?.audio}`,
          duration: 100,
          file_id: 77,
          auto: { file_id: 77, item_id: 9, quality: 'original', converts: false, why: '' },
        }
      ),
    });
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.subtitle = async (i, id) => (subs.push([i.id, i.part, id]), 'WEBVTT');
    t.store.set('audioLang', 'en');
    t.store.set('subLang', 'en');
    t.engine.playItems([movie('1')]);
    await t.flush();
    await t.flush();
    expect(read).toEqual([
      ['1', undefined],
      ['9', '77'],
    ]);
    // english is the second sound of the one and the first of the other
    expect(asked).toEqual([
      { audio: 1, pin: undefined },
      { audio: 0, pin: { item: '9', part: '77' } },
    ]);
    const s = t.engine.getState();
    expect([s.audioTrack, s.subtitle, s.tracks?.subtitles.length]).toEqual([0, 's0', 2]);
    expect(subs).toEqual([['9', '77', 's0']]);
    expect(t.media.video!.src).toBe('/s?audio=0');
    expect(s.item?.id).toBe('1');
    // another sound of it: the same copy, nothing read again
    t.media.video!.tick(40);
    t.engine.setAudioTrack(1);
    await t.flush();
    expect(read.length).toBe(2);
    expect(asked.at(-1)).toEqual({ audio: 1, pin: undefined });
  });

  it('the copy that was read plays: asked and read once', async () => {
    let asked = 0;
    let read = 0;
    const t = setup({
      tracksOf: () => (read++, { ...tracks, file_id: 10 }),
      playable: () => (asked++, { url: '/s', duration: 100, file_id: 10 }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    await t.flush();
    expect([asked, read]).toEqual([1, 1]);
  });

  it('switching audio or a picture subtitle reloads at the same spot; text does not', async () => {
    const t = setup({ tracks, playable });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(40);
    t.engine.setAudioTrack(1);
    await t.flush();
    expect(t.media.video!.src).toBe('/s?audio=1&burn=');
    expect(t.store.get('audioLang')).toBe('jpn');
    t.engine.setSubtitle('s1');
    await t.flush();
    expect(t.media.video!.src).toBe('/s?audio=1&burn=1');
    t.engine.setSubtitle(null);
    await t.flush();
    expect(t.media.video!.src).toBe('/s?audio=1&burn=');
    expect(t.store.get('subLang')).toBe('off');
    const before = t.media.video!.src;
    t.engine.setSubtitle('s0');
    await t.flush();
    expect(t.media.video!.src).toBe(before);
    expect(t.engine.getState().cues.length).toBe(1);
  });
});

describe('louder than full, and audio sync', () => {
  it('goes to 150%: the element at full, the rest through the boost', async () => {
    const gains: number[] = [];
    const t = setup({});
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.boost = (_el, g) => gains.push(g);
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.engine.setVolume(1.4);
    expect(t.media.video!.volume).toBe(1);
    expect(gains.at(-1)).toBe(1.4);
    t.engine.setVolume(0.5);
    expect(t.media.video!.volume).toBe(0.5);
    expect(gains.at(-1)).toBe(1); // the boost stays wired, back to 1
    t.engine.setVolume(9);
    expect(t.engine.getState().volume).toBe(1.5);
  });

  it('audio sync asks for the moved sound at the same spot and is kept for the title', async () => {
    const asked: (number | undefined)[] = [];
    const t = setup({
      playable: (_i, _q, pick) => (asked.push(pick?.delay), { url: '/s', duration: 100 }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(30);
    t.engine.setAudioDelay(-150);
    await t.flush();
    expect(asked).toEqual([0, -150]);
    expect(t.engine.getState().audioDelay).toBe(-150);
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(asked.at(-1)).toBe(-150);
    t.engine.playItems([movie('2')]);
    await t.flush();
    expect(asked.at(-1)).toBe(0);
  });

  it('audio sync is kept per file: another copy of the same movie starts at 0', async () => {
    const asked: { part?: string; delay?: number }[] = [];
    const t = setup({
      playable: (i, _q, pick) => (
        asked.push({ part: i.part, delay: pick?.delay }),
        { url: '/s', duration: 100, file_id: i.part ? Number(i.part) : 10 }
      ),
    });
    // the default copy (file 10, picked by the server)
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.tick(30);
    t.engine.setAudioDelay(-200);
    await t.flush();
    expect(asked.at(-1)).toEqual({ part: undefined, delay: -200 });
    // the 4k copy (file 11) of the same movie: its own sync, none yet
    t.engine.playItems([{ ...movie('1'), part: '11' }]);
    await t.flush();
    expect(asked.at(-1)).toEqual({ part: '11', delay: 0 });
    t.engine.setAudioDelay(300);
    await t.flush();
    // back to the default copy: its -200 comes back, asked once more once the server names the file
    asked.length = 0;
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(asked.at(-1)).toEqual({ part: undefined, delay: -200 });
    expect(t.engine.getState().audioDelay).toBe(-200);
    // and the 4k copy picked by name keeps its 300 from the first ask
    asked.length = 0;
    t.engine.playItems([{ ...movie('1'), part: '11' }]);
    await t.flush();
    expect(asked).toEqual([{ part: '11', delay: 300 }]);
  });
});

describe('watched', () => {
  it('marks a movie watched once, into its credits', async () => {
    const marked: string[] = [];
    const t = setup({ playable: () => ({ url: '/s', duration: 100 }) });
    (t.engine as unknown as { deps: EngineDeps }).deps.watched = (i) => marked.push(i.id);
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.media.video!.duration = 100;
    t.media.video!.tick(50);
    expect(marked).toEqual([]);
    t.media.video!.tick(93);
    t.media.video!.tick(95);
    expect(marked).toEqual(['1']);
    expect(t.engine.getState().watchedKey).toBe('movie:1');
  });

  it('marks a youtube video watched at the same mark, mid-play', async () => {
    const marked: string[] = [];
    const t = setup({ playable: () => ({ url: '/s', duration: 100 }) });
    (t.engine as unknown as { deps: EngineDeps }).deps.watched = (i) => marked.push(i.id);
    t.engine.playItems([{ ...movie('yt1'), type: 'youtube' as const }]);
    await t.flush();
    t.media.video!.duration = 100;
    t.media.video!.tick(91);
    expect(marked).toEqual([]);
    t.media.video!.tick(93);
    expect(marked).toEqual(['yt1']);
    expect(t.engine.getState().watchedKey).toBe('youtube:yt1');
  });
});

describe('are you still watching', () => {
  it('asks after a run of episodes nobody touched, and goes on when told', async () => {
    const t = setup({});
    const eps = ['1', '2', '3', '4', '5', '6'].map((id) => ({
      ...movie(id),
      type: 'episode' as const,
    }));
    t.engine.playItems(eps);
    await t.flush();
    for (let i = 0; i < STILL_WATCHING_AFTER; i++) {
      t.media.video!.finish();
      await t.flush();
    }
    expect(t.engine.getState().queue.index).toBe(STILL_WATCHING_AFTER);
    t.media.video!.finish();
    await t.flush();
    expect(t.engine.getState().stillWatching).toBe(true);
    expect(t.engine.getState().queue.index).toBe(STILL_WATCHING_AFTER);
    t.engine.keepWatching();
    await t.flush();
    expect(t.engine.getState().stillWatching).toBe(false);
    expect(t.engine.getState().queue.index).toBe(STILL_WATCHING_AFTER + 1);
  });

  it('anyone moving resets the count', async () => {
    const t = setup({});
    const eps = ['1', '2', '3', '4', '5', '6'].map((id) => ({
      ...movie(id),
      type: 'episode' as const,
    }));
    t.engine.playItems(eps);
    await t.flush();
    for (let i = 0; i < 5; i++) {
      t.engine.activity();
      t.media.video!.finish();
      await t.flush();
    }
    expect(t.engine.getState().stillWatching).toBe(false);
    expect(t.engine.getState().queue.index).toBe(5);
  });
});

describe('subtitle sync and new subtitles', () => {
  const tracks: Tracks = {
    audio: [],
    subtitles: [
      {
        id: 's0',
        language: 'en',
        title: null,
        codec: 'subrip',
        kind: 'text',
        forced: false,
        default: false,
        external: false,
      },
    ],
  };

  it('keeps a subtitle shift for the title, without reloading the stream', async () => {
    let asked = 0;
    const t = setup({ tracks, playable: () => (asked++, { url: '/s', duration: 100 }) });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.engine.setSubtitleDelay(400);
    expect(t.engine.getState().subtitleDelay).toBe(400);
    expect(asked).toBe(1);
    t.engine.playItems([movie('2')]);
    await t.flush();
    expect(t.engine.getState().subtitleDelay).toBe(0);
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.engine.getState().subtitleDelay).toBe(400);
  });

  it('uses the delay saved on the server for that subtitle file, and saves nudges once', async () => {
    const saved: Array<[string, number]> = [];
    const t = setup({
      tracks: {
        audio: [],
        subtitles: [
          { ...tracks.subtitles[0], id: 's0', delay_ms: -1500 },
          { ...tracks.subtitles[0], id: 'x0', external: true, ai: true, delay_ms: 0 },
        ],
      },
    });
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.saveSubtitleDelay = async (_item, id, ms) => {
      saved.push([id, ms]);
    };
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.engine.setSubtitle('s0');
    expect(t.engine.getState().subtitleDelay).toBe(-1500);
    t.engine.setSubtitle('x0');
    expect(t.engine.getState().subtitleDelay).toBe(0);
    t.engine.setSubtitleDelay(100);
    t.engine.setSubtitleDelay(200);
    t.engine.setSubtitleDelay(99_000);
    expect(t.engine.getState().subtitleDelay).toBe(30_000);
    await new Promise((r) => setTimeout(r, 700));
    // a run of nudges is one save, clamped, for the subtitle on screen
    expect(saved).toEqual([['x0', 30_000]]);
    // back on the first one: its own saved delay, not the other file's
    t.engine.setSubtitle('s0');
    expect(t.engine.getState().subtitleDelay).toBe(-1500);
  });

  it('switches to a subtitle file just downloaded beside the video', async () => {
    const t = setup({ tracks });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.tracks = async () => ({
      audio: [],
      subtitles: [
        ...tracks.subtitles,
        {
          id: 'x0',
          language: 'fr',
          title: null,
          codec: 'srt',
          kind: 'text',
          forced: false,
          default: false,
          external: true,
        },
      ],
    });
    await t.engine.refreshTracks('fr');
    await t.flush();
    expect(t.engine.getState().subtitle).toBe('x0');
    expect(t.engine.getState().tracks?.subtitles).toHaveLength(2);
  });
});

describe('a reload keeps the length', () => {
  it('an audio sync change on a title with no listed length keeps the one it learned', async () => {
    const t = setup({ playable: () => ({ url: '/s' }) });
    t.engine.playItems([{ ...movie('1'), duration: null }]);
    await t.flush();
    t.media.video!.duration = 300;
    t.media.video!.emit('loadedmetadata');
    expect(t.engine.getState().duration).toBe(300);
    t.engine.setAudioDelay(100);
    await t.flush();
    expect(t.engine.getState().duration).toBe(300);
  });
});

describe("the profile's playback settings", () => {
  it('autoplay off stops at the end of an episode; asking can be turned off', async () => {
    const t = setup({});
    const eps = ['1', '2', '3', '4', '5', '6'].map((id) => ({
      ...movie(id),
      type: 'episode' as const,
    }));
    t.engine.configure({ autoplayNext: false });
    t.engine.playItems(eps);
    await t.flush();
    t.media.video!.finish();
    await t.flush();
    expect(t.engine.getState().status).toBe('ended');
    expect(t.engine.getState().queue.index).toBe(0);
    t.engine.configure({ autoplayNext: true, stillWatchingAfter: 0 });
    for (let i = 0; i < 5; i++) {
      t.media.video!.finish();
      await t.flush();
    }
    expect(t.engine.getState().stillWatching).toBe(false);
    expect(t.engine.getState().queue.index).toBe(5);
  });

  it("a youtube video plays on into its channel's next one, and autoplay off stops it", async () => {
    const yt = (id: string) => ({ ...movie(id), type: 'youtube' as const, parentId: 'UCa' });
    const t = setup({});
    t.engine.playItems([yt('a2')]);
    // what up next (core/player/youtube.up_next) queues after it
    t.engine.append([yt('a3')]);
    await t.flush();
    t.media.video!.finish();
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('a3');
    expect(t.engine.getState().status).not.toBe('ended');

    const off = setup({});
    off.engine.configure({ autoplayNext: false });
    off.engine.playItems([yt('a2')]);
    off.engine.append([yt('a3')]);
    await off.flush();
    off.media.video!.finish();
    await off.flush();
    // stops on it: the end screen offers a3 instead
    expect(off.engine.getState().status).toBe('ended');
    expect(off.engine.getState().item?.id).toBe('a2');
  });
});

/** a promise the test resolves by hand */
function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

describe('while the next item loads', () => {
  it('the old file stops, and its clock never lands on the new item', async () => {
    const gate = deferred<Playable>();
    const t = setup({
      slowPlayable: (item) => (item.id === 'e2' ? gate.promise : null),
    });
    t.engine.playItems([movie('m1')]);
    await t.flush();
    const el = t.media.video!;
    el.duration = 7000;
    el.tick(6000);
    t.engine.playItems([{ type: 'episode', id: 'e2', title: 'e2', duration: 1400 }]);
    await t.flush();
    // the movie kept where it got to, and stopped
    expect(t.saves).toContainEqual({ id: 'm1', position: 6000, finished: false });
    expect(el.paused).toBe(true);
    // a stray tick from the old src: not the episode's position, not watched
    el.tick(6001);
    t.every10s();
    expect(t.engine.getState().position).toBe(0);
    expect(t.engine.getState().watchedKey).toBeNull();
    expect(t.saves.some((x) => x.id === 'e2')).toBe(false);
    gate.resolve({ url: '/s/episode/e2', duration: 1400 });
    await t.flush();
    expect(el.src).toBe('/s/episode/e2');
  });

  it('the old file ending does not skip the next item', async () => {
    const gate = deferred<Playable>();
    const t = setup({ slowPlayable: (item) => (item.id === 'b' ? gate.promise : null) });
    t.engine.playItems([track('a'), track('b'), track('c')]);
    await t.flush();
    t.engine.next();
    await t.flush();
    t.media.audio!.finish(); // 'a' running out under the load
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('b');
    gate.resolve({ url: '/s/track/b', duration: 100 });
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('b');
    expect(t.media.audio!.src).toBe('/s/track/b');
  });

  it("a seek before the next item's source is known does nothing", async () => {
    const gate = deferred<Playable>();
    const t = setup({ slowPlayable: (item) => (item.id === 'b' ? gate.promise : null) });
    t.engine.playItems([movie('a'), movie('b')]);
    await t.flush();
    t.engine.next();
    await t.flush();
    t.engine.seek(500);
    expect(t.media.video!.src).toBe('/s/movie/a');
    gate.resolve({ url: '/s/movie/b', duration: 100 });
    await t.flush();
    expect(t.media.video!.src).toBe('/s/movie/b');
  });
});

describe('a converted stream cut short (#2575)', () => {
  const converted = () => ({
    url: '/t/1',
    duration: 6000,
    transcode: { video: 'copy' as const, audio: 'aac' as const, reasons: [] },
  });

  it('picks up at the same spot instead of calling it watched', async () => {
    const t = setup({ playable: converted });
    t.engine.playItems([movie('1'), movie('2')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(1500);
    el.finish();
    await settle();
    await t.flush();
    expect(el.src).toBe('/t/1?t=1500.30');
    expect(t.engine.getState().item?.id).toBe('1');
    expect(t.saves.some((x) => x.finished)).toBe(false);
  });

  it('a stream that ends at the same spot again really ends', async () => {
    const t = setup({ playable: converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(1500);
    el.finish();
    await settle();
    await t.flush();
    el.tick(0.5);
    el.finish();
    await t.flush();
    expect(t.engine.getState().status).toBe('ended');
  });

  it('the real end is still the end', async () => {
    const t = setup({ playable: converted });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(5990);
    el.finish();
    await t.flush();
    expect(t.engine.getState().status).toBe('ended');
  });
});

describe('two quick seeks on a converted stream', () => {
  it('the last one wins even when its answer comes first', async () => {
    const answers: Record<
      number,
      ReturnType<typeof deferred<{ start: number; seek: number }>>
    > = {};
    const t = setup({
      playable: () => ({
        url: '/t/1',
        duration: 5000,
        transcode: { video: 'copy', audio: 'aac', reasons: [] },
      }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    // swap the keyframe lookup for one the test answers by hand
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.transcodeStart = (_url, at) => (answers[at] = deferred()).promise;
    t.engine.seek(1000);
    await settle();
    t.engine.seek(3000);
    await settle();
    answers[3000].resolve({ start: 3000, seek: 3000 });
    await t.flush();
    answers[1000].resolve({ start: 1000, seek: 1000 });
    await t.flush();
    expect(t.media.video!.src).toBe('/t/1?t=3000.00');
    expect(t.engine.getState().position).toBe(3000);
  });
});

describe('a burst of seeks past a converted stream', () => {
  it('starts one stream, at the last one', async () => {
    const asked: number[] = [];
    const t = setup({
      playable: () => ({
        url: '/t/1',
        duration: 5000,
        transcode: { video: 'copy', audio: 'aac', reasons: [] },
      }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    const deps = (t.engine as unknown as { deps: EngineDeps }).deps;
    deps.transcodeStart = async (_url, at) => {
      asked.push(at);
      return { start: at, seek: at };
    };
    for (const at of [1010, 1020, 1030, 1040]) t.engine.seek(at);
    expect(t.engine.getState().position).toBe(1040); // the clock moves at once
    await settle();
    await t.flush();
    expect(asked).toEqual([1040]);
    expect(t.media.video!.src).toBe('/t/1?t=1040.00');
  });
});

describe('saving the start', () => {
  it('a restart to the very beginning is saved', async () => {
    const t = setup({});
    t.engine.playItems([movie('1')]);
    await t.flush();
    const el = t.media.video!;
    el.tick(50);
    t.engine.saveNow();
    el.tick(0);
    t.engine.saveNow();
    expect(t.saves.at(-1)).toEqual({ id: '1', position: 0, finished: false });
  });
});

describe('a song played here is a play', () => {
  it('goes into the listening history ten seconds in, once, and counts at half way', async () => {
    const heard: string[] = [];
    const counted: number[] = [];
    const t = setup({
      listened: async (item) => {
        heard.push(item.id);
        return 77;
      },
      counted: (id) => counted.push(id),
    });
    t.engine.playItems([track('a')]);
    await t.flush();
    const el = t.media.audio!;
    el.tick(9);
    expect(heard).toEqual([]);
    el.tick(10);
    el.tick(12);
    await t.flush();
    expect(heard).toEqual(['a']); // once, however many ticks
    el.tick(49);
    expect(counted).toEqual([]);
    el.tick(50); // half of the 100 second song
    el.tick(60);
    expect(counted).toEqual([77]);
  });

  it('the next song is its own play, and a film is not a listen', async () => {
    const heard: string[] = [];
    const t = setup({
      listened: async (item) => {
        heard.push(item.id);
        return 1;
      },
    });
    t.engine.playItems([track('a'), track('b')]);
    await t.flush();
    t.media.audio!.tick(11);
    await t.flush();
    t.engine.next();
    await t.flush();
    t.media.audio!.tick(11);
    await t.flush();
    expect(heard).toEqual(['a', 'b']);
    t.engine.playItems([movie('m')]);
    await t.flush();
    t.media.video!.tick(30);
    await t.flush();
    expect(heard).toEqual(['a', 'b']);
  });

  it('a play that was not recorded is never counted', async () => {
    const counted: number[] = [];
    const t = setup({ listened: async () => null, counted: (id) => counted.push(id) });
    t.engine.playItems([track('a')]);
    await t.flush();
    t.media.audio!.tick(11);
    await t.flush();
    t.media.audio!.tick(90);
    expect(counted).toEqual([]);
  });
});

describe('volume levelling', () => {
  const loud = {
    track_gain: -4,
    track_peak: 0.5,
    album_gain: -8,
    album_peak: 0.7,
    reference_lufs: -18,
  };
  const albumSong = (id: string, n: number): PlayItem => ({
    type: 'track',
    id,
    title: id,
    parentId: 'al',
    trackNumber: n,
  });
  const levelled = () => {
    const calls: { linear: number; instant: boolean }[] = [];
    const t = setup({
      playable: (item) => ({ url: `/s/${item.type}/${item.id}`, duration: 100, loudness: loud }),
      level: (_el, linear, instant) => {
        calls.push({ linear, instant });
        return true;
      },
    });
    return { t, calls };
  };

  it('an album in order plays at its album gain, set before a sound plays', async () => {
    const { t, calls } = levelled();
    t.engine.playItems([albumSong('1', 1), albumSong('2', 2)]);
    await t.flush();
    expect(t.engine.getState().level).toEqual({ db: -8, basis: 'album' });
    expect(calls.at(-1)?.instant).toBe(true);
    expect(calls.at(-1)?.linear).toBeCloseTo(Math.pow(10, -8 / 20), 6);
    // levelling rides on its own gain: the element keeps the person's volume
    expect(t.media.audio!.volume).toBe(1);
  });

  it('a lone song plays at its track gain; on shuffle too', async () => {
    const { t } = levelled();
    t.engine.playItems([track('9')]);
    await t.flush();
    expect(t.engine.getState().level).toEqual({ db: -4, basis: 'track' });
  });

  it('a settings change glides, never jumps', async () => {
    const { t, calls } = levelled();
    t.engine.playItems([track('9')]);
    await t.flush();
    t.engine.configureLevelling({ preamp: 2 });
    expect(t.engine.getState().level?.db).toBe(-2);
    expect(calls.at(-1)?.instant).toBe(false);
    t.engine.configureLevelling({ mode: 'off' });
    expect(t.engine.getState().level).toBeNull();
    expect(calls.at(-1)?.linear).toBe(1);
  });

  it('without web audio it turns the element down instead (never up)', async () => {
    const t = setup({
      playable: (item) => ({ url: `/s/${item.type}/${item.id}`, duration: 100, loudness: loud }),
      level: () => false,
    });
    t.engine.playItems([track('9')]);
    await t.flush();
    expect(t.media.audio!.volume).toBeCloseTo(Math.pow(10, -4 / 20), 6);
    t.engine.setVolume(0.5);
    expect(t.media.audio!.volume).toBeCloseTo(0.5 * Math.pow(10, -4 / 20), 6);
  });

  it('a video is levelled only when asked, and audiobooks never', async () => {
    const t = setup({
      playable: (item) => ({
        url: `/s/${item.type}/${item.id}`,
        duration: 100,
        loudness: { integrated_lufs: -29, true_peak_db: -10, audio_stream: 0 },
      }),
      level: () => true,
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.engine.getState().level).toBeNull();
    t.engine.configureLevelling({ video: true });
    expect(t.engine.getState().level).toEqual({ db: 6, basis: 'video' });
    t.engine.playItems([{ type: 'audiobook', id: 'b', title: 'b' }]);
    await t.flush();
    expect(t.engine.getState().level).toBeNull();
  });
});

/** past the engine's wait for a burst of seeks to settle (RESTART_SETTLE_MS) */
function settle() {
  return new Promise((resolve) => setTimeout(resolve, 400));
}

describe('resume or start over', () => {
  const ep = (id: string): PlayItem => ({ type: 'episode', id, title: id });

  it('a resume from the saved place shows the chip, with where it picked up', async () => {
    const t = setup({
      saved: { position: 2530, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    t.engine.playItems([movie('1')]);
    await t.flush();
    expect(t.media.video!.currentTime).toBe(2530);
    expect(t.engine.getState().resumed).toMatchObject({ at: 2530, key: 'movie:1' });
  });

  it('no chip for a resume under 30 seconds, an explicit start, or a start over', async () => {
    const small = setup({ saved: { position: 20, finished: false } });
    small.engine.playItems([movie('1')]);
    await small.flush();
    expect(small.media.video!.currentTime).toBe(20);
    expect(small.engine.getState().resumed).toBeNull();

    const party = setup({ saved: { position: 500, finished: false } });
    party.engine.playItems([movie('1')], 0, { startAt: 40 });
    await party.flush();
    expect(party.engine.getState().resumed).toBeNull();

    const over = setup({ saved: { position: 500, finished: false } });
    over.engine.playItems([movie('1')], 0, { from: 'start' });
    await over.flush();
    expect(over.media.video!.currentTime).toBe(0);
    expect(over.engine.getState().resumed).toBeNull();
  });

  it('start over goes back to 0 on the same item, keeping its audio sync, and drops the chip', async () => {
    const t = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    t.engine.playItems([ep('7')]);
    await t.flush();
    t.engine.setAudioDelay(250);
    await t.flush();
    const el = t.media.video!;
    el.tick(905);
    const src = el.src;
    t.engine.startOver();
    expect(el.currentTime).toBe(0);
    expect(el.src).toBe(src);
    const st = t.engine.getState();
    expect(st.item?.id).toBe('7');
    expect(st.audioDelay).toBe(250);
    expect(st.resumed).toBeNull();
  });

  it("a start over you leave after a few seconds keeps the old place; two minutes in, it's yours", async () => {
    const t = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    t.engine.playItems([ep('7')]);
    await t.flush();
    const el = t.media.video!;
    t.engine.startOver();
    const before = t.saves.length;
    el.tick(2);
    t.every10s();
    t.engine.saveNow();
    t.engine.stop();
    expect(t.saves.slice(before)).toEqual([]);

    const u = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    u.engine.playItems([ep('7')], 0, { from: 'start' });
    await u.flush();
    u.media.video!.tick(60);
    u.every10s();
    expect(u.saves).toEqual([]);
    u.media.video!.tick(125);
    u.every10s();
    expect(u.saves).toEqual([{ id: '7', position: 125, finished: false }]);
  });

  it('a short old place lets go once you pass it, and finishing is never held', async () => {
    const t = setup({
      saved: { position: 60, finished: false },
      playable: () => ({ url: '/s', duration: 100 }),
    });
    t.engine.playItems([movie('1')], 0, { from: 'start' });
    await t.flush();
    t.media.video!.tick(50);
    t.every10s();
    expect(t.saves).toEqual([]);
    t.media.video!.tick(61);
    t.every10s();
    expect(t.saves).toEqual([{ id: '1', position: 61, finished: false }]);

    const f = setup({
      saved: { position: 90, finished: false },
      playable: () => ({ url: '/s', duration: 100 }),
    });
    f.engine.playItems([movie('1')], 0, { from: 'start' });
    await f.flush();
    f.media.video!.finish();
    expect(f.saves).toContainEqual({ id: '1', position: 0, finished: true });
  });

  it('asks first when the profile wants it, and plays the answer', async () => {
    const t = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    t.engine.configure({ askResume: true });
    t.engine.playItems([ep('7')]);
    await t.flush();
    expect(t.engine.getState().resumeAsk).toEqual({ at: 900, key: 'episode:7' });
    expect(t.media.video?.src ?? '').toBe('');
    t.engine.answerResume('start');
    await t.flush();
    expect(t.engine.getState().resumeAsk).toBeNull();
    expect(t.media.video!.currentTime).toBe(0);
    // they just chose: no chip on top of it
    expect(t.engine.getState().resumed).toBeNull();
    t.media.video!.tick(30);
    t.every10s();
    expect(t.saves).toEqual([]);

    const r = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    r.engine.configure({ askResume: true });
    r.engine.playItems([ep('7')]);
    await r.flush();
    r.engine.answerResume('resume');
    await r.flush();
    expect(r.media.video!.currentTime).toBe(900);
    expect(r.engine.getState().resumed).toBeNull();
  });

  it("an explicit choice, a watch party's start, or nothing saved never asks", async () => {
    for (const opts of [{ from: 'saved' as const }, { from: 'start' as const }, { startAt: 12 }]) {
      const t = setup({ saved: { position: 900, finished: false } });
      t.engine.configure({ askResume: true });
      t.engine.playItems([movie('1')], 0, opts);
      await t.flush();
      expect(t.engine.getState().resumeAsk).toBeNull();
      expect(t.engine.getState().status).toBe('playing');
    }
    const fresh = setup({ saved: null });
    fresh.engine.configure({ askResume: true });
    fresh.engine.playItems([movie('1')]);
    await fresh.flush();
    expect(fresh.engine.getState().resumeAsk).toBeNull();
  });

  it('another item picked while it asks drops the question', async () => {
    const t = setup({
      saved: { position: 900, finished: false },
      playable: () => ({ url: '/s', duration: 6000 }),
    });
    t.engine.configure({ askResume: true });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.engine.playItems([movie('2')], 0, { from: 'saved' });
    await t.flush();
    expect(t.engine.getState().resumeAsk).toBeNull();
    expect(t.engine.getState().item?.id).toBe('2');
    expect(t.media.video!.currentTime).toBe(900);
  });

  describe('autoplay into one partway through', () => {
    afterEach(() => vi.useRealTimers());
    const long = { playable: () => ({ url: '/s', duration: 6000 }) };

    it('resumes from its saved place, with the chip', async () => {
      const t = setup({ saved: { position: 900, finished: false }, ...long });
      t.engine.playItems([ep('1'), ep('2')], 0, { startAt: 0 });
      await t.flush();
      t.media.video!.finish();
      await t.flush();
      expect(t.engine.getState().item?.id).toBe('2');
      expect(t.media.video!.currentTime).toBe(900);
      expect(t.engine.getState().resumed).toMatchObject({ at: 900, key: 'episode:2' });
    });

    it('asking: nobody answers in 10 seconds, it resumes on its own and the run goes on', async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      const t = setup({ saved: { position: 900, finished: false }, ...long });
      t.engine.configure({ askResume: true });
      t.engine.playItems([ep('1'), ep('2')], 0, { startAt: 0 });
      await vi.advanceTimersByTimeAsync(0);
      t.media.video!.finish();
      await vi.advanceTimersByTimeAsync(0);
      expect(t.engine.getState().resumeAsk).toMatchObject({ key: 'episode:2', auto: true });
      await vi.advanceTimersByTimeAsync(9_000);
      expect(t.engine.getState().resumeAsk).not.toBeNull();
      await vi.advanceTimersByTimeAsync(1_100);
      expect(t.engine.getState().resumeAsk).toBeNull();
      expect(t.media.video!.currentTime).toBe(900);
      expect(t.engine.getState().resumed).toMatchObject({ at: 900 });
    });

    it("a person's own play waits for the answer", async () => {
      vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] });
      const t = setup({ saved: { position: 900, finished: false }, ...long });
      t.engine.configure({ askResume: true });
      t.engine.playItems([ep('2')]);
      await vi.advanceTimersByTimeAsync(60_000);
      expect(t.engine.getState().resumeAsk).toMatchObject({ key: 'episode:2' });
      expect(t.engine.getState().resumeAsk?.auto).toBeUndefined();
    });
  });
});

describe('keeping the music going', () => {
  const like = (...ids: string[]) =>
    vi.fn(async (_r: readonly string[], _q: readonly string[]) => ids.map(track));
  const ids = (t: ReturnType<typeof setup>) => t.engine.getState().queue.items.map((x) => x.id);

  it('two songs from the end, more like the last few go on the end', async () => {
    const moreLike = like('8', '9', '2');
    const t = setup({ moreLike });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems(['1', '2', '3', '4'].map(track), 0);
    await t.flush();
    expect(moreLike).not.toHaveBeenCalled(); // three to go
    t.engine.jump(1);
    await t.flush();
    expect(moreLike).toHaveBeenCalledTimes(1);
    expect(moreLike).toHaveBeenCalledWith(['2', '1'], ['1', '2', '3', '4']);
    expect(ids(t)).toEqual(['1', '2', '3', '4', '8', '9']); // never one that's there
    const added = t.engine.getState().queue.items.slice(4);
    expect(added.every((x) => x.similar && !x.radio)).toBe(true);
    // a stall and back isn't another ask
    t.media.audio!.emit('waiting');
    t.media.audio!.emit('playing');
    await t.flush();
    expect(moreLike).toHaveBeenCalledTimes(1);
  });

  it('off, it ends where the queue does; a radio goes on anyway', async () => {
    const moreLike = like('8');
    const off = setup({ moreLike });
    off.engine.configure({ keepMusicGoing: false });
    off.engine.playItems([track('1')]);
    await off.flush();
    off.media.audio!.finish();
    await off.flush();
    expect(off.engine.getState().status).toBe('ended');
    expect(moreLike).not.toHaveBeenCalled();
    off.engine.playItems([{ ...track('1'), radio: true }]);
    await off.flush();
    expect(off.engine.getState().queue.items[1]).toMatchObject({ id: '8', radio: true });
    expect(off.engine.getState().queue.items[1].similar).toBeUndefined();
  });

  it('never on repeat, for a video, or before something that isn’t music', async () => {
    const moreLike = like('8');
    const t = setup({ moreLike });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems([movie('1')]);
    await t.flush();
    t.engine.playItems([track('1'), { type: 'audiobook', id: 'b', title: 'b' }]);
    await t.flush();
    t.engine.cycleRepeat();
    t.engine.playItems([track('1')]);
    await t.flush();
    expect(moreLike).not.toHaveBeenCalled();
  });

  it('an answer after the last song ended plays on from there', async () => {
    let answer: (x: PlayItem[]) => void = () => {};
    const t = setup({ moreLike: () => new Promise((r) => (answer = r)) });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems([track('1')]);
    await t.flush();
    t.media.audio!.finish();
    await t.flush();
    expect(t.engine.getState().status).toBe('ended');
    answer([track('8')]);
    await t.flush();
    await t.flush();
    expect(t.engine.getState().item?.id).toBe('8');
    expect(t.engine.getState().status).toBe('playing');
  });

  it('an answer for a queue that was replaced changes nothing', async () => {
    let answer: (x: PlayItem[]) => void = () => {};
    const t = setup({ moreLike: () => new Promise((r) => (answer = r)) });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems([track('1')]);
    await t.flush();
    const old = answer;
    t.engine.playItems([movie('5')]);
    await t.flush();
    old([track('8')]);
    await t.flush();
    expect(ids(t)).toEqual(['5']);
  });

  it('from a playlist that doesn’t count plays, these don’t either', async () => {
    const t = setup({ moreLike: like('8') });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems([{ ...track('1'), playlistId: 7 }]);
    await t.flush();
    expect(t.engine.getState().queue.items[1]).toMatchObject({ id: '8', playlistId: 7 });
  });

  it('no answer leaves the queue as it is', async () => {
    const t = setup({ moreLike: () => Promise.reject(new Error('offline')) });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems([track('1')]);
    await t.flush();
    expect(ids(t)).toEqual(['1']);
  });
});
describe('a shuffle over more than the queue holds', () => {
  const source = (after: string | null) => ({ view: { letter: 'b' }, seed: 's', after });
  const songs = (from: number, to: number) =>
    Array.from({ length: to - from + 1 }, (_, i) => track(String(from + i)));
  const ids = (t: ReturnType<typeof setup>) =>
    t.engine.getState().queue.items.map((x) => Number(x.id));

  async function playing(more: EngineDeps['moreShuffled'], first = 4) {
    const t = setup({ moreShuffled: more, moreLike: async () => [track('999')] });
    t.engine.configure({ keepMusicGoing: true });
    t.engine.playItems(songs(1, first), 0, { source: source('4.9') });
    t.engine.toggleShuffle();
    await t.flush();
    return t;
  }

  it('goes on from where it was, repeat or not, before it runs out', async () => {
    const asked: unknown[] = [];
    const t = await playing(async (from) => {
      asked.push(from);
      return { items: songs(5, 8), source: source(null) };
    });
    t.engine.setRepeat('all');
    expect(asked).toEqual([]);
    t.engine.jump(1);
    await t.flush();
    expect(asked).toEqual([source('4.9')]);
    expect(ids(t).slice(4)).toEqual([5, 6, 7, 8]);
    expect(t.engine.getState().queue.source).toEqual(source(null));
    // none of them is a "similar song", and turning shuffle off keeps them all
    expect(t.engine.getState().queue.items.some((x) => x.similar)).toBe(false);
    t.engine.toggleShuffle();
    expect(ids(t)).toEqual([1, 2, 3, 4, 5, 6, 7, 8]);
  });

  it('forgets what played long ago, and keeps the last fifty', async () => {
    const t = await playing(async () => ({ items: songs(101, 150), source: source('4.99') }), 100);
    const now = t.engine.getState().queue.items[98].id;
    t.engine.jump(98);
    await t.flush();
    const q = t.engine.getState().queue;
    expect(q.items).toHaveLength(50 + 2 + 50);
    expect(q.items[q.index].id).toBe(now);
    expect(q.index).toBe(50);
    expect(q.unshuffled).toHaveLength(102);
  });

  it('a new round doesn’t start with what just played', async () => {
    const t = await playing(async () => ({
      items: [4, 9, 3, 8].map((n) => track(String(n))),
      source: source('4.99'),
    }));
    t.engine.jump(2);
    await t.flush();
    expect(ids(t).slice(4)).toEqual([9, 8, 4, 3]);
  });

  it('nothing matches any more: the queue ends like any other', async () => {
    const t = await playing(async () => ({ items: [], source: source(null) }));
    t.engine.jump(3);
    await t.flush();
    expect(
      ids(t)
        .slice(0, 4)
        .sort((a, b) => a - b),
    ).toEqual([1, 2, 3, 4]);
    expect(t.engine.getState().queue.source).toBeNull();
  });

  it('another queue, or a radio from here, ends it', async () => {
    let answer: (x: { items: PlayItem[]; source: ReturnType<typeof source> }) => void = () => {};
    const t = await playing(() => new Promise((r) => (answer = r)));
    t.engine.jump(2);
    await t.flush();
    t.engine.replaceUpcoming([track('50'), track('51'), track('52')]);
    expect(t.engine.getState().queue.source).toBeNull();
    answer({ items: songs(5, 8), source: source('4.99') });
    await t.flush();
    expect(ids(t).slice(-3)).toEqual([50, 51, 52]);
    t.engine.playItems(songs(60, 65));
    expect(t.engine.getState().queue.source).toBeNull();
  });

  it('asks again when the server was away', async () => {
    let up = false;
    const t = await playing(async () => {
      if (!up) throw new Error('offline');
      return { items: songs(5, 8), source: source('4.99') };
    });
    t.engine.jump(2);
    await t.flush();
    expect(ids(t)).toHaveLength(4);
    up = true;
    t.engine.jump(3);
    await t.flush();
    expect(ids(t)).toHaveLength(8);
  });
});

describe("songs that aren't in the library", () => {
  const gone = (id: string): PlayItem => ({ ...track(id), missing: true });
  const world = (dead: string[]) => {
    const passed: [string, boolean][] = [];
    const prepared: string[] = [];
    const t = setup({
      playable: (item) => {
        if (dead.includes(item.id)) throw new Error(`${item.id} isn't in your library`);
        return { url: `/s/${item.id}`, duration: 100 };
      },
      passedOver: (item, sound) => passed.push([item.id, sound]),
      prepare: (item) => prepared.push(item.id),
    });
    return { ...t, passed, prepared };
  };
  const now = (t: ReturnType<typeof world>) => [
    t.engine.getState().item?.id,
    t.engine.getState().status,
  ];

  it('one nobody has is passed over', async () => {
    const t = world(['a', 'b']);
    t.engine.playItems([gone('a'), gone('b'), track('c')]);
    await t.flush();
    await t.flush();
    expect(now(t)).toEqual(['c', 'playing']);
    expect(t.passed).toEqual([
      ['a', false],
      ['b', false],
    ]);
  });

  it('one whose sound does not play is passed over too', async () => {
    const t = world([]);
    t.engine.playItems([gone('a'), track('b')]);
    await t.flush();
    t.media.audio!.emit('error');
    await t.flush();
    expect(now(t)).toEqual(['b', 'playing']);
    expect(t.passed).toEqual([['a', true]]);
  });

  it('a queue where nothing can be had says so and stops, on repeat too', async () => {
    const t = world(['a', 'b']);
    t.engine.setRepeat('all');
    t.engine.playItems([gone('a'), gone('b')]);
    for (let i = 0; i < 10; i++) await t.flush();
    expect(t.passed.map(([id]) => id)).toEqual(['a', 'b']);
    expect(t.engine.getState()).toMatchObject({
      status: 'error',
      error: "b isn't in your library",
    });
  });

  it('an advert that is gone does not stop a channel, and nobody is told', async () => {
    const t = world(['ad']);
    const video = (type: 'commercial' | 'episode', id: string): PlayItem => ({
      type,
      id,
      title: id,
    });
    t.engine.playItems([video('commercial', 'ad'), video('episode', 'e2')], 0, { live: true });
    await t.flush();
    await t.flush();
    expect(now(t)).toEqual(['e2', 'playing']);
    expect(t.passed).toEqual([]);
    // away from a channel it says what's wrong
    t.engine.playItems([video('commercial', 'ad'), video('episode', 'e2')]);
    await t.flush();
    await t.flush();
    expect(now(t)).toEqual(['ad', 'error']);
  });

  it('a song of yours that fails still says so instead of being passed over', async () => {
    const t = world(['a']);
    t.engine.playItems([track('a'), track('b')]);
    await t.flush();
    expect(now(t)).toEqual(['a', 'error']);
    expect(t.passed).toEqual([]);
  });

  it('the next one is got ready while this one plays, and again when it changes', async () => {
    const t = world([]);
    t.engine.playItems([track('a'), gone('b'), gone('c')]);
    await t.flush();
    t.media.audio!.tick(5);
    t.media.audio!.tick(6);
    expect(t.prepared).toEqual(['b']);
    t.engine.move(2, 1);
    t.media.audio!.tick(7);
    expect(t.prepared).toEqual(['b', 'c']);
  });

  it('a clip is no play of the song', async () => {
    const heard: string[] = [];
    for (const clip of [true, false]) {
      const t = setup({
        playable: () => ({ url: '/clip', duration: 30, clip }),
        listened: async (item) => (heard.push(`${item.id} ${clip}`), 1),
      });
      t.engine.playItems([gone('a')]);
      await t.flush();
      expect(t.engine.getState().source?.clip).toBe(clip);
      t.media.audio!.tick(12);
    }
    expect(heard).toEqual(['a false']);
  });
});

describe('iOS media controls', () => {
  it('refreshes track actions and clears seek buttons when audio plays', async () => {
    const setActionHandler = vi.fn();
    const mediaSession = { setActionHandler } as unknown as MediaSession;
    const iosPlays = vi.fn();
    const t = setup({ mediaSession, iosPlays });
    t.engine.playItems([track('1'), track('2')]);
    await t.flush();
    setActionHandler.mockClear();
    t.media.audio!.emit('playing');
    expect(iosPlays).toHaveBeenCalled();
    expect(setActionHandler).toHaveBeenCalledWith('nexttrack', expect.any(Function));
    expect(setActionHandler).toHaveBeenCalledWith('previoustrack', expect.any(Function));
    expect(setActionHandler).toHaveBeenCalledWith('seekforward', null);
    expect(setActionHandler).toHaveBeenCalledWith('seekbackward', null);
  });

  it('keeps seek controls for video on iOS', async () => {
    const setActionHandler = vi.fn();
    const mediaSession = { setActionHandler } as unknown as MediaSession;
    const t = setup({ mediaSession, iosPlays: vi.fn() });
    t.engine.playItems([movie('1')]);
    await t.flush();
    setActionHandler.mockClear();
    t.media.video!.emit('playing');
    expect(setActionHandler).toHaveBeenCalledWith('seekforward', expect.any(Function));
    expect(setActionHandler).toHaveBeenCalledWith('seekbackward', expect.any(Function));
  });

  it("a podcast keeps its skip buttons on an iphone's lock screen", async () => {
    const setActionHandler = vi.fn();
    const mediaSession = { setActionHandler } as unknown as MediaSession;
    const t = setup({ mediaSession, iosPlays: vi.fn() });
    t.engine.playItems([{ type: 'podcast_episode', id: 'p1', title: 'An episode' }]);
    await t.flush();
    setActionHandler.mockClear();
    t.media.audio!.emit('playing');
    expect(setActionHandler).toHaveBeenCalledWith('seekforward', expect.any(Function));
    expect(setActionHandler).toHaveBeenCalledWith('seekbackward', expect.any(Function));
  });

  it('leaves seek controls enabled on other platforms', async () => {
    const setActionHandler = vi.fn();
    const mediaSession = { setActionHandler } as unknown as MediaSession;
    const t = setup({ mediaSession });
    t.engine.playItems([track('1')]);
    await t.flush();
    expect(setActionHandler).toHaveBeenCalledWith('seekforward', expect.any(Function));
    expect(setActionHandler).toHaveBeenCalledWith('seekbackward', expect.any(Function));
  });
});
