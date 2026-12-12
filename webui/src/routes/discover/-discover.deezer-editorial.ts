/**
 * Deezer's own editors publish playlists, and the public API serves them with
 * no key and no linked account. This is the browse half of a pipeline that
 * already exists: picking a card opens the same playlist preview search
 * uses (#2555), and adding it there is the mirror a pasted link makes.
 *
 * The genre chips are served rather than hardcoded here so the two ends cannot
 * drift: core/deezer_client.py owns the list.
 */

import { apiClient, readJson } from '@/app/api-client';

export interface DeezerEditorialPlaylist {
  id: string;
  title: string;
  creator: string;
  track_count: number;
  image_url: string;
  link: string;
  source: string;
}

export interface DeezerEditorialGenre {
  id: number;
  name: string;
}

interface EditorialResponse {
  success?: boolean;
  playlists?: DeezerEditorialPlaylist[];
  count?: number;
  error?: string;
}

interface GenresResponse {
  success?: boolean;
  genres?: DeezerEditorialGenre[];
}

/**
 * One genre's curated playlists.
 *
 * Never throws. A browse row that cannot load is an empty row — the server
 * already answers 200 with an empty list rather than an error status, and a
 * transport failure is treated the same way, because a dead shelf must not take
 * the page with it.
 */
export async function fetchDeezerEditorial(genreId: number): Promise<DeezerEditorialPlaylist[]> {
  try {
    const data = await readJson<EditorialResponse>(
      apiClient.get('discover/deezer/editorial', { searchParams: { genre: String(genreId) } }),
    );
    return data.playlists ?? [];
  } catch {
    return [];
  }
}

/**
 * Search Deezer's playlists by name. Editorial and user playlists come back
 * mixed, which is what Deezer's own search does.
 *
 * The server has supported ?q= since the shelf shipped; nothing called it, so
 * the capability existed and no user could reach it.
 */
export async function searchDeezerPlaylists(query: string): Promise<DeezerEditorialPlaylist[]> {
  const trimmed = query.trim();
  if (!trimmed) return [];
  try {
    const data = await readJson<EditorialResponse>(
      apiClient.get('discover/deezer/editorial', { searchParams: { q: trimmed } }),
    );
    return data.playlists ?? [];
  } catch {
    return [];
  }
}

/** The chips. Empty on failure, which hides the chip row rather than the shelf. */
export async function fetchDeezerEditorialGenres(): Promise<DeezerEditorialGenre[]> {
  try {
    const data = await readJson<GenresResponse>(apiClient.get('discover/deezer/genres'));
    return data.genres ?? [];
  } catch {
    return [];
  }
}
