/** gapless: the next song's opening from memory, and its element taking over */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { ScheduledHandoff } from './automix';
import type { EngineDeps } from './engine';
import type { MediaKind, PlayItem } from './types';

import { Bridge, type Beside } from './bridge';
import { setCrossfadeSeconds } from './crossfade';
import { PlayerEngine } from './engine';

const h = vi.hoisted(() => ({ laid: [] as Record<string, unknown>[] }));
vi.mock('./crossfade', async (real) => ({
  ...(await real<typeof import('./crossfade')>()),
  getCachedTrackBlob: () => new Blob(['song']),
  getCachedTrackLoudness: () => ({ track_gain: -6, track_peak: 1, reference_lufs: -18 }),
  prefetchUpcomingTracks: () => {},
}));
vi.mock('./automix', async (real) => ({
  ...(await real<typeof import('./automix')>()),
  decodeOpening: async () => ({ duration: 30 }),
  scheduleWebAudioBridge: (_ctx: unknown, _song: unknown, how: object) => {
    const sound = { ...how, cancel: vi.fn(), setGain: vi.fn(), fadeOut: vi.fn(), at: () => 0.2 };
    h.laid.push(sound);
    return sound;
  },
}));

const RATE = 8000;
const samples = Float32Array.from({ length: RATE * 6 }, () => Math.random() - 0.5);
const song = {
  sampleRate: RATE,
  numberOfChannels: 1,
  length: samples.length,
  duration: 6,
  getChannelData: () => samples,
} as unknown as AudioBuffer;

const param = () => {
  const said: [string, number][] = [];
  const say = (what: string) => (v: number) => void said.push([what, v]);
  return {
    said,
    cancelScheduledValues: () => {},
    setValueAtTime: say('set'),
    linearRampToValueAtTime: say('ramp'),
  };
};

describe('an element taking over from the bridge', () => {
  // on a clock of its own: a busy machine's late timers put it 20 ms off
  beforeEach(() => vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout', 'performance'] }));
  afterEach(() => vi.useRealTimers());
  const played = async (taking: Promise<boolean>) => {
    await vi.advanceTimersByTimeAsync(5000);
    return taking;
  };

  /** an element that takes ``slow`` to land and whose clock says ``wrong`` less
   *  than what comes out of it */
  function stage(slow: number, wrong: number, quiet = false) {
    const now = () => performance.now() / 1000;
    const began = now();
    let from = 0;
    let landedAt = now();
    const el = new FakeMedia('audio');
    const real = () => from + (now() - landedAt);
    Object.defineProperty(el, 'currentTime', {
      get: () => real() - wrong,
      set: (to: number) => {
        setTimeout(() => {
          from = to + wrong;
          landedAt = now();
          el.emit('seeked');
        }, slow * 1000);
      },
    });
    (el as unknown as { removeEventListener: () => void }).removeEventListener = () => {};
    const own = param();
    const sound = { at: () => now() - began, cancel: vi.fn(), setGain: vi.fn(), fadeOut: vi.fn() };
    const beside: Beside = {
      into: {} as AudioNode,
      own: own as unknown as AudioParam,
      hear: () => {
        const end = Math.round(real() * RATE);
        return quiet ? new Float32Array(400) : samples.slice(end - 400, end);
      },
    };
    const ctx = { currentTime: 0 } as AudioContext;
    const b = new Bridge('2', ctx, sound as unknown as ScheduledHandoff, song, beside, 0.5);
    b.lead();
    return { b, el: el as unknown as HTMLMediaElement, own, sound, off: () => real() - sound.at() };
  }

  it('goes by what the element sends out, not by its clock', async () => {
    const t = stage(0.12, 0.07);
    expect(t.own.said).toEqual([['set', 0]]);
    expect(await played(t.b.handTo(t.el))).toBe(true);
    expect(Math.abs(t.off())).toBeLessThan(0.006);
    // the element comes in as the bridge goes out
    expect(t.own.said.slice(1)).toEqual([
      ['set', 0],
      ['ramp', 1],
    ]);
    expect(t.sound.fadeOut).toHaveBeenCalledTimes(1);
    expect(t.sound.cancel).toHaveBeenCalledTimes(1);
  });

  it('goes by the clock when the opening is too quiet to tell', async () => {
    const t = stage(0.1, 0, true);
    expect(await played(t.b.handTo(t.el))).toBe(true);
    expect(Math.abs(t.off())).toBeLessThan(0.006);
  });

  it('dropped on the way, the element is heard again at once', async () => {
    const t = stage(0.05, 0);
    const taking = t.b.handTo(t.el);
    t.b.drop();
    expect(await played(taking)).toBe(false);
    expect(t.own.said.at(-1)).toEqual(['set', 1]);
    expect(t.sound.fadeOut).not.toHaveBeenCalled();
  });
});

describe('the player and the bridge', () => {
  beforeEach(() => {
    h.laid.length = 0;
    setCrossfadeSeconds(0);
  });
  afterEach(() => localStorage.clear());

  const track = (id: string): PlayItem => ({ type: 'track', id, title: id });
  const flush = (ms = 0) => new Promise((r) => setTimeout(r, ms));

  async function nearTheEnd(playable?: EngineDeps['playable']) {
    const own = param();
    let el!: FakeMedia;
    const engine = new PlayerEngine({
      createMedia: (kind: MediaKind) => {
        el = new FakeMedia(kind);
        (el as unknown as { removeEventListener: () => void }).removeEventListener = () => {};
        return el as unknown as HTMLMediaElement;
      },
      playable: playable ?? (async (item) => ({ url: `/s/${item.id}`, duration: 100 })),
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
      audioContext: () => ({ currentTime: 0, state: 'running' }) as AudioContext,
      besides: () => ({
        into: 'the equalizer' as unknown as AudioNode,
        own: own as unknown as AudioParam,
        hear: () => new Float32Array(16),
      }),
    } as unknown as EngineDeps);
    engine.playItems([track('1'), track('2'), track('3')]);
    await flush();
    el.duration = 100;
    el.tick(99.2);
    await vi.waitFor(() => expect(h.laid).toHaveLength(1));
    const [laid] = h.laid as unknown as (ScheduledHandoff & {
      delaySec: number;
      targetGain: number;
      into: unknown;
    })[];
    return { engine, el, own, laid };
  }

  it('lays it to the end of this song, at the next one’s level, through the equalizer', async () => {
    const { laid } = await nearTheEnd();
    expect(laid.delaySec).toBeCloseTo(0.8, 3);
    expect(laid.targetGain).toBeCloseTo(Math.pow(10, -6 / 20), 4);
    expect(laid.into).toBe('the equalizer');
  });

  it('is what’s heard while the next song loads, not an echo of it', async () => {
    const { engine, el, own, laid } = await nearTheEnd();
    el.finish();
    expect(engine.getState().item?.id).toBe('2');
    expect(own.said).toEqual([['set', 0]]);
    await flush(20);
    expect(el.paused).toBe(false);
    expect(laid.cancel).not.toHaveBeenCalled();
    // it catches up with the bridge instead of starting at 0:00
    expect(el.currentTime).toBeGreaterThan(0.2);
  });

  it.each([
    ['pause', (e: PlayerEngine) => e.pause()],
    ['a seek', (e: PlayerEngine) => e.seek(10)],
    ['another song', (e: PlayerEngine) => e.jump(2)],
    ['stop', (e: PlayerEngine) => e.stop()],
  ])('%s takes it away', async (_what, act) => {
    const { engine, laid } = await nearTheEnd();
    act(engine);
    expect(laid.cancel).toHaveBeenCalled();
  });

  it('a pause and play in the last second lays it again', async () => {
    const { engine, el } = await nearTheEnd();
    engine.pause();
    engine.resume();
    await flush();
    el.tick(99.4);
    await vi.waitFor(() => expect(h.laid).toHaveLength(2));
  });

  it('a next song that won’t load doesn’t play on under the error', async () => {
    const { engine, el, own, laid } = await nearTheEnd(async (item) => {
      if (item.id === '2') throw new Error('gone');
      return { url: `/s/${item.id}`, duration: 100 };
    });
    el.finish();
    await flush(10);
    expect(engine.getState().status).toBe('error');
    expect(laid.cancel).toHaveBeenCalled();
    expect(own.said.at(-1)).toEqual(['set', 1]);
  });

  it('follows the volume', async () => {
    const { engine, laid } = await nearTheEnd();
    engine.setVolume(0.5);
    expect(vi.mocked(laid.setGain).mock.lastCall![0]).toBeCloseTo(0.5 * Math.pow(10, -6 / 20), 4);
    engine.setMuted(true);
    expect(vi.mocked(laid.setGain).mock.lastCall![0]).toBe(0);
  });
});
