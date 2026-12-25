/** two songs fading into each other: what mute, volume and pause do to the old one */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { FakeMedia } from '@/test/fake-media';

import type { MediaKind, PlayItem } from './types';

import { setAutoMixMode } from './automix';
import { setCrossfadeSeconds, startEqualPowerCrossfade } from './crossfade';
import { PlayerEngine } from './engine';

const tails: FakeMedia[] = [];
beforeEach(() => {
  vi.useFakeTimers();
  tails.length = 0;
  const real = document.createElement.bind(document);
  vi.spyOn(document, 'createElement').mockImplementation(((tag: string) => {
    if (tag !== 'audio') return real(tag);
    const el = new FakeMedia('audio');
    tails.push(el);
    return el;
  }) as typeof document.createElement);
});
afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('the song that fades out', () => {
  it('follows mute and the volume all the way', () => {
    const next = new FakeMedia('audio') as unknown as HTMLMediaElement;
    let volume = 0.8;
    const done = vi.fn();
    startEqualPowerCrossfade(next, 4, 0.8, { outVolume: () => volume, done });
    expect(tails[0].volume).toBeCloseTo(0.8);
    volume = 0;
    vi.advanceTimersByTime(1000);
    expect(tails[0].volume).toBe(0);
    volume = 0.4;
    vi.advanceTimersByTime(1000);
    // halfway: 0.4 * cos(45 degrees)
    expect(tails[0].volume).toBeCloseTo(0.283, 1);
    expect(done).not.toHaveBeenCalled();
    vi.advanceTimersByTime(2100);
    expect(tails[0].paused).toBe(true);
    expect(done).toHaveBeenCalledTimes(1);
  });

  it('stops when the player is paused', async () => {
    setAutoMixMode('smart_fades');
    setCrossfadeSeconds(6);
    const media: Partial<Record<MediaKind, FakeMedia>> = {};
    const engine = new PlayerEngine({
      createMedia: (kind) => (media[kind] = new FakeMedia(kind)) as unknown as HTMLMediaElement,
      playable: async (item) => ({ url: `/s/${item.id}`, duration: 100 }),
      progress: async () => null,
      tracks: async () => ({ audio: [], subtitles: [] }),
      subtitle: async () => '',
      transcodeStart: async (_u, t) => ({ start: t, seek: t }),
      save: () => undefined,
      store: { get: () => null, set: () => undefined },
      now: () => Date.now(),
      mediaSession: null,
      setInterval: () => 0,
      clearInterval: () => undefined,
    });
    const song = (id: string): PlayItem => ({ type: 'track', id, title: id });
    engine.playItems([song('1'), song('2')]);
    await vi.advanceTimersByTimeAsync(10);
    const el = media.audio!;
    el.duration = 100;
    el.tick(97);
    await vi.advanceTimersByTimeAsync(1000);
    expect(engine.getState().item?.id).toBe('2');
    expect(tails).toHaveLength(1);
    expect(tails[0].paused).toBe(false);
    const own = 10 ** (engine.getState().level!.db / 20);
    expect(el.volume).toBeLessThan(own * 0.6);
    engine.pause();
    expect(tails[0].paused).toBe(true);
    // and the new one is at its own volume when it goes on
    expect(el.volume).toBeCloseTo(own);
  });
});
