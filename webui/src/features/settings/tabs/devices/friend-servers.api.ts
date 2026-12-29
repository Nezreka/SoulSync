/** Friend servers (api/friend_servers.py), drawn in Settings > Devices. */

import { call, type LiveCode } from './api';

export interface FriendServer {
  id: number;
  name: string;
  fingerprint: string;
  /** "ended": the friend unlinked this server */
  state: 'linked' | 'ended';
  online: boolean;
  /** unix seconds */
  last_seen: number | null;
  linked_at: number;
  /** which way a connection opens right now; one is enough */
  we_reach: boolean;
  they_reach: boolean;
}

export interface FriendServers {
  /** the connect service offers server links */
  available: boolean;
  fingerprint: string;
  friends: FriendServer[];
  codes: LiveCode[];
}

export interface FriendCode {
  id: number;
  code: string;
  seconds_left: number;
  fingerprint: string;
}

export interface FoundServer {
  find_id: string;
  fingerprint: string;
  /** this server is linked with it already: linking again renews it */
  already: boolean;
  name: string | null;
}

const BASE = '/api/friend-servers';
const post = (body?: unknown): RequestInit => ({
  method: 'POST',
  body: JSON.stringify(body ?? {}),
});

export const getFriends = () => call<FriendServers>(BASE);
export const createFriendCode = () => call<FriendCode>(`${BASE}/codes`, post());
export const cancelFriendCode = (id: number) =>
  call<unknown>(`${BASE}/codes/${id}`, { method: 'DELETE' });
export const findFriend = (code: string) => call<FoundServer>(`${BASE}/find`, post({ code }));
export const linkFriend = (find_id: string) =>
  call<{ friend: FriendServer }>(`${BASE}/link`, post({ find_id }));
export const checkFriend = (id: number) =>
  call<{ reached: boolean; friend: FriendServer | null }>(`${BASE}/${id}/check`, post());
export const unlinkFriend = (id: number) => call<unknown>(`${BASE}/${id}`, { method: 'DELETE' });

// ── what a friend gets, and who here visits it ──

export interface FriendShare {
  libraries: number[];
  /** the whole music library, or none of it */
  music: boolean;
  /** "G" | "PG" | "PG-13" | "R" | "any" */
  max_rating: string;
  /** 0: no limit */
  max_kbps: number;
  streams: number;
  /** may their server copy titles to keep: "ask" waits for a yes each time */
  copies: 'off' | 'ask' | 'auto';
  /** how many a day, 0 is no limit */
  copy_day: { movie: number; episode: number; track: number };
}

/** every friend's copies together */
export interface CopyLimits {
  /** 0: no limit */
  total_kbps: number;
  at_once: number;
}

/** copying from a friend: what they allow, and does our wishlist search them */
export interface FriendCopying {
  copies: 'off' | 'ask' | 'auto';
  kinds: ('movie' | 'episode' | 'track')[];
  auto: boolean;
}

export interface ShareOptions {
  share: FriendShare;
  libraries: { id: number; kind: 'movie' | 'show'; name: string }[];
  ages: string[];
}

export interface Visitors {
  profiles: { id: number; name: string; is_admin: boolean }[];
  visitors: number[];
  tell_names: boolean;
}

export const getShare = (id: number) => call<ShareOptions>(`${BASE}/${id}/share`);
export const saveShare = (id: number, share: FriendShare) =>
  call<{ share: FriendShare }>(`${BASE}/${id}/share`, {
    method: 'PUT',
    body: JSON.stringify(share),
  });
export const getCopyLimits = () => call<CopyLimits>(`${BASE}/copy-limits`);
export const saveCopyLimits = (limits: CopyLimits) =>
  call<CopyLimits>(`${BASE}/copy-limits`, {
    method: 'PUT',
    body: JSON.stringify({ total_kbps: limits.total_kbps, at_once: limits.at_once }),
  });
export const getCopying = (id: number) => call<FriendCopying>(`${BASE}/${id}/copies`);
export const searchFriend = (id: number, auto: boolean) =>
  call<{ auto: boolean }>(`${BASE}/${id}/search`, {
    method: 'PUT',
    body: JSON.stringify({ auto }),
  });

/** a friend's music in this library's own lists (core/friends/merged.py) */
export interface FriendMusic {
  on: boolean;
  songs: number;
  /** when their list was last read, in seconds; null: not yet */
  checked_at: number | null;
  /** why there's nothing: 'away', 'old' (their SoulSync), 'no_music' */
  note: string | null;
}
export const getFriendMusic = (id: number) => call<FriendMusic>(`${BASE}/${id}/music`);
export const mergeFriendMusic = (id: number, on: boolean) =>
  call<FriendMusic>(`${BASE}/${id}/music`, { method: 'PUT', body: JSON.stringify({ on }) });
export const getVisitors = (id: number) => call<Visitors>(`${BASE}/${id}/visitors`);
export const saveVisitors = (id: number, profiles: number[], tell_names: boolean) =>
  call<{ visitors: number[] }>(`${BASE}/${id}/visitors`, {
    method: 'PUT',
    body: JSON.stringify({ profiles, tell_names }),
  });
