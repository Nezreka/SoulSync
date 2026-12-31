/** the ten sliders of a player that has nothing else, over whatever is on */

import { beforeEach, describe, expect, it } from 'vitest';

import {
  addCurve,
  applyEqPreset,
  editCurve,
  EQ_BANDS,
  getActiveEqProfile,
  resetEqForTests,
  setEffects,
  setEqBand,
  slideEqBand,
  slidersOf,
} from './eq';

beforeEach(() => {
  localStorage.clear();
  resetEqForTests();
});

const bell = (hz: number, gain: number, on = true) => ({
  kind: 'peak' as const,
  freq: hz,
  gain,
  q: 1,
  on,
});

describe('the ten sliders', () => {
  it('stand where they were put', () => {
    setEqBand(2, 4.5);
    expect(slidersOf()).toEqual([0, 0, 4.5, 0, 0, 0, 0, 0, 0, 0]);
  });

  it('show what a curve does at each of them', () => {
    addCurve('Mine', -4, [bell(1000, 6), bell(64, 9, false)]);
    const at = slidersOf();
    expect(at[EQ_BANDS.indexOf(1000)]).toBe(6);
    // one that's off does nothing
    expect(at[1]).toBe(0);
    expect(at.every((db) => db * 2 === Math.round(db * 2))).toBe(true);
  });

  it('go no further than a slider can', () => {
    addCurve('Loud', 0, [bell(1000, 12), bell(1000, 12)]);
    expect(Math.max(...slidersOf())).toBe(12);
  });

  it('take over from a curve with its shape, and the curve is kept as it was', () => {
    addCurve('Mine', -4, [bell(1000, 6)]);
    setEffects({ bass: 40 });
    const before = slidersOf();
    slideEqBand(0, 3);
    const now = getActiveEqProfile();
    expect(now.curve).toBeNull();
    // its pre-gain was for its own filters
    expect(now.preampDb).toBe(0);
    expect(now.gains).toEqual([3, ...before.slice(1)]);
    expect(now.presetId).toBe('custom');
    expect(now.effects.bass).toBe(40);
  });

  it('move one of a preset like the big panel does', () => {
    applyEqPreset('bass');
    const before = slidersOf();
    slideEqBand(9, -5);
    expect(slidersOf()).toEqual([...before.slice(0, 9), -5]);
  });

  it('are straight for a curve with nothing in it', () => {
    addCurve('Mine', 0, [bell(1000, 6)]);
    editCurve({ filters: [] });
    expect(slidersOf().every((db) => db === 0)).toBe(true);
  });
});
