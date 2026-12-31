/** the collections on the media server: what's shown, in what order, and what a
 *  click selects (#2912, #2913). pure, so a list of hundreds is easy to test */

export interface ServerCollection {
  server_id: string;
  name: string;
  count: number;
  /** null on jellyfin: its box sets aren't per library */
  media_type: 'movie' | 'show' | null;
  section?: string | null;
  smart?: boolean;
  kometa?: boolean;
  managed?: boolean;
  /** SoulSync has a rule or a list for it. an adopted one starts without: it
   *  holds what it held that day */
  follows?: boolean;
  definition_name?: string | null;
}

/** could be given something to follow (#2966). Plex fills a smart one itself,
 *  and an empty one is a heading */
export const canFollow = (c: ServerCollection) => !c.smart && !c.follows && (c.count || 0) > 0;

export type Source = 'soulsync' | 'kometa' | 'unmanaged';
export type SortKey = 'name' | 'count' | 'type' | 'source';

export interface Filters {
  q: string;
  media: '' | 'movie' | 'show';
  kind: '' | 'smart' | 'regular';
  source: '' | Source;
  section: string;
  /** item count, both ends included; null: no limit */
  min: number | null;
  max: number | null;
}

export interface Sort {
  key: SortKey;
  desc: boolean;
}

export const NO_FILTERS: Filters = {
  q: '',
  media: '',
  kind: '',
  source: '',
  section: '',
  min: null,
  max: null,
};

export const sourceOf = (c: ServerCollection): Source =>
  c.managed ? 'soulsync' : c.kometa ? 'kometa' : 'unmanaged';

export const activeFilters = (f: Filters) =>
  (Object.keys(NO_FILTERS) as (keyof Filters)[]).filter((k) =>
    typeof f[k] === 'string' ? (f[k] as string).trim() !== '' : f[k] !== null,
  ).length;

export function matches(c: ServerCollection, f: Filters) {
  const count = c.count || 0;
  return (
    (!f.media || c.media_type === f.media) &&
    (!f.kind || Boolean(c.smart) === (f.kind === 'smart')) &&
    (!f.source || sourceOf(c) === f.source) &&
    (!f.section || c.section === f.section) &&
    (f.min === null || count >= f.min) &&
    (f.max === null || count <= f.max) &&
    (c.name || '').toLocaleLowerCase().includes(f.q.trim().toLocaleLowerCase())
  );
}

const words = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
const SOURCE_ORDER: Source[] = ['unmanaged', 'kometa', 'soulsync'];

export function visibleRows(all: ServerCollection[], f: Filters, sort: Sort) {
  const by: Record<SortKey, (a: ServerCollection, b: ServerCollection) => number> = {
    name: (a, b) => words.compare(a.name || '', b.name || ''),
    count: (a, b) => (a.count || 0) - (b.count || 0),
    type: (a, b) =>
      words.compare(a.media_type || '', b.media_type || '') ||
      Number(!!a.smart) - Number(!!b.smart),
    source: (a, b) => SOURCE_ORDER.indexOf(sourceOf(a)) - SOURCE_ORDER.indexOf(sourceOf(b)),
  };
  // ties always fall back to the title, then the id: the order never shuffles
  return all
    .filter((c) => matches(c, f))
    .sort(
      (a, b) =>
        by[sort.key](a, b) * (sort.desc ? -1 : 1) ||
        by.name(a, b) ||
        words.compare(a.server_id, b.server_id),
    );
}

/** a click, with shift held or not. shift does to every shown row between the
 *  last one clicked and this one what the click does to this one: it can clear
 *  a range as well as select one. rows a filter hides are never touched */
export function click(
  selected: ReadonlySet<string>,
  shown: readonly string[],
  id: string,
  anchor: string | null,
  shift: boolean,
): Set<string> {
  const on = !selected.has(id);
  const from = shift && anchor !== null ? shown.indexOf(anchor) : -1;
  const to = shown.indexOf(id);
  const ids = from < 0 || to < 0 ? [id] : shown.slice(Math.min(from, to), Math.max(from, to) + 1);
  return change(selected, ids, on);
}

export function change(selected: ReadonlySet<string>, ids: Iterable<string>, on: boolean) {
  const next = new Set(selected);
  for (const id of ids) {
    if (on) next.add(id);
    else next.delete(id);
  }
  return next;
}

const plural = (n: number, one: string, many = one + 's') => `${n} ${n === 1 ? one : many}`;

/** "12 movie collections and 3 show collections" */
export function whatKinds(rows: ServerCollection[]) {
  const n = (t: ServerCollection['media_type']) => rows.filter((c) => c.media_type === t).length;
  const parts = [
    n('movie') && plural(n('movie'), 'movie collection'),
    n('show') && plural(n('show'), 'show collection'),
    n(null) && plural(n(null), 'collection'),
  ].filter(Boolean) as string[];
  return parts.length > 1 ? parts.slice(0, -1).join(', ') + ' and ' + parts.at(-1) : parts[0] || '';
}
