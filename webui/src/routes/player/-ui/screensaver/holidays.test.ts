import { describe, expect, it } from 'vitest';

import { holidayFor } from './holidays';

const d = (y: number, m: number, day: number) => new Date(y, m - 1, day);

describe('holidayFor', () => {
  it('christmas runs dec 18 through dec 28, edges included', () => {
    expect(holidayFor(d(2026, 12, 17))).toBeNull();
    expect(holidayFor(d(2026, 12, 18))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 25))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 28))).toBe('christmas');
    expect(holidayFor(d(2026, 12, 29))).toBe('fireworks');
  });

  it('halloween runs oct 24 through nov 7', () => {
    expect(holidayFor(d(2026, 10, 23))).toBeNull();
    expect(holidayFor(d(2026, 10, 24))).toBe('halloween');
    expect(holidayFor(d(2026, 10, 31))).toBe('halloween');
    expect(holidayFor(d(2026, 11, 7))).toBe('halloween');
    expect(holidayFor(d(2026, 11, 8))).toBeNull();
  });

  it('new year fireworks run dec 29 to jan 4, the fourth jun 27 to jul 11', () => {
    expect(holidayFor(d(2026, 12, 29))).toBe('fireworks');
    expect(holidayFor(d(2026, 12, 31))).toBe('fireworks');
    expect(holidayFor(d(2027, 1, 1))).toBe('fireworks');
    expect(holidayFor(d(2027, 1, 4))).toBe('fireworks');
    expect(holidayFor(d(2027, 1, 5))).toBeNull();
    expect(holidayFor(d(2026, 6, 26))).toBeNull();
    expect(holidayFor(d(2026, 6, 27))).toBe('fireworks');
    expect(holidayFor(d(2026, 7, 4))).toBe('fireworks');
    expect(holidayFor(d(2026, 7, 11))).toBe('fireworks');
    expect(holidayFor(d(2026, 7, 12))).toBeNull();
  });

  it('an ordinary day is no holiday, whatever the year', () => {
    expect(holidayFor(d(2026, 3, 14))).toBeNull();
    expect(holidayFor(d(2031, 6, 20))).toBeNull();
    expect(holidayFor(d(2024, 2, 29))).toBeNull();
  });

  it('the late-night hours still belong to the local date', () => {
    expect(holidayFor(new Date(2026, 11, 25, 23, 59))).toBe('christmas');
    expect(holidayFor(new Date(2026, 11, 17, 23, 59))).toBeNull();
    expect(holidayFor(new Date(2026, 11, 18, 0, 1))).toBe('christmas');
  });
});
