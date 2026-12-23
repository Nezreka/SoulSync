/** getting a song ready for endless in this browser: the server's plan, then its sound */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { EndlessOut } from './endless';
import type { PlayItem } from './types';

const h = vi.hoisted(() => ({
  gets: [] as string[],
  plans: [] as unknown[],
  cached: null as Blob | null,
}));
vi.mock('@/app/api-client', () => ({
  readJson: async (p: Promise<unknown>) => p,
  apiClient: {
    get: async (url: string) => {
      h.gets.push(url);
      return h.plans.length > 1 ? h.plans.shift() : h.plans[0];
    },
  },
}));
vi.mock('./crossfade', () => ({
  getCachedTrackBlob: () => h.cached,
  browserTrackUrl: (id: string) => `/stream/${id}?convert=1`,
}));

import { EndlessSound } from './endless';
import { type EndlessAsk, endlessSound, whyNot } from './endless-browser';

const plan = { ready: true, suited: true, why: null, beat: 0.5, last: 90, jumps: [[90, 30, 0.01]] };
const song: PlayItem = { type: 'track', id: '12', title: 'Lateralus' };
const decodeAudioData = vi.fn(async () => ({}));
const out = {
  ctx: { createGain: () => ({ connect: () => undefined }), decodeAudioData },
  into: {},
  dry: {},
} as unknown as EndlessOut;
const fetched = vi.fn(async (_url: string) => new Response('bytes'));

let wanted = true;
const finding = vi.fn();
const ask = (more: Partial<EndlessAsk> = {}) =>
  endlessSound({ item: song, out, landed: () => {}, wanted: () => wanted, finding, ...more });

beforeEach(() => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', fetched);
  Object.assign(h, { plans: [plan], cached: null });
  h.gets.length = 0;
  wanted = true;
  for (const f of [finding, fetched, decodeAudioData]) f.mockClear();
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe('a song for endless', () => {
  it('is ready with its plan and its sound', async () => {
    expect(await ask()).toBeInstanceOf(EndlessSound);
    expect(h.gets).toEqual(['player/music/endless/12']);
    expect(fetched.mock.calls[0][0]).toBe('/stream/12?convert=1');
    expect(finding).not.toHaveBeenCalled();
    // one that's here already isn't fetched again
    h.cached = new Blob(['bytes']);
    await ask();
    expect(fetched).toHaveBeenCalledTimes(1);
  });

  it('waits while the server listens through it, and says so once', async () => {
    h.plans = [{ ready: false }, { ready: false }, plan];
    const got = ask();
    await vi.advanceTimersByTimeAsync(6_000);
    expect(await got).toBeInstanceOf(EndlessSound);
    expect(h.gets).toHaveLength(3);
    expect(finding).toHaveBeenCalledTimes(1);
  });

  it('stops asking when nobody waits for it any more', async () => {
    h.plans = [{ ready: false }];
    const got = ask();
    await vi.advanceTimersByTimeAsync(100);
    wanted = false;
    await vi.advanceTimersByTimeAsync(20_000);
    expect(await got).toBe('');
    expect(h.gets).toHaveLength(1);
    expect(fetched).not.toHaveBeenCalled();
  });

  it("says why it can't be, without fetching the song", async () => {
    h.plans = [{ ...plan, suited: false, why: 'no_beat' }];
    expect(await ask()).toBe('no_beat');
    expect(await ask({ out: null })).toBe('no_web_audio');
    expect(await ask({ item: { ...song, missing: true } })).toBe('not_here');
    expect(fetched).not.toHaveBeenCalled();
    expect(h.gets).toHaveLength(1);
    expect(whyNot('no_beat')).toBe('This song has no steady beat for Endless, so it repeats');
    expect(whyNot('unreadable')).toBe("Endless didn't work for this song, so it repeats");
  });

  it('fails when its sound does', async () => {
    fetched.mockResolvedValueOnce(new Response('', { status: 404 }));
    await expect(ask()).rejects.toThrow('HTTP 404');
  });
});
