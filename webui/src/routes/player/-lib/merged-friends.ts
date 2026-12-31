/**
 * friends whose music is in this library's own lists (core/friends/merged.py).
 * their songs stand among yours, say whose they are, and play from there: in
 * the queue one is a song that isn't here, asked for by the friend's number.
 */

import { queryOptions, useQuery } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { currentPlace } from '@/platform/place';

import type { PlayItem } from '../-engine/types';
import type { LibAlbum, LibArtist, LibSong } from '../-player.types';
import type { RailCard } from './rails';

import { libraryThumb } from './images';
import { albumName } from './music';

export interface FriendPlace {
  id: number;
  name: string;
  online: boolean;
  /** their music is in the lists here */
  in_library?: boolean;
}

/** what the friends are called, for the line under a song in the queue */
const names = new Map<number, string>();

export const friendsQuery = () =>
  queryOptions({
    queryKey: ['player', 'friends'],
    queryFn: async () => {
      const said = await readJson<{ friends: FriendPlace[] }>(apiClient.get('friends'));
      for (const f of said.friends ?? []) names.set(f.id, f.name);
      return said;
    },
    staleTime: 30_000,
    retry: false,
  });

const NONE: FriendPlace[] = [];
const merged = (d: { friends?: FriendPlace[] }) => (d.friends ?? NONE).filter((f) => f.in_library);

/** the friends whose music is in your lists. none while you visit one */
export function useMergedFriends(enabled = true): FriendPlace[] {
  const visiting = currentPlace() !== null;
  const { data } = useQuery({
    ...friendsQuery(),
    enabled: enabled && !visiting,
    select: merged,
  });
  return visiting ? NONE : (data ?? NONE);
}

// ── a song of theirs ────────────────────────────────────────────────────

const SONG = /^friend:(\d+):(\d+)$/;

export const friendSongId = (friend: number, song: number) => `friend:${friend}:${song}`;

export function friendSongOf(id: string): { id: number; song: number } | null {
  const m = SONG.exec(id);
  return m ? { id: Number(m[1]), song: Number(m[2]) } : null;
}

export function friendNameOf(id: string): string | null {
  const at = friendSongOf(id);
  return at ? (names.get(at.id) ?? 'a friend') : null;
}

export const friendAlbumHref = (friend: number, album: number | string) =>
  `/player/music/friend/${friend}/album/${album}`;
export const friendArtistHref = (friend: number, artist: number | string) =>
  `/player/music/friend/${friend}/artist/${artist}`;

/** one of their songs as the queue takes it */
export function friendSongItem(
  friend: { id: number; name?: string },
  x: Pick<
    LibSong,
    'id' | 'title' | 'artist_name' | 'album_title' | 'album_id' | 'duration' | 'album_thumb_url'
  >,
): PlayItem {
  if (friend.name) names.set(friend.id, friend.name);
  return {
    type: 'track',
    id: friendSongId(friend.id, x.id),
    missing: true,
    title: x.title,
    subtitle: x.artist_name ?? undefined,
    artwork: libraryThumb(x.album_thumb_url),
    href: x.album_id ? friendAlbumHref(friend.id, x.album_id) : '/player/music',
    duration: x.duration ? x.duration / 1000 : null,
    parentTitle: x.album_title ?? undefined,
  };
}

// ── cards ───────────────────────────────────────────────────────────────

const whose = (f: Omit<FriendPlace, 'in_library'>): NonNullable<RailCard['from']> => ({
  name: f.name,
  away: !f.online,
});

export const friendAlbumCard = (a: LibAlbum & { friend: FriendPlace }): RailCard => ({
  key: `fal${a.friend.id}-${a.id}`,
  title: albumName(a.title),
  subtitle: [a.artist_name, a.year].filter(Boolean).join(' · ') || undefined,
  art: libraryThumb(a.image_url),
  href: friendAlbumHref(a.friend.id, a.id),
  play: { kind: 'friend-album', id: Number(a.id), friend: a.friend.id },
  shape: 'square',
  from: whose(a.friend),
});

export const friendArtistCard = (a: LibArtist & { friend: FriendPlace }): RailCard => ({
  key: `far${a.friend.id}-${a.id}`,
  title: a.name,
  subtitle: a.album_count ? `${a.album_count} album${a.album_count === 1 ? '' : 's'}` : undefined,
  art: libraryThumb(a.image_url),
  href: friendArtistHref(a.friend.id, a.id),
  shape: 'square',
  from: whose(a.friend),
});

// ── their pages ─────────────────────────────────────────────────────────

export interface FriendAlbumSong {
  id: number;
  title: string;
  artist_name: string;
  disc_number: number | null;
  track_number: number | null;
  duration: number | null;
  explicit: boolean;
  /** yours, when it's here too: that one plays */
  track_id: number | null;
}

export interface FriendAlbum {
  friend: FriendPlace;
  id: number;
  title: string;
  artist_name: string;
  artist_id: number | null;
  year: number | null;
  image_url: string | null;
  songs: FriendAlbumSong[];
}

export interface FriendArtist {
  friend: FriendPlace;
  id: number;
  name: string;
  image_url: string | null;
  albums: (LibAlbum & { here: boolean; friend: FriendPlace })[];
}

const FIVE_MINUTES = 5 * 60_000;

export const friendAlbumQuery = (friend: number, album: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'friend-album', friend, album],
    queryFn: () =>
      readJson<FriendAlbum>(apiClient.get(`library/v2/friends/${friend}/albums/${album}`)),
    staleTime: FIVE_MINUTES,
  });

export const friendArtistQuery = (friend: number, artist: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'friend-artist', friend, artist],
    queryFn: () =>
      readJson<FriendArtist>(apiClient.get(`library/v2/friends/${friend}/artists/${artist}`)),
    staleTime: FIVE_MINUTES,
  });

/** what friends have by an artist of yours that you don't */
export const atFriendsQuery = (artist: number) =>
  queryOptions({
    queryKey: ['player', 'music', 'at-friends', artist],
    queryFn: () =>
      readJson<{ albums: (LibAlbum & { friend: FriendPlace })[] }>(
        apiClient.get(`library/v2/artists/${artist}/friends`),
      ),
    staleTime: FIVE_MINUTES,
  });

/** the album's songs as a queue: yours where you have it, theirs where not */
export function friendAlbumItems(a: FriendAlbum): PlayItem[] {
  return a.songs.map((x) => {
    const theirs = friendSongItem(a.friend, {
      ...x,
      album_title: a.title,
      album_id: a.id,
      album_thumb_url: a.image_url,
    });
    return {
      ...theirs,
      ...(x.track_id === null ? {} : { id: String(x.track_id), missing: undefined }),
      trackNumber: x.track_number,
      discNumber: x.disc_number,
    };
  });
}
