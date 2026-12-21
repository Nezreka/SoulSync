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
