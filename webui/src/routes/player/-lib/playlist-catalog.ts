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
  tracks: CatalogTrack[];
  share_url: string;
  published_at: number | null;
  updated_at: number | null;
  already_followed: boolean;
  /** published from this very server */
  from_here: boolean;
}

export interface CatalogSearch {
  configured: boolean;
  results: CatalogEntry[];
  /** set when the node could not be reached: the search failed, the
   * catalog is not empty. no_catalog: this metasync is from before it */
  error?: string | null;
}

export const searchCatalog = async (q: string, genre = '', tag = '') =>
  readJson(
    apiClient.get('playlist-catalog/search', {
      searchParams: { q, ...(genre ? { genre } : {}), ...(tag ? { tag } : {}) },
    }),
  ).then((d) => d as unknown as CatalogSearch);

/** "3:25" from milliseconds */
export function durationWords(ms: number): string {
  if (!ms) return '';
  const seconds = Math.round(ms / 1000);
  return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}
