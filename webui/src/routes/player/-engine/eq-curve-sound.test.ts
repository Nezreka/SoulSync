/** an equalizer curve of one's own, as it's heard (#3059) */

import { beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: () => ({ json: async () => ({ curves: [] }) }),
    put: vi.fn(async () => ({})),
    delete: vi.fn(async () => ({})),
  },
}));

import {
  addCurve,
  adoptEqualizer,
  applyEqPreset,
  applyEqToChain,
  bandsOfGains,
  buildEqChain,
  dropCurve,
  editCurve,
  effectivePreampDb,
  eqName,
  getActiveEqProfile,
  playCurve,
  resetEqForTests,
  setEqBand,
  setEqDevice,
  setEqEnabled,
  setEqPreamp,
} from './eq';
import { curvesState, resetCurvesForTests } from './eq-curves';
import { type EqFilter, responseDb } from './peq';

const param = (value: number) => {
  const p = {
    value,
    setValueAtTime: vi.fn((v: number) => void (p.value = v)),
    setTargetAtTime: vi.fn((v: number) => void (p.value = v)),
  };
  return p;
};
class Node {
  type = '';
  gain = param(1);
  frequency = param(0);
  Q = param(0);
  to: Node[] = [];
  constructor(
    readonly kind: string,
    readonly numbers?: [number[], number[]],
  ) {}
  connect(n: Node) {
    this.to.push(n);
    return n;
  }
  disconnect(n?: Node) {
    this.to = n ? this.to.filter((x) => x !== n) : [];
  }
}
const context = () =>
  ({
    currentTime: 1,
    sampleRate: 48000,
    state: 'running',
    createGain: () => new Node('gain'),
    createBiquadFilter: () => new Node('biquad'),
    createIIRFilter: (b: number[], a: number[]) => new Node('iir', [b, a]),
  }) as unknown as AudioContext;

/** the bands a sound goes through on the way out, newest strip */
const heard = (chain: { input: unknown }) => {
  const out: Node[] = [];
  for (let at = (chain.input as Node).to.at(-1); at; at = at.to[0])
    if (at.kind !== 'gain') out.push(at);
  return out;
};
const SHELF: EqFilter = { on: true, kind: 'lowshelf', freq: 105, gain: 5.5, q: 0.6 };
const PEAK: EqFilter = { on: true, kind: 'peak', freq: 2800, gain: -3, q: 1.8 };

beforeEach(() => {
  vi.useFakeTimers();
  resetCurvesForTests();
  resetEqForTests();
  return () => vi.useRealTimers();
});

describe('a curve of one’s own', () => {
  it('plays its bands in place of the ten sliders, and off is flat', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    expect(heard(chain)).toHaveLength(10);
    addCurve('Mine', -6, [PEAK, { ...PEAK, on: false, freq: 500 }]);
    applyEqToChain(chain, ctx);
    const [band, ...more] = heard(chain);
    expect(more).toHaveLength(0);
    expect(band).toMatchObject({ kind: 'biquad', type: 'peaking' });
    expect([band.frequency.value, band.gain.value, band.Q.value]).toEqual([2800, -3, 1.8]);
    // the old bands are faded out, then gone
    expect((chain.input as unknown as Node).to).toHaveLength(2);
    vi.advanceTimersByTime(500);
    expect((chain.input as unknown as Node).to).toHaveLength(1);
    setEqEnabled(false);
    applyEqToChain(chain, ctx);
    expect(heard(chain).map((n) => n.gain.value)).toEqual(Array(10).fill(0));
  });

  it('a dragged band is moved, not made again', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    addCurve('Mine', 0, [PEAK]);
    applyEqToChain(chain, ctx);
    const [band] = heard(chain);
    editCurve({ filters: [{ ...PEAK, freq: 3000, gain: 4 }] });
    applyEqToChain(chain, ctx);
    expect(heard(chain)[0]).toBe(band);
    expect(band.frequency.setTargetAtTime).toHaveBeenLastCalledWith(3000, 1, expect.any(Number));
    expect(band.gain.value).toBe(4);
  });

  it('gives a shelf its own width, which the browser’s shelf can’t', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    addCurve('Mine', 0, [SHELF, { ...SHELF, q: 0.707 }]);
    applyEqToChain(chain, ctx);
    const [own, plain] = heard(chain);
    expect(own.kind).toBe('iir');
    expect(plain).toMatchObject({ kind: 'biquad', type: 'lowshelf' });
    // its numbers are the shelf: at the lowest tones all of the gain
    const [b, a] = own.numbers!;
    const lowest = b.reduce((x, y) => x + y, 0) / a.reduce((x, y) => x + y, 0);
    expect(20 * Math.log10(lowest)).toBeCloseTo(5.5, 3);
    editCurve({ filters: [{ ...SHELF, gain: 2 }] });
    applyEqToChain(chain, ctx);
    expect(heard(chain)[0]).not.toBe(own);
  });

  it('a low pass takes its width in dB', () => {
    const ctx = context();
    const chain = buildEqChain(ctx);
    addCurve('Mine', 0, [{ on: true, kind: 'lowpass', freq: 8000, gain: 0, q: 0.5 }]);
    applyEqToChain(chain, ctx);
    expect(heard(chain)[0].Q.value).toBeCloseTo(-6.02, 1);
  });

  it('turns down by what the bands really add up to', () => {
    addCurve('Mine', -2, [
      { ...PEAK, gain: 6 },
      { ...PEAK, gain: 6 },
    ]);
    expect(effectivePreampDb(getActiveEqProfile())).toBeCloseTo(-12, 0);
    setEqPreamp(-19.8);
    expect(effectivePreampDb(getActiveEqProfile())).toBe(-19.8);
  });

  it('is changed on every device that plays it, and stays on after a reload', () => {
    const curve = addCurve('  Mine  ', 0, [PEAK]);
    expect(curve.name).toBe('Mine');
    setEqDevice('car');
    playCurve(curve);
    editCurve({ name: 'Road' });
    setEqDevice('headphones');
    expect(eqName()).toBe('Road');
    resetEqForTests(false);
    expect(getActiveEqProfile().curve).toMatchObject({ name: 'Road', filters: [PEAK] });
    expect(curvesState().curves).toHaveLength(1);
    dropCurve();
    expect(getActiveEqProfile()).toMatchObject({ presetId: 'flat', enabled: false });
    setEqDevice('car');
    expect(getActiveEqProfile().curve).toBeFalsy();
    expect(curvesState().curves).toHaveLength(0);
  });

  it('is left for a preset, and the sliders become bands that sound the same', () => {
    addCurve('Mine', 0, [PEAK]);
    applyEqPreset('bass');
    expect(getActiveEqProfile().curve).toBeNull();
    const { gains } = getActiveEqProfile();
    const bands = bandsOfGains(gains);
    expect(bands.map((b) => b.gain)).toEqual(gains);
    expect([bands[0].kind, bands[5].kind, bands[9].kind]).toEqual([
      'lowshelf',
      'peak',
      'highshelf',
    ]);
    expect(responseDb(bands, 64)).toBeGreaterThan(4);
  });
});

describe('the dock’s old sliders', () => {
  const rock = [4, 3, 2, 1, 0, 0, 1, 2, 3, 4];
  it('are carried over, by their preset’s name when they are one', () => {
    adoptEqualizer({ on: true, gains: rock });
    expect(getActiveEqProfile()).toMatchObject({ enabled: true, presetId: 'rock', gains: rock });
  });

  it('never replace an equalizer that was already used here', () => {
    setEqBand(0, 3);
    adoptEqualizer({ on: true, gains: rock });
    expect(getActiveEqProfile().gains[0]).toBe(3);
  });

  it('that were flat leave nothing behind', () => {
    adoptEqualizer({ on: false, gains: Array(10).fill(0) });
    expect(localStorage.getItem('ss-player:eq_v1')).toBeNull();
  });
});
