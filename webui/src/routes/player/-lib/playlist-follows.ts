/**
 * playlists followed on someone else's soulsync server, by the link they gave
 * out (api/playlist_follows.py). a mirror is a playlist here like any other. a
 * stream keeps nothing: its songs go in the queue as songs that aren't in the
 * library (missing-songs.ts) and play from the other server.
 */

import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { appURL } from '@/platform/url-base';

import type { Playable } from '../-engine/engine';
import type { PlayItem } from '../-engine/types';

/** 'claimed': another server is the one that may follow it. 'clock': this
 *  server's is off. 'unreadable': the link it kept can't be read any more */
export type FollowState = 'ok' | 'unreachable' | 'claimed' | 'clock' | 'gone' | 'unreadable';

export interface PlaylistFollow {
  id: number;
  name: string;
  mode: 'mirror' | 'stream';
  /** the other server's address */
  origin: string;
  /** its fingerprint, the short form people compare */
  origin_fingerprint: string | null;
  /** only this server may follow it */
  claimed: boolean;
  /** a mirror's playlist here */
  playlist_id: number | null;
  /** how the last look at it went */
  state: FollowState;
  track_count: number;
  /** its picture, from the other server */
  cover?: string | null;
  /** seconds since 1970 */
  last_synced_at: number | null;
  created_at: number;
}

export interface FollowPreview {
  name: string;
  mode: 'mirror' | 'stream';
  count: number;
  /** where it comes from over there (spotify, say) */
  source: string | null;
  origin: string;
  origin_fingerprint: string | null;
  /** the follow there already is */
  following: number | null;
  /** its picture, from the other server */
  cover?: string | null;
  /** may this profile follow it: one that plays is for who may play songs from elsewhere */
  allowed: boolean;
}

export interface FollowedSong {
  /** what the other server plays it by. null: it can't play it either */
  id: string | null;
  title: string;
  artist: string;
  album: string;
  duration_ms: number;
}

export const hostOf = (origin: string) => origin.replace(/^https?:\/\//, '').replace(/\/$/, '');

/** its page: a mirror's is the playlist */
export const followHref = (f: Pick<PlaylistFollow, 'id' | 'mode' | 'playlist_id'>) =>
  f.mode === 'mirror' && f.playlist_id
    ? `/player/music/playlist/${f.playlist_id}`
    : `/player/music/shared/${f.id}`;

const PROBLEMS: Partial<Record<FollowState, string>> = {
  unreachable: "Can't reach that server right now",
  claimed: 'Another server follows this link now',
  clock: "Your server's clock is off",
  gone: 'This link has ended',
  unreadable: 'Add this link again',
};

/** what's wrong with it, in a few words */
export const followProblem = (state: FollowState): string | null => PROBLEMS[state] ?? null;

export const playlistFollowsQuery = () =>
  queryOptions({
    queryKey: ['player', 'playlist-follows'],
    queryFn: async () =>
      (await readJson<{ follows: PlaylistFollow[] }>(apiClient.get('playlist-follows'))).follows,
  });

export const followSongsQuery = (id: number) =>
  queryOptions({
    queryKey: ['player', 'playlist-follows', id, 'songs'],
    queryFn: () =>
      readJson<{ follow: PlaylistFollow; description: string; songs: FollowedSong[] }>(
        apiClient.get(`playlist-follows/${id}/songs`),
      ),
    retry: false,
  });

export const previewFollow = async (url: string) =>
  (
    await readJson<{ preview: FollowPreview }>(
      apiClient.post('playlist-follows/preview', { json: { url }, timeout: 60_000 }),
    )
  ).preview;

/** ``fromCatalog``: a stranger's link, so never one to a server at home */
export const createFollow = async (url: string, claim: boolean, fromCatalog = false) =>
  (
    await readJson<{ follow: PlaylistFollow }>(
      apiClient.post('playlist-follows', {
        json: { url, claim, ...(fromCatalog ? { from_catalog: true } : {}) },
        timeout: 60_000,
      }),
    )
  ).follow;

/** its songs as a playlist of your own, once. nothing is followed */
export const copyPlaylist = async (url: string, fromCatalog = false) =>
  (
    await readJson<{ playlist: { id: number; name: string; track_count: number } }>(
      apiClient.post('playlist-follows/copy', {
        json: { url, ...(fromCatalog ? { from_catalog: true } : {}) },
        timeout: 60_000,
      }),
    )
  ).playlist;

/** read it again now. ``problem``: why it couldn't be */
export const syncFollow = (id: number) =>
  readJson<{ follow: PlaylistFollow; problem: string | null }>(
    apiClient.post(`playlist-follows/${id}/sync`, { timeout: 60_000 }),
  );

export const removeFollow = (id: number) => apiClient.delete(`playlist-follows/${id}`).json();

// ── playing one ─────────────────────────────────────────────────────────

const PREFIX = 'followed:';

export const isFollowedSong = (id: string) => id.startsWith(PREFIX);

/** the songs the other server can play, as a queue */
export function followedItems(follow: PlaylistFollow, songs: readonly FollowedSong[]): PlayItem[] {
  return songs
    .filter((x) => x.id !== null)
    .map((x) => ({
      type: 'track' as const,
      id: `${PREFIX}${follow.id}:${x.id}`,
      missing: true,
      title: x.title,
      subtitle: x.artist || undefined,
      href: followHref(follow),
      duration: x.duration_ms ? x.duration_ms / 1000 : null,
      parentTitle: x.album || undefined,
    }));
}

/** how one plays. asked before its turn, so the other server is ready for it */
export async function followedSong(item: PlayItem): Promise<Playable> {
  const [follow, song] = item.id.slice(PREFIX.length).split(':');
  const found = await readJson<
    Pick<Playable, 'url' | 'duration' | 'loudness' | 'mime'> & { from: string }
  >(apiClient.get(`playlist-follows/${follow}/songs/${song}`, { timeout: 25_000 }));
  return {
    url: appURL(found.url),
    duration: found.duration ?? item.duration ?? null,
    loudness: found.loudness,
    mime: found.mime,
    via: 'online',
    service: hostOf(found.from),
  };
}
