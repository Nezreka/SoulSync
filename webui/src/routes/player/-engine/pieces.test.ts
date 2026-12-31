/** safari gets its converted video in pieces, every other browser as before */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const asked: Record<string, unknown>[] = [];
let answer: Record<string, unknown> = {};
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (_url: string, opts: { searchParams: Record<string, unknown> }) => {
      asked.push(opts.searchParams);
      return Promise.resolve({ ok: true, json: async () => answer });
    },
  },
}));

import { deviceCaps } from './auto-caps';
import { browserDeps } from './browser';
import { comesInPieces, inPieces, wantsPieces } from './pieces';

const movie = { type: 'movie', id: '5', title: 'Dune' } as never;
const pick = { audio: 0, burn: null };
const plays = (yes: string[]) =>
  vi
    .spyOn(HTMLMediaElement.prototype, 'canPlayType')
    .mockImplementation((type: string) => (yes.some((y) => type.includes(y)) ? 'probably' : ''));
const madeBy = (vendor: string) => vi.spyOn(navigator, 'vendor', 'get').mockReturnValue(vendor);

beforeEach(() => {
  asked.length = 0;
  answer = {
    success: true,
    url: '/api/player/transcode/movie/5?q=1080p&part=7',
    stream_url: '/api/player/token-transcode/movie/5?q=1080p&part=7&ct=abc',
    fallback_url: '/api/player/transcode/movie/5?q=1080p&part=7&vcopy=0',
    stream_fallback_url: '/api/player/token-transcode/movie/5?q=1080p&part=7&vcopy=0&ct=abc',
    transcode: { video: 'h264', audio: 'aac' },
  };
});
afterEach(() => vi.restoreAllMocks());

describe('which browser wants pieces', () => {
  it('safari does, chrome does not, though it says it plays them', () => {
    plays(['mpegurl']);
    madeBy('Apple Computer, Inc.');
    expect(wantsPieces()).toBe(true);
    madeBy('Google Inc.');
    expect(wantsPieces()).toBe(false);
  });

  it('nor an old webkit without them', () => {
    plays([]);
    madeBy('Apple Computer, Inc.');
    expect(wantsPieces()).toBe(false);
  });
});

describe('the address', () => {
  it('only a signed converter address has pieces', () => {
    expect(inPieces('/api/player/token-transcode/movie/5?q=1080p&ct=a')).toBe(
      '/api/player/token-transcode/movie/5/index.m3u8?q=1080p&ct=a',
    );
    expect(inPieces('/api/player/token-stream/movie/5?ct=a')).toBe(
      '/api/player/token-stream/movie/5?ct=a',
    );
    expect(comesInPieces('/x/index.m3u8?ct=a')).toBe(true);
    expect(comesInPieces('/x/movie/5?name=/index.m3u8')).toBe(false);
  });
});

describe('a converted film', () => {
  it('on an iphone plays from the list of pieces, with its fallback', async () => {
    plays(['mpegurl', 'avc1']);
    madeBy('Apple Computer, Inc.');
    const got = await browserDeps().playable(movie, 'original', pick);
    expect(got.url).toMatch(
      /^\/api\/player\/token-transcode\/movie\/5\/index\.m3u8\?q=1080p&part=7&ct=abc&ps=[\w-]+$/,
    );
    expect(got.fallback_url).toMatch(
      /token-transcode\/movie\/5\/index\.m3u8\?.*vcopy=0&ct=abc&ps=/,
    );
  });

  it("a shared link's visitor is only given the signed one, and gets the list too", async () => {
    plays(['mpegurl']);
    madeBy('Apple Computer, Inc.');
    answer = {
      success: true,
      url: '/api/player/token-transcode/movie/5?q=1080p&ct=abc',
      transcode: { video: 'h264', audio: 'aac' },
    };
    const got = await browserDeps().playable(movie, 'original', pick);
    expect(got.url).toMatch(/token-transcode\/movie\/5\/index\.m3u8\?q=1080p&ct=abc&ps=/);
  });

  it('everywhere else it stays the one stream', async () => {
    plays(['mpegurl']);
    madeBy('Google Inc.');
    const got = await browserDeps().playable(movie, 'original', pick);
    expect(got.url).toMatch(/^\/api\/player\/transcode\/movie\/5\?q=1080p&part=7&ps=/);
  });

  it('a file that plays as it is stays the file', async () => {
    plays(['mpegurl']);
    madeBy('Apple Computer, Inc.');
    answer = {
      success: true,
      url: '/api/player/stream/movie/5',
      stream_url: '/api/player/token-stream/movie/5?ct=abc',
    };
    const got = await browserDeps().playable(movie, 'original', pick);
    expect(got.url).toBe('/api/player/stream/movie/5');
  });
});

describe('what safari says it takes', () => {
  it('only what can go in the pieces is left as it is', () => {
    plays(['mpegurl', 'hvc1', 'av01', 'flac', 'opus', 'ac-3', 'ec-3']);
    madeBy('Apple Computer, Inc.');
    const caps = deviceCaps();
    expect(caps.mp4_codecs).toBe('h264');
    expect(caps.acodecs).toBe('aac,ac3,eac3');
    // a file with hevc still plays as it is
    expect(caps.codecs).toContain('hevc');
    madeBy('Google Inc.');
    expect(deviceCaps().mp4_codecs).toBe('h264,hevc,av1');
    expect(deviceCaps().acodecs).toContain('flac');
  });
});
