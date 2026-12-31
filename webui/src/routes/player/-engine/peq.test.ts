/** the parametric equalizer's maths, and the files of the headphone sites */

import { describe, expect, it } from 'vitest';

import {
  cleanFilter,
  cleanFilters,
  type EqFilter,
  MAX_FILTERS,
  parsePeq,
  peakDb,
  peqText,
  responseDb,
} from './peq';

const band = (kind: EqFilter['kind'], freq: number, gain: number, q: number): EqFilter => ({
  on: true,
  kind,
  freq,
  gain,
  q,
});

/** #3059's: a headphone turned into another one, by peqdb */
const PEQDB = `Preamp: -19.8 dB
Filter 1: ON PK Fc 20 Hz Gain 3.06 dB Q 0.400
Filter 2: ON LSC Fc 105 Hz Gain -4.70 dB Q 0.600
Filter 3: ON PK Fc 3208.5 Hz Gain -9.35 dB Q 2.710
Filter 4: OFF PK Fc 6100 Hz Gain 17.45 dB Q 3.000
Filter 5: ON HSC Fc 10000 Hz Gain 17.45 dB Q 1.582
`;

describe('what the bands do', () => {
  it('a peak is its gain at its frequency and nothing far away', () => {
    const f = [band('peak', 1000, 6, 1.4)];
    expect(responseDb(f, 1000)).toBeCloseTo(6, 2);
    expect(responseDb(f, 30)).toBeCloseTo(0, 1);
    expect(responseDb(f, 16000)).toBeCloseTo(0, 0);
  });

  it('a shelf is half its gain in the middle, whatever its width', () => {
    for (const q of [0.4, 0.707, 1.5]) {
      expect(responseDb([band('lowshelf', 200, 8, q)], 200)).toBeCloseTo(4, 2);
      expect(responseDb([band('highshelf', 4000, -8, q)], 4000)).toBeCloseTo(-4, 2);
    }
    expect(responseDb([band('lowshelf', 200, 8, 0.707)], 20)).toBeCloseTo(8, 1);
    expect(responseDb([band('highshelf', 4000, -8, 0.707)], 30)).toBeCloseTo(0, 2);
  });

  it('a low or high pass is 3 dB down at its frequency, a notch is silent there', () => {
    expect(responseDb([band('lowpass', 1000, 0, Math.SQRT1_2)], 1000)).toBeCloseTo(-3.01, 1);
    expect(responseDb([band('highpass', 1000, 0, Math.SQRT1_2)], 1000)).toBeCloseTo(-3.01, 1);
    expect(responseDb([band('highpass', 1000, 0, Math.SQRT1_2)], 100)).toBeCloseTo(-40, 0);
    expect(responseDb([band('notch', 1000, 0, 2)], 1000)).toBeLessThan(-60);
  });

  it('bands add up, one switched off adds nothing, and the peak is of them all', () => {
    const two = [band('peak', 1000, 6, 1), band('peak', 1100, 6, 1)];
    expect(peakDb(two)).toBeGreaterThan(11);
    expect(peakDb([two[0], { ...two[1], on: false }])).toBeCloseTo(6, 1);
    expect(peakDb([band('peak', 1000, -6, 1)])).toBeCloseTo(0, 1);
    expect(peakDb([band('peak', 1015, 12, 20)])).toBeCloseTo(12, 1);
  });
});

describe('reading a file', () => {
  it('takes the preamp and every band, with its kind, width and on or off', () => {
    const got = parsePeq(PEQDB)!;
    expect(got.preampDb).toBe(-19.8);
    expect(got.skipped).toBe(0);
    expect(got.filters).toEqual([
      band('peak', 20, 3.06, 0.4),
      band('lowshelf', 105, -4.7, 0.6),
      band('peak', 3208.5, -9.35, 2.71),
      { ...band('peak', 6100, 17.45, 3), on: false },
      band('highshelf', 10000, 17.45, 1.582),
    ]);
  });

  it('reads what other sites and REW write', () => {
    const got = parsePeq(
      [
        '\ufeff# made by hand',
        'Preamp: \u22126,5 dB',
        'Filter: ON PEQ Fc 1,000 Hz Gain -3,5 dB BW Oct 1',
        'Filter 2: ON LS Fc 0.1 kHz Gain +4 dB',
        'Filter 3: ON HPQ Fc 20 Hz Q 0.5',
        'Filter 4: ON None',
        'Filter 5: ON AP Fc 900 Hz Q 0.707',
      ].join('\r\n'),
    )!;
    expect(got.preampDb).toBe(-6.5);
    expect(got.filters).toHaveLength(3);
    expect(got.filters[0]).toMatchObject({ kind: 'peak', freq: 1000, gain: -3.5 });
    expect(got.filters[0].q).toBeCloseTo(1.414, 2);
    expect(got.filters[1]).toMatchObject({ kind: 'lowshelf', freq: 100, gain: 4, q: 0.707 });
    expect(got.filters[2]).toMatchObject({ kind: 'highpass', freq: 20, gain: 0, q: 0.5 });
    expect(got.skipped).toBe(1); // the all-pass; REW's empty slot isn't one
  });

  it('a slope is a width, and "LS 6dB" says where the shelf begins', () => {
    const [centre, corner] = parsePeq(
      'Filter 1: ON LSC 12 dB Fc 300 Hz Gain 6 dB\nFilter 2: ON LS 6dB Fc 100 Hz Gain 6 dB',
    )!.filters;
    expect(centre).toMatchObject({ freq: 300, q: 0.707 });
    expect(corner.freq).toBeCloseTo(141.4, 0);
    expect(corner.q).toBeLessThan(0.707);
  });

  it('a curve of points becomes ten bands that follow it', () => {
    const at = (hz: number) => (hz < 200 ? 0 : hz < 2000 ? -4 : -8);
    const points = Array.from({ length: 60 }, (_, i) => Math.round(20 * Math.pow(1000, i / 59)));
    const got = parsePeq(`GraphicEQ: ${points.map((hz) => `${hz} ${at(hz)}`).join('; ')}`)!;
    expect(got.filters).toHaveLength(10);
    for (const hz of [62.5, 500, 1000, 8000])
      expect(got.preampDb + responseDb(got.filters, hz)).toBeCloseTo(at(hz), 0);
  });

  it('says no to anything else, and reads no more bands than can be kept', () => {
    expect(parsePeq('')).toBeNull();
    expect(parsePeq('<html>not found</html>')).toBeNull();
    expect(parsePeq('Preamp: -3 dB')).toBeNull();
    const many = Array.from({ length: 40 }, (_, i) => `Filter ${i}: ON PK Fc 100 Hz Gain 1 dB Q 1`);
    const got = parsePeq(many.join('\n'))!;
    expect(got.filters).toHaveLength(MAX_FILTERS);
    expect(got.skipped).toBe(40 - MAX_FILTERS);
  });

  it('comes back the same after being written to a file', () => {
    const { preampDb, filters } = parsePeq(PEQDB)!;
    expect(parsePeq(peqText(preampDb, filters))).toEqual({ preampDb, filters, skipped: 0 });
  });
});

describe('a band from anywhere', () => {
  it('is kept within what can be played', () => {
    expect(cleanFilter({ freq: 90000, gain: 99, q: 500 })).toEqual(band('peak', 22000, 30, 20));
    expect(cleanFilter({ freq: 1, gain: Number.NaN, q: 0 })).toEqual(band('peak', 10, 0, 1.41));
    expect(cleanFilter({ kind: 'notch', freq: 50, gain: 5, q: 1 })?.gain).toBe(0);
    expect(cleanFilter({ freq: 0 })).toBeNull();
    expect(cleanFilters('nope')).toEqual([]);
    expect(cleanFilters([null, { freq: 100 }, {}])).toHaveLength(1);
  });
});
