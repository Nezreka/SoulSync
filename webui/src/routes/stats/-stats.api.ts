import { queryOptions, type QueryClient } from '@tanstack/react-query';
import { HTTPError } from 'ky';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type { SpotifyHistorySummary, SpotifyPlayRow } from './-spotify-history';
import type {
  ListeningStatsStatus,
  LastfmListeningImportStatus,
  ListenbrainzListeningImportStatus,
  StatsCachedPayload,
  StatsDbStoragePayload,
  StatsLibraryDiskUsagePayload,
  StatsListeningEventsFilter,
  StatsListeningEventsPayload,
  StatsRange,
  StatsResolveTrackPayload,
  StatsStreamTrackPayload,
} from './-stats.types';

import { EMPTY_STATS_PAYLOAD } from './-stats.helpers';

export const STATS_QUERY_KEY = ['stats'] as const;

const NO_STATS_YET_PATTERNS = [
  /not synced/i,
  /no listening stats/i,
  /no cached stats/i,
  /cache miss/i,
  /stats cache.*(missing|empty|not found)/i,
] as const;

function isNoStatsYetMessage(message: string | undefined): boolean {
  if (!message) return false;
  return NO_STATS_YET_PATTERNS.some((pattern) => pattern.test(message));
}

function getEmptyStatsPayload(): StatsCachedPayload {
  return {
    success: true,
    ...EMPTY_STATS_PAYLOAD,
  };
}

export async function fetchStatsCached(range: StatsRange): Promise<StatsCachedPayload> {
  try {
    const payload = await readJson<StatsCachedPayload>(
      apiClient.get('stats/cached', {
        searchParams: { range },
      }),
    );
    if (!payload.success) {
      if (isNoStatsYetMessage(payload.error)) {
        return getEmptyStatsPayload();
      }
      throw new Error(
        payload.error ||
          i18nT('stats.api.loadListeningStatsFailed', {
            defaultValue: 'Failed to load listening stats',
          }),
      );
    }
    return payload;
  } catch (error) {
    if (error instanceof HTTPError && isNoStatsYetMessage(error.message)) {
      return getEmptyStatsPayload();
    }
    throw error;
  }
}

export async function fetchListeningStatsStatus(): Promise<ListeningStatsStatus> {
  return await readJson<ListeningStatsStatus>(apiClient.get('listening-stats/status'));
}

export async function fetchLastfmListeningImportStatus(): Promise<LastfmListeningImportStatus> {
  return await readJson<LastfmListeningImportStatus>(
    apiClient.get('lastfm/listening-import/status'),
  );
}

export async function fetchListenbrainzListeningImportStatus(): Promise<ListenbrainzListeningImportStatus> {
  return await readJson<ListenbrainzListeningImportStatus>(
    apiClient.get('listenbrainz/listening-import/status'),
  );
}

export async function fetchStatsDbStorage(): Promise<StatsDbStoragePayload> {
  const payload = await readJson<StatsDbStoragePayload>(apiClient.get('stats/db-storage'));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.loadDbStorageFailed', {
          defaultValue: 'Failed to load database storage',
        }),
    );
  }
  return payload;
}

export async function fetchStatsLibraryDiskUsage(): Promise<StatsLibraryDiskUsagePayload> {
  const payload = await readJson<StatsLibraryDiskUsagePayload>(
    apiClient.get('stats/library-disk-usage'),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.loadDiskUsageFailed', {
          defaultValue: 'Failed to load library disk usage',
        }),
    );
  }
  return payload;
}

export async function triggerListeningStatsSync(): Promise<void> {
  const payload = await readJson<{ success: boolean; error?: string }>(
    apiClient.post('listening-stats/sync'),
  );
  if (!payload.success) {
    throw new Error(
      payload.error || i18nT('stats.api.syncFailed', { defaultValue: 'Sync failed' }),
    );
  }
}

export async function runLastfmListeningImport(
  username?: string,
): Promise<LastfmListeningImportStatus> {
  const payload = await readJson<LastfmListeningImportStatus>(
    apiClient.post('lastfm/listening-import/run', {
      json: { username: username?.trim() || undefined, enabled: true },
    }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.lastfmImportFailed', { defaultValue: 'Last.fm import failed' }),
    );
  }
  return payload;
}

export async function runListenbrainzListeningImport(
  username?: string,
): Promise<ListenbrainzListeningImportStatus> {
  const payload = await readJson<ListenbrainzListeningImportStatus>(
    apiClient.post('listenbrainz/listening-import/run', {
      json: { username: username?.trim() || undefined, enabled: true },
    }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.listenbrainzImportFailed', { defaultValue: 'ListenBrainz import failed' }),
    );
  }
  return payload;
}

export async function cancelListenbrainzListeningImport(): Promise<ListenbrainzListeningImportStatus> {
  return await readJson<ListenbrainzListeningImportStatus>(
    apiClient.post('listenbrainz/listening-import/cancel'),
  );
}

export async function fetchStatsListeningEvents(
  range: StatsRange,
  filter: StatsListeningEventsFilter,
): Promise<StatsListeningEventsPayload> {
  const searchParams: Record<string, string> = {
    range,
    type: filter.type,
    limit: '100',
  };
  if (filter.type === 'date') {
    searchParams.date = filter.date;
  } else if (filter.type === 'weekday_hour') {
    searchParams.weekday = String(filter.weekday);
    searchParams.hour = String(filter.hour);
  } else {
    searchParams.hour = String(filter.hour);
  }
  const payload = await readJson<StatsListeningEventsPayload>(
    apiClient.get('stats/listening-events', { searchParams, timeout: 30_000 }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.loadListeningDetailsFailed', {
          defaultValue: 'Failed to load listening details',
        }),
    );
  }
  return payload;
}

export async function resolveStatsTrack(
  title: string,
  artist: string,
): Promise<StatsResolveTrackPayload['track'] | null> {
  const payload = await readJson<StatsResolveTrackPayload>(
    apiClient.post('stats/resolve-track', {
      json: { title, artist },
    }),
  );
  if (!payload.success) return null;
  return payload.track ?? null;
}

export async function streamStatsTrack(
  title: string,
  artist: string,
  album: string,
): Promise<Record<string, unknown> | null> {
  const payload = await readJson<StatsStreamTrackPayload>(
    apiClient.post('enhanced-search/stream-track', {
      json: {
        track_name: title,
        artist_name: artist,
        album_name: album,
        duration_ms: 0,
      },
    }),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('stats.api.trackNotFound', {
          defaultValue: 'Track not found in library or any source',
        }),
    );
  }
  return payload.result ?? null;
}

export function statsCachedQueryOptions(range: StatsRange) {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'cached', range],
    queryFn: () => fetchStatsCached(range),
  });
}

export function listeningStatsStatusQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'listening-status'],
    queryFn: fetchListeningStatsStatus,
  });
}

export function lastfmListeningImportStatusQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'lastfm-import'],
    queryFn: fetchLastfmListeningImportStatus,
  });
}

export function listenbrainzListeningImportStatusQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'listenbrainz-import'],
    queryFn: fetchListenbrainzListeningImportStatus,
  });
}

// ── Spotify streaming history (privacy export, parsed in the browser) ──────

type SpotifyHistoryResponse = SpotifyHistorySummary & { success: boolean; error?: string };

export type SpotifyBatchResult = {
  success: boolean;
  error?: string;
  received: number;
  kept: number;
  added: number;
  merged: number;
};

function checked(payload: SpotifyHistoryResponse): SpotifyHistorySummary {
  if (!payload.success)
    throw new Error(
      payload.error ||
        i18nT('stats.api.spotifyHistoryFailed', {
          defaultValue: 'Spotify history request failed',
        }),
    );
  return payload;
}

export async function fetchSpotifyHistory(): Promise<SpotifyHistorySummary> {
  return checked(await readJson<SpotifyHistoryResponse>(apiClient.get('listening-import/spotify')));
}

export async function sendSpotifyHistoryBatch(
  rows: SpotifyPlayRow[],
  includeInStats: boolean,
): Promise<SpotifyBatchResult> {
  const payload = await readJson<SpotifyBatchResult>(
    apiClient.post('listening-import/spotify/batch', {
      json: { rows, include_in_stats: includeInStats },
    }),
  );
  if (!payload.success)
    throw new Error(
      payload.error ||
        i18nT('stats.api.sendPlaysFailed', { defaultValue: 'Could not send these plays' }),
    );
  return payload;
}

export async function finishSpotifyHistoryImport(): Promise<SpotifyHistorySummary> {
  return checked(
    await readJson<SpotifyHistoryResponse>(apiClient.post('listening-import/spotify/finish')),
  );
}

export async function setSpotifyHistoryInStats(include: boolean): Promise<SpotifyHistorySummary> {
  return checked(
    await readJson<SpotifyHistoryResponse>(
      apiClient.post('listening-import/spotify/settings', {
        json: { include_in_stats: include },
      }),
    ),
  );
}

export async function removeSpotifyHistory(): Promise<number> {
  const payload = await readJson<{ success: boolean; error?: string; removed?: number }>(
    apiClient.delete('listening-import/spotify'),
  );
  if (!payload.success)
    throw new Error(
      payload.error ||
        i18nT('stats.api.removeImportFailed', { defaultValue: 'Could not remove the import' }),
    );
  return payload.removed ?? 0;
}

export function spotifyHistoryQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'spotify-history'],
    queryFn: fetchSpotifyHistory,
  });
}

// ── YouTube Music history (google takeout, parsed in the browser) ─────────
// the same calls as spotify's, on the youtube import

export type HistorySource = 'spotify' | 'youtube';

export async function fetchHistory(source: HistorySource): Promise<SpotifyHistorySummary> {
  return checked(
    await readJson<SpotifyHistoryResponse>(apiClient.get(`listening-import/${source}`)),
  );
}

export async function sendHistoryBatch(
  source: HistorySource,
  rows: unknown[],
  includeInStats: boolean,
): Promise<SpotifyBatchResult> {
  const payload = await readJson<SpotifyBatchResult>(
    apiClient.post(`listening-import/${source}/batch`, {
      json: { rows, include_in_stats: includeInStats },
    }),
  );
  if (!payload.success)
    throw new Error(
      payload.error ||
        i18nT('stats.api.sendPlaysFailed', { defaultValue: 'Could not send these plays' }),
    );
  return payload;
}

export async function finishHistoryImport(source: HistorySource): Promise<SpotifyHistorySummary> {
  return checked(
    await readJson<SpotifyHistoryResponse>(apiClient.post(`listening-import/${source}/finish`)),
  );
}

export async function setHistoryInStats(
  source: HistorySource,
  include: boolean,
): Promise<SpotifyHistorySummary> {
  return checked(
    await readJson<SpotifyHistoryResponse>(
      apiClient.post(`listening-import/${source}/settings`, {
        json: { include_in_stats: include },
      }),
    ),
  );
}

export async function removeHistory(source: HistorySource): Promise<number> {
  const payload = await readJson<{ success: boolean; error?: string; removed?: number }>(
    apiClient.delete(`listening-import/${source}`),
  );
  if (!payload.success)
    throw new Error(
      payload.error ||
        i18nT('stats.api.removeImportFailed', { defaultValue: 'Could not remove the import' }),
    );
  return payload.removed ?? 0;
}

export function historyQueryOptions(source: HistorySource) {
  return source === 'spotify'
    ? spotifyHistoryQueryOptions()
    : queryOptions({
        queryKey: [...STATS_QUERY_KEY, 'youtube-history'],
        queryFn: () => fetchHistory('youtube'),
      });
}

const REPORT_REFRESH_MS = 3000;
// asks in a row while the server still says refreshing. the server ends a
// pass (stored or failed) and stops saying so, but a pass that hangs must not
// keep the page polling forever (review 5 W3-TU-2)
export const REPORT_MAX_POLLS = 40;

interface ReportQueryState {
  state: {
    data?: { refreshing?: boolean };
    status?: string;
    dataUpdatedAt?: number;
  };
}

const reportStreaks = new WeakMap<object, { at: number | undefined; count: number }>();

/** poll while the report says refreshing, never after a failed fetch, and
 *  at most REPORT_MAX_POLLS answers in a row (review 5 W3-TU-2) */
export function reportRefetchInterval(query: ReportQueryState): number | false {
  const { data, status, dataUpdatedAt } = query.state;
  if (status === 'error' || !data?.refreshing) {
    reportStreaks.delete(query);
    return false;
  }
  // count answers, not calls: this runs on every observer update
  const streak = reportStreaks.get(query) ?? { at: undefined, count: 0 };
  if (streak.at !== dataUpdatedAt) {
    streak.at = dataUpdatedAt;
    streak.count += 1;
    reportStreaks.set(query, streak);
  }
  return streak.count > REPORT_MAX_POLLS ? false : REPORT_REFRESH_MS;
}

export function statsDbStorageQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'db-storage'],
    queryFn: fetchStatsDbStorage,
    // a whole-file report: the server answers from its last result and says
    // when a newer one is on the way
    refetchInterval: reportRefetchInterval,
  });
}

export function statsLibraryDiskUsageQueryOptions() {
  return queryOptions({
    queryKey: [...STATS_QUERY_KEY, 'library-disk-usage'],
    queryFn: fetchStatsLibraryDiskUsage,
    refetchInterval: reportRefetchInterval,
  });
}

export function invalidateStatsQueries(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: STATS_QUERY_KEY });
}
