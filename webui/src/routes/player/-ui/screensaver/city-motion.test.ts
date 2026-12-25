import { describe, expect, it } from 'vitest';

import { tracks, sample } from './city-motion';

describe('City motion pack', () => {
  it('loops at every seek point without a visible reset', () => {
    for (const tr of tracks) {
      expect(tr.frames).toHaveLength(25);
      const first = tr.frames[0],
        last = tr.frames[24];
      expect(last).toEqual(first);
      for (const [x, y, a] of tr.frames) {
        expect(Number.isFinite(x + y)).toBe(true);
        expect(a).toBeGreaterThanOrEqual(0);
        expect(a).toBeLessThanOrEqual(1);
      }
      const t = (1.25 - tr.phase) * tr.period;
      sample(tr, t + tr.period).forEach((v, i) => expect(v).toBeCloseTo(tr.frames[6][i]));
      sample(tr, t + tr.period / 48).forEach((v, i) =>
        expect(v).toBeCloseTo((tr.frames[6][i] + tr.frames[7][i]) / 2),
      );
    }
  });
  it('reserves aurora for winter nights and lets mist and water move by day', () => {
    expect(
      tracks.filter((t) => t.ink === 'polar' || t.ink === 'violet').map((t) => t.winter && t.night),
    ).toEqual([true, true, true, true]);
    for (const zone of ['downtown', 'neighborhood', 'cruise', 'beacon', 'valley', 'highway']) {
      expect(tracks.some((t) => t.zone === zone && !t.night && !t.winter)).toBe(true);
    }
    expect(tracks.some((t) => t.zone === 'all' && t.winter && !t.night)).toBe(true);
  });
});
