/**
 * The albums and songs you own that match a search.
 *
 * The sources answer what exists, not what is here: a bootleg, or a song no
 * source lists, was never found. This is the library's own answer
 * (/api/library/v2/quick-search), read next to the source search, so it is on
 * screen before the source is done and when it finds nothing.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type { LibrarySong } from '../library/-library-v2.songs';
import type { SearchAlbum, SearchTrack } from './-search.types';

import { fetchLibraryV2Album } from '../library/-library-v2.api';
import { albumQueueRows } from '../library/-library-v2.play';
import { songQueueTrack } from '../library/-library-v2.songs';

/** One album from the quick search. */
export interface LibraryAlbumHit {
  id: number;
  title: string;
  album_type?: string | null;
  year?: number | null;
  image_url?: string | null;
  remote_image_url?: string | null;
  artist_id?: number | null;
  artist_name?: string | null;
  /** how many tracks the release has, 0 when nobody said */
  track_count: number;
  /** how many of them are here */
  tracks_present: number;
}

export interface LibraryHits {
  albums: LibraryAlbumHit[];
  songs: LibrarySong[];
}

export const NO_LIBRARY_HITS: LibraryHits = { albums: [], songs: [] };

/** the most of each the server is asked for; at the cap there may be more */
export const LIBRARY_ALBUMS_MAX = 24;
export const LIBRARY_SONGS_MAX = 30;

export const LIBRARY_HITS_KEY = ['search-library'] as const;

export function libraryHitsQueryOptions(query: string, scope: number) {
  return queryOptions({
    queryKey: [...LIBRARY_HITS_KEY, query, scope] as const,
    queryFn: async ({ signal }): Promise<LibraryHits> => {
      const data = await readJson<Partial<LibraryHits>>(
        apiClient.get('library/v2/quick-search', {
          searchParams: {
            q: query,
            artists: 0,
            albums: LIBRARY_ALBUMS_MAX,
            songs: LIBRARY_SONGS_MAX,
          },
          signal,
        }),
      );
      return { albums: data.albums ?? [], songs: data.songs ?? [] };
    },
    staleTime: 60_000,
    retry: false,
  });
}

export function hasLibraryHits(hits: LibraryHits): boolean {
  return hits.albums.length + hits.songs.length > 0;
}

function key(text: string | null | undefined): string {
  return (text ?? '')
    .normalize('NFKD')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, '');
}

/** "A feat. B" is filed under A; a comma or an & can be part of a band's name */
function mainArtist(credit: string | undefined): string {
  return key((credit ?? '').split(/\s+(?:feat|ft|featuring)\b\.?\s*/i)[0]);
}

const isSingle = (type: string | null | undefined) => type === 'single' || type === 'ep';

/**
 * The source's albums without the ones "In your library" already shows whole.
 *
 * Careful on purpose: a card hidden by mistake is an album nobody can get. An
 * album with tracks missing keeps its card, and so does one of another year
 * (Weezer has six albums called Weezer). A source that sends no year has to
 * list the name once only.
 */
export function withoutOwnedAlbums(albums: SearchAlbum[], owned: LibraryAlbumHit[]): SearchAlbum[] {
  if (!owned.length) return albums;
  const names = albums.map((album) => `${key(album.name)}|${mainArtist(album.artist)}`);
  return albums.filter((album, index) => {
    const year = Number((album.release_date ?? '').slice(0, 4)) || 0;
    const alone = names.indexOf(names[index]) === names.lastIndexOf(names[index]);
    return !owned.some(
      (mine) =>
        key(mine.title) !== '' &&
        `${key(mine.title)}|${key(mine.artist_name)}` === names[index] &&
        isSingle(mine.album_type) === isSingle(album.album_type) &&
        (year ? year === mine.year : alone) &&
        mine.tracks_present >= Math.max(mine.track_count, album.total_tracks ?? 0, 1),
    );
  });
}

/** The source's tracks without the ones already listed: same song, same album. */
export function withoutOwnedTracks(tracks: SearchTrack[], songs: LibrarySong[]): SearchTrack[] {
  if (!songs.length) return tracks;
  const mine = new Set(
    songs.map((song) => `${key(song.title)}|${key(song.artist_name)}|${key(song.album_title)}`),
  );
  return tracks.filter((track) => {
    const artist = mainArtist(track.artists?.[0] || track.artist);
    return !mine.has(`${key(track.name)}|${artist}|${key(track.album)}`);
  });
}

export function playLibrarySong(song: LibrarySong): void {
  void window.playTrackList?.([songQueueTrack(song)], song.album_title);
}

export async function playLibraryAlbum(album: LibraryAlbumHit): Promise<void> {
  try {
    const rows = albumQueueRows(
      await fetchLibraryV2Album(album.id),
      album.artist_name ?? '',
    ).filter((row) => row.is_library);
    if (!rows.length) {
      window.showToast?.(
        i18nT('search.library.nothingToPlay', {
          defaultValue: 'Nothing in {{album}} to play',
          album: album.title,
        }),
        'info',
      );
      return;
    }
    await window.playTrackList?.(
      rows.map((row) => ({ ...row, playback_status: 'ready' })),
      album.title,
    );
  } catch {
    window.showToast?.(
      i18nT('search.library.playFailed', {
        defaultValue: 'Could not play {{album}}',
        album: album.title,
      }),
      'error',
    );
  }
}
