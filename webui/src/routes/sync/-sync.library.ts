/**
 * The playlist library's filters — the sync page organised by STATE instead of
 * by source.
 *
 * The page used to ask "which service did this come from?" fifteen times, in a
 * strip. But provenance is the thing a user cares about least once a playlist
 * is in; what they came to find out is which ones still need something doing to
 * them. So the top-level split is state, and source drops to a chip you can
 * filter by — which is what source always actually was.
 *
 * Everything here is pure: rows in, rows out. The counts the tabs show come
 * from the same predicates that do the filtering, so a tab can never advertise
 * a number its own filter would not produce.
 */

import { t as i18nT } from '@/i18n';

import type { MirroredPlaylistRow } from './-sync.mirrored';

import { inOwnOrder } from '../../features/playlists/own-order';

export type LibraryFilter =
  | 'all'
  | 'attention'
  | 'running'
  | 'synced'
  /**
   * Schedule is a SECOND dimension sharing one strip, which is a deliberate
   * simplification rather than an oversight: the page only ever narrows to one
   * group at a time, and two rows of tabs to express that would cost more than
   * the combinations are worth. The page shows a cadence on every card now, so
   * "which of these is actually scheduled" is the obvious next question and it
   * had no answer.
   */
  | 'scheduled'
  | 'unscheduled';

/** Chip order, and the labels. `all` is first and always present. */
export const LIBRARY_FILTERS: readonly { id: LibraryFilter; label: string }[] = [
  {
    id: 'all',
    get label() {
      return i18nT('sync.library.filterAll', { defaultValue: 'All' });
    },
  },
  {
    id: 'attention',
    get label() {
      return i18nT('sync.library.filterAttention', { defaultValue: 'Needs attention' });
    },
  },
  {
    id: 'running',
    get label() {
      return i18nT('sync.library.filterRunning', { defaultValue: 'Working' });
    },
  },
  /**
   * "Discovered", not "Complete". The count behind it is discovered_count —
   * tracks the discovery step MATCHED to a source track — which is not the same
   * as owning the file. A playlist can sit here with every track matched and
   * nothing downloaded, and "Complete" claimed otherwise. The database keeps a
   * separate `in_library` figure for the stronger question; nothing on this
   * page reads it yet.
   */
  {
    id: 'synced',
    get label() {
      return i18nT('sync.library.filterSynced', { defaultValue: 'Discovered' });
    },
  },
  {
    id: 'scheduled',
    get label() {
      return i18nT('sync.library.filterScheduled', { defaultValue: 'Scheduled' });
    },
  },
  {
    id: 'unscheduled',
    get label() {
      return i18nT('sync.library.filterUnscheduled', { defaultValue: 'Unscheduled' });
    },
  },
];

/** How many of a row's tracks have been found. */
export function libraryDiscovered(row: MirroredPlaylistRow): number {
  return row.discovered_count || 0;
}

/**
 * How many tracks SoulSync owns a FILE for.
 *
 * The honest answer to "do I actually have this music", as opposed to
 * libraryDiscovered, which only says a match was found. The two diverge exactly
 * when discovery has run and the downloads have not.
 */
/**
 * NOT WIRED INTO ANYTHING, DELIBERATELY. The number is not trustworthy yet.
 *
 * in_library_count is computed by a SQL join with two paths, and both are weak
 * (music_database.py, the batch status counts):
 *
 *   1. `tracks.spotify_track_id = mirrored.source_track_id`. Only ever matches
 *      when the source id happens to BE a Spotify id. buildMirrorPayload sets
 *      it from `source_track_id || id || spotify_track_id`, so a ListenBrainz
 *      playlist carries an MBID here and this path matches nothing at all.
 *   2. `artists.name = artist_name AND tracks.title = track_name`, exact and
 *      case-sensitive. The query's own comment admits this undercounts, since
 *      the sync matcher stores tracks under normalised names.
 *
 * Measured against reality: a 50-track ListenBrainz playlist showing 47/50 on
 * the media server — and 47/50 in SoulSync's OWN Server Playlists tab, which
 * uses the real per-track matcher — reported 18 here. The error is also
 * DIFFERENTIAL: roughly right for Spotify, badly wrong for every other source,
 * which is worse than uniformly wrong because it looks fine where you check it.
 *
 * Kept because the plumbing is right and only the count is bad. Wiring it back
 * in needs the count derived from the same matcher the Server Playlists tab
 * uses, not from string equality.
 */
export function libraryOwned(row: MirroredPlaylistRow): number {
  return row.in_library_count || 0;
}

/**
 * Whether the ownership figure is COMPLETE and therefore safe to state.
 *
 * Two things have to hold. The sync matcher must have checked this playlist at
 * all — one not synced since the flag existed reports 0 owned, which is
 * indistinguishable from owning none of it unless you look here, and reporting
 * the second when you only know the first is how the previous attempt at this
 * went wrong. And it must have checked EVERY track: the sync skips rows with no
 * usable id or name, so a partial check would let a small "not downloaded"
 * number stand for a playlist where many more were never examined.
 */
export function libraryOwnedKnown(row: MirroredPlaylistRow): boolean {
  const total = libraryTotal(row);
  return total > 0 && (row.library_checked_count || 0) >= total;
}

/**
 * WHICH gap a playlist has, which everything else reads rather than re-deriving.
 *
 * Discovery and ownership are sequential, not alternative: you cannot own what
 * was never found. So a discovery shortfall wins — it is the earlier and more
 * actionable of the two — and ownership is only asked about once discovery is
 * complete. The ring, the meta line, the missing count and the button all key
 * off this, so they cannot disagree about which number they are showing.
 */
export type LibraryGap = 'none' | 'discovery';

export function libraryGap(row: MirroredPlaylistRow): LibraryGap {
  const total = libraryTotal(row);
  if (total <= 0) return 'none';
  const discovered = libraryDiscovered(row);
  // Never attempted is not a gap — it is a playlist nobody has run yet, and
  // flagging those would mark a fresh import as broken.
  if (discovered <= 0) return 'none';
  return discovered < total ? 'discovery' : 'none';
}

/** How many there are in total — `total_count` first, the row's own count after. */
export function libraryTotal(row: MirroredPlaylistRow): number {
  return row.total_count || row.track_count || 0;
}

/**
 * A pipeline is mid-flight. Read off the live pipeline state rather than the
 * row, because that is what the card's phase line is already showing.
 */
export function libraryIsRunning(row: MirroredPlaylistRow): boolean {
  const status = row.pipeline_state?.status;
  return status === 'running' || status === 'pipeline_running';
}

/**
 * Something here would benefit from a human.
 *
 * Three ways in: the pipeline failed outright, its source is gone or signed
 * out, or discovery finished short — tracks the playlist claims to have that we
 * could not find. A playlist nothing
 * has ever been attempted on is NOT "attention": it is untouched, and calling
 * every new mirror a problem would make the filter useless on day one.
 */
export function libraryNeedsAttention(row: MirroredPlaylistRow): boolean {
  if (row.pipeline_state?.status === 'error' || row.pipeline_state?.error) return true;
  // A run still in flight is ALWAYS short of its total — it has not finished
  // yet. Counting that as "needs attention" would flag every playlist the
  // moment you started working on it, which is the opposite of useful. An
  // error above still wins, because a failed run needs a human whether or not
  // the poller has caught up.
  if (libraryIsRunning(row)) return false;
  // its service won't hand it over: only a person can sign in or let it go
  if (row.source_problem) return true;
  return libraryGap(row) !== 'none';
}

/**
 * Every track the playlist claims to have, MATCHED — not necessarily owned.
 * See the label note on LIBRARY_FILTERS.
 */
export function libraryIsComplete(row: MirroredPlaylistRow): boolean {
  const total = libraryTotal(row);
  if (total <= 0) return false;
  if (libraryNeedsAttention(row) || libraryIsRunning(row)) return false;
  return libraryDiscovered(row) >= total;
}

/**
 * `scheduled` is the set of playlist ids that have a cadence.
 *
 * Passed in rather than read off the row: a schedule is an automation, stored
 * nowhere on the playlist itself, and the card strip already holds this map.
 * Omitting it makes both schedule filters match NOTHING rather than everything
 * — an empty tab is a visible mistake, whereas silently showing all 38 under
 * "Scheduled" would look like an answer.
 */
export function libraryMatchesFilter(
  row: MirroredPlaylistRow,
  filter: LibraryFilter,
  scheduled?: ReadonlySet<number>,
): boolean {
  switch (filter) {
    case 'attention':
      return libraryNeedsAttention(row);
    case 'running':
      return libraryIsRunning(row);
    case 'synced':
      return libraryIsComplete(row);
    case 'scheduled':
      return row.id !== undefined && Boolean(scheduled?.has(row.id));
    case 'unscheduled':
      return row.id !== undefined && !scheduled?.has(row.id);
    default:
      return true;
  }
}

/**
 * Free-text match over the name a user actually SEES.
 *
 * A renamed playlist is matched on both its custom name and its original: the
 * card shows the custom one, but someone who remembers importing "Discover
 * Weekly" should still find it after calling it "Monday".
 */
export function libraryMatchesSearch(row: MirroredPlaylistRow, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  return [row.custom_name, row.name].some((n) => (n ?? '').toLowerCase().includes(needle));
}

/**
 * Narrow by text BEFORE the tabs count, so the counts describe what a search
 * actually left behind rather than the whole library.
 */
export function librarySearch(
  rows: readonly MirroredPlaylistRow[],
  query: string,
): MirroredPlaylistRow[] {
  return rows.filter((row) => libraryMatchesSearch(row, query));
}

/**
 * Apply the state filter and the source filter together.
 *
 * `sources` empty means "no source filter" rather than "no sources" — an empty
 * chip selection showing an empty library would read as data loss.
 */
export function libraryVisibleRows(
  rows: readonly MirroredPlaylistRow[],
  filter: LibraryFilter,
  sources: ReadonlySet<string>,
  scheduled?: ReadonlySet<number>,
): MirroredPlaylistRow[] {
  return rows.filter(
    (row) =>
      libraryMatchesFilter(row, filter, scheduled) &&
      (sources.size === 0 || sources.has(row.source ?? '')),
  );
}

/**
 * Counts per state tab, computed against the SOURCE filter only.
 *
 * Deliberately not against the active state filter: the tabs have to say how
 * many you would get by switching to them, and a count that collapsed to the
 * current tab's own total would make every other tab read zero.
 */
export function libraryFilterCounts(
  rows: readonly MirroredPlaylistRow[],
  sources: ReadonlySet<string>,
  scheduled?: ReadonlySet<number>,
): Record<LibraryFilter, number> {
  const scoped = rows.filter((row) => sources.size === 0 || sources.has(row.source ?? ''));
  return {
    all: scoped.length,
    attention: scoped.filter(libraryNeedsAttention).length,
    running: scoped.filter(libraryIsRunning).length,
    synced: scoped.filter(libraryIsComplete).length,
    scheduled: scoped.filter((r) => libraryMatchesFilter(r, 'scheduled', scheduled)).length,
    unscheduled: scoped.filter((r) => libraryMatchesFilter(r, 'unscheduled', scheduled)).length,
  };
}

/**
 * Which state tabs to render.
 *
 * A tab with no rows has no tab — the dashboard's rule, and the reason its
 * bands stay calm. `all` always survives so the strip never empties, and the
 * ACTIVE tab survives even at zero, because removing the tab you are standing
 * on would move the page out from under you.
 */
export function libraryVisibleFilters(
  counts: Record<LibraryFilter, number>,
  active: LibraryFilter,
): readonly { id: LibraryFilter; label: string }[] {
  return LIBRARY_FILTERS.filter((f) => f.id === 'all' || f.id === active || counts[f.id] > 0);
}

/** The sources present in the library, in a stable order, for the chip row. */
export function librarySources(rows: readonly MirroredPlaylistRow[]): string[] {
  const seen: string[] = [];
  for (const row of rows) {
    const source = row.source ?? '';
    if (source && !seen.includes(source)) seen.push(source);
  }
  return seen.sort();
}

/**
 * The header line — the dashboard's hello-strip rule applied here.
 *
 * Anything unknown is OMITTED rather than zeroed: a fresh install shows
 * "No playlists yet" instead of a row of zeroes pretending to be a report.
 */
export function librarySummary(rows: readonly MirroredPlaylistRow[]): string {
  if (rows.length === 0) {
    return i18nT('sync.library.summaryEmpty', { defaultValue: 'No playlists yet' });
  }
  const parts = [
    i18nT('sync.library.summaryPlaylists', {
      count: rows.length,
      defaultValue_one: '{{count}} playlist',
      defaultValue_other: '{{count}} playlists',
    }),
  ];

  const running = rows.filter(libraryIsRunning).length;
  if (running > 0) {
    parts.push(
      i18nT('sync.library.summaryWorking', {
        count: running,
        defaultValue: '{{count}} working',
      }),
    );
  }

  const missing = rows.reduce((sum, row) => {
    if (!libraryNeedsAttention(row)) return sum;
    return sum + Math.max(0, libraryTotal(row) - libraryDiscovered(row));
  }, 0);
  if (missing > 0) {
    parts.push(
      i18nT('sync.library.summaryMissing', {
        count: missing,
        defaultValue_one: '{{count}} track missing',
        defaultValue_other: '{{count}} tracks missing',
      }),
    );
  }

  return parts.join(' · ');
}

/* ── The card's own state ─────────────────────────────────────────────────── */

/**
 * What a card is, in one word — the thing its artwork ring expresses.
 *
 * `ok` is the interesting one: it renders NOTHING extra. A ring on every card
 * would be forty things announcing that nothing is wrong, which is the same
 * mistake as a full green progress bar on a finished row.
 */
export type LibraryCardState = 'error' | 'short' | 'working' | 'ok';

export function libraryCardState(row: MirroredPlaylistRow): LibraryCardState {
  if (row.pipeline_state?.status === 'error' || row.pipeline_state?.error) return 'error';
  if (libraryIsRunning(row)) return 'working';
  if (libraryNeedsAttention(row)) return 'short';
  return 'ok';
}

/** How full the ring is: discovered over total, clamped, 0 when unknowable. */
export function libraryCoveragePct(row: MirroredPlaylistRow): number {
  const total = libraryTotal(row);
  if (total <= 0) return 0;
  return Math.max(0, Math.min(100, Math.round((libraryDiscovered(row) / total) * 100)));
}

/** How many tracks the playlist claims to have that we have not found. */
export function libraryMissingCount(row: MirroredPlaylistRow): number {
  return Math.max(0, libraryTotal(row) - libraryDiscovered(row));
}

/**
 * Problems first.
 *
 * This ordering is what lets the cards stay calm: with the broken one already
 * at the front, the design does not need warning colours, severity stripes or
 * alarm chrome to make it findable. Ties keep the incoming order — the backend
 * sends newest-updated first, which is a sensible second key and one the user
 * has already been living with.
 */
const STATE_RANK: Readonly<Record<LibraryCardState, number>> = {
  error: 0,
  short: 1,
  working: 2,
  ok: 3,
};

export type LibrarySort = 'own' | 'state' | 'name' | 'tracks' | 'recent';

export const LIBRARY_SORTS: readonly { id: LibrarySort; label: string }[] = [
  {
    id: 'state',
    get label() {
      return i18nT('sync.library.sortState', { defaultValue: 'Needs attention' });
    },
  },
  {
    id: 'name',
    get label() {
      return i18nT('sync.library.sortName', { defaultValue: 'Name' });
    },
  },
  {
    id: 'tracks',
    get label() {
      return i18nT('sync.library.sortTracks', { defaultValue: 'Track count' });
    },
  },
  {
    id: 'recent',
    get label() {
      return i18nT('sync.library.sortRecentlySynced', { defaultValue: 'Recently synced' });
    },
  },
  {
    id: 'own',
    get label() {
      return i18nT('sync.library.sortYourOrder', { defaultValue: 'Your order' });
    },
  },
];

/** The name a user sees, which is what sorting by "name" has to mean. */
function sortName(row: MirroredPlaylistRow): string {
  return (row.display_name || row.custom_name || row.name || '').toLowerCase();
}

function syncedAt(row: MirroredPlaylistRow): number {
  const raw = row.updated_at || row.mirrored_at;
  const t = raw ? Date.parse(raw) : NaN;
  return Number.isNaN(t) ? 0 : t;
}

/**
 * `state` stays the DEFAULT, and is the only order that is about the library
 * rather than about the rows: problems first, so nothing needs a warning colour
 * to be findable. The others exist because thirty-eight playlists is enough
 * that "where is the big one" and "what did I sync last" are real questions.
 *
 * Every order falls back to STATE_RANK on a tie rather than to the incoming
 * order, so two playlists with the same track count still surface the broken
 * one first. `own` is the order the person dragged them into.
 */
export function librarySortedRows(
  rows: readonly MirroredPlaylistRow[],
  sort: LibrarySort = 'state',
): MirroredPlaylistRow[] {
  if (sort === 'own') return inOwnOrder(rows);
  const byState = (a: MirroredPlaylistRow, b: MirroredPlaylistRow) =>
    STATE_RANK[libraryCardState(a)] - STATE_RANK[libraryCardState(b)];

  // A COPY: sorting the caller's array in place would reorder the row list the
  // rest of the tab still holds.
  return [...rows].sort((a, b) => {
    if (sort === 'name') return sortName(a).localeCompare(sortName(b)) || byState(a, b);
    if (sort === 'tracks') return libraryTotal(b) - libraryTotal(a) || byState(a, b);
    if (sort === 'recent') return syncedAt(b) - syncedAt(a) || byState(a, b);
    return byState(a, b);
  });
}
