import { describe, expect, it } from 'vitest';

import { outIn } from './out-in';

const NOW = new Date(2026, 11, 28, 23, 30);

describe('how long until a release', () => {
  it.each([
    ['2026-12-29', 'Out tomorrow'],
    ['2027-01-11', 'Out in 14 days'],
    ['2027-01-11T08:00:00Z', 'Out in 14 days'],
    ['2026-12-28', ''],
    ['2020-01-01', ''],
    ['2027', ''],
    ['', ''],
    [null, ''],
    [undefined, ''],
  ])('%s is "%s"', (date, words) => expect(outIn(date, NOW)).toBe(words));

  it('says the day when it is far off, with its year when that is another', () => {
    expect(outIn('2027-06-04', NOW)).toMatch(/^Out .*2027/);
    expect(outIn('2026-12-01', new Date(2026, 1, 1))).not.toMatch(/2026/);
  });

  it('counts whole days over a clock change', () => {
    expect(outIn('2026-04-01', new Date(2026, 2, 1, 12))).toBe('Out in 31 days');
  });
});
