import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';

/**
 * playlists this profile follows on someone else's server (api/playlist_follows.py).
 * a mirror follow keeps a copy here, synced from the other server's list;
 * a stream follow keeps nothing: its songs are read and played from there.
 */
export interface PlaylistFollow {
  id: number;
  name: string;
  /** 'mirror': a copy lives here · 'stream': songs play from the other server */
  mode: 'mirror' | 'stream';
  /** the other server's address */
  origin: string;
  /** the other server's fingerprint, the short form people compare */
  origin_fingerprint: string | null;
  /** this server holds the link's claim: no other server can follow it */
  claimed: boolean;
  /** a mirror follow's own playlist here, once built */
  playlist_id: number | null;
  /** 'ok', or 'unreachable': the other server couldn't be reached last time */
  state: 'ok' | 'unreachable';
  track_count: number;
  /** seconds since 1970, or null when it has never synced */
  last_synced_at: number | null;
  created_at: number;
}

/** what the other server says about a link, before anything is followed */
export interface FollowPreview {
  name: string;
  mode: 'mirror' | 'stream';
  count: number;
  /** the playlist's own source over there (a spotify list, say) */
  source: string | null;
  origin: string;
  origin_fingerprint: string | null;
}

/** one song on a stream follow, read live from the other server */
export interface FollowTrack {
  title: string;
  artist: string;
  album: string;
  duration_ms: number;
}

export const playlistFollowsQuery = queryOptions({
  queryKey: ['player', 'playlist-follows'],
  queryFn: () =>
    readJson(apiClient.get('playlist-follows')).then(
      (d) => (d as { follows: PlaylistFollow[] }).follows,
    ),
});

/** look at a link before following it: the other server describes itself */
export const previewFollow = async (url: string) =>
  readJson(apiClient.post('playlist-follows/preview', { json: { url } })).then(
    (d) => (d as { preview: FollowPreview }).preview,
  );

/** follow a link; claim asks the other server to hold its list for this one */
export const createFollow = async (url: string, claim: boolean) =>
  readJson(apiClient.post('playlist-follows', { json: { url, claim } })).then(
    (d) => (d as { follow: PlaylistFollow }).follow,
  );

/** ask the other server how the playlist stands now; gone means its link ended */
export const syncFollow = async (id: number) =>
  readJson(apiClient.post(`playlist-follows/${id}/sync`)).then(
    (d) => d as { gone?: boolean; follow?: PlaylistFollow },
  );

/** stop following; a mirror copy already made here stays */
export const removeFollow = async (id: number) => apiClient.delete(`playlist-follows/${id}`).json();

/** a stream follow's songs, as the other server lists them right now */
export const followTracks = async (id: number) =>
  readJson(apiClient.get(`playlist-follows/${id}/tracks`)).then(
    (d) => d as { name: string; tracks: FollowTrack[] },
  );
