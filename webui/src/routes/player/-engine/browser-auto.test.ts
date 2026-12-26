/** auto quality from the browser: it says what it can do, and a 4K
 *  conversion waits on the person's word */

import { beforeEach, describe, expect, it, vi } from 'vitest';

const calls: Record<string, unknown>[] = [];
let answers: Record<string, unknown>[] = [];

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (_url: string, opts: { searchParams: Record<string, unknown> }) => {
      calls.push(opts.searchParams);
      const body = answers.shift() ?? { success: true, url: '/s/movie/1' };
      return Promise.resolve({ ok: true, json: async () => body });
    },
  },
}));
vi.mock('./auto-caps', () => ({
  deviceCaps: () => ({
    max_h: 1080,
    codecs: 'h264,vp9',
    mp4_codecs: 'h264',
    acodecs: 'aac,opus',
    hdr: 0,
  }),
  measuredKbps: async () => 25000,
  rememberedFourK: () => null,
}));
const ask = vi.fn();
vi.mock('../-ui/playback/fourk-ask', () => ({ askFourK: (q: unknown) => ask(q) }));

import { browserDeps } from './browser';
import { setSongKbps } from './song-size';

const movie = { type: 'movie', id: '5', title: 'Dune' } as never;
const pick = { audio: 0, burn: null };

beforeEach(() => {
  calls.length = 0;
  answers = [];
  ask.mockReset();
});

describe('a song from the browser', () => {
  it('asks for the size picked here, and only a song does', async () => {
    const song = { type: 'track', id: '7', title: 'Song' } as never;
    await browserDeps().playable(song, 'original', pick);
    expect(calls[0]).not.toHaveProperty('kbps');
    setSongKbps(128);
    try {
      answers = [
        { success: true, url: '/s/track/7?kbps=128', smaller: { kbps: 128, ready: false } },
      ];
      const got = await browserDeps().playable(song, 'original', pick);
      expect(calls[1]).toMatchObject({ kbps: 128 });
      expect(got.smaller).toEqual({ kbps: 128, ready: false });
      await browserDeps().playable(movie, 'original', pick);
      expect(calls[2]).not.toHaveProperty('kbps');
    } finally {
      setSongKbps(0);
    }
  });
});

describe('auto quality from the browser', () => {
  it('sends the screen, the codecs and the speed, and a stall cap', async () => {
    await browserDeps().playable(movie, 'auto', { ...pick, cap: '720p' });
    expect(calls[0]).toMatchObject({
      q: 'auto',
      max_h: 1080,
      codecs: 'h264,vp9',
      mp4_codecs: 'h264',
      acodecs: 'aac,opus',
      hdr: 0,
      kbps: 25000,
      cap: '720p',
    });
  });

  it('a pinned copy is asked for by its own item and file', async () => {
    const urls: string[] = [];
    const { apiClient } = await import('@/app/api-client');
    const get = apiClient.get;
    (apiClient as { get: unknown }).get = (url: string, opts: never) => {
      urls.push(url);
      return (get as (u: string, o: never) => unknown)(url, opts);
    };
    try {
      await browserDeps().playable(movie, 'auto', {
        ...pick,
        cap: '720p',
        pin: { item: '9', part: '77' },
      });
      await browserDeps().playable(movie, '720p', { ...pick, pin: { item: '9', part: '77' } });
    } finally {
      (apiClient as { get: unknown }).get = get;
    }
    expect(urls).toEqual(['player/playable/movie/9', 'player/playable/movie/5']);
    expect(calls[0]).toMatchObject({ part: '77', cap: '720p' });
    expect(calls[1]).toEqual({
      q: '720p',
      max_h: 1080,
      codecs: 'h264,vp9',
      mp4_codecs: 'h264',
      acodecs: 'aac,opus',
      hdr: 0,
    });
  });

  it('a picked quality sends screen caps but no speed, stall cap, or confirm4k', async () => {
    await browserDeps().playable(movie, '720p', { ...pick, cap: '480p', confirm4k: 'convert' });
    expect(calls[0]).toEqual({
      q: '720p',
      max_h: 1080,
      codecs: 'h264,vp9',
      mp4_codecs: 'h264',
      acodecs: 'aac,opus',
      hdr: 0,
    });
  });

  it('a 4K conversion asks, and the answer goes back with the request', async () => {
    answers = [
      {
        success: true,
        needs_choice: { options: ['convert'], quality: '1080p', message: 'x', reason: 'y' },
      },
      { success: true, url: '/t/movie/5?q=1080p' },
    ];
    ask.mockResolvedValue('convert');
    const got = await browserDeps().playable(movie, 'auto', pick);
    expect(ask).toHaveBeenCalledTimes(1);
    expect(calls[1]).toMatchObject({ q: 'auto', confirm4k: 'convert' });
    expect(got.url).toContain('/t/movie/5');
  });

  it("a reload carries the item's answer, and never asks again mid-movie", async () => {
    await browserDeps().playable(movie, 'auto', { ...pick, cap: '1080p', confirm4k: 'convert' });
    expect(calls[0]).toMatchObject({ cap: '1080p', confirm4k: 'convert' });
    // the server won't convert it (the admin's never): it carries on as it was
    answers = [
      {
        success: true,
        needs_choice: {
          options: ['original'],
          quality: '1080p',
          message: 'x',
          reason: 'y',
          never: true,
        },
      },
      { success: true, url: '/s/movie/5' },
    ];
    const got = await browserDeps().playable(movie, 'auto', { ...pick, confirm4k: 'convert' });
    expect(ask).not.toHaveBeenCalled();
    expect(calls[2]).toMatchObject({ confirm4k: 'original' });
    expect(got.fourK).toEqual({ answer: 'original', canConvert: false });
  });

  it('says which answer it went with', async () => {
    answers = [
      {
        success: true,
        needs_choice: {
          options: ['convert', 'original'],
          quality: '1080p',
          message: 'x',
          reason: 'y',
        },
      },
      { success: true, url: '/t/movie/5?q=1080p' },
    ];
    ask.mockResolvedValue('original');
    const got = await browserDeps().playable(movie, 'auto', pick);
    expect(got.fourK).toEqual({ answer: 'original', canConvert: true });
  });

  it('declining plays nothing', async () => {
    answers = [
      {
        success: true,
        needs_choice: { options: ['convert'], quality: '1080p', message: 'x', reason: 'y' },
      },
    ];
    ask.mockResolvedValue(null);
    await expect(browserDeps().playable(movie, 'auto', pick)).rejects.toThrow(/declined/);
    expect(calls).toHaveLength(1);
  });
});
