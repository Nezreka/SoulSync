/**
 * Shows near you (core/discovery/nearby_shows.py): one area search, matched
 * against every artist the profile watches, owns, plays or is recommended.
 */

import { queryOptions } from '@tanstack/react-query';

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
    // a search that's running is asked again shortly
    refetchInterval: (q) => (q.state.data?.refreshing ? 15_000 : false),
    staleTime: 5 * 60_000,
  });

export function findPlaces(q: string): Promise<{ success: boolean; places?: Place[] }> {
  return readJson(apiClient.get('discover/shows/places', { searchParams: { q } }));
}

export function saveArea(
  area: (Place & { radius_km: number }) | null,
): Promise<{ success: boolean; area?: ShowArea | null; error?: string }> {
  return readJson(
    apiClient.put('discover/shows/area', {
      json: area ?? { area: null },
      throwHttpErrors: false,
    }),
  );
}

export const RADII = [25, 50, 80, 150, 250, 400];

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
