/** endless on the browser's audio graph: in the element's place, so levelling, eq and boost still count */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { EndlessAsk } from './endless-browser';
import type { PlayItem } from './types';

const h = vi.hoisted(() => ({
  asks: [] as unknown[],
  answer: (() => 'no_beat') as () => unknown,
  said: [] as string[],
}));
vi.mock('./endless-browser', async (real) => ({
  ...(await real<typeof import('./endless-browser')>()),
  endlessSound: async (ask: unknown) => {
    h.asks.push(ask);
    return h.answer();
  },
}));
vi.mock('../-ui/notice', () => ({ notify: (text: string) => void h.said.push(text) }));

class Part {
  gain = { value: 1, setValueAtTime: () => {}, setTargetAtTime: () => {} };
  frequency = { value: 0 };
  Q = { value: 0 };
  fftSize = 0;
  to: Part[] = [];
  constructor(readonly kind: string) {}
  connect(n: Part) {
    this.to.push(n);
    return n;
  }
  disconnect() {}
  getFloatTimeDomainData(into: Float32Array) {
    into.fill(0.5);
  }
}
const made: Part[] = [];
const part = (kind: string) => () => {
  const p = new Part(kind);
  made.push(p);
  return p;
};
class Context {
  state = 'running';
  currentTime = 0;
  destination = new Part('speakers');
  createGain = part('gain');
  createAnalyser = part('analyser');
  createBiquadFilter = part('filter');
  createDynamicsCompressor = part('squeeze');
  createMediaElementSource = part('element');
}
const song: PlayItem = { type: 'track', id: '1', title: 'One' };

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal('AudioContext', Context);
  made.length = h.asks.length = h.said.length = 0;
  h.answer = () => 'no_beat';
});
afterEach(() => vi.unstubAllGlobals());

const start = async (wanted = () => true) => {
  const { browserDeps } = await import('./browser');
  const el = document.createElement('audio');
  const go = () => browserDeps().endless!({ item: song, el, landed: () => {}, wanted });
  return { go, ask: () => h.asks.at(-1) as EndlessAsk };
};

describe('endless in the browser', () => {
  it("comes in where the element's own sound does, which it can turn off", async () => {
    const { go, ask } = await start();
    const sound = {};
    h.answer = () => sound;
    expect(await go()).toBe(sound);
    const element = made.find((p) => p.kind === 'element')!;
    const [dry] = element.to;
    const { into, dry: off, hear } = ask().out!;
    expect(off).toBe(dry.gain);
    // after the element's own switch, before everything that shapes the sound
    expect(dry.to[0]).toBe(into);
    expect((into as unknown as Part).to).toHaveLength(1);
    expect(hear!()!.length).toBe(2048);
    expect(h.said).toEqual([]);
    // a second song on the same element adds nothing to the graph
    const parts = made.length;
    await go();
    expect(made).toHaveLength(parts);
  });

  it('says why a song just repeats, and nothing when nobody waits', async () => {
    const { go, ask } = await start();
    expect(await go()).toBeNull();
    ask().finding();
    h.answer = () => '';
    expect(await go()).toBeNull();
    expect(h.said).toEqual([
      'This song has no steady beat for Endless, so it repeats',
      'Listening for places where this song can go on from itself. It plays on meanwhile',
    ]);
  });

  it('says so when it failed, if anyone still wants it', async () => {
    let wanted = true;
    const { go } = await start(() => wanted);
    h.answer = () => {
      throw new Error('offline');
    };
    expect(await go()).toBeNull();
    wanted = false;
    expect(await go()).toBeNull();
    expect(h.said).toEqual(["Endless didn't work for this song, so it repeats"]);
  });

  it("isn't tried without web audio", async () => {
    vi.stubGlobal('AudioContext', undefined);
    const { go, ask } = await start();
    await go();
    expect(ask().out).toBeNull();
  });
});
