import { afterEach, describe, expect, it, vi } from 'vitest';

import { contrast, OURS } from '../color';
import { Motor } from '../desktop/motor';
import { lookOf } from '../look';
import { SHELF } from '../shelf';
import { TenLevels } from './levels';
import { rackLook, rackShape, SHARES } from './look';

const RACKS = SHELF.filter((s) => s.stage === 'rack');

describe('the stack', () => {
  it('stands as it fits', () => {
    expect(rackShape(390, 844, 3).kind).toBe('tower');
    expect(rackShape(820, 1180, 2).kind).toBe('tower');
    expect(rackShape(1440, 900, 1).kind).toBe('stack');
    expect(rackShape(844, 390, 3).kind).toBe('pair');
  });

  it.each([
    [320, 568, 2],
    [390, 844, 3],
    [412, 915, 2.625],
    [600, 700, 1],
    [820, 1180, 2],
    [1024, 700, 1],
    [1440, 900, 1],
    [1920, 1080, 1],
    [3840, 1600, 1.5],
    [844, 390, 3],
    [667, 375, 2],
    [1100, 560, 1],
  ])('is all there in %i by %i', (w, h, sharp) => {
    const r = rackShape(w, h, sharp);
    expect(r.w).toBeLessThanOrEqual(w);
    expect(r.h).toBeLessThanOrEqual(h);
    // whole dots of the screen
    expect(Number.isInteger(Math.round(r.dot * sharp * 1000) / 1000)).toBe(true);
    // the clock of a long song beside the number of the track, and four lines of it
    expect(r.cols).toBeGreaterThanOrEqual(82);
    expect(r.rows).toBeGreaterThanOrEqual(r.kind === 'stack' ? 60 : 56);
    // the volume and two rows of knobs leave the needles their room
    const amp = (r.h * SHARES[r.kind][2]) / 100;
    expect(amp - r.big - 60 * r.u).toBeGreaterThan(60 * r.u);
    expect(r.small).toBeGreaterThan(24 * r.u);
    expect(r.disc).toBeGreaterThan(60);
  });

  it.each(RACKS.map((s) => [s.name, s] as const))('%s can be read', (_name, skin) => {
    const r = rackLook(lookOf(skin, OURS));
    for (const [ink, ground] of [
      [r.ink, r.metal],
      [r.keyInk, r.key],
      [r.glow, r.glass],
      [r.mark, r.face],
    ])
      expect(contrast(ink, ground)).toBeGreaterThanOrEqual(3);
  });
});

describe('the lamps beside the sliders', () => {
  it('go up at once and down slowly', () => {
    const ten = new TenLevels();
    const bands = Array.from({ length: 64 }, (_, i) => (i < 6 ? 0.9 : 0));
    ten.step(bands, true, 0.016);
    expect(ten.at[0]).toBeCloseTo(0.9);
    expect(ten.at[9]).toBe(0);
    ten.step(bands, false, 0.1);
    expect(ten.at[0]).toBeCloseTo(0.77);
    for (let i = 0; i < 10; i++) ten.step(bands, false, 0.1);
    expect(ten.at[0]).toBe(0);
  });

  it('hear every band, even when there are fewer than ten', () => {
    const ten = new TenLevels();
    ten.step([0, 0, 0, 1], true, 0.016);
    expect(ten.at[9]).toBe(1);
    expect(ten.at[0]).toBe(0);
  });
});

describe('the clock everything goes by', () => {
  afterEach(() => vi.unstubAllGlobals());
  const pictures = (every?: number) => {
    let next: ((at: number) => void) | null = null;
    vi.stubGlobal('requestAnimationFrame', (f: (at: number) => void) => {
      next = f;
      return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    const motor = new Motor({ analyser: () => null, levels: () => null }, every);
    motor.playing = true;
    let n = 0;
    motor.add(() => n++);
    // a second of a sixty hertz screen
    for (let i = 1; i <= 60; i++) next!(i * (1000 / 60));
    return n;
  };
  it('paints as often as the screen does here, and half as often for the old desktop', () => {
    expect(pictures(0)).toBe(60);
    expect(pictures()).toBe(30);
  });
});
