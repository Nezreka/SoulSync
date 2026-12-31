/**
 * playlists in the player, the pure parts: a playlist's songs as a queue
 * (only the ones this profile can play), a song as the playlist routes take
 * it, and the cover a playlist shows.
 */

import type { PlayItem } from '../-engine/types';
import type {
  AlbumMorePlaylist,
  PlaylistDetail,
  PlaylistSong,
  PlaylistSummary,
  SongRef,
} from '../-player.api';
import type { RailCard } from './rails';

import { apartSongId } from './apart-songs';
import { albumArtwork, libraryThumb, remoteImage } from './images';
import { friendSongId } from './merged-friends';
import { missingItemId } from './missing-songs';

/** what a queue needs of a song: a playlist's, or a discovery playlist's */
export type PlayableSong = Pick<
  PlaylistSong,
  | 'title'
  | 'artist'
  | 'album'
  | 'album_id'
  | 'duration_ms'
  | 'image_url'
  | 'track_id'
  | 'unplayable'
  | 'friend'
  | 'apart'
>;

/** a song goes in a queue: it's in the library, or (``missing``) found online when it plays.
 *  one hidden for this profile never does */
export function songPlays(x: PlayableSong, missing: boolean): boolean {
  if (x.track_id !== null || x.friend || x.apart) return true;
  return missing && x.unplayable === 'missing' && !!x.title && !!x.artist;
}

/** the songs this profile can play, in order, as a queue. ``missing``: with
 *  the ones that aren't in the library (usePlaysMissing) */
export function playlistItems(
  p: Pick<PlaylistDetail, 'id' | 'name'> & { songs: readonly PlayableSong[]; mixKey?: string },
  back = `/player/music/playlist/${p.id}`,
  missing = false,
): PlayItem[] {
  return p.songs
    .filter((x) => songPlays(x, missing))
    .map((x) => ({
      type: 'track' as const,
      ...(x.track_id === null
        ? {
            id: x.apart
              ? apartSongId(x.apart)
              : x.friend
                ? friendSongId(x.friend.id, x.friend.song)
                : missingItemId(x.title, x.artist),
            missing: true,
          }
        : { id: String(x.track_id) }),
      title: x.title,
      subtitle: x.artist || undefined,
      artwork: albumArtwork(x.album_id) ?? remoteImage(x.image_url),
      href: x.album_id ? `/player/music/album/${x.album_id}` : back,
      duration: x.duration_ms ? x.duration_ms / 1000 : null,
      parentId: x.album_id ? String(x.album_id) : undefined,
      parentTitle: x.album || undefined,
      // a real playlist (not a discover one, id 0): the server checks its
      // "don't count plays" switch when the song is logged
      ...(p.id ? { playlistId: p.id } : {}),
      ...(p.mixKey ? { mixKey: p.mixKey } : {}),
    }));
}

/** a queued song as the playlist routes take it (by name, with its library track) */
export function songFromItem(item: PlayItem): SongRef | null {
  if (item.type !== 'track') return null;
  const id = Number(item.id);
  return {
    title: item.title,
    artist: item.subtitle ?? '',
    album: item.parentTitle ?? null,
    duration_ms: item.duration ? Math.round(item.duration * 1000) : null,
    lib2_track_id: Number.isInteger(id) && id > 0 ? id : null,
  };
}

export type SongSort = 'order' | 'added' | 'title' | 'artist' | 'album' | 'length' | 'sound';

/** a playlist's songs in another order. ties keep the playlist's own.
 *  ``flow``: the places in the order they flow in, once the server has it */
export function sortSongs(
  songs: PlaylistSong[],
  sort: SongSort,
  flow: readonly number[] | null = null,
): PlaylistSong[] {
  if (sort === 'order') return songs;
  if (sort === 'sound') {
    if (!flow) return songs;
    const place = new Map(flow.map((position, i) => [position, i]));
    const at = (x: PlaylistSong) => place.get(x.position) ?? Infinity;
    return [...songs].sort((a, b) => (at(a) === at(b) ? 0 : at(a) - at(b)));
  }
  const text = (a: string, b: string) => a.localeCompare(b, undefined, { sensitivity: 'base' });
  const by: Record<
    Exclude<SongSort, 'order' | 'sound'>,
    (a: PlaylistSong, b: PlaylistSong) => number
  > = {
    // newest first; the ones nobody kept a date for go last
    added: (a, b) => (b.added_at ?? '').localeCompare(a.added_at ?? ''),
    title: (a, b) => text(a.title, b.title),
    artist: (a, b) => text(a.artist, b.artist) || text(a.album, b.album),
    album: (a, b) => text(a.album, b.album),
    length: (a, b) => a.duration_ms - b.duration_ms,
  };
  return [...songs].sort(by[sort]);
}

/** a playlist under an album or an artist, with how much of it is theirs */
export function playlistHoldsCard(p: AlbumMorePlaylist): RailCard {
  return {
    key: `on-${p.id}`,
    title: p.name,
    subtitle: songCount(p.matched_tracks),
    art: libraryThumb(p.image_url) ?? remoteImage(p.image_url) ?? remoteImage(p.cover_tiles?.[0]),
    href: `/player/music/playlist/${p.id}`,
    shape: 'square',
  };
}

/** a playlist song as the routes take it */
export function songFromRow(x: PlayableSong): SongRef {
  return {
    title: x.title,
    artist: x.artist,
    album: x.album || null,
    duration_ms: x.duration_ms || null,
    lib2_track_id: x.track_id,
  };
}

/** what a playlist shows: its own cover, else up to four album covers, else nothing (a tint) */
export function playlistCover(p: Pick<PlaylistSummary, 'image_url' | 'cover_tiles'>): {
  image: string | null;
  tiles: string[];
} {
  const image = remoteImage(p.image_url);
  if (image) return { image, tiles: [] };
  const tiles = p.cover_tiles.map((t) => remoteImage(t)).filter((t): t is string => !!t);
  return { image: null, tiles: tiles.length >= 4 ? tiles.slice(0, 4) : tiles.slice(0, 1) };
}

const SOURCES: Record<string, string> = {
  spotify: 'Spotify',
  deezer: 'Deezer',
  tidal: 'Tidal',
  youtube: 'YouTube',
  youtube_music: 'YouTube Music',
  apple: 'Apple Music',
  qobuz: 'Qobuz',
  beatport: 'Beatport',
  listenbrainz: 'ListenBrainz',
  lastfm: 'Last.fm',
  soundcloud: 'SoundCloud',
  soulsync_smart: 'your rules',
  soulsync_mix: 'your mix',
  shared: 'a shared link',
  setlistfm: 'setlist.fm',
  road_trip: 'a road trip',
  file: 'a file',
  m3u: 'a file',
};

/** where a mirrored playlist comes from, in words */
export function sourceName(source: string | null | undefined): string | null {
  if (!source || source === 'soulsync') return null;
  const key = source.toLowerCase();
  // spotify_public, deezer_link: the service is what counts
  const known = SOURCES[key] ?? SOURCES[key.split(/[_-]/)[0]];
  if (known) return known;
  const words = key.replace(/[_-]+/g, ' ').trim();
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "12 songs · 48 min", "1 song" */
export function songCount(n: number): string {
  return `${n.toLocaleString()} ${n === 1 ? 'song' : 'songs'}`;
}
