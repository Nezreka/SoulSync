import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { parseUtc, stampText } from './server-time';

describe("the server's times", () => {
  const zone = process.env.TZ;
  beforeEach(() => {
    process.env.TZ = 'America/Los_Angeles';
  });
  afterEach(() => {
    process.env.TZ = zone;
  });

  it('is tested where UTC and the clock on the wall differ', () => {
    expect(new Date('2026-12-23T19:44:01Z').getHours()).toBe(11);
  });

  it('takes a time without a zone for UTC, as SQLite means it', () => {
    expect(parseUtc('2026-12-23 19:44:01')?.toISOString()).toBe('2026-12-23T19:44:01.000Z');
    expect(parseUtc('2026-12-23T19:44:01')?.toISOString()).toBe('2026-12-23T19:44:01.000Z');
    expect(stampText('2026-12-23 19:44:01', new Date('2026-12-24T00:00:00Z'))).toMatch(
      /Dec 23.*11:44/,
    );
  });

  it('keeps a zone that is named, and a day that has no time', () => {
    expect(parseUtc('2026-12-20T04:19:05Z')?.toISOString()).toBe('2026-12-20T04:19:05.000Z');
    expect(parseUtc('2026-12-20T06:41:56+02:00')?.toISOString()).toBe('2026-12-20T04:41:56.000Z');
    expect(parseUtc('2026-12-20')?.toISOString()).toBe('2026-12-20T00:00:00.000Z');
    expect(parseUtc('Sun, 20 Dec 2026 10:00:00 GMT')?.toISOString()).toBe(
      '2026-12-20T10:00:00.000Z',
    );
  });

  it('names the year of an old one, and nothing for none', () => {
    expect(stampText('2024-03-02 20:00:00', new Date('2026-12-24T00:00:00Z'))).toMatch(/2024/);
    expect(stampText(null)).toBe('—');
    expect(stampText('soon')).toBe('—');
  });
});
