import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { normalizeStatuses, type ReleaseStatus } from '@/components/release-statuses';
import { searchFailure, type SearchRefusal } from '@/features/match-search/search-problem';
import { t as i18nT } from '@/i18n';

import type {
  WatchlistFoundRelease,
  WatchlistScanRun,
  ProviderSearchResult,
  WatchlistArtist,
  WatchlistArtistConfigResponse,
  WatchlistArtistsResponse,
  WatchlistCountResponse,
  WatchlistGlobalConfig,
  WatchlistGlobalConfigResponse,
  WatchlistLabel,
  WatchlistLabelsResponse,
  WatchlistPodcast,
  WatchlistPodcastsResponse,
  WatchlistRecentReleaseRow,
  WatchlistRecentReleasesResponse,
  WatchlistScanStatusResponse,
} from './-watchlist.types';

import { primaryArtistId } from './-watchlist.helpers';

export const WATCHLIST_QUERY_KEY = ['watchlist'] as const;

/** the roster's list for the undo toast (src/platform/undo.ts) */
export const WATCHED_ARTISTS = 'watchlist-artists';

// The watchlist endpoints resolve the profile from the Flask SESSION
// (`get_current_profile_id` reads `g.profile_id`, set from the session cookie in
// `_set_profile_context`) — unlike /api/issues/*, which reads an X-Profile-Id
// header. So no profile header is sent here; sending one would be ignored.
//
// The profile id still belongs in every query key: switching profiles must not
// serve the previous profile's watchlist out of the cache.

export function watchlistCountQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'count', profileId] as const,
    queryFn: () => fetchWatchlistCount(),
  });
}

export function watchlistArtistsQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'artists', profileId] as const,
    queryFn: () => fetchWatchlistArtists(),
  });
}

export function watchlistScanStatusQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'scan-status', profileId] as const,
    queryFn: () => fetchWatchlistScanStatus(),
  });
}

export function watchlistGlobalConfigQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'global-config', profileId] as const,
    queryFn: () => fetchWatchlistGlobalConfig(),
  });
}

export function watchlistArtistConfigQueryOptions(profileId: number, artistId: string) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'artist-config', profileId, artistId] as const,
    queryFn: () => fetchWatchlistArtistConfig(artistId),
  });
}

export function watchlistLabelsQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'labels', profileId] as const,
    queryFn: () => fetchWatchlistLabels(),
  });
}

export function watchlistPodcastsQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'podcasts', profileId] as const,
    queryFn: () => fetchWatchlistPodcasts(),
  });
}

export function watchlistRecentReleasesQueryOptions(profileId: number, limit = 12) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'recent-releases', profileId, limit] as const,
    queryFn: () => fetchWatchlistRecentReleases(limit),
  });
}

export function watchlistFoundQueryOptions(profileId: number, limit = 24) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'found', profileId, limit] as const,
    queryFn: () => fetchWatchlistFound(limit),
  });
}

export function watchlistLastRunQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'last-run', profileId] as const,
    queryFn: () => fetchWatchlistLastRun(),
  });
}

// ---------------------------------------------------------------------------
// Reads
// ---------------------------------------------------------------------------

export interface WatchlistCount {
  count: number;
  nextRunInSeconds: number;
}

export async function fetchWatchlistCount(): Promise<WatchlistCount> {
  const payload = await readJson<WatchlistCountResponse>(apiClient.get('watchlist/count'));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadCountFailed', { defaultValue: 'Failed to load watchlist count' }),
    );
  }
  return {
    count: payload.count ?? 0,
    nextRunInSeconds: payload.next_run_in_seconds ?? 0,
  };
}

export async function fetchWatchlistArtists(): Promise<WatchlistArtist[]> {
  const payload = await readJson<WatchlistArtistsResponse>(apiClient.get('watchlist/artists'));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadArtistsFailed', { defaultValue: 'Failed to load watchlist' }),
    );
  }
  return payload.artists ?? [];
}

export async function fetchWatchlistScanStatus(): Promise<WatchlistScanStatusResponse> {
  const payload = await readJson<WatchlistScanStatusResponse>(
    apiClient.get('watchlist/scan/status'),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadScanStatusFailed', {
          defaultValue: 'Failed to load scan status',
        }),
    );
  }
  return payload;
}

export async function fetchWatchlistGlobalConfig(): Promise<WatchlistGlobalConfig | null> {
  // The vanilla page caught this one and carried on with the banner hidden —
  // a missing global config must not take the whole page down with it.
  try {
    const payload = await readJson<WatchlistGlobalConfigResponse>(
      apiClient.get('watchlist/global-config'),
    );
    if (!payload.success || !payload.config) return null;
    return withEditionDefaults(payload.config);
  } catch {
    return null;
  }
}

/** The three edition-preference values the backend accepts (#1450). */
export const EDITION_PREFERENCES = ['all', 'one_standard', 'one_complete'] as const;

/**
 * #1450: merge a server config object over the new keys' defaults, so a
 * stale server (or a cached row from before the keys existed) still yields
 * a complete WatchlistGlobalConfig. A stored value outside the enum renders
 * as "all" rather than leaving the pill group with nothing selected.
 */
export function withEditionDefaults(config: WatchlistGlobalConfig): WatchlistGlobalConfig {
  const rawPreference = (config as { edition_preference?: unknown }).edition_preference;
  return {
    ...config,
    edition_preference:
      typeof rawPreference === 'string' &&
      (EDITION_PREFERENCES as readonly string[]).includes(rawPreference)
        ? (rawPreference as (typeof EDITION_PREFERENCES)[number])
        : 'all',
    prefer_explicit_edition: config.prefer_explicit_edition ?? true,
    // #2082: an older server has one Live rule for albums and tracks
    include_live_tracks:
      (config as { include_live_tracks?: boolean }).include_live_tracks ?? config.include_live,
    // #2175: an older server has no statuses, which is every one
    release_statuses: normalizeStatuses(
      (config as { release_statuses?: unknown }).release_statuses,
    ),
  };
}

export async function fetchWatchlistLabels(): Promise<WatchlistLabel[]> {
  // This endpoint has no `success` key and answers `{labels: []}` on its own
  // errors, so there is nothing to check beyond the shape.
  const payload = await readJson<WatchlistLabelsResponse>(apiClient.get('labels/watchlist'));
  return payload.labels ?? [];
}

export async function fetchWatchlistPodcasts(): Promise<WatchlistPodcast[]> {
  const payload = await readJson<WatchlistPodcastsResponse>(apiClient.get('podcasts/watchlist'));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadPodcastsFailed', {
          defaultValue: 'Failed to load watchlist podcasts',
        }),
    );
  }
  return payload.podcasts ?? [];
}

export async function fetchWatchlistRecentReleases(
  limit = 12,
): Promise<WatchlistRecentReleaseRow[]> {
  const payload = await readJson<WatchlistRecentReleasesResponse>(
    apiClient.get(`watchlist/recent-releases?limit=${encodeURIComponent(String(limit))}`),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadRecentReleasesFailed', {
          defaultValue: 'Failed to load recent watchlist releases',
        }),
    );
  }
  return payload.releases ?? [];
}

export async function fetchWatchlistFound(limit = 24): Promise<WatchlistFoundRelease[]> {
  const payload = await readJson<{
    success?: boolean;
    error?: string;
    releases?: WatchlistFoundRelease[];
  }>(apiClient.get(`watchlist/found?limit=${encodeURIComponent(String(limit))}`));
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadFoundFailed', {
          defaultValue: 'Failed to load what the watchlist found',
        }),
    );
  }
  return payload.releases ?? [];
}

/** the newest saved scan run, so the page still knows after a restart */
export async function fetchWatchlistLastRun(): Promise<WatchlistScanRun | null> {
  const payload = await readJson<{ success?: boolean; error?: string; runs?: WatchlistScanRun[] }>(
    apiClient.get('watchlist/scan/history?limit=1'),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadLastScanFailed', { defaultValue: 'Failed to load the last scan' }),
    );
  }
  return payload.runs?.[0] ?? null;
}

// ---------------------------------------------------------------------------
// Writes
// ---------------------------------------------------------------------------

interface SuccessResponse {
  success?: boolean;
  error?: string;
}

function assertSuccess(payload: SuccessResponse, fallback: string): void {
  if (payload.success === false) {
    throw new Error(payload.error || fallback);
  }
}

export async function removeWatchlistArtist(artistId: string): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('watchlist/remove', { json: { artist_id: artistId }, keepalive: true }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.removeArtistFailed', {
      defaultValue: 'Failed to remove artist from watchlist',
    }),
  );
}

// a big library takes the server a while to unwatch many artists at once;
// the 10s default gave up on a removal that went on to finish (#2200)
export const REMOVE_BATCH_TIMEOUT_MS = 120_000;

export interface WatchlistBatchRemoval {
  removed: number;
  /** still on the watchlist when the page stopped waiting */
  pending: number;
  timedOut: boolean;
}

export async function removeWatchlistArtistsBatch(
  artistIds: string[],
): Promise<WatchlistBatchRemoval> {
  try {
    const payload = await readJson<SuccessResponse & { removed?: number }>(
      apiClient.post('watchlist/remove-batch', {
        json: { artist_ids: artistIds },
        timeout: REMOVE_BATCH_TIMEOUT_MS,
        // one, from the undo toast, may go out as the page closes. a whole
        // selection can be past what keepalive carries
        keepalive: artistIds.length === 1,
      }),
    );
    assertSuccess(
      payload,
      i18nT('watchlist.api.removeArtistsFailed', {
        defaultValue: 'Failed to remove artists from watchlist',
      }),
    );
    return { removed: payload.removed ?? artistIds.length, pending: 0, timedOut: false };
  } catch (error) {
    if (!(error instanceof Error && error.name === 'TimeoutError')) throw error;
    // the server keeps going after the page stops waiting: say what the
    // watchlist holds now instead of calling it a failure
    const onList = new Set(
      (await fetchWatchlistArtists()).map((artist) => primaryArtistId(artist)),
    );
    const pending = artistIds.filter((id) => onList.has(id)).length;
    return { removed: artistIds.length - pending, pending, timedOut: true };
  }
}

export async function addWatchlistArtist(input: {
  artistId: string;
  artistName: string;
  source?: string;
}): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('watchlist/add', {
      json: {
        artist_id: input.artistId,
        artist_name: input.artistName,
        ...(input.source ? { source: input.source } : {}),
      },
    }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.addArtistFailed', { defaultValue: 'Failed to add artist to watchlist' }),
  );
}

export async function startWatchlistScan(): Promise<void> {
  const payload = await readJson<SuccessResponse>(apiClient.post('watchlist/scan'));
  assertSuccess(
    payload,
    i18nT('watchlist.api.startScanFailed', { defaultValue: 'Failed to start watchlist scan' }),
  );
}

export async function cancelWatchlistScan(): Promise<void> {
  const payload = await readJson<SuccessResponse>(apiClient.post('watchlist/scan/cancel'));
  assertSuccess(
    payload,
    i18nT('watchlist.api.cancelScanFailed', { defaultValue: 'Failed to cancel watchlist scan' }),
  );
}

export async function startSimilarArtistsUpdate(): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('watchlist/update-similar-artists'),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.updateSimilarArtistsFailed', {
      defaultValue: 'Failed to update similar artists',
    }),
  );
}

export interface SimilarArtistsStatus {
  status?: string;
  artists_processed?: number;
  total_artists?: number;
  current_artist?: string | null;
}

export function similarArtistsStatusQueryOptions(profileId: number, enabled: boolean) {
  return queryOptions({
    queryKey: [...WATCHLIST_QUERY_KEY, 'similar-artists', profileId] as const,
    queryFn: async () =>
      await readJson<SimilarArtistsStatus & { success?: boolean }>(
        apiClient.get('watchlist/similar-artists-status'),
      ),
    // Polled only while an update is running, mirroring pollSimilarArtistsUpdate.
    refetchInterval: enabled ? 2000 : false,
    enabled,
  });
}

export async function saveWatchlistGlobalConfig(
  config: WatchlistGlobalConfig,
): Promise<WatchlistGlobalConfig> {
  const payload = await readJson<WatchlistGlobalConfigResponse>(
    apiClient.post('watchlist/global-config', { json: config }),
  );
  if (!payload.success) {
    // The server rejects a config with every release type off; surface that
    // message rather than a generic one, it is the only way the user learns why.
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.saveGlobalConfigFailed', {
          defaultValue: 'Failed to save global watchlist settings',
        }),
    );
  }
  // The save echo carries the stored row; run the same defaults pass so an
  // old server's echo can't strip the new keys out of the cached config.
  return withEditionDefaults(payload.config ?? config);
}

/** #1822: every artist with its own rules follows the defaults again. */
export async function resetWatchlistToDefaults(): Promise<number> {
  const payload = await readJson<{ success: boolean; reset?: number; error?: string }>(
    apiClient.post('watchlist/reset-to-defaults'),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.resetArtistsFailed', { defaultValue: 'Failed to reset artists' }),
    );
  }
  return payload.reset ?? 0;
}

export async function fetchWatchlistArtistConfig(
  artistId: string,
): Promise<WatchlistArtistConfigResponse> {
  const payload = await readJson<WatchlistArtistConfigResponse>(
    apiClient.get(`watchlist/artist/${encodeURIComponent(artistId)}/config`),
  );
  if (!payload.success) {
    throw new Error(
      payload.error ||
        i18nT('watchlist.api.loadArtistConfigFailed', {
          defaultValue: 'Failed to load artist configuration',
        }),
    );
  }
  return payload;
}

/** The subset the modal actually writes. Anything omitted keeps its stored
 *  value: the endpoint reads the current row first rather than defaulting
 *  absent fields, so a partial POST is safe. */
export interface WatchlistArtistConfigUpdate {
  include_albums: boolean;
  include_eps: boolean;
  include_singles: boolean;
  include_live: boolean;
  /** #2082: live versions on other releases. Left out, the server keeps it. */
  include_live_tracks?: boolean;
  include_remixes: boolean;
  include_acoustic: boolean;
  include_compilations: boolean;
  include_instrumentals: boolean;
  /** Include tracks by artists other than the watched one (tributes, soundtracks). Default off. */
  include_other_artists: boolean;
  /** The three-state preference: null = follow the global. Sent INSTEAD of the
   *  legacy `auto_download` boolean — the server reads that one as a deliberate
   *  choice, so posting it on every save would pin every artist the user ever
   *  opened out of the global default. */
  auto_download_pref: number | null;
  quality_profile_id: number | null;
  lookback_days: number | null;
  preferred_metadata_source: string | null;
  /** #1822: always sent by the panel, so a save says which rules it means. */
  follow_defaults: boolean;
  /** #2175: the artist's own release statuses, null = the library's. */
  release_statuses: ReleaseStatus[] | null;
}

export async function saveWatchlistArtistConfig(
  artistId: string,
  update: WatchlistArtistConfigUpdate,
): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post(`watchlist/artist/${encodeURIComponent(artistId)}/config`, { json: update }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.saveArtistConfigFailed', {
      defaultValue: 'Failed to save artist preferences',
    }),
  );
}

/**
 * Point a watchlist artist at a different provider id, or clear the match.
 *
 * An empty provider_id is the clear operation — same endpoint, same shape, as
 * the vanilla `_clearSourceMatch` did.
 */
export async function linkWatchlistProvider(
  artistId: string,
  provider: string,
  providerId: string,
): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post(`watchlist/artist/${encodeURIComponent(artistId)}/link-provider`, {
      json: { provider, provider_id: providerId },
    }),
  );
  assertSuccess(
    payload,
    providerId
      ? i18nT('watchlist.api.linkFailed', { defaultValue: 'Failed to link' })
      : i18nT('watchlist.api.clearFailed', { defaultValue: 'Failed to clear' }),
  );
}

/** Search one provider for artists to link against. */
export async function searchProviderArtists(
  service: string,
  query: string,
): Promise<ProviderSearchResult[]> {
  const payload = await readJson<SearchRefusal & { results?: ProviderSearchResult[] }>(
    apiClient.post('library/search-service', {
      json: { service, entity_type: 'artist', query },
    }),
  );
  if (payload.success === false) {
    throw searchFailure(
      payload,
      service,
      i18nT('watchlist.api.searchFailed', { defaultValue: 'Search failed' }),
    );
  }
  return payload.results ?? [];
}

export async function setWatchlistLabelBacklog(mbid: string, backlog: boolean): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('labels/watchlist/backlog', {
      json: { musicbrainz_label_id: mbid, backlog },
    }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.updateLabelBacklogFailed', {
      defaultValue: 'Failed to update label backlog',
    }),
  );
}

export async function removeWatchlistLabel(mbid: string): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('labels/watchlist/remove', {
      json: { musicbrainz_label_id: mbid },
      keepalive: true,
    }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.unfollowLabelFailed', { defaultValue: 'Failed to unfollow label' }),
  );
}

export async function removeWatchlistPodcast(
  feedUrl: string,
  itunesId?: number | null,
): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('podcasts/watchlist/remove', {
      json: { feed_url: feedUrl, itunes_id: itunesId },
      keepalive: true,
    }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.removePodcastFailed', {
      defaultValue: 'Failed to remove podcast from watchlist',
    }),
  );
}

export async function updateWatchlistPodcastSettings(
  feedUrl: string,
  itunesId: number | null | undefined,
  settings: { auto_download?: boolean; retention_days?: number },
): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('podcasts/watchlist/settings', {
      json: {
        feed_url: feedUrl,
        itunes_id: itunesId,
        auto_download: settings.auto_download,
        retention_days: settings.retention_days,
      },
    }),
  );
  assertSuccess(
    payload,
    i18nT('watchlist.api.updatePodcastSettingsFailed', {
      defaultValue: 'Failed to update podcast settings',
    }),
  );
}
