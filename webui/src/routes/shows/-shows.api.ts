/**
 * Upcoming concerts (core/discovery/nearby_shows.py): one area search,
 * matched against every artist the profile watches, owns, plays or is
 * recommended. Discover's shelf and the full page (/shows) read the same
 * query, so they never disagree and never fetch twice.
 */

import { type QueryClient, queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

export type ShowReason = 'watchlist' | 'library' | 'listened' | 'recommended';

export const REASON_LABELS: Record<ShowReason, string> = {
  get watchlist() {
    return i18nT('shows.reason.watchlist', { defaultValue: 'On your watchlist' });
  },
  get library() {
    return i18nT('shows.reason.library', { defaultValue: 'In your library' });
  },
  get listened() {
    return i18nT('shows.reason.listened', { defaultValue: 'You play them' });
  },
  get recommended() {
    return i18nT('shows.reason.recommended', { defaultValue: 'Recommended' });
  },
};

export interface ShowArea {
  label: string;
  lat: number;
  lon: number;
  radius_km: number;
  country_code?: string;
}

export interface Show {
  id: string;
  date: string;
  datetime: string;
  title: string;
  venue: string;
  city: string;
  region?: string;
  km: number | null;
  url: string;
  image?: string | null;
  artist_name: string;
  reason: ShowReason;
  artists: { name: string; reason: ShowReason }[];
}

export interface ShowsPayload {
  success: boolean;
  area: ShowArea | null;
  configured: boolean;
  shows: Show[];
  fetched_at?: number | null;
  error?: string | null;
  refreshing?: boolean;
  events_in_area?: number;
}

export interface Place {
  label: string;
  lat: number;
  lon: number;
  country_code: string;
}

export const SHOWS_KEY = ['shows'] as const;

export const showsQuery = () =>
  queryOptions({
    queryKey: SHOWS_KEY,
    queryFn: () => readJson<ShowsPayload>(apiClient.get('discover/shows')),
    // a search that's running is asked again shortly (one takes a second or two)
    refetchInterval: (q) => (q.state.data?.refreshing ? 3_000 : false),
    staleTime: 5 * 60_000,
  });

export function findPlaces(q: string): Promise<{ success: boolean; places?: Place[] }> {
  return readJson(apiClient.get('discover/shows/places', { searchParams: { q } }));
}

export interface SaveAreaResult {
  success: boolean;
  area?: ShowArea | null;
  /** false when there's no Ticketmaster key */
  configured?: boolean;
  /** true when the area's search started (or was already running) */
  refreshing?: boolean;
  error?: string;
}

export function saveArea(area: (Place & { radius_km: number }) | null): Promise<SaveAreaResult> {
  return readJson(
    apiClient.put('discover/shows/area', {
      json: area ?? { area: null },
      throwHttpErrors: false,
    }),
  );
}

/** search the area again now (the retry after Ticketmaster failed) */
export function refreshShows(): Promise<{ success: boolean; started?: boolean; error?: string }> {
  return readJson(apiClient.post('discover/shows/refresh', { throwHttpErrors: false }));
}

/**
 * a saved area shows at once: the page leaves the picker and says it's
 * searching, instead of keeping the picker up until the next read answers
 * (boulder typed his zip, picked Medford and "nothing happened")
 */
export function applySavedArea(qc: QueryClient, res: SaveAreaResult): void {
  const area = res.area ?? null;
  qc.setQueryData<ShowsPayload>(SHOWS_KEY, (old) => ({
    success: true,
    ...old,
    area,
    configured: res.configured ?? old?.configured ?? true,
    ...(area
      ? {
          // a new place or radius: the old list was for somewhere else
          shows: sameArea(old?.area, area) ? (old?.shows ?? []) : [],
          events_in_area: sameArea(old?.area, area) ? old?.events_in_area : undefined,
          fetched_at: sameArea(old?.area, area) ? old?.fetched_at : null,
          refreshing: res.refreshing ?? old?.refreshing ?? false,
          error: sameArea(old?.area, area) ? old?.error : null,
        }
      : { shows: [], refreshing: false, error: null }),
  }));
  void qc.invalidateQueries({ queryKey: SHOWS_KEY });
  // the inbox (and Discover's poster) follow the area too
  void qc.invalidateQueries({ queryKey: ['discover', 'inbox'] });
}

function sameArea(a: ShowArea | null | undefined, b: ShowArea): boolean {
  return !!a && a.lat === b.lat && a.lon === b.lon && a.radius_km === b.radius_km;
}

export const RADII = [25, 50, 80, 150, 250, 400];

/** the next radius out, for "look further", or null at the edge */
export function widerRadius(km: number): number | null {
  return RADII.find((r) => r > km) ?? null;
}

/** where the Ticketmaster key goes */
export const KEY_SETTINGS_PATH = '/settings?tab=connections&view=services&open=concerts';

/** artists you watch or own: highlighted, and first */
export const YOURS: ShowReason[] = ['watchlist', 'library'];

export function isYours(show: Show): boolean {
  return YOURS.includes(show.reason);
}

/** your artists' shows first, then the rest, each by date */
export function yoursFirst(shows: Show[]): Show[] {
  return [...shows.filter(isYours), ...shows.filter((s) => !isYours(s))];
}

/** the place's first part: 'Medford, Oregon, United States' -> 'Medford' */
export function placeName(label: string): string {
  return label.split(',')[0]?.trim() || label;
}

export type ShowsState =
  | 'loading'
  | 'no-area'
  | 'no-key'
  | 'searching'
  | 'failed'
  | 'none'
  | 'list';

/** what the page should say right now. every state is a visible one */
export function showsState(data: ShowsPayload | undefined): ShowsState {
  if (!data) return 'loading';
  if (!data.area) return 'no-area';
  if (!data.configured) return 'no-key';
  if (data.shows.length) return 'list';
  if (data.refreshing) return 'searching';
  // never searched yet (the first read after saving lands before the search)
  if (!data.fetched_at && !data.error) return 'searching';
  if (data.error && !data.events_in_area) return 'failed';
  return 'none';
}

/** one show as a calendar file */
export function showIcsHref(id: string): string {
  return `/api/discover/shows.ics?id=${encodeURIComponent(id)}`;
}

/** a short month name for a date ('Dec'), 1 = January */
function shortMonth(month: number): string {
  switch (month) {
    case 1:
      return i18nT('shows.date.monthShortJan', { defaultValue: 'Jan' });
    case 2:
      return i18nT('shows.date.monthShortFeb', { defaultValue: 'Feb' });
    case 3:
      return i18nT('shows.date.monthShortMar', { defaultValue: 'Mar' });
    case 4:
      return i18nT('shows.date.monthShortApr', { defaultValue: 'Apr' });
    case 5:
      return i18nT('shows.date.monthShortMay', { defaultValue: 'May' });
    case 6:
      return i18nT('shows.date.monthShortJun', { defaultValue: 'Jun' });
    case 7:
      return i18nT('shows.date.monthShortJul', { defaultValue: 'Jul' });
    case 8:
      return i18nT('shows.date.monthShortAug', { defaultValue: 'Aug' });
    case 9:
      return i18nT('shows.date.monthShortSep', { defaultValue: 'Sep' });
    case 10:
      return i18nT('shows.date.monthShortOct', { defaultValue: 'Oct' });
    case 11:
      return i18nT('shows.date.monthShortNov', { defaultValue: 'Nov' });
    case 12:
      return i18nT('shows.date.monthShortDec', { defaultValue: 'Dec' });
    default:
      return '';
  }
}

/** a long month name ('December'), 1 = January */
function longMonth(month: number): string {
  switch (month) {
    case 1:
      return i18nT('shows.date.monthLongJanuary', { defaultValue: 'January' });
    case 2:
      return i18nT('shows.date.monthLongFebruary', { defaultValue: 'February' });
    case 3:
      return i18nT('shows.date.monthLongMarch', { defaultValue: 'March' });
    case 4:
      return i18nT('shows.date.monthLongApril', { defaultValue: 'April' });
    case 5:
      return i18nT('shows.date.monthLongMay', { defaultValue: 'May' });
    case 6:
      return i18nT('shows.date.monthLongJune', { defaultValue: 'June' });
    case 7:
      return i18nT('shows.date.monthLongJuly', { defaultValue: 'July' });
    case 8:
      return i18nT('shows.date.monthLongAugust', { defaultValue: 'August' });
    case 9:
      return i18nT('shows.date.monthLongSeptember', { defaultValue: 'September' });
    case 10:
      return i18nT('shows.date.monthLongOctober', { defaultValue: 'October' });
    case 11:
      return i18nT('shows.date.monthLongNovember', { defaultValue: 'November' });
    case 12:
      return i18nT('shows.date.monthLongDecember', { defaultValue: 'December' });
    default:
      return '';
  }
}

/** a short weekday name for a date ('Thu'), 0 = Sunday */
function shortWeekday(weekday: number): string {
  switch (weekday) {
    case 0:
      return i18nT('shows.date.weekdaySun', { defaultValue: 'Sun' });
    case 1:
      return i18nT('shows.date.weekdayMon', { defaultValue: 'Mon' });
    case 2:
      return i18nT('shows.date.weekdayTue', { defaultValue: 'Tue' });
    case 3:
      return i18nT('shows.date.weekdayWed', { defaultValue: 'Wed' });
    case 4:
      return i18nT('shows.date.weekdayThu', { defaultValue: 'Thu' });
    case 5:
      return i18nT('shows.date.weekdayFri', { defaultValue: 'Fri' });
    case 6:
      return i18nT('shows.date.weekdaySat', { defaultValue: 'Sat' });
    default:
      return '';
  }
}

/** '2026-12-10' -> { day: '10', month: 'Dec', weekday: 'Thu' } (the date as written, no time zone shift) */
export function dateParts(date: string): { day: string; month: string; weekday: string } {
  const [y, m, d] = date.split('-').map(Number);
  const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
  return {
    day: String(d || ''),
    month: shortMonth(m || 1),
    weekday: shortWeekday(dt.getUTCDay()),
  };
}

/** shows grouped by month, in order: [['December 2026', shows], ...] */
export function byMonth(shows: Show[]): [string, Show[]][] {
  const out = new Map<string, Show[]>();
  for (const s of shows) {
    const [y, m] = s.date.split('-').map(Number);
    const label = i18nT('shows.date.monthYear', {
      month: longMonth(m || 1),
      year: String(y),
      defaultValue: '{{month}} {{year}}',
    });
    out.set(label, [...(out.get(label) ?? []), s]);
  }
  return [...out];
}
