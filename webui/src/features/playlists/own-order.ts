/**
 * pinned playlists and your own order of them, on the playlists page and in the
 * player. the server keeps two places per person: `position` counts among the
 * pinned ones for a pinned playlist and among the ones you dragged for the
 * rest. one you never dragged (a new one) has none, and shows first after the
 * pinned ones. Liked Songs always leads.
 */

import { isLikedPlaylist, json, send } from './user-playlists';

export interface Placed {
  id: number;
  name?: string;
  liked?: boolean;
  source?: string | null;
  source_playlist_id?: string | null;
  pinned?: boolean;
  position?: number | null;
}

/** Liked Songs: always first, so nothing to pin or drag */
export const leads = (row: Placed) => Boolean(row.liked) || isLikedPlaylist(row);

/** you put these in an order once, so the list opens in it */
export const isArranged = (rows: readonly Placed[]) =>
  rows.some((r) => !r.pinned && r.position != null && !leads(r));

/** what a row can trade places with: pinned ones among themselves, the rest among the rest */
const groupOf = (row: Placed) => (leads(row) ? 'leads' : row.pinned ? 'pinned' : 'rest');

const byPlace = (a: Placed, b: Placed) => (a.position ?? -1) - (b.position ?? -1);

/** Liked Songs, the pinned ones in their order, then the rest as they come */
export function pinsFirst<T extends Placed>(rows: readonly T[]): T[] {
  return [
    ...rows.filter(leads),
    ...rows.filter((r) => groupOf(r) === 'pinned').sort(byPlace),
    ...rows.filter((r) => groupOf(r) === 'rest'),
  ];
}

/** your order: pinned, then new ones as they come, then the ones you placed */
export function inOwnOrder<T extends Placed>(rows: readonly T[]): T[] {
  return pinsFirst([...rows].sort(byPlace));
}

/** for a list that has no sort of its own: your order when there is one */
export function asArranged<T extends Placed>(rows: readonly T[]): T[] {
  return isArranged(rows) ? inOwnOrder(rows) : pinsFirst(rows);
}

/** may this one be dropped on (or moved past) that one */
export const tradesWith = (a: Placed, b: Placed) => a.id !== b.id && groupOf(a) === groupOf(b);

/**
 * the ids of the row's group in their new order, once it's dropped beside
 * another one. null when that changes nothing. `shown` is the list as it stands.
 */
export function droppedBeside(
  shown: readonly Placed[],
  id: number,
  beside: number,
  after: boolean,
): number[] | null {
  const row = shown.find((r) => r.id === id);
  const other = shown.find((r) => r.id === beside);
  if (!row || !other || !tradesWith(row, other)) return null;
  const before = shown.filter((r) => groupOf(r) === groupOf(row)).map((r) => r.id);
  const next = before.filter((x) => x !== id);
  next.splice(next.indexOf(beside) + (after ? 1 : 0), 0, id);
  return next.every((x, i) => x === before[i]) ? null : next;
}

/** the same, one place earlier or later: what the menus do. null at the edge */
export function stepped(shown: readonly Placed[], id: number, by: -1 | 1): number[] | null {
  const row = shown.find((r) => r.id === id);
  if (!row) return null;
  const group = shown.filter((r) => groupOf(r) === groupOf(row));
  const other = group[group.indexOf(row) + by];
  return other ? droppedBeside(shown, id, other.id, by > 0) : null;
}

/** the rows as the server will send them after that order is saved */
export function withOrder<T extends Placed>(rows: readonly T[], ids: readonly number[]): T[] {
  const at = new Map(ids.map((id, i) => [id, i]));
  return rows.map((r) => (at.has(r.id) ? { ...r, position: at.get(r.id) } : r));
}

/** and after the order of these is reset: the pins stay */
export function withoutOrder<T extends Placed>(rows: readonly T[], ids: readonly number[]): T[] {
  return rows.map((r) => (r.pinned || !ids.includes(r.id) ? r : { ...r, position: null }));
}

export const shelfOrder = {
  /** answers where it stands now */
  pin: async (id: number, pinned: boolean) => {
    const now = await send<{ pinned: boolean; position: number | null }>(
      `/api/player/playlists/${id}/pin`,
      json('POST', { pinned }),
    );
    return { pinned: now.pinned, position: now.position };
  },
  save: (ids: number[]) => send('/api/player/playlists/order', json('PUT', { ids })),
  /** these back to the usual order; pinned ones stay pinned */
  clear: (ids: number[]) => send('/api/player/playlists/order', json('DELETE', { ids })),
};
