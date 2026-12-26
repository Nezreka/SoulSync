import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import {
  type ArtistDetailResponse,
  type Discography,
  normalizeSource,
} from './-artist-detail.types';

export const ARTIST_DETAIL_QUERY_KEY = ['artist-detail'] as const;

/**
 * The one call that backs first paint.
 *
 * Everything else on the page (gap-fill, the completion stream, enhance
 * eligibility) is fire-and-forget AFTER this resolves — the vanilla loader
 * never awaited any of them, and neither should the route.
 *
 * `source` and `name` are only sent when present, matching the vanilla
 * URLSearchParams build: it set() them conditionally, so a library artist's
 * request carries no query string at all and does not fragment the cache.
 */
export function artistDetailQueryOptions(source: string, id: string, name: string) {
  const normalized = normalizeSource(source);
  const params: Record<string, string> = {};
  if (normalized) params.source = normalized;
  if (name) params.name = name;

  return queryOptions({
    queryKey: [...ARTIST_DETAIL_QUERY_KEY, normalized ?? 'library', id, name] as const,
    queryFn: () =>
      readJson<ArtistDetailResponse>(
        apiClient.get(`artist-detail/${encodeURIComponent(id)}`, {
          searchParams: params,
          // A source artist with a cold provider can take a while; the vanilla
          // fetch had no timeout at all, and ky's default 10s would surface as
          // a spurious failure the old page never had.
          timeout: false,
        }),
      ),
  });
}

/**
 * Unwrap the payload the way the vanilla loader did.
 *
 * It threw on `!response.ok || !data.success`, preferring the server's own
 * `error` string. The status-text half of that message has no equivalent here
 * — readJson already throws on a non-2xx — so only the body case is rebuilt.
 */
export function readArtistDetail(payload: ArtistDetailResponse | undefined): ArtistDetailResponse {
  if (!payload || payload.success === false) {
    throw new Error(
      payload?.error ||
        i18nT('artist.api.loadFailed', { defaultValue: 'Failed to load artist data' }),
    );
  }
  return payload;
}

/**
 * A source-only artist has no library to check ownership against, so the
 * vanilla loader rewrote every null/undefined `owned` to false before render.
 * Without it those releases sit in the "checking" state forever, because
 * nothing will ever stream a result for them.
 *
 * Returns a new object; the response from the cache is not mutated.
 */
export function settleOwnershipForSourceArtist(discography: Discography): Discography {
  const settled: Discography = { ...discography };
  for (const bucket of ['albums', 'eps', 'singles'] as const) {
    const releases = discography[bucket];
    if (!releases) continue;
    settled[bucket] = releases.map((release) =>
      release.owned === null || release.owned === undefined
        ? { ...release, owned: false }
        : release,
    );
  }
  return settled;
}

/** True when the artist has no library record — drives several UI gates. */
export function isSourceOnlyArtist(payload: ArtistDetailResponse): boolean {
  return !payload.artist?.server_source;
}

/**
 * Whether the completion stream should run.
 *
 * The vanilla loader started it only for a LIBRARY artist whose discography
 * still had at least one `owned === null`. Starting it otherwise opens an SSE
 * connection that can never report anything.
 */
export function needsCompletionStream(payload: ArtistDetailResponse): boolean {
  if (isSourceOnlyArtist(payload)) return false;
  const disc = payload.discography;
  if (!disc?.albums) return false;
  return [...(disc.albums ?? []), ...(disc.eps ?? []), ...(disc.singles ?? [])].some(
    (release) => release.owned === null,
  );
}

export interface WatchlistIdentity {
  id: string;
  name: string;
  /** Provider that owns `id`; set only when the server cannot work that out itself. */
  source?: string;
}

/** Providers the watchlist has an id column for (core/watchlist_sources.py). */
const WATCHLIST_SOURCES = new Set(['spotify', 'itunes', 'deezer', 'discogs', 'musicbrainz']);

/**
 * Which identity the watchlist button acts on.
 *
 * A library artist that has been enriched gets the CANONICAL Spotify identity,
 * because the watchlist is keyed on Spotify ids — otherwise the same artist
 * watched from here and from the Watchlist page would be two different rows.
 * A library artist without one is sent by library id, which the server turns
 * into a provider id. Source artists (Deezer/iTunes/Discogs) have no Spotify
 * id and fall back to whatever id they arrived with, so they also carry the
 * `source` of the page they were opened on: a bare numeric id is otherwise
 * filed under the primary metadata source, whichever provider it came from.
 *
 * Returns null when neither half resolves; the vanilla required BOTH before
 * initialising the button.
 */
export function watchlistIdentity(
  payload: ArtistDetailResponse,
  routeSource?: string,
): WatchlistIdentity | null {
  const spotify = payload.spotify_artist;
  const id = spotify?.spotify_artist_id || payload.artist?.id;
  const name = spotify?.spotify_artist_name || payload.artist?.name;
  if (!id || !name) return null;
  const source = normalizeSource(routeSource ?? '');
  const identity: WatchlistIdentity = { id: String(id), name: String(name) };
  if (
    !spotify?.spotify_artist_id &&
    isSourceOnlyArtist(payload) &&
    source &&
    WATCHLIST_SOURCES.has(source)
  ) {
    identity.source = source;
  }
  return identity;
}

/** a catalogue artist's provider identity (names and ids only). used when the
 * profile may search but not open the library, so the provider page opens. */
export async function fetchLibraryArtistIdentity(
  lib2Id: number,
): Promise<{ name: string; source: string | null; providerId: string | null }> {
  const payload = await readJson<{
    success: boolean;
    name?: string;
    source?: string | null;
    provider_id?: string | null;
  }>(apiClient.get(`artist-detail/library/${lib2Id}/identity`));
  return {
    name: payload.name ?? '',
    source: payload.source ?? null,
    providerId: payload.provider_id ?? null,
  };
}
