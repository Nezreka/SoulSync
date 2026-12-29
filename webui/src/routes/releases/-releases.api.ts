/**
 * The music release calendar's data: GET /api/library/v2/release-calendar
 * (core/library2/release_calendar.py), refreshed by a daily MusicBrainz sweep
 * (core/library2/release_sweep.py).
 */

import { keepPreviousData, queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import type { AcqState, CalendarRelease } from '../calendar/-calendar.types';

export type ReleaseScope = 'all' | 'watchlist';

export interface ReleasesPayload {
  success?: boolean;
  error?: string;
  today: string;
  start: string;
  end: string;
  days: number;
  scope: ReleaseScope;
  total: number;
  counts: Partial<Record<CalendarRelease['state'], number>>;
  releases: Omit<CalendarRelease, 'acq'>[];
  sweep?: { swept_at: string | null; running: boolean; last_error: string | null };
}

export const RELEASES_QUERY_KEY = ['music-releases'] as const;

const ACQ: Record<CalendarRelease['state'], AcqState> = {
  owned: 'owned',
  wanted: 'wanted',
  upcoming: 'unaired',
  missing: 'missing',
};

/** the server's release with the calendar's state on it */
export function withAcq(r: Omit<CalendarRelease, 'acq'>): CalendarRelease {
  return { ...r, acq: ACQ[r.state] ?? 'missing' };
}

/** while a sweep runs the page asks again often, to show what it found */
export function releasesPoll(data: ReleasesPayload | undefined): number {
  return data?.sweep?.running ? 15_000 : 10 * 60_000;
}

export function releasesQueryOptions(
  profileId: number,
  p: { start: string; days: number; scope: ReleaseScope },
) {
  return queryOptions({
    queryKey: [...RELEASES_QUERY_KEY, profileId, p.start, p.days, p.scope] as const,
    queryFn: () =>
      readJson<ReleasesPayload>(
        apiClient.get('library/v2/release-calendar', {
          searchParams: { start: p.start, days: p.days, scope: p.scope },
          timeout: 30_000,
        }),
      ),
    placeholderData: keepPreviousData,
    refetchOnWindowFocus: true,
    refetchInterval: (q) => releasesPoll(q.state.data),
  });
}

export function refreshReleases(): Promise<{ success?: boolean; started?: boolean }> {
  return readJson(apiClient.post('library/v2/release-calendar/refresh'));
}

/** want an announced release only musicbrainz has: the library files it first */
export function wantAnnounced(
  releaseGroupMbid: string,
): Promise<{ success?: boolean; error?: string }> {
  return readJson(
    apiClient.post('library/v2/release-calendar/want', {
      json: { release_group_mbid: releaseGroupMbid },
    }),
  );
}

/** want a release the library knows (monitor it): the wishlist gets it, on
 *  release day for one that isn't out yet */
export function setReleaseWanted(
  albumId: number,
  wanted: boolean,
): Promise<{ success?: boolean; error?: string }> {
  return readJson(
    apiClient.post(`library/v2/albums/${albumId}/monitor`, { json: { monitored: wanted } }),
  );
}
