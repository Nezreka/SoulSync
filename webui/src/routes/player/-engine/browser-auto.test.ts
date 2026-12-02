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
  deviceCaps: () => ({ max_h: 1080, codecs: 'h264,vp9', hdr: 0 }),
  measuredKbps: async () => 25000,
  rememberedFourK: () => null,
}));
const ask = vi.fn();
vi.mock('../-ui/playback/fourk-ask', () => ({ askFourK: (q: unknown) => ask(q) }));

import { browserDeps } from './browser';

const movie = { type: 'movie', id: '5', title: 'Dune' } as never;
const pick = { audio: 0, burn: null };

beforeEach(() => {
  calls.length = 0;
  answers = [];
  ask.mockReset();
});

describe('auto quality from the browser', () => {
  it('sends the screen, the codecs and the speed, and a stall cap', async () => {
    await browserDeps().playable(movie, 'auto', { ...pick, cap: '720p' });
    expect(calls[0]).toMatchObject({
      q: 'auto',
      max_h: 1080,
      codecs: 'h264,vp9',
      hdr: 0,
      kbps: 25000,
      cap: '720p',
    });
  });

  it('a picked quality sends none of it', async () => {
    await browserDeps().playable(movie, '720p', pick);
    expect(calls[0]).toEqual({ q: '720p' });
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
