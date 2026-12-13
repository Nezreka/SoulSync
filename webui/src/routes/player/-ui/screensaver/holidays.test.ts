import { describe, expect, it } from 'vitest';

import { holidayFor } from './holidays';

const d = (y: number, m: number, day: number) => new Date(y, m - 1, day);

describe('holidayFor', () => {
  it('christmas runs dec 18 through dec 26, edges included', () => {
    expect(holidayFor(d(2026, 12, 17))).toBeNull();
    expect(holidayFor(d(2026, 12, 18))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 25))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 26))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 27))).toBeNull();
  });

  it('halloween runs oct 29 through oct 31', () => {
    expect(holidayFor(d(2026, 10, 28))).toBeNull();
    expect(holidayFor(d(2026, 10, 29))).toBe('halloween');
    expect(holidayFor(d(2026, 10, 31))).toBe('halloween');
    expect(holidayFor(d(2026, 11, 1))).toBeNull();
  });

  it('fireworks fly on dec 31, jan 1 and jul 4 only', () => {
    expect(holidayFor(d(2026, 12, 31))).toBe('fireworks');
    expect(holidayFor(d(2027, 1, 1))).toBe('fireworks');
    expect(holidayFor(d(2026, 7, 4))).toBe('fireworks');
    expect(holidayFor(d(2026, 12, 30))).toBeNull();
    expect(holidayFor(d(2027, 1, 2))).toBeNull();
    expect(holidayFor(d(2026, 7, 3))).toBeNull();
    expect(holidayFor(d(2026, 7, 5))).toBeNull();
  });

  it('an ordinary day is no holiday, whatever the year', () => {
    expect(holidayFor(d(2026, 3, 14))).toBeNull();
    expect(holidayFor(d(2031, 6, 30))).toBeNull();
    expect(holidayFor(d(2024, 2, 29))).toBeNull();
  });

  it('the late-night hours still belong to the local date', () => {
    expect(holidayFor(new Date(2026, 11, 25, 23, 59))).toBe('christmas');
    expect(holidayFor(new Date(2026, 11, 27, 0, 1))).toBeNull();
  });
});
