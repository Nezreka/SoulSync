/**
 * The video library, as a manager.
 *
 * The page used to be a wall of posters with five filters and six bulk
 * actions. This is the same library three ways: posters to browse, a table of
 * titles to sort and filter by what they are made of on disk, and a table of
 * the files themselves. Whatever is selected, in whichever view, the bar at
 * the bottom acts on.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import {
  CardSizeSlider,
  cardGridStyle,
  useCardSize,
  type CardSizeRange,
} from '@/components/card-size';
import { PageBar, PageFrame, PageHeader, PagePills, PageSearch } from '@/components/page-header';

import type {
  Facets,
  FileRow,
  Filters,
  Need,
  SavedView,
  Side,
  Sort,
  TitleRow,
  Undoable,
  ViewMode,
} from './types';

import {
  fetchFacets,
  fetchFiles,
  fetchMatchingIds,
  fetchSides,
  fetchTitles,
  ManagerError,
  type UsableSides,
} from './api';
import { NEED_COPY, NEED_ORDER, countFilters, formatSize, noun, plural } from './format';
import { BulkBar } from './manager-bulk';
import { HistoryDialog, UndoStrip, ViewsMenu } from './manager-extras';
import { ActiveFilters, FilterPanel } from './manager-filters';
import { ChannelsGrid, LegacyPosters } from './manager-legacy';
import { ScanDialog } from './manager-scan';
import {
  FilesTable,
  PosterBadgeMenu,
  PosterGrid,
  TitleTable,
  type ColumnId,
  type PosterBadge,
  defaultColumns,
  rememberPosterBadge,
  rememberedPosterBadge,
} from './manager-views';
import { SortMenu, defaultDir, rememberSort, rememberedSort, sortOptions } from './sort-menu';
import { TitleSheet } from './title-sheet';
import { EMPTY_FILTERS } from './types';
import s from './video-manager.module.css';

type Tab = Side | 'channels';

/** the tabs in the order they're drawn, and tried for the first usable one */
const TAB_ORDER: Tab[] = ['movies', 'shows', 'anime', 'channels'];
const TAB_LABEL: Record<Tab, string> = {
  movies: 'Movies',
  shows: 'Shows',
  anime: 'Anime',
  channels: 'Channels',
};

const LIMITS: Record<ViewMode, number> = { posters: 60, table: 100, files: 100 };
const DEFAULT_SORT: Record<ViewMode, Sort> = {
  posters: { by: 'title', dir: 'asc' },
  table: { by: 'title', dir: 'asc' },
  files: { by: 'title', dir: 'asc' },
};

function remembered<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? (JSON.parse(raw) as T) : fallback;
  } catch {
    return fallback;
  }
}

function remember(key: string, value: unknown) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* private mode: the choice just isn't kept */
  }
}

export function openTitle(kind: 'movie' | 'show', id: number) {
  document.dispatchEvent(
    new CustomEvent('soulsync:video-open-detail', { detail: { kind, id, source: 'library' } }),
  );
}

function ViewSwitch({ value, onChange }: { value: ViewMode; onChange: (v: ViewMode) => void }) {
  const views: [ViewMode, string, string][] = [
    ['posters', 'Posters', 'M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM13 13h7v7h-7z'],
    ['table', 'Titles', 'M4 6h16M4 12h16M4 18h16'],
    ['files', 'Files', 'M6 3h8l4 4v14H6zM14 3v4h4'],
  ];
  return (
    <div className={s.viewSwitch} role="group" aria-label="View">
      {views.map(([id, label, path]) => (
        <button
          key={id}
          type="button"
          className={s.viewBtn}
          aria-pressed={value === id}
          title={label}
          onClick={() => onChange(id)}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth={1.8}
            aria-hidden="true"
          >
            <path d={path} strokeLinecap="round" strokeLinejoin="round" />
          </svg>
          <span>{label}</span>
        </button>
      ))}
    </div>
  );
}

/** #2108: the poster grid's card size; base is its own desktop width */
const POSTER_SIZES: CardSizeRange = { min: 110, max: 300, base: 156 };

export function ManagerPage() {
  const [tab, setTab] = useState<Tab>(() => remembered<Tab>('vmgr:tab', 'movies'));
  const [view, setViewState] = useState<ViewMode>(() =>
    remembered<ViewMode>('vmgr:view', 'posters'),
  );
  const [filters, setFilters] = useState<Filters>(EMPTY_FILTERS);
  // #2469: the order each side and view was last sorted in
  const [sort, setSort] = useState<Sort>(() =>
    rememberedSort(
      remembered<Tab>('vmgr:tab', 'movies') === 'shows' ? 'shows' : 'movies',
      remembered<ViewMode>('vmgr:view', 'posters'),
    ),
  );
  const [page, setPage] = useState(1);
  const [facets, setFacets] = useState<Facets | null>(null);
  const [titles, setTitles] = useState<TitleRow[]>([]);
  const [files, setFiles] = useState<FileRow[]>([]);
  const [totals, setTotals] = useState({ count: 0, size: 0, files: 0, pages: 1 });
  /** the Shelf Life job's threshold: set only while it is on and has scored */
  const [shelfThreshold, setShelfThreshold] = useState<number | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  /** the manager is the admin's; anyone else browses posters */
  const [restricted, setRestricted] = useState(false);
  const [selected, setSelected] = useState<Set<number>>(() => new Set());
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [editing, setEditing] = useState<{ kind: 'movie' | 'show'; id: number } | null>(null);
  const [columns, setColumns] = useState<Partial<Record<Side, ColumnId[]>>>(() =>
    remembered('vmgr:columns', {
      movies: defaultColumns('movies'),
      shows: defaultColumns('shows'),
      anime: defaultColumns('anime'),
    }),
  );
  /** an anime library is usable: the Anime tab is offered (every facets
   *  answer says, whichever side it is for) */
  const [animeSide, setAnimeSide] = useState(false);
  /** the tabs this profile can use (null until the server says, or when it
   *  doesn't: every tab is drawn, as before). a tab it can't use is unseen */
  const [usable, setUsable] = useState<UsableSides | null>(null);
  const [scan, setScan] = useState<{ running: boolean; label: string }>({
    running: false,
    label: '',
  });
  const [reloadKey, setReloadKey] = useState(0);
  /** the last run that moved files, offered back as Undo */
  const [undoable, setUndoable] = useState<Undoable | null>(null);
  const [scanAsk, setScanAsk] = useState(false);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [posterSize, setPosterSize] = useCardSize('vmgr:posterSize', POSTER_SIZES);
  const [posterBadge, setPosterBadge] = useState<PosterBadge>(rememberedPosterBadge);
  const pickPosterBadge = (next: PosterBadge) => {
    setPosterBadge(next);
    rememberPosterBadge(next);
  };
  const side: Side = tab === 'shows' || tab === 'anime' ? tab : 'movies';
  /** is this tab drawn? once the server has said, only the usable ones */
  const usableTab = (t: Tab): boolean =>
    usable ? usable[t] : t !== 'anime' || animeSide || tab === 'anime';
  /** the server said this tab can't be used: nothing is asked for it */
  const unusable = usable !== null && !usable[tab];
  // columns remembered before the Anime tab existed have none for it
  const sideColumns = columns[side] ?? defaultColumns(side);
  const libraryName =
    facets?.libraries.find((l) => String(l.id) === filters.video_library)?.name ?? '';
  const requestRef = useRef(0);

  /** nothing from the list being left stays on screen while the next one
   *  loads: movie rows under a Shows heading read as the shows' own */
  const clearRows = () => {
    setTitles([]);
    setFiles([]);
    setTotals({ count: 0, size: 0, files: 0, pages: 1 });
    setLoading(true);
    setError(null);
  };
  const setView = (next: ViewMode) => {
    if (next === view) return;
    setViewState(next);
    remember('vmgr:view', next);
    setSort(rememberedSort(side, next));
    setPage(1);
    setSelected(new Set());
    clearRows();
  };
  const changeTab = (next: Tab) => {
    if (next === tab) return;
    setTab(next);
    remember('vmgr:tab', next);
    setFilters(EMPTY_FILTERS);
    setPage(1);
    setSelected(new Set());
    setSort(rememberedSort(next === 'shows' ? 'shows' : 'movies', view));
    setFacets(null);
    clearRows();
  };
  // #2655: each library is a view of its own. switching saves where this
  // one was (filters, sort, layout) and opens the other as it was left
  const libKey = (lib: string) => `vmgr:lib:${side}:${lib || 'all'}`;
  const changeLibrary = (lib: string) => {
    if (lib === filters.video_library) return;
    remember(libKey(filters.video_library), { filters, sort, view });
    const saved = remembered<{ filters?: Filters; sort?: Sort; view?: ViewMode } | null>(
      libKey(lib),
      null,
    );
    setFilters({ ...EMPTY_FILTERS, ...(saved?.filters ?? {}), video_library: lib });
    if (saved?.sort) setSort(saved.sort);
    if (saved?.view && saved.view !== view) {
      setViewState(saved.view);
      remember('vmgr:view', saved.view);
    }
    setPage(1);
    setSelected(new Set());
    clearRows();
  };
  const changeFilters = useCallback((next: Filters) => {
    setFilters(next);
    setPage(1);
  }, []);
  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  // what there is to filter by, for this side
  useEffect(() => {
    if (tab === 'channels' || restricted || unusable) return;
    let live = true;
    fetchFacets(side)
      .then((f) => {
        if (!live) return;
        setAnimeSide(Boolean(f.anime_side));
        if (side === 'anime' && !f.anime_side) {
          // no anime library (any more): a remembered Anime tab or a saved
          // Anime view opens Shows, which lists every show
          setTab('shows');
          remember('vmgr:tab', 'shows');
          clearRows();
          return;
        }
        setFacets(f);
      })
      .catch((e: unknown) => {
        if (live && e instanceof ManagerError && e.status === 403) setRestricted(true);
      });
    return () => {
      live = false;
    };
  }, [side, tab, restricted, unusable, reloadKey]);

  // which tabs this profile can use (the library names any profile can read
  // say, with whether there is an anime side: a profile the manager is not
  // for reads no facets)
  useEffect(() => {
    let live = true;
    void fetchSides()
      .catch(() => null)
      .then((out) => {
        if (!live || !out) return;
        setUsable(out.sides);
        if (out.sides || restricted) setAnimeSide(out.animeSide);
      });
    return () => {
      live = false;
    };
  }, [restricted, reloadKey]);

  // a tab that can't be used isn't opened: the remembered one if it can be,
  // else Shows for Anime (anime are shows underneath), else the first usable
  useEffect(() => {
    const goTo = (next: Tab) => {
      setTab(next);
      remember('vmgr:tab', next);
      setFacets(null);
      clearRows();
    };
    if (usable) {
      if (usable[tab]) return;
      const next = tab === 'anime' && usable.shows ? 'shows' : TAB_ORDER.find((t) => usable[t]);
      if (next) goTo(next);
      return;
    }
    // a server that doesn't say: a profile the manager is not for has an Anime
    // tab only with an anime side
    if (restricted && !animeSide && tab === 'anime') goTo('shows');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [usable, restricted, animeSide, tab]);

  // the rows
  const searchKey = filters.search;
  useEffect(() => {
    if (tab === 'channels' || restricted || unusable) return;
    const request = ++requestRef.current;
    setLoading(true);
    const limit = LIMITS[view];
    const run = () => {
      const job =
        view === 'files'
          ? fetchFiles(side, filters, sort, page, limit).then((out) => {
              if (request !== requestRef.current) return;
              setFiles(out.items);
              setTotals({
                count: out.totals.files,
                size: out.totals.size_bytes,
                files: out.totals.files,
                pages: out.pagination.total_pages,
              });
            })
          : fetchTitles(side, filters, sort, page, limit).then((out) => {
              if (request !== requestRef.current) return;
              setTitles(out.items);
              setShelfThreshold(out.shelf_life_threshold ?? null);
              setTotals({
                count: out.totals.titles,
                size: out.totals.size_bytes,
                files: out.totals.files,
                pages: out.pagination.total_pages,
              });
            });
      job
        .then(() => request === requestRef.current && setError(null))
        .catch((e: unknown) => {
          if (request !== requestRef.current) return;
          if (e instanceof ManagerError && e.status === 403) setRestricted(true);
          else setError(e instanceof Error ? e.message : 'Could not load the library');
        })
        .finally(() => request === requestRef.current && setLoading(false));
    };
    // typing in search waits a moment; everything else is immediate
    const timer = window.setTimeout(run, searchKey ? 220 : 0);
    return () => window.clearTimeout(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [side, tab, view, filters, sort, page, restricted, unusable, reloadKey]);

  // a scan changes everything underneath the page
  useEffect(() => {
    const onProgress = (e: Event) => {
      const d = (e as CustomEvent).detail || {};
      setScan({
        running: true,
        label: d.percent ? `Scanning ${Math.round(d.percent)}%` : 'Scanning',
      });
    };
    const onDone = () => {
      setScan({ running: false, label: '' });
      reload();
    };
    document.addEventListener('soulsync:video-scan-progress', onProgress);
    document.addEventListener('soulsync:video-scan-done', onDone);
    return () => {
      document.removeEventListener('soulsync:video-scan-progress', onProgress);
      document.removeEventListener('soulsync:video-scan-done', onDone);
    };
  }, [reload]);

  const toggle = useCallback((id: number, on?: boolean) => {
    setSelected((prev) => {
      const next = new Set(prev);
      const want = on ?? !next.has(id);
      if (want) next.add(id);
      else next.delete(id);
      return next;
    });
  }, []);
  const pageIds = useMemo(
    () => (view === 'files' ? files.map((f) => f.id) : titles.map((t) => t.id)),
    [view, files, titles],
  );
  const togglePage = useCallback(
    (on: boolean) => {
      setSelected((prev) => {
        const next = new Set(prev);
        for (const id of pageIds) {
          if (on) next.add(id);
          else next.delete(id);
        }
        return next;
      });
    },
    [pageIds],
  );
  const selectAllMatching = async () => {
    try {
      const out = await fetchMatchingIds(side, filters);
      setSelected(new Set(out.ids));
      if (out.truncated)
        window.showToast?.(`Selected the first ${out.ids.length.toLocaleString()}`, 'info');
    } catch (e) {
      window.showToast?.(e instanceof Error ? e.message : 'Could not select them all', 'error');
    }
  };

  const toggleNeed = (need: Need) => {
    const has = filters.needs.includes(need);
    changeFilters({
      ...filters,
      needs: has ? filters.needs.filter((n) => n !== need) : [...filters.needs, need],
    });
  };
  /** a column head: the same column flips, a new one opens its own way */
  const changeSort = (by: string) => {
    pickSort(
      sort.by === by
        ? { by, dir: sort.dir === 'asc' ? 'desc' : 'asc' }
        : // Shelf Life opens lowest first: the titles worth a look
          { by, dir: defaultDir(by) },
    );
  };
  const pickSort = (next: Sort) => {
    setSort(next);
    rememberSort(side, view, next);
    setPage(1);
  };
  const changeColumns = (next: ColumnId[]) => {
    const all = { ...columns, [side]: next };
    setColumns(all);
    remember('vmgr:columns', all);
  };

  /** a saved view puts back the side, layout, filters, sort and columns */
  const applyView = (state: SavedView['state']) => {
    const nextTab: Tab = state.tab === 'shows' || state.tab === 'anime' ? state.tab : 'movies';
    const nextView: ViewMode = (['posters', 'table', 'files'] as const).includes(state.view)
      ? state.view
      : 'table';
    if (nextTab !== tab) {
      setTab(nextTab);
      remember('vmgr:tab', nextTab);
      setFacets(null);
    }
    setViewState(nextView);
    remember('vmgr:view', nextView);
    setFilters({ ...EMPTY_FILTERS, ...state.filters });
    setSort(state.sort?.by ? state.sort : DEFAULT_SORT[nextView]);
    if (state.columns?.length) {
      const all = { ...columns, [state.tab]: state.columns as ColumnId[] };
      setColumns(all);
      remember('vmgr:columns', all);
    }
    setPage(1);
    setSelected(new Set());
    clearRows();
  };

  const needsAttention = facets
    ? NEED_ORDER.reduce((sum, need) => sum + (facets.needs[need] ? 1 : 0), 0)
    : 0;
  const status = restricted ? (
    'Movies and shows from your media server'
  ) : facets && tab !== 'channels' ? (
    <>
      <b>{facets.titles.toLocaleString()}</b> {noun(side, facets.titles)}
      {facets.size_bytes ? (
        <>
          {' '}
          · <b>{formatSize(facets.size_bytes)}</b> in <b>{facets.files.toLocaleString()}</b> files
        </>
      ) : null}
      {facets.drives.length > 1 ? <> on {facets.drives.length} drives</> : null}
      {needsAttention ? null : facets.titles ? <> · nothing needs a look</> : null}
    </>
  ) : tab === 'channels' ? (
    'YouTube channels you follow'
  ) : (
    'Reading your library…'
  );

  const selecting = selected.size > 0;
  const filterCount = countFilters(filters);

  return (
    <PageFrame className={s.frame} data-video-manager="">
      <PageHeader
        title="Library"
        subtitle={status}
        actions={
          <>
            {restricted ? null : (
              <button
                type="button"
                className="pgf-btn"
                title="Recycle bin: deleted files you can still restore"
                aria-label="Recycle bin"
                onClick={() => window.videoOpenRecycleBin?.()}
              >
                {/* #2128: the bin was three clicks deep in Downloads */}
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={1.9}
                  aria-hidden="true"
                >
                  <path
                    d="M4 7h16M9 7V4h6v3M6 7l1 13h10l1-13M10 11v5M14 11v5"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
              </button>
            )}
            {restricted || tab === 'channels' ? null : (
              <button
                type="button"
                className="pgf-btn"
                title="Renames, moves and deletes made by hand, with undo"
                onClick={() => setHistoryOpen(true)}
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={1.9}
                  aria-hidden="true"
                >
                  <path
                    d="M4 12a8 8 0 1 0 2.6-5.9M4 4v5h5M12 8v4l3 2"
                    strokeLinecap="round"
                    strokeLinejoin="round"
                  />
                </svg>
                History
              </button>
            )}
            <button
              type="button"
              className="pgf-btn"
              disabled={scan.running}
              title="Read the media server again: every library or one"
              onClick={() => setScanAsk(true)}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.9}
                aria-hidden="true"
              >
                <path
                  d="M20 12a8 8 0 1 1-2.6-5.9M20 4v5h-5"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
              {scan.running ? scan.label : 'Scan'}
            </button>
          </>
        }
      />

      {scanAsk ? (
        <ScanDialog
          kind={side === 'shows' ? 'show' : 'movie'}
          prefer={libraryName || undefined}
          onClose={() => setScanAsk(false)}
        />
      ) : null}

      <PageBar
        end={
          tab === 'channels' ? null : (
            <>
              {restricted || view !== 'posters' ? null : (
                <CardSizeSlider
                  label="Poster size"
                  size={posterSize}
                  range={POSTER_SIZES}
                  onChange={setPosterSize}
                />
              )}
              {view !== 'posters' ? null : (
                <PosterBadgeMenu value={posterBadge} onChange={pickPosterBadge} />
              )}
              {restricted ? null : (
                <SortMenu
                  options={sortOptions(side, view, shelfThreshold != null)}
                  value={sort}
                  onChange={pickSort}
                />
              )}
              {restricted ? null : <ViewSwitch value={view} onChange={setView} />}
              <PageSearch
                value={filters.search}
                onChange={(search) => changeFilters({ ...filters, search })}
                placeholder={view === 'files' ? 'Search titles and file names' : `Search ${side}`}
              />
            </>
          )
        }
      >
        <PagePills<Tab>
          ariaLabel="Library"
          value={tab}
          onChange={changeTab}
          pills={TAB_ORDER.filter(usableTab).map((id) => ({
            id,
            label: TAB_LABEL[id],
            count: id === 'channels' ? undefined : side === id ? facets?.titles : null,
          }))}
        />
      </PageBar>

      {tab !== 'channels' && !restricted && (facets?.libraries.length ?? 0) > 1 ? (
        <div className={s.libraryRow}>
          <PagePills<string>
            ariaLabel="Which library"
            value={filters.video_library}
            onChange={changeLibrary}
            pills={[
              { id: '', label: side === 'shows' ? 'All shows' : 'All movies' },
              ...(facets?.libraries ?? []).map((l) => ({
                id: String(l.id),
                label: l.name,
                count: l.count ?? null,
              })),
            ]}
          />
          {libraryName && !loading ? (
            <span className={s.libraryFacts}>
              {libraryName}: {plural(totals.count, noun(side, 1), noun(side, 2))}
              {totals.size ? ` · ${formatSize(totals.size)}` : ''}
            </span>
          ) : null}
        </div>
      ) : null}

      {tab === 'channels' ? (
        <ChannelsGrid />
      ) : restricted ? (
        <LegacyPosters side={side} search={filters.search} />
      ) : (
        <>
          <div className={s.needsRow}>
            <div className={s.needs} role="group" aria-label="Needs a look">
              {NEED_ORDER.filter((need) => facets?.needs[need] || filters.needs.includes(need)).map(
                (need) => (
                  <button
                    key={need}
                    type="button"
                    className={s.need}
                    aria-pressed={filters.needs.includes(need)}
                    title={NEED_COPY[need][side]}
                    onClick={() => toggleNeed(need)}
                  >
                    {NEED_COPY[need].label}
                    <span className={s.needCount}>
                      {(facets?.needs[need] ?? 0).toLocaleString()}
                    </span>
                  </button>
                ),
              )}
            </div>
            <div className={s.needsEnd}>
              <ViewsMenu
                current={{ tab: side, view, filters, sort, columns: sideColumns }}
                onApply={applyView}
              />
              <button
                type="button"
                className={s.filterBtn}
                aria-expanded={filtersOpen}
                onClick={() => setFiltersOpen((o) => !o)}
              >
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth={1.9}
                  aria-hidden="true"
                >
                  <path d="M4 6h16M7 12h10M10 18h4" strokeLinecap="round" />
                </svg>
                Filters
                {filterCount ? <span className={s.filterCount}>{filterCount}</span> : null}
              </button>
            </div>
          </div>

          {filtersOpen && facets ? (
            <FilterPanel
              side={side}
              view={view}
              facets={facets}
              filters={filters}
              onChange={changeFilters}
              onClose={() => setFiltersOpen(false)}
            />
          ) : null}
          <ActiveFilters side={side} filters={filters} facets={facets} onChange={changeFilters} />

          {undoable ? (
            <UndoStrip undoable={undoable} onDone={reload} onDismiss={() => setUndoable(null)} />
          ) : null}

          <div className={s.resultLine}>
            <span>
              {loading && !totals.count ? (
                'Loading…'
              ) : view === 'files' ? (
                <>
                  <b>{plural(totals.count, 'file', 'files')}</b>
                  {totals.size ? <> · {formatSize(totals.size)}</> : null}
                </>
              ) : (
                <>
                  <b>
                    {totals.count.toLocaleString()} {noun(side, totals.count)}
                  </b>
                  {totals.size ? <> · {formatSize(totals.size)}</> : null}
                </>
              )}
            </span>
            {view !== 'files' && totals.count > pageIds.length && !selecting ? (
              <button type="button" className={s.linkBtn} onClick={() => void selectAllMatching()}>
                Select all {totals.count.toLocaleString()}
              </button>
            ) : null}
          </div>

          {error ? <div className={s.empty}>{error}</div> : null}
          {!error && loading && pageIds.length === 0 ? (
            <div className={s.skeleton} aria-busy="true" aria-label="Loading">
              {Array.from({ length: 8 }, (_, i) => (
                <span key={i} />
              ))}
            </div>
          ) : null}
          {!error && !loading && totals.count === 0 ? (
            <div className={s.empty}>
              <strong>Nothing matches</strong>
              <span>
                {filterCount || filters.needs.length || filters.search
                  ? 'Try fewer filters.'
                  : 'Scan your media server to fill the library.'}
              </span>
              {filterCount || filters.needs.length || filters.search ? (
                <button
                  type="button"
                  className="pgf-btn"
                  onClick={() => changeFilters(EMPTY_FILTERS)}
                >
                  Clear filters
                </button>
              ) : null}
            </div>
          ) : null}

          {!error && view === 'posters' ? (
            <PosterGrid
              rows={titles}
              side={side}
              selected={selected}
              selecting={selecting}
              loading={loading}
              cardSize={posterSize}
              onToggle={toggle}
              onEdit={(row) => setEditing({ kind: row.kind, id: row.id })}
              shelfThreshold={shelfThreshold}
              badge={posterBadge}
            />
          ) : null}
          {!error && view === 'table' ? (
            <TitleTable
              rows={titles}
              side={side}
              facets={facets}
              columns={sideColumns}
              onColumns={changeColumns}
              sort={sort}
              onSort={changeSort}
              selected={selected}
              onToggle={toggle}
              onTogglePage={togglePage}
              loading={loading}
              onEdit={(row) => setEditing({ kind: row.kind, id: row.id })}
              shelfThreshold={shelfThreshold}
            />
          ) : null}
          {!error && view === 'files' ? (
            <FilesTable
              rows={files}
              side={side}
              sort={sort}
              onSort={changeSort}
              selected={selected}
              onToggle={toggle}
              onTogglePage={togglePage}
              loading={loading}
            />
          ) : null}

          {totals.pages > 1 ? (
            <nav className={s.pager} aria-label="Pages">
              <button
                type="button"
                className="pgf-btn"
                disabled={page <= 1}
                onClick={() => setPage(page - 1)}
              >
                Previous
              </button>
              <span>
                Page <b>{page}</b> of {totals.pages.toLocaleString()}
              </span>
              <button
                type="button"
                className="pgf-btn"
                disabled={page >= totals.pages}
                onClick={() => setPage(page + 1)}
              >
                Next
              </button>
            </nav>
          ) : null}

          {selecting ? (
            <BulkBar
              side={side}
              view={view}
              ids={[...selected]}
              facets={facets}
              videoLibrary={filters.video_library}
              libraryName={libraryName}
              onClear={() => setSelected(new Set())}
              onDone={(done) => {
                setSelected(new Set());
                setUndoable(done ?? null);
                reload();
              }}
            />
          ) : null}
        </>
      )}

      {editing ? (
        <TitleSheet
          kind={editing.kind}
          id={editing.id}
          facets={facets}
          onClose={() => setEditing(null)}
          onChanged={(done) => {
            if (done) setUndoable(done);
            reload();
          }}
        />
      ) : null}
      {historyOpen ? (
        <HistoryDialog onClose={() => setHistoryOpen(false)} onChanged={reload} />
      ) : null}
    </PageFrame>
  );
}
