/** Collection Studio's own collections: what's shown, in what order and in
 *  which groups (#2942). pure, so hundreds of them are easy to test */

export interface Collection {
  id: number;
  name: string;
  kind: 'smart' | 'list';
  media_type: 'movie' | 'show';
  enabled: number | boolean;
  pinned?: number | boolean;
  wishlist_missing?: number | boolean;
  home?: boolean;
  guide?: boolean;
  in_season?: boolean | null;
  member_count?: number | null;
  synced_at?: string | null;
  display_poster?: string | null;
  /** the group somebody put it in, null when it's worked out */
  shelf?: string | null;
  auto_shelf: string;
  shelf_title: string;
  /** where it stands on the media server, as last listed */
  server_place?: number | null;
  server_section?: string | null;
  server_heading?: string | null;
}
export interface Shelf {
  id: string;
  title: string;
}

export const SORTS = [
  ['smart', 'Pinned and wishlists first'],
  ['name', 'Title A to Z'],
  ['synced', 'Recently synced'],
  ['items', 'Most items'],
  ['server', 'As on the server'],
] as const;
export const GROUPS = [
  ['none', 'No groups'],
  ['shelf', 'Type'],
  ['heading', 'Server headings'],
  ['library', 'Library'],
] as const;
export type SortKey = (typeof SORTS)[number][0];
export type GroupKey = (typeof GROUPS)[number][0];
export type Media = 'all' | 'movie' | 'show';
export type View = 'posters' | 'list';

/** more than this and the page starts in groups: a handful is quicker to read whole */
export const MANY = 24;

const words = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const byName = (a: Collection, b: Collection) => words.compare(a.name, b.name) || a.id - b.id;
const place = (c: Collection) => c.server_place ?? Infinity;
const weight = (c: Collection) => (c.pinned ? 2 : 0) + (c.wishlist_missing ? 1 : 0);

export function find(all: readonly Collection[], media: Media, q: string) {
  const asked = q.trim().toLocaleLowerCase();
  return all.filter(
    (c) =>
      (media === 'all' || c.media_type === media) &&
      (!asked || `${c.name}\n${c.shelf_title}`.toLocaleLowerCase().includes(asked)),
  );
}

export function sorted(rows: readonly Collection[], key: SortKey): Collection[] {
  const by: Record<SortKey, (a: Collection, b: Collection) => number> = {
    // ties keep the server's order, newest changed first
    smart: (a, b) => weight(b) - weight(a),
    name: byName,
    synced: (a, b) => (b.synced_at ?? '').localeCompare(a.synced_at ?? '') || byName(a, b),
    items: (a, b) => (b.member_count ?? 0) - (a.member_count ?? 0) || byName(a, b),
    // Infinity minus Infinity is no number
    server: (a, b) => (place(a) === place(b) ? byName(a, b) : place(a) - place(b)),
  };
  return [...rows].sort(by[key]);
}

export interface Group {
  key: string;
  title: string;
  rows: Collection[];
}

/** the rows in groups, each still in the order they came in */
export function grouped(
  rows: readonly Collection[],
  by: GroupKey,
  shelves: readonly Shelf[],
): Group[] {
  if (by === 'none') return rows.length ? [{ key: 'all', title: '', rows: [...rows] }] : [];
  const groups = new Map<string, Group>();
  const rank = new Map<string, number>();
  const standard = new Map(shelves.map((s, i) => [s.title.toLocaleLowerCase(), i]));
  for (const c of rows) {
    let title: string;
    let order: number;
    if (by === 'shelf') {
      title = c.shelf_title;
      // the ones you made come before the ones that were worked out
      order = standard.get(title.toLocaleLowerCase()) ?? -1;
    } else if (by === 'library') {
      title = c.server_section || (c.media_type === 'show' ? 'Shows' : 'Movies');
      order = 0;
    } else {
      const onServer = c.server_place != null;
      title = c.server_heading || (onServer ? 'Under no heading' : 'Not on the server yet');
      order = c.server_heading ? place(c) : onServer ? 1e9 : 2e9;
    }
    const key = title.toLocaleLowerCase();
    const group = groups.get(key);
    if (group) group.rows.push(c);
    else groups.set(key, { key, title, rows: [c] });
    rank.set(key, Math.min(rank.get(key) ?? Infinity, order));
  }
  return [...groups.values()].sort(
    (a, b) => rank.get(a.key)! - rank.get(b.key)! || words.compare(a.title, b.title),
  );
}

/** the first ``max`` of the rows, group by group; closed groups cost nothing */
export function upTo(groups: readonly Group[], closed: ReadonlySet<string>, max: number) {
  let left = max;
  return groups.map((g) => {
    const rows = closed.has(g.key) ? [] : g.rows.slice(0, left);
    left -= rows.length;
    return { ...g, shown: rows };
  });
}

/** every group a collection can be moved to: the ones in use, yours first,
 *  then the rest of the standard ones */
export function groupNames(all: readonly Collection[], shelves: readonly Shelf[]) {
  const standard = shelves.map((s) => s.title);
  const known = new Set(standard.map((t) => t.toLocaleLowerCase()));
  const own = new Map<string, string>();
  for (const { shelf } of all)
    if (shelf && !known.has(shelf.toLocaleLowerCase())) own.set(shelf.toLocaleLowerCase(), shelf);
  return [...[...own.values()].sort(words.compare), ...standard];
}

/** sqlite's datetime('now') is utc and doesn't say so */
export function ago(stamp: string | null | undefined, now = Date.now()) {
  const at = stamp ? Date.parse(stamp.replace(' ', 'T') + 'Z') : NaN;
  if (Number.isNaN(at)) return null;
  const s = Math.max(0, (now - at) / 1000);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)}m ago`;
  if (s < 86400) return `${Math.round(s / 3600)}h ago`;
  return `${Math.round(s / 86400)}d ago`;
}

export const plural = (n: number, one: string, many = one + 's') =>
  `${n.toLocaleString()} ${n === 1 ? one : many}`;
