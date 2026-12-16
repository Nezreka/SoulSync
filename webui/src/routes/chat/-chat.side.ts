/**
 * the sidebar's local choices (chat.js): channels muted in this browser,
 * DMs closed in this browser, and the room browser's filter. nothing here
 * rides the wire: muting or closing is this browser's preference only.
 */

import { avatarAllowed } from './-chat.settings';

/** localStorage keys chat.js uses, so both pages agree */
export const CHAN_MUTED_KEY = 'chat_chan_muted';
export const HIDDEN_DMS_KEY = 'chat_hidden_dms';

/** a muted channel keeps its place and stays readable; it just loses its badge */
export function quietUnread(
  unread: Readonly<Record<string, number>>,
  muted: readonly string[],
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [slug, n] of Object.entries(unread)) if (!muted.includes(slug)) out[slug] = n;
  return out;
}

export interface SideConvo {
  username: string;
  hasUnAcknowledgedMessages?: boolean;
  unAcknowledgedMessageCount?: number;
}

const unreadIn = (c: SideConvo) =>
  !!c.hasUnAcknowledgedMessages || (c.unAcknowledgedMessageCount ?? 0) > 0;

/**
 * the DMs to list: closed ones stay out unless they're open or have
 * something new (which reopens them for good, as chat.js does)
 */
export function visibleConvos<C extends SideConvo>(
  convos: readonly C[],
  hidden: readonly string[],
  openUser: string | null,
): { list: C[]; reopen: string[] } {
  const closed = new Set(hidden.map((h) => h.toLowerCase()));
  const reopen: string[] = [];
  const list = convos.filter((c) => {
    if (!c.username) return false;
    const isClosed = closed.has(c.username.toLowerCase());
    if (unreadIn(c)) {
      if (isClosed) reopen.push(c.username);
      return true;
    }
    return c.username === openUser || !isClosed;
  });
  return { list, reopen };
}

/** add or drop a name, any case (chat.js hideDm / unhideDm) */
export function withDm(hidden: readonly string[], name: string, closed: boolean): string[] {
  const lower = name.toLowerCase();
  const rest = hidden.filter((h) => h.toLowerCase() !== lower);
  return closed ? [...rest, name] : rest;
}

export interface AvailableRoom {
  name: string;
  users: number;
  private?: boolean;
}

/** public rooms whose name has the filter in it, busiest first as served, 200 at most */
export function roomsMatching(rooms: readonly AvailableRoom[], filter: string): AvailableRoom[] {
  const f = filter.trim().toLowerCase();
  return rooms.filter((r) => !r.private && (!f || r.name.toLowerCase().includes(f))).slice(0, 200);
}

/** who wears which avatar: chat.js's cache of faces seen before, then this room's lines */
export function avatarsFrom(
  msgs: readonly { username?: string; av?: number }[],
  cached: Readonly<Record<string, unknown>> = {},
): Record<string, number> {
  const out: Record<string, number> = {};
  for (const [u, id] of Object.entries(cached)) {
    const n = Number(id);
    if (n > 0) out[u] = n;
  }
  for (const m of msgs) if (m.username && m.av && m.av > 0) out[m.username] = m.av;
  // a reserved face (the creator's) is drawn only on its owner: anyone else
  // claiming it falls back to initials, as chat.js's _avatarMap did
  for (const [u, n] of Object.entries(out)) if (!avatarAllowed(n, u)) delete out[u];
  return out;
}

export type SocialTab = 'friends' | 'blocked' | 'bookmarks';
