/** dj mode in the player: slipping into the sound between two songs, and out of it */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { ScheduledHandoff, TransitionPlan } from './automix';
import type { Blend, BlendInfo } from './blend';
import type { EngineDeps } from './engine';
import type { MediaKind, PlayItem } from './types';

import { setAutoMixMode } from './automix';
import { canSlipIn, placeInNext, planWith, turnsAt } from './blend';
import { fetchBlend } from './blend-browser';
import { PlayerEngine } from './engine';

const h = vi.hoisted(() => ({
  laid: [] as Record<string, unknown>[],
  at: 0,
  faded: [] as unknown[][],
  loud: true,
  get: vi.fn(),
}));
vi.mock('@/app/api-client', () => ({ apiClient: { get: h.get } }));
vi.mock('./crossfade', async (real) => ({
  ...(await real<typeof import('./crossfade')>()),
  getCachedTrackBlob: () => new Blob(['song']),
  getCachedTrackLoudness: (id: string) =>
    h.loud ? { track_gain: id === '1' ? -6 : -3, track_peak: 1, reference_lufs: -18 } : null,
  prefetchUpcomingTracks: () => {},
  startEqualPowerCrossfade: (...how: unknown[]) => {
    h.faded.push(how);
    return () => {};
  },
}));
vi.mock('./automix', async (real) => ({
  ...(await real<typeof import('./automix')>()),
  scheduleWebAudioBridge: (_ctx: unknown, _song: unknown, how: object) => {
    const sound = {
      ...how,
      startTime: 7,
      cancel: vi.fn(),
      setGain: vi.fn(),
      fadeOut: vi.fn(),
      at: () => h.at,
    };
    h.laid.push(sound);
    return sound;
  },
}));

// 120 bpm into 118: 16 beats together from 172 to 180, its own tempo from 188 on
const INFO: BlendInfo = {
  kind: 'beat',
  out_s: 170,
  in_s: 24,
  lead_s: 2,
  over_s: 8,
  own_s: 18,
  seconds: 26,
  beats: 16,
  tempo: 120 / 118,
};

describe('where things are in a blend', () => {
  it('is a song at its own tempo in the end, and at the first one’s before', () => {
    // alone it's as in its file, up to where the element goes on
    expect(placeInNext(INFO, 26)).toBeCloseTo(24, 6);
    expect(placeInNext(INFO, 18)).toBeCloseTo(16, 6);
    // together it goes at the first one's tempo, and it never stops or jumps
    const speed = (at: number) => placeInNext(INFO, at + 0.5) - placeInNext(INFO, at - 0.5);
    expect(speed(6)).toBeCloseTo(120 / 118, 6);
    expect(speed(14)).toBeGreaterThan(1);
    expect(speed(14)).toBeLessThan(120 / 118);
    for (const seam of [10, 18])
      expect(placeInNext(INFO, seam + 1e-6) - placeInNext(INFO, seam - 1e-6)).toBeLessThan(1e-4);
    // a plain fade has nothing to ease
    const fade = { ...INFO, own_s: 10, tempo: 1 };
    expect(placeInNext(fade, 6)).toBeCloseTo(4, 6);
  });

  it('slips in only while the first song is alone, with time to spare', () => {
    expect([169, 170, 170.4, 171.7, 171.9, 175].map((at) => canSlipIn(INFO, at))).toEqual([
      false,
      false,
      true,
      true,
      false,
      false,
    ]);
    expect(turnsAt(INFO)).toBe(176);
  });

  it('shows on the seek bar as it will go', () => {
    const plan = { mode: 'dj', kind: 'dj_mix', fromBpm: 120, camelotScore: 1 } as TransitionPlan;
    expect(planWith(plan, INFO)).toMatchObject({
      kind: 'dj_mix',
      mixOutSec: 172,
      fadeSec: 8,
      phraseBeats: 16,
      tempoMatched: true,
      fromBpm: 120,
    });
    expect(planWith(plan, { ...INFO, kind: 'fade', beats: 0 })).toMatchObject({
      kind: 'smart_fade',
      tempoMatched: false,
    });
  });
});

describe('fetching one', () => {
  const ctx = { decodeAudioData: async () => 'decoded' } as unknown as BaseAudioContext;
  const ask = { from: '1', to: '2', fromDb: -3.21, toDb: 0, wanted: () => true };
  const says = (...answers: object[]) => {
    h.get.mockReset();
    for (const a of answers) h.get.mockReturnValueOnce({ json: async () => a });
  };
  beforeEach(() => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('flac')),
    );
  });
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it('asks again while it’s being made', async () => {
    says({ ready: false }, { ready: true, url: '/api/player/stream/blend/k', ...INFO });
    const got = fetchBlend(ctx, ask);
    await vi.advanceTimersByTimeAsync(2_100);
    expect(await got).toMatchObject({ info: INFO, sound: 'decoded' });
    expect(h.get.mock.calls[0]).toMatchObject([
      'player/music/blend/1/2',
      { searchParams: { mode: 'dj', longest: 12, from_db: '-3.2', to_db: '0.0' } },
    ]);
    expect(vi.mocked(fetch).mock.calls[0][0]).toContain('/api/player/stream/blend/k');
  });

  it('gives up on songs nobody wants it for, or with nothing between them', async () => {
    says({ ready: true, kind: 'none', why: 'album' });
    expect(await fetchBlend(ctx, ask)).toBeNull();
    let wanted = true;
    says({ ready: false }, { ready: true, url: '/x', ...INFO });
    const got = fetchBlend(ctx, { ...ask, wanted: () => wanted });
    wanted = false;
    await vi.advanceTimersByTimeAsync(2_100);
    expect(await got).toBeNull();
    expect(h.get).toHaveBeenCalledTimes(1);
    expect(fetch).not.toHaveBeenCalled();
  });
});

describe('the player and a blend', () => {
  const track = (id: string): PlayItem => ({ type: 'track', id, title: id });
  const flush = (ms = 0) => new Promise((r) => setTimeout(r, ms));
  const param = () => {
    const said: [string, number, number][] = [];
    const say = (what: string) => (v: number, t: number) => void said.push([what, v, t]);
    return {
      said,
      cancelScheduledValues: () => {},
      setValueAtTime: say('set'),
      linearRampToValueAtTime: say('ramp'),
    };
  };
  const analysis = { duration_s: 185, bpm: 120, mix_out_s: 180, camelot: '8A' };

  beforeEach(() => {
    h.laid.length = 0;
    h.faded.length = 0;
    h.at = 0.5;
    h.loud = true;
    setAutoMixMode('dj');
  });
  afterEach(() => localStorage.clear());

  // the piece itself, and an element whose sound is a little further on than its clock
  const RATE = 4000;
  const LATE = 0.03;
  const samples = Float32Array.from({ length: RATE * 26 }, () => Math.random() - 0.5);
  const sound = {
    sampleRate: RATE,
    numberOfChannels: 1,
    length: samples.length,
    duration: 26,
    getChannelData: () => samples,
  };

  async function playing(found = true, items = ['1', '2', '3']) {
    const own = param();
    let el!: FakeMedia;
    const ear = { quiet: false };
    const heard = () => {
      // the first song up to the turn, then the second on its own clock
      const at = el.currentTime > 100 ? el.currentTime - INFO.out_s : el.currentTime + 2;
      const end = Math.round((at + LATE) * RATE);
      return ear.quiet || end < 400 ? new Float32Array(400) : samples.slice(end - 400, end);
    };
    const blend = vi.fn(async () => (found ? ({ info: INFO, sound } as unknown as Blend) : null));
    const engine = new PlayerEngine({
      createMedia: (kind: MediaKind) => {
        el = new FakeMedia(kind);
        (el as unknown as { removeEventListener: () => void }).removeEventListener = () => {};
        return el as unknown as HTMLMediaElement;
      },
      playable: async (item: PlayItem) => ({ url: `/s/${item.id}`, duration: 185 }),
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
      audioContext: () => ({ currentTime: 6.9, state: 'running' }) as AudioContext,
      besides: () => ({
        into: 'the equalizer' as unknown as AudioNode,
        own: own as unknown as AudioParam,
        hear: heard,
      }),
      trackAnalysisBatch: async (ids: string[]) =>
        Object.fromEntries(ids.map((id) => [id, analysis])),
      blend,
    } as unknown as EngineDeps);
    engine.playItems(items.map(track));
    await flush();
    el.duration = 185;
    const at = async (position: number) => {
      el.tick(position);
      await flush();
    };
    return { engine, el, own, blend, at, ear };
  }

  it('asks in good time, with the level of both', async () => {
    const { blend, at, engine } = await playing();
    await at(60);
    expect(blend).not.toHaveBeenCalled();
    await at(100);
    await at(101);
    expect(blend).toHaveBeenCalledTimes(1);
    expect(blend.mock.lastCall).toMatchObject([{ from: '1', to: '2', fromDb: -6, toDb: -3 }]);
    expect(engine.getState().transitionPlan).toMatchObject({ mixOutSec: 172, fadeSec: 8 });
  });

  it('waits for the next song’s loudness, but not for ever', async () => {
    h.loud = false;
    const { blend, at } = await playing();
    await at(100);
    expect(blend).not.toHaveBeenCalled();
    await at(145);
    expect(blend).toHaveBeenCalledTimes(1);
  });

  it('slips in under the first song and moves on halfway', async () => {
    const { engine, el, own, at } = await playing();
    await at(100);
    await at(170.1);
    expect(h.laid).toHaveLength(0);
    await at(170.5);
    expect(h.laid).toHaveLength(1);
    const [laid] = h.laid;
    expect(laid).toMatchObject({ into: 'the equalizer', slipSec: 0.03, targetGain: 1 });
    // from what is heard, not from what the clock says
    expect(laid.offsetSec).toBeCloseTo(0.5 + LATE + 0.05, 3);
    expect(laid.startAt).toBeCloseTo(6.9 + 0.05, 6);
    // the song goes down in the same line, at the same moment
    expect(own.said).toEqual([
      ['set', 1, 7],
      ['ramp', 0, 7.03],
    ]);
    await at(175.8);
    expect(engine.getState().item?.id).toBe('1');
    h.at = 6.1;
    await at(176.1);
    await flush(5);
    expect(engine.getState().item?.id).toBe('2');
    expect(h.laid).toHaveLength(1);
    expect(h.faded).toHaveLength(0);
    expect(own.said.at(-1)?.slice(0, 2)).toEqual(['set', 0]);
    expect(el.currentTime).toBeCloseTo(placeInNext(INFO, 6.1), 2);
    // its element isn't up to it yet: nothing else starts meanwhile
    await at(5);
    expect(h.laid).toHaveLength(1);
  });

  it('a short song isn’t left before its own element is heard', async () => {
    const { engine, at } = await playing();
    await at(100);
    await at(170.5);
    h.at = 6.1;
    await at(176.1);
    await flush(5);
    expect(engine.getState().item?.id).toBe('2');
    // the way into the third is ready, and it's time for it
    await at(100);
    await at(170.5);
    expect(h.laid).toHaveLength(1);
    expect((h.laid[0] as unknown as ScheduledHandoff).cancel).not.toHaveBeenCalled();
  });

  it('takes another look in a quiet moment, and goes by the clock in the end', async () => {
    const { at, ear } = await playing();
    await at(100);
    ear.quiet = true;
    await at(170.5);
    await at(171);
    expect(h.laid).toHaveLength(0);
    ear.quiet = false;
    await at(171.2);
    expect(h.laid[0].offsetSec).toBeCloseTo(1.2 + LATE + 0.05, 3);
    h.laid.length = 0;
    const quiet = await playing();
    quiet.ear.quiet = true;
    await quiet.at(100);
    await quiet.at(171.6);
    expect(h.laid[0].offsetSec).toBeCloseTo(1.6 + 0.05, 6);
  });

  it('gives the sound to the next song’s element once it’s alone, not before', async () => {
    const { el, own, at } = await playing();
    await at(100);
    await at(170.5);
    h.at = 17.9;
    await at(176.1);
    await flush(20);
    const before = own.said.length;
    expect(vi.mocked(h.laid[0] as unknown as ScheduledHandoff).fadeOut).not.toHaveBeenCalled();
    h.at = 18.2;
    await flush(200);
    el.emit('seeked');
    await vi.waitFor(() => expect(own.said.at(-1)?.slice(0, 2)).toEqual(['ramp', 1]), 3000);
    expect(own.said.length).toBeGreaterThan(before);
    // on the song's own clock: the piece ends at 26, which is second 24 of it
    expect(el.currentTime).toBeCloseTo(18.2 - 2, 0);
  });

  it.each([
    ['a pause', (e: PlayerEngine) => e.pause()],
    ['a seek', (e: PlayerEngine) => e.seek(20)],
    ['another song', (e: PlayerEngine) => e.jump(2)],
    ['stop', (e: PlayerEngine) => e.stop()],
  ])('%s ends it, and the song is heard again', async (_what, act) => {
    const { engine, own, at } = await playing();
    await at(100);
    await at(170.5);
    act(engine);
    expect((h.laid[0] as unknown as ScheduledHandoff).cancel).toHaveBeenCalled();
    expect(own.said.at(-1)?.slice(0, 2)).toEqual(['set', 1]);
  });

  it.each([
    ['the next song is another one now', (e: PlayerEngine) => void e.remove(1)],
    ['it’s to stop after this song', (e: PlayerEngine) => e.setSleep('end')],
    ['dj mode is off', () => setAutoMixMode('off')],
  ])('%s: the song goes on by itself', async (_what, act) => {
    const { engine, own, at } = await playing();
    await at(100);
    await at(170.5);
    act(engine);
    await at(171);
    expect((h.laid[0] as unknown as ScheduledHandoff).cancel).toHaveBeenCalled();
    expect(own.said.at(-1)?.slice(0, 2)).toEqual(['set', 1]);
    expect(engine.getState().item?.id).toBe('1');
  });

  it('a pause in the middle of it leaves a fade', async () => {
    const { engine, at } = await playing();
    await at(100);
    await at(170.5);
    await at(174);
    engine.pause();
    engine.resume();
    await flush();
    await at(174.5);
    expect(h.faded).toHaveLength(1);
    expect(engine.getState().item?.id).toBe('2');
  });

  it('with nothing from the server the songs fade as before', async () => {
    const { engine, at } = await playing(false);
    await at(100);
    await at(178.5);
    expect(h.laid).toHaveLength(0);
    expect(h.faded).toHaveLength(1);
    expect(engine.getState().item?.id).toBe('2');
  });

  it('the same song twice in a row needs none', async () => {
    const { blend, at } = await playing(true, ['1', '1']);
    await at(100);
    expect(blend).not.toHaveBeenCalled();
  });
});
