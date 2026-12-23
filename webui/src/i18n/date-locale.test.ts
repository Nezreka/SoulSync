// Which locale a date is written in. English is read all over the world, so it
// keeps the browser's own style: 31/01 stays 31/01 outside the US.

import { afterEach, describe, expect, it, vi } from 'vitest';

import { addedLabel } from '@/features/playlists/user-playlists';
import { dateLocale } from '@/i18n';
import { blacklistEntryDate } from '@/routes/discover/-discover.blacklist';
import { inboxWhen } from '@/routes/discover/-discover.inbox';
import { autoSyncFormatDateTime } from '@/routes/sync/-sync.autosync';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

describe('the locale of a date', () => {
  it('leaves English to the browser', () => {
    expect(dateLocale('en')).toBeUndefined();
    expect(dateLocale('')).toBeUndefined();
  });

  it('writes the months in any other language', () => {
    expect(dateLocale('ru')).toBe('ru');
    const january = new Date(2026, 0, 31).toLocaleDateString(dateLocale('ru'), { month: 'long' });
    expect(january).toBe('январь');
  });

  it('a pack folder that is no language tag does not take the page down', () => {
    expect(dateLocale('my_own_pack')).toBeUndefined();
  });
});

describe('the pages ask for that locale', () => {
  it('a run time, a hidden artist and an inbox item', () => {
    const time = vi.spyOn(Date.prototype, 'toLocaleString');
    const day = vi.spyOn(Date.prototype, 'toLocaleDateString');

    autoSyncFormatDateTime('2026-01-31T12:00:00');
    expect(time).toHaveBeenCalledTimes(1);
    expect(time.mock.calls[0][0]).toBeUndefined();

    blacklistEntryDate('2026-01-31T12:00:00');
    inboxWhen(
      { id: 1, kind: 'upcoming', title: 'x', item_date: '2026-03-31' },
      new Date(2026, 0, 1),
    );
    expect(day).toHaveBeenCalledTimes(2);
    expect(day.mock.calls.map((call) => call[0])).toEqual([undefined, undefined]);
  });

  it('the day a song joined a playlist', () => {
    const asked: unknown[] = [];
    const Real = Intl.DateTimeFormat;
    vi.stubGlobal(
      'Intl',
      Object.assign(Object.create(Intl), {
        DateTimeFormat: function (locale?: string, options?: Intl.DateTimeFormatOptions) {
          asked.push(locale);
          return new Real(locale, options);
        },
      }),
    );
    expect(addedLabel('2026-01-31 12:00:00')).toContain('2026');
    expect(asked).toEqual([undefined]);
  });
});
