import { infiniteQueryOptions, queryOptions } from '@tanstack/react-query';
import { HTTPError, TimeoutError } from 'ky';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type {
  WishlistBulkAction,
  WishlistBulkResponse,
  WishlistBulkResult,
  WishlistCycleResponse,
  WishlistRetryProfileResponse,
  WishlistStatsResponse,
  WishlistTracksResponse,
} from './-wishlist.types';

export const WISHLIST_QUERY_KEY = ['wishlist'] as const;

/**
 * the music wishlist's heavy reads (#2689). a 20,000 track wishlist takes the
 * server tens of seconds under load. the shared 10 s deadline gave up and
 * react query asked again, so one page load ran each read two or three times
 * at once, every copy slower for the others, and the page, with no answer,
 * said the wishlist was empty. a real deadline, and no second ask after one
 * timed out (only after a quick network blip)
 */
export const WISHLIST_READ_TIMEOUT_MS = 180_000;

export function retryWishlistRead(failures: number, error: unknown): boolean {
  if (failures >= 1) return false;
  if (error instanceof TimeoutError) return false;
  if (error instanceof HTTPError) return false;
  return true;
}

// Like the watchlist endpoints, these resolve the profile from the Flask
// SESSION rather than an X-Profile-Id header, so no profile header is sent.
// The profile still keys every query — switching profiles must not serve the
// previous profile's wishlist out of the cache.

export function wishlistStatsQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'stats', profileId] as const,
    queryFn: () =>
      readJson<WishlistStatsResponse>(
        apiClient.get('wishlist/stats', { timeout: WISHLIST_READ_TIMEOUT_MS }),
      ),
    retry: retryWishlistRead,
  });
}

export function wishlistCycleQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'cycle', profileId] as const,
    queryFn: () => readJson<WishlistCycleResponse>(apiClient.get('wishlist/cycle')),
  });
}

/**
 * The wishlist retry profile: how long repeatedly-failing tracks cool down
 * between scheduled cycles. The profile is global, not per-profile, but the
 * query is still keyed by profile like every other wishlist query.
 */
export function wishlistRetryProfileQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'retry-profile', profileId] as const,
    queryFn: () => readJson<WishlistRetryProfileResponse>(apiClient.get('wishlist/retry-profile')),
  });
}

/** Set the active retry profile by name; a custom ladder stays API-only. */
export async function setWishlistRetryProfile(name: string): Promise<WishlistRetryProfileResponse> {
  const payload = await readJson<WishlistRetryProfileResponse>(
    apiClient.put('wishlist/retry-profile', { json: { profile: name } }),
  );
  assertSuccess(
    payload,
    i18nT('wishlist.api.changeRetryProfileFailed', {
      defaultValue: 'Could not change the retry profile.',
    }),
  );
  return payload;
}

/**
 * one category's tracks, compact (#2690): only what the page draws (names,
 * the album and its first two covers, retry state, the upgrade marks), not
 * the stored provider objects, which on a big wishlist were 140 MB of json
 * for 17,901 album tracks. artist photos come separately, never holding the
 * list up (wishlistArtistImagesQueryOptions)
 */
export function wishlistTracksQueryOptions(profileId: number, category: 'albums' | 'singles') {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'tracks', profileId, category] as const,
    queryFn: () =>
      readJson<WishlistTracksResponse>(
        apiClient.get('wishlist/tracks', {
          searchParams: { category, view: 'compact', images: '0' },
          timeout: WISHLIST_READ_TIMEOUT_MS,
        }),
      ),
    retry: retryWishlistRead,
  });
}

/** rows per page of the music list (#2649): ~1 MB compact, the first page
 *  draws while the rest come in behind it */
export const WISHLIST_TRACKS_PAGE = 2000;

/** the offset of the page after this one, or undefined when it was the last */
export function nextWishlistTracksOffset(
  page: WishlistTracksResponse,
  offset: number,
  pageSize: number = WISHLIST_TRACKS_PAGE,
): number | undefined {
  const got = page.tracks?.length ?? 0;
  const loaded = offset + got;
  if (got < pageSize) return undefined;
  if (typeof page.total === 'number' && loaded >= page.total) return undefined;
  return loaded;
}

/**
 * one category's tracks a page at a time (#2649). the whole category in one
 * read was 18k rows the page waited on before drawing anything; now the
 * first page draws and the page asks for the next once the last answered,
 * one read per category at a time
 */
export function wishlistTrackPagesQueryOptions(profileId: number, category: 'albums' | 'singles') {
  return infiniteQueryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'tracks', profileId, category, 'pages'] as const,
    queryFn: ({ pageParam }) =>
      readJson<WishlistTracksResponse>(
        apiClient.get('wishlist/tracks', {
          searchParams: {
            category,
            view: 'compact',
            images: '0',
            offset: pageParam,
            limit: WISHLIST_TRACKS_PAGE,
          },
          timeout: WISHLIST_READ_TIMEOUT_MS,
        }),
      ),
    initialPageParam: 0,
    getNextPageParam: (lastPage, _pages, lastOffset) =>
      nextWishlistTracksOffset(lastPage, lastOffset),
    retry: retryWishlistRead,
  });
}

/** names asked for artist photos at a time: the page asks for the biggest
 *  orbs first, a chunk at a time, while the list is already up */
export const WISHLIST_ARTIST_IMAGE_CHUNK = 200;

/**
 * Library-v2 photos (and their CDN stand-ins) for some artists (#2690): the
 * same map /api/wishlist/tracks used to build over every artist on every
 * read, which was 15-20 s of the page load on a big wishlist. optional
 * decoration: a failure is no photos, never an error
 */
export function wishlistArtistImagesQueryOptions(profileId: number, names: readonly string[]) {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'artist-images', profileId, names] as const,
    queryFn: async (): Promise<WishlistTracksResponse> => {
      try {
        return await readJson<WishlistTracksResponse>(
          apiClient.post('wishlist/artist-images', {
            json: { names },
            timeout: WISHLIST_READ_TIMEOUT_MS,
          }),
        );
      } catch {
        return {};
      }
    },
    staleTime: 10 * 60_000,
    enabled: names.length > 0,
  });
}

/**
 * Watchlist artist photos, used to upgrade the orb art.
 *
 * Optional decoration, so a failure resolves to an empty list rather than
 * taking the page down — the vanilla loader caught this one specifically.
 */
export function wishlistArtistPhotosQueryOptions(profileId: number) {
  return queryOptions({
    queryKey: [...WISHLIST_QUERY_KEY, 'artist-photos', profileId] as const,
    queryFn: async () => {
      try {
        const payload = await readJson<{
          success?: boolean;
          artists?: { artist_name?: string | null; image_url?: string | null }[];
        }>(apiClient.get('watchlist/artists', { timeout: WISHLIST_READ_TIMEOUT_MS }));
        return payload.success ? (payload.artists ?? []) : [];
      } catch {
        return [];
      }
    },
  });
}

interface SuccessResponse {
  success?: boolean;
  error?: string;
}

function assertSuccess(payload: SuccessResponse, fallback: string): void {
  if (payload.success === false) throw new Error(payload.error || fallback);
}

/** the artist scopes the album: two artists' "Greatest Hits" are two cards,
 *  and a bare name removed and ignore-listed both (review 5 R5-X1-2) */
export async function removeWishlistAlbum(albumName: string, artistName: string): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('wishlist/remove-album', {
      json: { album_name: albumName, artist_name: artistName },
      keepalive: true,
    }),
  );
  assertSuccess(payload, i18nT('wishlist.common.failed', { defaultValue: 'Failed' }));
}

export async function removeWishlistTrack(trackId: string): Promise<void> {
  const payload = await readJson<SuccessResponse>(
    apiClient.post('wishlist/remove-track', {
      json: { spotify_track_id: trackId },
      // the undo toast may send it as the page closes
      keepalive: true,
    }),
  );
  assertSuccess(payload, i18nT('wishlist.common.failed', { defaultValue: 'Failed' }));
}

/**
 * Bulk queue action on selected wishlist tracks. 207 Multi-Status is NOT an
 * error here — it carries the per-item results — so only transport errors
 * (ky rejections on 4xx/5xx) throw. Callers read `results` either way.
 */
export async function bulkWishlistAction(
  action: WishlistBulkAction,
  trackIds: string[],
  options: BulkGrabOptions = {},
): Promise<WishlistBulkResponse> {
  const json: Record<string, unknown> = { action, track_ids: trackIds };
  if (action === 'grab' && options.lidarrWholeAlbum !== undefined) {
    json.lidarr_whole_album = options.lidarrWholeAlbum;
  }
  return readJson<WishlistBulkResponse>(
    // a skip is a removal, which the undo toast may send as the page closes
    apiClient.post('wishlist/bulk', { json, keepalive: action === 'skip' }),
  );
}

/** "Whole album via Lidarr": undefined leaves the server's default. */
export interface BulkGrabOptions {
  lidarrWholeAlbum?: boolean;
}

/** Whether the "Whole album via Lidarr" toggle applies, and how it starts. */
export interface LidarrWholeAlbumOption {
  available: boolean;
  default: boolean;
}

export function lidarrWholeAlbumQueryOptions() {
  return queryOptions({
    queryKey: ['downloads', 'lidarr-whole-album'] as const,
    queryFn: () => readJson<LidarrWholeAlbumOption>(apiClient.get('downloads/lidarr-whole-album')),
  });
}

/**
 * The bulk endpoint caps a call at 200 ids (400 beyond that), so big
 * selections — a whole artist, every stuck track — are split into sequential
 * chunks and the per-item `results` merged back together. A chunk that fails
 * at the transport level aborts the rest; the error names how far it got so
 * the toast can stay honest about partial progress.
 */
export const BULK_WISHLIST_MAX_IDS = 200;

export async function bulkWishlistActionChunked(
  action: WishlistBulkAction,
  trackIds: string[],
  options: BulkGrabOptions = {},
): Promise<WishlistBulkResponse> {
  const results: WishlistBulkResult[] = [];
  let batchId: string | undefined;
  let done = 0;
  for (let i = 0; i < trackIds.length; i += BULK_WISHLIST_MAX_IDS) {
    const chunk = trackIds.slice(i, i + BULK_WISHLIST_MAX_IDS);
    let response: WishlistBulkResponse;
    try {
      response = await bulkWishlistAction(action, chunk, options);
    } catch (error) {
      const reason = error instanceof Error ? error.message : String(error);
      throw new Error(
        i18nT('wishlist.api.bulkStopped', {
          count: trackIds.length,
          action,
          done,
          total: trackIds.length,
          reason,
          defaultValue: 'Bulk {{action}} stopped after {{done}} of {{total}} tracks: {{reason}}',
        }),
      );
    }
    done += chunk.length;
    if (response.results) results.push(...response.results);
    // Each chunk is its own download batch; keep the first id for reference.
    if (response.batch_id && !batchId) batchId = response.batch_id;
  }
  return { success: true, batch_id: batchId, results };
}
