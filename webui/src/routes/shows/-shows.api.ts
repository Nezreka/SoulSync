/**
 * Upcoming concerts (core/discovery/nearby_shows.py): one area search,
 * matched against every artist the profile watches, owns, plays or is
 * recommended. Discover's shelf and the full page (/shows) read the same
 * query, so they never disagree and never fetch twice.
 */

import { type QueryClient, queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

export type ShowReason = 'watchlist' | 'library' | 'listened' | 'recommended';

export const REASON_LABELS: Record<ShowReason, string> = {
  watchlist: 'On your watchlist',
  library: 'In your library',
  listened: 'You play them',
  recommended: 'Recommended',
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

/** '2026-12-10' -> { day: '10', month: 'Dec', weekday: 'Thu' } (the date as written, no time zone shift) */
export function dateParts(date: string): { day: string; month: string; weekday: string } {
  const [y, m, d] = date.split('-').map(Number);
  const dt = new Date(Date.UTC(y, (m || 1) - 1, d || 1));
  return {
    day: String(d || ''),
    month: dt.toLocaleString('en', { month: 'short', timeZone: 'UTC' }),
    weekday: dt.toLocaleString('en', { weekday: 'short', timeZone: 'UTC' }),
  };
}

/** shows grouped by month, in order: [['December 2026', shows], ...] */
export function byMonth(shows: Show[]): [string, Show[]][] {
  const out = new Map<string, Show[]>();
  for (const s of shows) {
    const [y, m] = s.date.split('-').map(Number);
    const label = new Date(Date.UTC(y, (m || 1) - 1, 1)).toLocaleString('en', {
      month: 'long',
      year: 'numeric',
      timeZone: 'UTC',
    });
    out.set(label, [...(out.get(label) ?? []), s]);
  }
  return [...out];
}
