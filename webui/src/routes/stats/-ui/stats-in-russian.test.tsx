// The Stats page in another language: range labels, durations, relative times,
// weekday names, storage units and the plural forms that bend with their
// number, and the words coming from the catalog rather than only from the code.

import { describe, expect, it, vi } from 'vitest';

// a page has the language it was opened in
const ru = await vi.hoisted(async () => {
  const words = (await import('@/i18n/locales/ru/stats.json')).default;
  Object.assign(window, {
    __I18N__: { language: 'ru', languages: ['en', 'ru'], resources: words },
  });
  return words.stats;
});

import { t as i18nT } from '@/i18n';

import {
  formatBytes,
  formatDbStorageValue,
  formatHourLabel,
  formatListeningTime,
  formatPeakSlot,
  formatRelativePlayedAt,
  getStatsRangeLabel,
  groupDbStorageTables,
  periodSentence,
  statsRangePhrase,
  weekdayLabels,
} from '../-stats.helpers';
import { describeListeningTime, formatHour, formatStoryDate } from '../-year.helpers';

const MINUTE = 60_000;

describe('the stats helpers speak Russian', () => {
  it('names the ranges the picker offers', () => {
    expect(getStatsRangeLabel('7d')).toBe('7 дней');
    expect(getStatsRangeLabel('30d')).toBe('30 дней');
    expect(getStatsRangeLabel('12m')).toBe('12 месяцев');
    expect(getStatsRangeLabel('all')).toBe('За всё время');
  });

  it('says the range as the end of a sentence', () => {
    expect(statsRangePhrase('7d')).toBe('за последние 7 дней');
    expect(statsRangePhrase('12m')).toBe('за последние 12 месяцев');
    expect(statsRangePhrase('all')).toBe('за всё время');
  });

  it('builds the period sentence as neutral labels', () => {
    const text = periodSentence(
      '30d',
      {
        unique_tracks: 50,
        unique_artists: 2,
        total_time_ms: (2 * 60 + 16) * MINUTE,
      },
      { topGenre: 'рок', peak: { weekday: 3, hour: 21 }, activeDays: 14 },
    )
      .map((part) => part.text)
      .join('');
    expect(text).toBe(
      'За период: треков — 50, исполнителей — 2, время — 2 ч 16 мин. ' +
        'В основном рок, чаще всего — ср в 21:00, и 14 из 30 дней — с музыкой.',
    );
  });
});

describe('durations and relative times', () => {
  it('uses Russian unit letters with a space', () => {
    expect(formatListeningTime((2 * 60 + 16) * MINUTE)).toBe('2 ч 16 мин');
    expect(formatListeningTime(45 * MINUTE)).toBe('45 мин');
    expect(formatListeningTime(0)).toBe('0 ч');
  });

  it('counts minutes and days in the story wording', () => {
    expect(describeListeningTime(30)).toBe('30 минут');
    expect(describeListeningTime(1440 * 2)).toBe('2 дня');
    expect(describeListeningTime(1440 * 5)).toBe('5 дней');
    expect(describeListeningTime(0)).toBe('0 минут');
  });

  it('writes how long ago a play was', () => {
    const now = Date.UTC(2026, 7, 4, 10, 0, 0);
    expect(formatRelativePlayedAt('2026-08-04 09:55:00', now)).toBe('5 мин назад');
    expect(formatRelativePlayedAt('2026-08-04 07:00:00', now)).toBe('3 ч назад');
    expect(formatRelativePlayedAt('2026-08-01 10:00:00', now)).toBe('3 дн. назад');
  });
});

describe('the 24-hour clock and the weekdays', () => {
  it('shows the chart axis in 24 hours', () => {
    expect(formatHourLabel(21)).toBe('21:00');
    expect(formatHourLabel(9)).toBe('09:00');
    expect(formatHourLabel(0)).toBe('полночь');
    expect(formatHourLabel(12)).toBe('полдень');
  });

  it('names the weekdays in the interface language, Sunday first', () => {
    expect(weekdayLabels()).toEqual(['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб']);
    expect(formatPeakSlot(3, 21)).toBe('ср 21:00');
  });

  it('formats the story hour and date in Russian', () => {
    expect(formatHour(22)).toBe('22:00');
    expect(formatHour(0)).toBe('полночь');
    expect(formatHour(12)).toBe('полдень');
    const date = formatStoryDate('2026-05-20');
    expect(date).toContain('среда');
    expect(date).toContain('мая');
  });
});

describe('sizes and storage rows', () => {
  it('translates the byte units', () => {
    expect(formatBytes(1536)).toBe('1.50 КБ');
    expect(formatBytes(0)).toBe('0 Б');
  });

  it('translates the database storage rows', () => {
    expect(formatDbStorageValue(2048, 'dbstat')).toBe('2 КБ');
    expect(formatDbStorageValue(12, null)).toBe('Строк: 12');
  });

  it('names the rest of the tables', () => {
    const tables = Array.from({ length: 10 }, (_, index) => ({
      name: `t${index}`,
      size: index === 0 ? 100 : 10,
    }));
    expect(groupDbStorageTables(tables).at(-1)).toEqual({ name: 'Прочее', size: 20 });
  });
});

describe('counts bend with their number', () => {
  it('picks the Russian plural form of plays', () => {
    const plays = (count: number) =>
      i18nT('stats.year.story.playsFormatted', { count, formatted: String(count) });
    expect(plays(1)).toBe('1 прослушивание');
    expect(plays(3)).toBe('3 прослушивания');
    expect(plays(5)).toBe('5 прослушиваний');
    expect(plays(21)).toBe('21 прослушивание');
  });

  it('picks the Russian plural form of days with music', () => {
    const days = (count: number) => i18nT('stats.year.story.daysWithMusicUnit', { count });
    expect(days(1)).toBe('день с музыкой');
    expect(days(2)).toBe('дня с музыкой');
    expect(days(11)).toBe('дней с музыкой');
  });
});

describe('the words live in the catalog', () => {
  it('carries the page copy in Russian', () => {
    expect(ru.page.title).toBe('Статистика');
    expect(ru.page.tab.listening).toBe('Прослушивания');
    expect(ru.year.story.heroTitle).toBe('Ваш музыкальный год');
    expect(ru.year.card.palette.paper).toBe('Бумага');
    expect(ru.import.spotifyUi.importButton).toBe('Импорт');
  });
});
