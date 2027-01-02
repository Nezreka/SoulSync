/** what this browser asks for and wires up for a film's sound */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const calls: Record<string, unknown>[] = [];
let answer: Record<string, unknown> = {};
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (_url: string, opts: { searchParams: Record<string, unknown> }) => {
      calls.push(opts.searchParams);
      return Promise.resolve({ ok: true, json: async () => ({ success: true, ...answer }) });
    },
  },
}));
const safari = vi.hoisted(() => ({ is: false }));
vi.mock('./pieces', async (real) => ({
  ...(await real<typeof import('./pieces')>()),
  wantsPieces: () => safari.is,
}));

const param = () => ({
  value: 1,
  setValueAtTime: () => {},
  linearRampToValueAtTime: () => {},
  setTargetAtTime: () => {},
  cancelScheduledValues: () => {},
});
class Part {
  to: Part[] = [];
  gain = param();
  threshold = param();
  knee = param();
  ratio = param();
  attack = param();
  release = param();
  frequency = param();
  Q = param();
  constructor(readonly kind: string) {}
  connect(n: Part) {
    this.to.push(n);
    return n;
  }
  disconnect(n: Part) {
    this.to = this.to.filter((x) => x !== n);
  }
}
let elements: Part[] = [];
let waiting: (() => void) | undefined;
let speakers = 2;
class Context {
  state = waiting ? 'suspended' : 'running';
  currentTime = 0;
  destination = Object.assign(new Part('speakers'), { maxChannelCount: speakers });
  resume = () =>
    new Promise<void>((done) => {
      waiting = () => {
        this.state = 'running';
        done();
      };
    });
  createGain = () => new Part('gain');
  createAnalyser = () => new Part('analyser');
  createBiquadFilter = () => new Part('filter');
  createDynamicsCompressor = () => new Part('hold');
  createChannelSplitter = () => new Part('split');
  createChannelMerger = () => new Part('merge');
  createMediaElementSource = () => {
    const p = new Part('element');
    elements.push(p);
    return p;
  };
}
const held = (from: Part | undefined) => {
  let n = 0;
  for (let at = from; at; at = at.to[0]) if (at.kind === 'hold') n++;
  return n;
};

const movie = { type: 'movie', id: '5', title: 'Dune' } as never;
const SIGNED = '/api/player/token-transcode/movie/5?ct=sig';
const pick = (even: 'off' | 'on' | 'night', voices: boolean) => ({
  audio: 0,
  burn: null,
  sound: { even, voices },
});

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal('AudioContext', Context);
  calls.length = 0;
  elements = [];
  safari.is = false;
  waiting = undefined;
  speakers = 2;
  answer = { url: '/api/player/transcode/movie/5?q=original', stream_url: SIGNED };
});
afterEach(() => vi.unstubAllGlobals());
const browser = async () => (await import('./browser')).browserDeps();

describe('asking for a film', () => {
  it('leaves even sound to this browser, and asks only for voices with their own speaker', async () => {
    const deps = await browser();
    await deps.playable(movie, 'original', pick('on', false));
    expect(calls[0]).not.toHaveProperty('voices');
    const got = await deps.playable(movie, 'original', pick('on', true));
    expect(calls[1]).toMatchObject({ voices: 'surround' });
    expect(got.url).not.toContain('even');
    await deps.playable({ type: 'track', id: '7' } as never, 'original', pick('on', true));
    expect(calls[2]).not.toHaveProperty('voices');
  });

  it('on safari the converter does it: a stream in pieces can’t be wired there', async () => {
    safari.is = true;
    const deps = await browser();
    const got = await deps.playable(movie, 'original', pick('night', true));
    expect(got.url).toContain('/index.m3u8?ct=sig&even=night&level=1&voices=1');
    answer = { url: '/api/player/transcode/movie/5?voices=1', stream_url: `${SIGNED}&voices=1` };
    const surround = await deps.playable(movie, 'original', pick('off', true));
    expect(surround.url.match(/voices=1/g)).toHaveLength(1);
    answer = { url: '/api/player/stream/movie/5', stream_url: '/api/player/token-stream/movie/5' };
    const plain = await deps.playable(movie, 'original', pick('on', false));
    expect(plain.url).not.toContain('even');
  });
});

describe('the film’s element', () => {
  const film = () => document.createElement('video');

  it('is only wired when somebody wants it, and goes back to a plain wire', async () => {
    const { shape } = await browser();
    const el = film();
    expect(shape!(el, { even: 'off', voices: false })).toBe(true);
    expect(elements).toHaveLength(0);
    shape!(el, { even: 'on', voices: false });
    expect(held(elements[0])).toBe(2);
    shape!(el, { even: 'night', voices: true });
    expect(elements).toHaveLength(1);
    expect(held(elements[0])).toBe(2);
    shape!(el, { even: 'off', voices: false });
    expect(held(elements[0])).toBe(0);
  });

  it('with safari’s own player it stays untouched', async () => {
    const { shape } = await browser();
    const el = film();
    el.src = '/api/live/5/index.m3u8';
    expect(shape!(el, { even: 'on', voices: false })).toBe(true);
    expect(elements).toHaveLength(0);
  });

  it('isn’t wired before the page can make sound, and says when it can', async () => {
    waiting = () => undefined;
    const { shape } = await browser();
    const el = film();
    const later = vi.fn();
    expect(shape!(el, { even: 'on', voices: false }, later)).toBe(false);
    expect(elements).toHaveLength(0); // wired to nothing that runs, it would be silent
    expect(later).not.toHaveBeenCalled();
    waiting();
    await vi.waitFor(() => expect(later).toHaveBeenCalled());
    expect(shape!(el, { even: 'on', voices: false }, later)).toBe(true);
    expect(elements).toHaveLength(1);
  });

  it('from another address stays untouched: wired, the browser would mute it', async () => {
    const { shape, evensByItself } = await browser();
    const el = film();
    el.src = 'https://films.example/a.mp4';
    expect(shape!(el, { even: 'on', voices: false })).toBe(true);
    expect(elements).toHaveLength(0);
    expect(evensByItself!(el.src)).toBe(false);
  });

  it('is evened out by itself on two speakers, not on more', async () => {
    const two = await browser();
    expect(two.evensByItself!()).toBe(true);
    expect(two.evensByItself!('/api/player/stream/movie/5')).toBe(true);
    vi.resetModules();
    speakers = 6;
    expect((await browser()).evensByItself!()).toBe(false);
  });

  it('on safari by itself only where the converter does it', async () => {
    safari.is = true;
    const { evensByItself } = await browser();
    expect(evensByItself!()).toBe(true);
    expect(evensByItself!('/api/player/stream/movie/5')).toBe(false);
    expect(evensByItself!(`${SIGNED}&even=on`)).toBe(true);
  });

  it('says so when there’s no web audio yet', async () => {
    vi.stubGlobal('AudioContext', undefined);
    const { shape } = await browser();
    expect(shape!(film(), { even: 'on', voices: false })).toBe(false);
  });
});
