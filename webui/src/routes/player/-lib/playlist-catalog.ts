import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

/**
 * the MetaSync catalog: playlists other SoulSync servers have published
 * (api/playlist_catalog.py). every string here is another server's
 * say-so and is shown as plain text only. following one is the ordinary
 * follow flow (playlist-follows.ts) on its share link.
 */
export interface CatalogTrack {
  title: string;
  artist: string;
  album: string;
  duration_ms: number;
}

export interface CatalogEntry {
  /** this server's own key for it: opens it whole */
  key: string;
  /** the catalog's own name for it: what a report goes by */
  catalog_id?: string;
  entry_key: string;
  publisher_fingerprint: string;
  name: string;
  description: string;
  owner_name: string;
  server_name: string;
  mode: 'mirror' | 'stream';
  /** the publisher's genres, tallied from the songs: at most 3 */
  genres: string[];
  /** the publisher's own freeform tags: at most 8, lowercased */
  user_tags: string[];
  track_count: number;
  /** the first few. catalogEntry has them all */
  tracks: CatalogTrack[];
  /** its picture, from its own server */
  cover?: string | null;
  /** how many artists are on it, and how many of them are in the library */
  artists?: number;
  artists_here?: number;
  share_url: string;
  published_at: number | null;
  updated_at: number | null;
  already_followed: boolean;
  /** the follow there is. a mirror's playlist here is ``playlist_id`` */
  follow?: { id: number; mode: 'mirror' | 'stream'; playlist_id: number | null } | null;
  /** published from this very server */
  from_here: boolean;
  /** your own playlist behind it */
  playlist_id?: number | null;
}

export interface CatalogSearch {
  configured: boolean;
  results: CatalogEntry[];
  /** set when the node could not be reached: the search failed, the
   * catalog is not empty. no_catalog: this metasync is from before it */
  error?: string | null;
  /** there may be a next page */
  more?: boolean;
}

/** a page of it. the network gives out 50 at a time at most */
export const CATALOG_PAGE = 48;

/** no words are the newest ones */
export const searchCatalog = async (q: string, genre = '', tag = '', offset = 0) =>
  readJson(
    apiClient.get('playlist-catalog/search', {
      searchParams: {
        q,
        limit: CATALOG_PAGE,
        ...(offset ? { offset } : {}),
        ...(genre ? { genre } : {}),
        ...(tag ? { tag } : {}),
      },
    }),
  ).then((d) => d as unknown as CatalogSearch);

/** one that was just found, with all its songs. ``have``: which are in the
 *  library, null when that couldn't be looked up */
export const catalogEntryQuery = (key: string) =>
  queryOptions({
    queryKey: ['player', 'playlist-catalog', 'entry', key],
    queryFn: () =>
      readJson<{ entry: CatalogEntry; have: boolean[] | null }>(
        apiClient.get(`playlist-catalog/entries/${encodeURIComponent(key)}`, { timeout: 60_000 }),
      ),
    retry: false,
  });

/** "3:25" from milliseconds */
export function durationWords(ms: number): string {
  if (!ms) return '';
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
