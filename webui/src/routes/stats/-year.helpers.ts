import { dateLocale, t as i18nT } from '@/i18n';

import type { YearDay, YearInListening, YearSlideKind } from './-year.types';

/**
 * Pure core for the Year in Listening story.
 *
 * The one idea holding this file together: a Wrapped earns its format from a
 * SEQUENCE OF SINGLE-IDEA MOMENTS. That only works if every moment has
 * something to say — an empty slide is worse than a shorter story, because it
 * breaks the promise that each screen is worth advancing to. So the slide list
 * is DERIVED from the data rather than fixed, and every "is there anything
 * here" decision lives in `buildYearSlides` where it can be tested, not
 * scattered through JSX as `{x && <Slide/>}`.
 */

/** Minutes as the unit people actually feel. 1,440 minutes is a day. */
export function minutesToDays(minutes: number): number {
  if (!Number.isFinite(minutes) || minutes <= 0) return 0;
  return Math.round((minutes / 1440) * 10) / 10;
}

/**
 * "12,480 minutes" / "8.7 days" — whichever is the more legible at this size.
 *
 * Under a day, "0.3 days" is a worse sentence than the minute count it came
 * from, so the crossover is deliberate rather than a formatting preference.
 */
export function describeListeningTime(minutes: number): string {
  if (!Number.isFinite(minutes) || minutes <= 0)
    return i18nT('stats.year.helpers.timeZero', { defaultValue: '0 minutes' });
  const days = minutesToDays(minutes);
  if (days < 1) {
    const rounded = Math.round(minutes);
    return i18nT('stats.year.helpers.timeMinutes', {
      count: rounded,
      n: rounded.toLocaleString(dateLocale()),
      defaultValue: '{{n}} minutes',
    });
  }
  return i18nT('stats.year.helpers.timeDays', {
    count: days,
    n: days.toLocaleString(dateLocale()),
    defaultValue_one: '{{n}} day',
    defaultValue_other: '{{n}} days',
  });
}

/** Bar height as a fraction of the tallest month, with a visible floor. */
export function monthBarHeight(plays: number, peak: number): number {
  if (!Number.isFinite(plays) || !Number.isFinite(peak)) return 0;
  if (plays <= 0 || peak <= 0) return 0;
  const FLOOR = 0.06;
  return FLOOR + (1 - FLOOR) * (plays / peak);
}

/** The busiest month's play count — the scale every bar is drawn against. */
export function peakMonthPlays(year: Pick<YearInListening, 'months'>): number {
  return (year.months ?? []).reduce((max, m) => (m.plays > max ? m.plays : max), 0);
}

/** '2026-05-20' -> 'Wednesday, 20 May'. Parsed as LOCAL, not UTC. */
export function formatStoryDate(iso: string | null | undefined): string | null {
  if (!iso) return null;
  // `new Date('2026-05-20')` is parsed as UTC and renders as the 19th west of
  // Greenwich. played_at is local wall-clock, so the parts are split by hand.
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso));
  if (!match) return null;
  const [, y, m, d] = match;
  const date = new Date(Number(y), Number(m) - 1, Number(d));
  if (Number.isNaN(date.getTime())) return null;
  return date.toLocaleDateString(dateLocale(), {
    weekday: 'long',
    day: 'numeric',
    month: 'long',
  });
}

/** 22 -> '10pm'. Hour 0 is midnight, not "missing". */
export function formatHour(hour: number | null | undefined): string | null {
  if (hour === null || hour === undefined) return null;
  if (!Number.isInteger(hour) || hour < 0 || hour > 23) return null;
  if (hour === 0) return i18nT('stats.year.helpers.hourMidnight', { defaultValue: 'midnight' });
  if (hour === 12) return i18nT('stats.year.helpers.hourNoon', { defaultValue: 'noon' });
  const twelve = hour % 12;
  const h24 = String(hour).padStart(2, '0');
  return hour < 12
    ? i18nT('stats.year.helpers.hourAm', { h: twelve, h24, defaultValue: '{{h}}am' })
    : i18nT('stats.year.helpers.hourPm', { h: twelve, h24, defaultValue: '{{h}}pm' });
}

/**
 * The slides this particular year can actually fill.
 *
 * `opening` and `card` always appear — they are the frame. Everything between
 * has to earn its place:
 *
 * - no plays at all → just the opening, which says so
 * - no month has a single play → no month strip (twelve empty bars is not a chart)
 * - fewer than two artists → no countdown (a "top 5" of one is a list of one)
 * - no albums resolved → no album wall (it is an artwork slide; with nothing
 *   to show it is four grey squares)
 * - nothing first played inside the window → no discoveries slide
 * - no peak day AND no top hour → no 'when' slide
 */
export function buildYearSlides(year: YearInListening | null | undefined): YearSlideKind[] {
  if (!year) return ['opening'];
  const slides: YearSlideKind[] = ['opening'];
  if (!year.has_data || (year.totals?.plays ?? 0) <= 0) return slides;

  slides.push('totals');

  if (peakMonthPlays(year) > 0) slides.push('months');

  const artists = year.top_artists ?? [];
  if ((year.artist_sprint ?? []).length >= 2 && artists.length >= 2) {
    slides.push('artist-sprint');
  }
  if (artists.length >= 1) slides.push('top-artist');
  if (artists.length >= 2) slides.push('artist-countdown');
  if (artists.length >= 3 && artists.some((a) => Boolean(a.top_track))) {
    slides.push('trading-cards');
  }

  if ((year.top_albums ?? []).length >= 1) slides.push('top-albums');
  const tracks = year.top_tracks ?? [];
  if (tracks.length >= 3 && Array.isArray(year.artist_sprint)) {
    slides.push('song-quiz');
  }
  if (tracks.length >= 1) slides.push('top-track');
  if (tracks.length >= 2) slides.push('song-countdown');
  if ((year.top_genres ?? []).length >= 1) slides.push('top-genre');
  if ((year.decades ?? []).length >= 1 || Boolean(year.intro_track)) {
    slides.push('listening-age');
  }
  if ((year.discoveries ?? []).length >= 1) slides.push('discoveries');
  // a streak of one day is just a day with music
  if ((year.streak?.days ?? 0) >= 2) slides.push('streak');

  // the busiest day has its own slide once the payload says who led it;
  // a year cached before that keeps the old combined 'when' slide
  const hasPeakDay = Boolean(year.peak_day?.date);
  const hasHour = year.top_hour?.hour !== null && year.top_hour?.hour !== undefined;
  const ownDaySlide = hasPeakDay && Array.isArray(year.days);
  if (ownDaySlide) slides.push('busiest-day');
  if ((year.days ?? []).length >= 1) slides.push('calendar');
  if (hasHour || (hasPeakDay && !ownDaySlide)) slides.push('when');
  if (Array.isArray(year.hours)) {
    slides.push('listening-place');
    slides.push('sound-status');
    slides.push('year-book');
    slides.push('persona');
  }
  if (Array.isArray(year.hours) && tracks.length >= 2) slides.push('receipt');

  slides.push('card');
  return slides;
}

// ── the calendar ─────────────────────────────────────────────────────────────

export interface CalendarCell {
  date: string;
  plays: number;
  /** 0 = nothing played, 1..4 = how much, against the year's busiest day */
  level: 0 | 1 | 2 | 3 | 4;
  /** false for the padding days before the window opens or after today */
  inYear: boolean;
}

export interface YearCalendar {
  /** columns of seven days, Monday first */
  weeks: CalendarCell[][];
  /** the week a month starts in, for the labels along the top */
  months: { week: number; label: string }[];
  max: number;
}

function isoDay(d: Date): string {
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${y}-${m}-${day}`;
}

function parseDay(iso: string): Date | null {
  const match = /^(\d{4})-(\d{2})-(\d{2})/.exec(iso ?? '');
  if (!match) return null;
  return new Date(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
}

/** How full a day's square is: quarters of the busiest day, never 0 for a play. */
export function calendarLevel(plays: number, max: number): CalendarCell['level'] {
  if (!Number.isFinite(plays) || plays <= 0 || max <= 0) return 0;
  const ratio = plays / max;
  if (ratio <= 0.25) return 1;
  if (ratio <= 0.5) return 2;
  if (ratio <= 0.75) return 3;
  return 4;
}

/**
 * Every day from `start` to `end` laid out as weeks, the way a contribution
 * calendar is. Days are local calendar days (parsed by hand, never as UTC).
 */
export function buildCalendar(days: YearDay[], start: string, end: string): YearCalendar {
  const from = parseDay(start);
  const to = parseDay(end);
  if (!from || !to || to < from) return { weeks: [], months: [], max: 0 };
  const plays = new Map((days ?? []).map((d) => [d.date, d.plays]));
  const max = (days ?? []).reduce((m, d) => (d.plays > m ? d.plays : m), 0);
  const cursor = new Date(from);
  // back to the Monday of the first week
  cursor.setDate(cursor.getDate() - ((cursor.getDay() + 6) % 7));
  const weeks: CalendarCell[][] = [];
  const months: YearCalendar['months'] = [];
  let lastMonth = -1;
  while (cursor <= to) {
    const week: CalendarCell[] = [];
    for (let i = 0; i < 7; i++) {
      const date = isoDay(cursor);
      const inYear = cursor >= from && cursor <= to;
      const n = inYear ? (plays.get(date) ?? 0) : 0;
      if (inYear && cursor.getDate() === 1 && cursor.getMonth() !== lastMonth) {
        months.push({
          week: weeks.length,
          label: cursor.toLocaleDateString(dateLocale(), { month: 'short' }),
        });
        lastMonth = cursor.getMonth();
      }
      week.push({ date, plays: n, level: calendarLevel(n, max), inYear });
      cursor.setDate(cursor.getDate() + 1);
    }
    weeks.push(week);
  }
  return { weeks, months, max };
}

/** '62%' of plays, rounded, for the genre slide. */
export function sharePercent(share: number): string {
  if (!Number.isFinite(share) || share <= 0) return '0%';
  return `${Math.max(1, Math.round(share * 100))}%`;
}
