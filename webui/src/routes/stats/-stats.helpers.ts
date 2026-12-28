import { dateLocale, t as i18nT } from '@/i18n';

import type {
  StatsArtistRow,
  StatsCachedPayload,
  StatsDbStorageTable,
  StatsHealth,
  StatsOverview,
  StatsRange,
} from './-stats.types';

export const EMPTY_STATS_OVERVIEW: StatsOverview = {
  total_plays: 0,
  total_time_ms: 0,
  unique_artists: 0,
  unique_albums: 0,
  unique_tracks: 0,
};

export const EMPTY_STATS_PAYLOAD: Required<
  Pick<
    StatsCachedPayload,
    'overview' | 'top_artists' | 'top_albums' | 'top_tracks' | 'timeline' | 'genres' | 'recent'
  >
> & { health: StatsHealth } = {
  overview: EMPTY_STATS_OVERVIEW,
  top_artists: [],
  top_albums: [],
  top_tracks: [],
  timeline: [],
  genres: [],
  recent: [],
  health: {},
};

export const STATS_GENRE_COLORS = [
  '#1db954',
  '#1ed760',
  '#4ade80',
  '#7c3aed',
  '#a855f7',
  '#ec4899',
  '#f43f5e',
  '#f97316',
  '#eab308',
  '#06b6d4',
] as const;

export const STATS_DB_STORAGE_COLORS = [
  '#3b82f6',
  '#f97316',
  '#a855f7',
  '#14b8a6',
  '#eab308',
  '#ec4899',
  '#6366f1',
  '#22c55e',
  '#555555',
] as const;

export const STATS_ENRICHMENT_SERVICES = [
  { key: 'spotify', label: 'Spotify', color: '#1db954' },
  { key: 'musicbrainz', label: 'MusicBrainz', color: '#ba55d3' },
  { key: 'deezer', label: 'Deezer', color: '#a238ff' },
  { key: 'jiosaavn', label: 'JioSaavn', color: '#2bc5b4' },
  { key: 'lastfm', label: 'Last.fm', color: '#d51007' },
  { key: 'itunes', label: 'iTunes', color: '#fc3c44' },
  { key: 'audiodb', label: 'AudioDB', color: '#1a9fff' },
  { key: 'genius', label: 'Genius', color: '#ffff64' },
  { key: 'tidal', label: 'Tidal', color: '#00ffff' },
  { key: 'qobuz', label: 'Qobuz', color: '#4285f4' },
  { key: 'bandcamp', label: 'Bandcamp', color: '#1da0c3' },
] as const;

export function visibleStatsEnrichmentServices(jiosaavnEnabled: boolean, bandcampEnabled: boolean) {
  return STATS_ENRICHMENT_SERVICES.filter((service) => {
    if (service.key === 'jiosaavn') return jiosaavnEnabled;
    if (service.key === 'bandcamp') return bandcampEnabled;
    return true;
  });
}

export function getStatsRangeLabel(range: StatsRange): string {
  switch (range) {
    case '7d':
      return i18nT('stats.helpers.range7d', { defaultValue: '7 Days' });
    case '30d':
      return i18nT('stats.helpers.range30d', { defaultValue: '30 Days' });
    case '12m':
      return i18nT('stats.helpers.range12m', { defaultValue: '12 Months' });
    case 'all':
      return i18nT('stats.helpers.rangeAll', { defaultValue: 'All Time' });
  }
}

/** The range as the end of a sentence: "1,317 plays in the last 30 days". */
export function statsRangePhrase(range: StatsRange): string {
  switch (range) {
    case '7d':
      return i18nT('stats.helpers.rangePhrase7d', { defaultValue: 'in the last 7 days' });
    case '30d':
      return i18nT('stats.helpers.rangePhrase30d', { defaultValue: 'in the last 30 days' });
    case '12m':
      return i18nT('stats.helpers.rangePhrase12m', { defaultValue: 'in the last 12 months' });
    case 'all':
      return i18nT('stats.helpers.rangePhraseAll', { defaultValue: 'all time' });
  }
}

const RANGE_DAYS: Partial<Record<StatsRange, number>> = { '7d': 7, '30d': 30 };

export interface PeriodSentencePart {
  text: string;
  /** a figure the eye should land on */
  strong?: boolean;
}

/**
 * The period in one sentence, as parts so the figures can be weighted.
 *
 * Five tiles say how much. This says what kind of month it was: how wide the
 * listening went, what it mostly was, when it mostly happened, and how many
 * of the days had music in them. Every clause is left out when its number is
 * missing rather than filled with a zero, and the days clause only exists for
 * the ranges that are a count of days.
 */
export function periodSentence(
  range: StatsRange,
  overview: Partial<StatsOverview>,
  extras: {
    topGenre?: string | null;
    peak?: { weekday: number | null; hour: number | null } | null;
    activeDays?: number | null;
  } = {},
): PeriodSentencePart[] {
  const tracks = overview.unique_tracks ?? 0;
  const artists = overview.unique_artists ?? 0;
  if (!tracks || !artists) return [];
  const parts: PeriodSentencePart[] = [
    { text: i18nT('stats.helpers.periodYouPlayed', { defaultValue: 'You played ' }) },
    {
      text: i18nT('stats.helpers.periodTracks', {
        count: tracks,
        formatted: tracks.toLocaleString(dateLocale()),
        defaultValue_one: '{{formatted}} song',
        defaultValue_other: '{{formatted}} songs',
      }),
      strong: true,
    },
    { text: i18nT('stats.helpers.periodBy', { defaultValue: ' by ' }) },
    {
      text: i18nT('stats.helpers.periodArtists', {
        count: artists,
        formatted: artists.toLocaleString(dateLocale()),
        defaultValue_one: '{{formatted}} artist',
        defaultValue_other: '{{formatted}} artists',
      }),
      strong: true,
    },
  ];
  if (overview.total_time_ms) {
    parts.push(
      { text: i18nT('stats.helpers.periodFor', { defaultValue: ' for ' }) },
      { text: formatListeningTime(overview.total_time_ms), strong: true },
    );
  }
  parts.push({ text: '.' });
  const tail: PeriodSentencePart[][] = [];
  if (extras.topGenre)
    tail.push([
      { text: i18nT('stats.helpers.periodMostly', { defaultValue: 'mostly ' }) },
      { text: extras.topGenre, strong: true },
    ]);
  const slot = formatPeakSlot(extras.peak?.weekday, extras.peak?.hour);
  if (slot) {
    const [day, hour] = slot.split(' ');
    tail.push([
      { text: i18nT('stats.helpers.periodMostOftenOn', { defaultValue: 'most often on ' }) },
      {
        text: i18nT('stats.helpers.periodDayAroundHour', {
          day,
          hour,
          defaultValue: '{{day}} around {{hour}}',
        }),
        strong: true,
      },
    ]);
  }
  const days = RANGE_DAYS[range];
  if (days && extras.activeDays) {
    tail.push([
      {
        text: i18nT('stats.helpers.periodDaysActive', {
          count: Math.min(extras.activeDays, days),
          days,
          defaultValue: '{{count}} of the {{days}} days',
        }),
        strong: true,
      },
      { text: i18nT('stats.helpers.periodDaysHadMusic', { defaultValue: ' had music in them' }) },
    ]);
  }
  tail.forEach((clause, index) => {
    const lead =
      index === 0
        ? ' '
        : index === tail.length - 1
          ? i18nT('stats.helpers.periodLeadAnd', { defaultValue: ', and ' })
          : i18nT('stats.helpers.periodLeadComma', { defaultValue: ', ' });
    const [first, ...rest] = clause;
    const text =
      index === 0 ? first.text.charAt(0).toUpperCase() + first.text.slice(1) : first.text;
    parts.push({ text: lead }, { ...first, text }, ...rest);
  });
  if (tail.length) parts.push({ text: '.' });
  return parts;
}

export function hasStatsData(overview: Partial<StatsOverview> | undefined): boolean {
  return (overview?.total_plays ?? 0) > 0;
}

export function formatCompactNumber(value: number | null | undefined): string {
  if (!value) return '0';
  if (value >= 1_000_000) return `${stripTrailingZero((value / 1_000_000).toFixed(1))}M`;
  if (value >= 1_000) return `${stripTrailingZero((value / 1_000).toFixed(1))}K`;
  return value.toLocaleString(dateLocale());
}

export function formatListeningTime(totalMs: number | null | undefined): string {
  if (!totalMs) return i18nT('stats.helpers.timeZero', { defaultValue: '0h' });
  const hours = Math.floor(totalMs / 3_600_000);
  const minutes = Math.floor((totalMs % 3_600_000) / 60_000);
  return hours > 0
    ? i18nT('stats.helpers.timeHoursMinutes', {
        hours,
        minutes,
        defaultValue: '{{hours}}h {{minutes}}m',
      })
    : i18nT('stats.helpers.timeMinutes', { minutes, defaultValue: '{{minutes}}m' });
}

export function formatTotalDuration(totalMs: number | null | undefined): string {
  if (!totalMs) return i18nT('stats.helpers.timeZero', { defaultValue: '0h' });
  return i18nT('stats.helpers.timeHours', {
    hours: Math.floor(totalMs / 3_600_000),
    defaultValue: '{{hours}}h',
  });
}

// the history stores utc as "YYYY-MM-DD HH:MM:SS". a bare stamp like that
// reads as local time in Date(), hours off for anyone not on utc
export function parsePlayedAt(dateStr: string): Date {
  const stamp = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(dateStr)
    ? `${dateStr.replace(' ', 'T')}Z`
    : dateStr;
  return new Date(stamp);
}

export function formatRelativePlayedAt(
  dateStr: string | null | undefined,
  now = Date.now(),
): string {
  if (!dateStr) return '';
  const diff = now - parsePlayedAt(dateStr).getTime();
  const minutes = Math.floor(diff / 60_000);
  if (minutes < 60)
    return i18nT('stats.helpers.playedMinutesAgo', { n: minutes, defaultValue: '{{n}}m ago' });
  const hours = Math.floor(minutes / 60);
  if (hours < 24)
    return i18nT('stats.helpers.playedHoursAgo', { n: hours, defaultValue: '{{n}}h ago' });
  const days = Math.floor(hours / 24);
  if (days < 30)
    return i18nT('stats.helpers.playedDaysAgo', { n: days, defaultValue: '{{n}}d ago' });
  return i18nT('stats.helpers.playedMonthsAgo', {
    n: Math.floor(days / 30),
    defaultValue: '{{n}}mo ago',
  });
}

const BYTE_UNITS = [
  { key: 'stats.helpers.bytesB', defaultValue: '{{size}} B' },
  { key: 'stats.helpers.bytesKb', defaultValue: '{{size}} KB' },
  { key: 'stats.helpers.bytesMb', defaultValue: '{{size}} MB' },
  { key: 'stats.helpers.bytesGb', defaultValue: '{{size}} GB' },
  { key: 'stats.helpers.bytesTb', defaultValue: '{{size}} TB' },
] as const;

export function formatBytes(value: number | null | undefined): string {
  if (!value || value <= 0) return i18nT('stats.helpers.bytesZero', { defaultValue: '0 B' });
  let index = 0;
  let next = value;
  while (next >= 1024 && index < BYTE_UNITS.length - 1) {
    next /= 1024;
    index += 1;
  }
  const unit = BYTE_UNITS[index];
  return i18nT(unit.key, {
    size: next.toFixed(next < 10 ? 2 : 1),
    defaultValue: unit.defaultValue,
  });
}

export function groupDbStorageTables(tables: StatsDbStorageTable[]): StatsDbStorageTable[] {
  const top = tables.slice(0, 8);
  const rest = tables.slice(8);
  const restSize = rest.reduce((sum, table) => sum + table.size, 0);
  return restSize > 0
    ? [
        ...top,
        { name: i18nT('stats.helpers.storageOther', { defaultValue: 'Other' }), size: restSize },
      ]
    : top;
}

export function formatDbStorageValue(size: number, method: string | null | undefined): string {
  if (method === 'dbstat') {
    if (size > 1_048_576)
      return i18nT('stats.helpers.dbValueMb', {
        size: (size / 1_048_576).toFixed(1),
        defaultValue: '{{size}} MB',
      });
    return i18nT('stats.helpers.dbValueKb', {
      size: Math.round(size / 1024),
      defaultValue: '{{size}} KB',
    });
  }
  return i18nT('stats.helpers.dbValueRows', {
    n: size.toLocaleString(dateLocale()),
    defaultValue: '{{n}} rows',
  });
}

export function getTopArtistBubbles(artists: StatsArtistRow[]) {
  const top = artists.slice(0, 5);
  const maxPlays = top[0]?.play_count || 1;

  return top.map((artist, index) => ({
    artist,
    percent: Math.round((artist.play_count / maxPlays) * 100),
    size: 44 + (4 - index) * 6,
  }));
}

function stripTrailingZero(value: string): string {
  return value.replace(/\.0$/, '');
}

/**
 * A stat's change against the equivalent previous period.
 *
 * The stats page printed totals with nothing to measure them against — "1,247
 * plays" says nothing about whether that is a lot. The delta is what turns a
 * trivia number into a signal.
 *
 * Returns null whenever a percentage would be a lie rather than a fact:
 *
 * - `previous` is null — the range is 'all', which has no period before it.
 * - `previous` is 0 — "up from nothing" has no honest percentage. Growth from
 *   0 to 5 is not 500%, it is not a ratio at all. The caller shows "new"
 *   instead of inventing ∞.
 * - either side is missing/NaN — a partial payload must not render a delta.
 *
 * Zero change returns a delta with pct 0 and direction 'flat' — "no change" is
 * a real answer and worth showing, unlike the cases above.
 */
export interface StatDelta {
  pct: number;
  direction: 'up' | 'down' | 'flat';
}

export function statDelta(
  current: number | undefined | null,
  previous: number | undefined | null,
): StatDelta | null {
  if (typeof current !== 'number' || !Number.isFinite(current)) return null;
  if (typeof previous !== 'number' || !Number.isFinite(previous)) return null;
  // Up from zero is not a percentage. Callers render "new".
  if (previous === 0) return null;

  const change = ((current - previous) / previous) * 100;
  if (!Number.isFinite(change)) return null;

  const pct = Math.round(Math.abs(change));
  // Round BEFORE deciding direction: a +0.4% change displays as "0%", and an
  // arrow next to "0%" reads as a rendering bug.
  if (pct === 0) return { pct: 0, direction: 'flat' };
  return { pct, direction: change > 0 ? 'up' : 'down' };
}

/** True when there is a previous period and it was empty — "new", not "+∞%". */
export function isNewSincePrevious(
  current: number | undefined | null,
  previous: number | undefined | null,
): boolean {
  return previous === 0 && typeof current === 'number' && current > 0;
}

// ── When you listen (stats P3) ───────────────────────────────────────────────

/** Sunday-first, matching SQLite's strftime('%w'). */
const WEEKDAY_REFERENCE_UTC = Date.UTC(2024, 0, 7); // 2024-01-07 is a Sunday
const DAY_MS = 86_400_000;

let weekdayLabelCache: { locale: string | undefined; labels: string[] } | null = null;

/**
 * Short weekday names, Sunday first, in the interface language.
 *
 * `Intl` names the days; the week starts on a Sunday so index 0 matches the
 * weekday numbers SQLite's strftime('%w') hands us.
 */
export function weekdayLabels(): string[] {
  // English keeps English weekday names whatever the browser runs in;
  // dateLocale() answers undefined for en so the rest of Intl follows the browser.
  const locale = dateLocale() ?? 'en-US';
  if (weekdayLabelCache && weekdayLabelCache.locale === locale) return weekdayLabelCache.labels;
  const formatter = new Intl.DateTimeFormat(locale, { weekday: 'short', timeZone: 'UTC' });
  const labels = Array.from({ length: 7 }, (_, index) =>
    formatter.format(new Date(WEEKDAY_REFERENCE_UTC + index * DAY_MS)),
  );
  weekdayLabelCache = { locale, labels };
  return labels;
}

/** One short weekday name (0 = Sunday), or undefined for an impossible day. */
export function weekdayLabel(index: number): string | undefined {
  if (!Number.isInteger(index)) return undefined;
  return weekdayLabels()[index];
}

/** "9pm", "12am", "1pm" — a heatmap axis nobody has to decode. */
export function formatHourLabel(hour: number): string {
  const h = ((hour % 24) + 24) % 24;
  if (h === 0) return i18nT('stats.helpers.hourMidnight', { defaultValue: '12am' });
  if (h === 12) return i18nT('stats.helpers.hourNoon', { defaultValue: '12pm' });
  const h24 = String(h).padStart(2, '0');
  return h < 12
    ? i18nT('stats.helpers.hourAm', { h, h24, defaultValue: '{{h}}am' })
    : i18nT('stats.helpers.hourPm', { h: h - 12, h24, defaultValue: '{{h}}pm' });
}

/**
 * Cell shade, 0..1, relative to the busiest cell.
 *
 * Relative and not absolute: an absolute scale makes every heatmap of a small
 * library look empty, and the question is "when do YOU listen", not "how do
 * you compare to someone else".
 *
 * A cell with ANY plays gets a visible floor — the difference between one play
 * and none is the most interesting one on the chart, and a linear ramp from 0
 * renders it invisible next to a peak of 300.
 */
export function heatIntensity(plays: number, peak: number): number {
  if (plays <= 0 || peak <= 0) return 0;
  const FLOOR = 0.18;
  return FLOOR + (1 - FLOOR) * Math.sqrt(plays / peak);
}

/** "Wed 9pm" — the one-line answer to when you listen most. */
export function formatPeakSlot(
  weekday: number | null | undefined,
  hour: number | null | undefined,
): string | null {
  if (typeof weekday !== 'number' || typeof hour !== 'number') return null;
  const day = weekdayLabel(weekday);
  if (!day) return null;
  return i18nT('stats.helpers.peakSlot', {
    day,
    hour: formatHourLabel(hour),
    defaultValue: '{{day}} {{hour}}',
  });
}
