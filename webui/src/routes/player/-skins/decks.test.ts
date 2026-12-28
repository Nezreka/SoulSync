import { describe, expect, it } from 'vitest';

import { reels, ring, SnowField, turned, vinyl, vu, VuNeedle } from './decks';

describe('the turntable', () => {
  it('has its needle over the place that plays', () => {
    for (const p of [0, 0.25, 0.5, 0.9, 1]) {
      const [x, y] = vinyl.needle(vinyl.angle(p));
      expect(Math.hypot(x, y)).toBeCloseTo(vinyl.radius(p), 6);
      expect(vinyl.at(x, y)).toBeCloseTo(p, 6);
    }
  });

  it('has nothing to play beside the record, and rests there', () => {
    const [x, y] = vinyl.needle(vinyl.rest());
    expect(vinyl.at(x, y)).toBeNull();
  });
});

it('a tape is as long on both reels together, wherever it is', () => {
  const area = (r: number) => r * r - 1;
  for (const p of [0, 0.3, 1])
    expect(area(reels.radius(1 - p, 1, 3)) + area(reels.radius(p, 1, 3))).toBeCloseTo(8, 6);
  expect(reels.speed(1, 2)).toBeGreaterThan(reels.speed(3, 2));
});

describe('a needle', () => {
  it('gets there in about a third of a second, a hair too far', () => {
    const n = new VuNeedle();
    let most = 0;
    for (let t = 0; t < 0.3; t += 0.016) n.step(0.7, 0.016);
    expect(n.at).toBeGreaterThan(0.66);
    for (let t = 0; t < 1; t += 0.016) {
      n.step(0.7, 0.016);
      most = Math.max(most, n.at);
    }
    expect(most).toBeGreaterThan(0.7);
    expect(most).toBeLessThan(0.74);
    expect(n.at).toBeCloseTo(0.7, 2);
  });

  it('stays on the scale through a slow frame', () => {
    const n = new VuNeedle();
    n.step(1, 9);
    expect(n.at).toBeGreaterThan(0.9);
    expect(n.at).toBeLessThanOrEqual(1.04);
  });

  it('reads 0 where the scale has it', () => {
    expect(vu.place(10 ** (vu.ZERO_DB / 20))).toBeCloseTo(vu.mark(0), 6);
    expect(vu.mark(3)).toBeCloseTo(1, 2);
    expect(vu.place(0)).toBe(0);
  });
});

it('the ring starts at the top and does not jump past it', () => {
  expect(ring.progress(0, -1)).toBeCloseTo(0, 6);
  expect(ring.progress(1, 0)).toBeCloseTo(0.25, 6);
  expect(ring.drag(0.97, 0.02)).toBe(1);
  expect(ring.drag(0.03, 0.98)).toBe(0);
  expect(ring.drag(0.4, 0.5)).toBe(0.5);
});

it('winding goes the short way round', () => {
  expect(turned(-1, 0.01, -1, -0.01)).toBeCloseTo(0.02, 3);
});

it('snow stays in the glass, whatever is done to it', () => {
  const snow = new SnowField(40);
  for (let i = 0; i < 200; i++) {
    if (i % 20 === 0) snow.stir(3, -4);
    snow.step(0.05, 1);
  }
  for (let i = 0; i < snow.count; i++)
    expect(Math.hypot(snow.x[i], snow.y[i])).toBeLessThanOrEqual(0.98);
});
