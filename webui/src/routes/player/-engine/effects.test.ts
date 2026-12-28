/** the dials beside the equalizer: what's kept, and when they're in the song's
 *  way. what they sound like is measured in a browser (tests/visual/effects.sound.spec.ts) */

import { beforeEach, describe, expect, it, vi } from 'vitest';

import { cleanEffects, effectsLine, NO_EFFECTS } from './effects';
import {
  applyEqToChain,
  buildEqChain,
  eqHeard,
  getActiveEqProfile,
  resetEqForTests,
  setEffects,
  setEqDevice,
} from './eq';

const param = () => {
  const p = {
    value: 1,
    setValueAtTime: vi.fn((v: number) => void (p.value = v)),
    setTargetAtTime: vi.fn((v: number) => void (p.value = v)),
  };
  return p;
};
class Node {
  gain = param();
  frequency = param();
  Q = param();
  delayTime = param();
  threshold = param();
  knee = param();
  ratio = param();
  attack = param();
  release = param();
  to: unknown[] = [];
  constructor(readonly kind: string) {}
  connect(n: unknown) {
    this.to.push(n);
    return n;
  }
  disconnect(n?: unknown) {
    this.to = n ? this.to.filter((x) => x !== n) : [];
  }
}
const context = () => {
  const make = (kind: string) => () => new Node(kind);
  return {
    currentTime: 1,
    sampleRate: 8000,
    state: 'running',
    createGain: make('gain'),
    createBiquadFilter: make('biquad'),
    createIIRFilter: make('iir'),
    createWaveShaper: make('shaper'),
    createConvolver: make('echoes'),
    createDynamicsCompressor: make('limiter'),
    createChannelSplitter: make('split'),
    createChannelMerger: make('merge'),
    createBuffer: (channels: number, length: number) => {
      const data = Array.from({ length: channels }, () => new Float32Array(length));
      return { length, getChannelData: (c: number) => data[c] };
    },
  } as unknown as AudioContext;
};
/** every kind of part the sound goes through on its way out */
const parts = (from: unknown, seen = new Set<unknown>()): Set<string> => {
  if (from instanceof Node && !seen.has(from)) {
    seen.add(from);
    for (const n of from.to) parts(n, seen);
  }
  return new Set([...seen].map((n) => (n as Node).kind));
};

beforeEach(() => {
  vi.useFakeTimers();
  resetEqForTests();
  return () => vi.useRealTimers();
});

describe('the effects', () => {
  it('keeps each dial between its ends, whatever was saved', () => {
    expect(cleanEffects(null)).toEqual(NO_EFFECTS);
    expect(cleanEffects({ bass: 140, punch: -3, air: '40', room: 'x', balance: -400 })).toEqual({
      ...NO_EFFECTS,
      bass: 100,
      air: 40,
      balance: -100,
    });
  });

  it('is kept for the headphones or speakers it was set for, and after a reload', () => {
    setEffects({ bass: 40 });
    setEffects({ balance: -20 });
    setEqDevice('speakers');
    expect(getActiveEqProfile().effects).toEqual(NO_EFFECTS);
    setEqDevice('headphones');
    resetEqForTests(false);
    expect(getActiveEqProfile().effects).toEqual({ ...NO_EFFECTS, bass: 40, balance: -20 });
  });

  it('says what they’re at', () => {
    expect(effectsLine(NO_EFFECTS)).toBeNull();
    expect(effectsLine({ ...NO_EFFECTS, room: 30, balance: 12 })).toBe('Room 30, Balance right 12');
  });

  it('is heard with the bands off, and counts as something to hear', () => {
    expect(eqHeard()).toBe(false);
    setEffects({ air: 10 });
    expect(getActiveEqProfile().enabled).toBe(false);
    expect(eqHeard()).toBe(true);
  });
});

describe('the song on its way', () => {
  it('meets none of it while every dial is at zero', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    applyEqToChain(chain, ctx);
    expect([...parts(chain.input)].toSorted()).toEqual(['biquad', 'gain']);
  });

  it('goes through them once one is turned, and straight again when all are back', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    setEffects({ balance: 30 });
    applyEqToChain(chain, ctx);
    expect(parts(chain.input).has('limiter')).toBe(true);
    expect(chain.past.gain.value).toBe(0);
    setEffects(NO_EFFECTS);
    applyEqToChain(chain, ctx);
    // faded over, then gone
    expect(chain.past.gain.value).toBe(1);
    expect(parts(chain.input).has('limiter')).toBe(true);
    vi.advanceTimersByTime(1000);
    expect(parts(chain.input).has('limiter')).toBe(false);
  });

  it('stays in when a dial comes back up before it was gone', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    setEffects({ width: 30 });
    applyEqToChain(chain, ctx);
    setEffects({ width: 0 });
    applyEqToChain(chain, ctx);
    setEffects({ width: 20 });
    applyEqToChain(chain, ctx);
    vi.advanceTimersByTime(5000);
    expect(parts(chain.input).has('limiter')).toBe(true);
    expect(parts(chain.input).has('echoes')).toBe(true);
    expect(chain.past.gain.value).toBe(0);
  });

  it('calculates only what’s turned up', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    setEffects({ bass: 50, room: 50 });
    applyEqToChain(chain, ctx);
    expect(parts(chain.input).has('echoes')).toBe(true);
    setEffects({ room: 0 });
    applyEqToChain(chain, ctx);
    vi.advanceTimersByTime(1000);
    expect(parts(chain.input).has('echoes')).toBe(false);
    expect(parts(chain.input).has('shaper')).toBe(true);
  });
});
