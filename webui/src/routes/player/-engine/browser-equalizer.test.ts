/** the equalizer on everything a song's sound is made of, whatever else is on */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

class Part {
  gain = {
    value: 1,
    setValueAtTime: () => {},
    setTargetAtTime: () => {},
    cancelScheduledValues: () => {},
  };
  frequency = { value: 0 };
  Q = { value: 0 };
  fftSize = 0;
  to: Part[] = [];
  constructor(
    readonly kind: string,
    readonly context: unknown,
  ) {}
  connect(n: Part) {
    this.to.push(n);
    return n;
  }
  disconnect() {
    this.to = [];
  }
  getFloatTimeDomainData() {}
}
const made: Part[] = [];
class Context {
  state = 'running';
  currentTime = 0;
  destination = new Part('speakers', this);
  private part(kind: string) {
    const p = new Part(kind, this);
    made.push(p);
    return p;
  }
  createGain = () => this.part('gain');
  createAnalyser = () => this.part('analyser');
  createBiquadFilter = () => this.part('filter');
  createMediaElementSource = () => this.part('element');
}

/** does the sound of ``from`` go through the equalizer's ten bands? */
const equalized = (from: Part) => {
  let bands = 0;
  for (let at: Part | undefined = from; at; at = at.to[0]) if (at.kind === 'filter') bands++;
  return bands === 10;
};
const elements = () => made.filter((p) => p.kind === 'element');

beforeEach(() => {
  vi.resetModules();
  vi.stubGlobal('AudioContext', Context);
  localStorage.clear();
  made.length = 0;
});
afterEach(() => vi.unstubAllGlobals());

const start = async () => {
  const deps = (await import('./browser')).browserDeps();
  return { deps, eq: await import('./eq'), el: document.createElement('audio') };
};

describe('the equalizer', () => {
  it('works on its own: no levelling, boost or visual has to be on', async () => {
    const { deps, eq, el } = await start();
    eq.setEqBand(0, 6);
    deps.equalize!(el);
    expect(elements()).toHaveLength(1);
    expect(equalized(elements()[0])).toBe(true);
  });

  it('turned on in the middle of a song, is heard in that song', async () => {
    const { deps, eq, el } = await start();
    deps.equalize!(el);
    expect(elements()).toHaveLength(0);
    eq.setEqBand(0, 6);
    expect(equalized(elements()[0])).toBe(true);
  });

  it("is on a crossfade's outgoing song too, turned down or up", async () => {
    const { deps, eq, el } = await start();
    eq.setEqBand(0, 6);
    deps.equalize!(el);
    for (const linear of [0.5, 1, 1.4]) {
      const letGo = deps.levelDetached!(document.createElement('audio'), linear, el);
      expect(letGo).not.toBeNull();
      const tail = elements().at(-1)!;
      expect(equalized(tail)).toBe(true);
      expect(tail.to[0].gain.value).toBe(linear);
      letGo!();
    }
  });

  it('a song without any of it stays a plain element, and so does its tail', async () => {
    const { deps, el } = await start();
    deps.equalize!(el);
    expect(deps.levelDetached!(document.createElement('audio'), 0.5, el)).toBeNull();
    expect(deps.besides!(el)).toBeNull();
    expect(elements()).toHaveLength(0);
  });

  it('is on the gapless bridge', async () => {
    const { deps, eq, el } = await start();
    eq.setEqBand(0, 6);
    deps.equalize!(el);
    expect(equalized(deps.besides!(el)!.into as unknown as Part)).toBe(true);
  });
});
