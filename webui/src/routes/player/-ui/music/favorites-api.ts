/**
 * the albums and artists you marked as favorites, in your library or not
 * (GET /api/player/music/favorites, core/player/music_favorites.py), what an
 * artist has coming, and asking for either.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

import { requestMusicTrack } from '../../-player.api';

export type FavoriteKind = 'album' | 'artist';

interface Favorite {
  /** null: the library has never heard of it, only a music app's catalogue has */
  id: number | null;
  catalogue_id?: number;
  /** in your library */
  here: boolean;
  image_url: string | null;
  remote_image_url: string | null;
  starred_at: string;
}
export interface FavoriteAlbum extends Favorite {
  title: string;
  artist: string;
  artist_id: number | null;
  year: number | null;
  release_date: string | null;
  type: string;
}
export interface FavoriteArtist extends Favorite {
  name: string;
  albums: number;
}

const ROOT = ['player', 'music', 'favorites'] as const;
const URL = 'player/music/favorites';

export const favoritesQuery = () =>
  queryOptions({
    queryKey: [...ROOT, 'all'],
    queryFn: () =>
      readJson<{ albums: FavoriteAlbum[]; artists: FavoriteArtist[] }>(apiClient.get(URL)),
    staleTime: 60_000,
  });

export const favoriteIdsQuery = () =>
  queryOptions({
    queryKey: [...ROOT, 'ids'],
    queryFn: () => readJson<Record<FavoriteKind, number[]>>(apiClient.get(`${URL}/ids`)),
    staleTime: 60_000,
  });

export const FAVORITES_KEY = ROOT;

export function setFavorite(thing: {
  kind: FavoriteKind;
  id: number;
  on: boolean;
  catalogue?: boolean;
}): Promise<unknown> {
  return readJson(apiClient.put(URL, { json: thing }));
}

/** a release somebody announced (core/library2/release_calendar coming_for) */
export interface ComingRelease {
  /** "mb-…": only musicbrainz has it so far */
  id: number | string;
  title: string;
  type: string;
  date: string;
  image_url: string | null;
  artist_id: number;
  artist_name: string;
  state: 'owned' | 'wanted' | 'upcoming';
  musicbrainz_release_group_id?: string;
}

/** want an album whole, out or not: the wishlist gets it, on its day when it
 *  isn't out. whoever has to ask first makes a request of it */
export async function wantAlbum(id: number, wanted = true): Promise<void> {
  await readJson(
    apiClient.post(`library/v2/albums/${id}/monitor`, { json: { monitored: wanted } }),
  );
}

export async function wantRelease(release: ComingRelease, wanted: boolean): Promise<void> {
  if (typeof release.id === 'number') return wantAlbum(release.id, wanted);
  await readJson(
    apiClient.post('library/v2/release-calendar/want', {
      json: { release_group_mbid: release.musicbrainz_release_group_id },
    }),
  );
}

/** ask for a favorite that isn't in your library. how many of its songs
 *  couldn't be asked for: 0 when all is well */
export async function getFavorite(album: FavoriteAlbum): Promise<number> {
  if (album.id !== null) {
    await wantAlbum(album.id);
    return 0;
  }
  const { album: found } = await readJson<{
    album: FavoriteAlbum & {
      tracks: {
        title: string;
        artist: string;
        track_number: number | null;
        disc_number: number;
        duration_ms: number | null;
      }[];
    };
  }>(apiClient.get(`${URL}/catalogue/${album.catalogue_id}`));
  if (!found.tracks.length) throw new Error('no songs');
  let failed = 0;
  for (const song of found.tracks) {
    const got = await requestMusicTrack({
      ...song,
      album: found.title,
      year: found.year,
      image_url: found.remote_image_url,
    });
    if (got.state === 'error') failed += 1;
  }
  if (failed === found.tracks.length) throw new Error('none of them');
  return failed;
}
