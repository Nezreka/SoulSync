/**
 * #2469: a Sort menu beside Views and Filters, in every view (the poster grid
 * had no way to sort at all). Only the orders the server really has
 * (core/video/library_manager.py _SORT_KEYS / _FILE_SORT_KEYS). The choice is
 * remembered per side and per view, so Movies and TV keep their own.
 */
import type { Side, Sort } from './types';

import s from './video-manager.module.css';

type ViewMode = 'posters' | 'table' | 'files';

export interface SortOption {
  by: string;
  label: string;
}

const TITLE_SORTS: SortOption[] = [
  { by: 'title', label: 'Title' },
  { by: 'added', label: 'Date added' },
  { by: 'year', label: 'Release year' },
  { by: 'rating', label: 'Rating' },
  { by: 'size', label: 'Size on disk' },
  { by: 'resolution', label: 'Quality' },
  { by: 'runtime', label: 'Runtime' },
  { by: 'files', label: 'Files' },
];
const SHOW_SORTS: SortOption[] = [
  { by: 'episodes', label: 'Episodes' },
  { by: 'missing', label: 'Missing episodes' },
];
const FILE_SORTS: SortOption[] = [
  { by: 'title', label: 'Title' },
  { by: 'added', label: 'Date added' },
  { by: 'size', label: 'Size on disk' },
  { by: 'resolution', label: 'Quality' },
  { by: 'runtime', label: 'Runtime' },
  { by: 'codec', label: 'Codec' },
  { by: 'path', label: 'Path' },
];

/** the orders a side and view can sort by; Shelf Life only while its job has scored */
export function sortOptions(side: Side, view: ViewMode, shelfLife: boolean): SortOption[] {
  if (view === 'files') return FILE_SORTS;
  return [
    ...TITLE_SORTS,
    ...(side === 'shows' ? SHOW_SORTS : []),
    ...(shelfLife ? [{ by: 'shelf_life', label: 'Shelf Life' }] : []),
  ];
}

/** words and paths read A to Z, Shelf Life lowest first, everything else biggest or newest first */
export function defaultDir(by: string): Sort['dir'] {
  return by === 'title' || by === 'path' || by === 'codec' || by === 'shelf_life' ? 'asc' : 'desc';
}

const KEY = 'vmgr:sort';
const FALLBACK: Sort = { by: 'title', dir: 'asc' };

function readAll(): Record<string, Sort> {
  try {
    const raw = window.localStorage.getItem(KEY);
    const parsed: unknown = raw ? JSON.parse(raw) : null;
    return parsed && typeof parsed === 'object' ? (parsed as Record<string, Sort>) : {};
  } catch {
    return {};
  }
}

/** the order last picked for this side and view, else Title A to Z */
export function rememberedSort(side: Side, view: ViewMode): Sort {
  const got = readAll()[`${side}:${view}`];
  const known = sortOptions(side, view, true).some((o) => o.by === got?.by);
  return got && known && (got.dir === 'asc' || got.dir === 'desc') ? got : FALLBACK;
}

export function rememberSort(side: Side, view: ViewMode, sort: Sort) {
  try {
    window.localStorage.setItem(KEY, JSON.stringify({ ...readAll(), [`${side}:${view}`]: sort }));
  } catch {
    /* private mode: the order just isn't kept */
  }
}

export function SortMenu({
  options,
  value,
  onChange,
}: {
  options: SortOption[];
  value: Sort;
  onChange: (next: Sort) => void;
}) {
  const current = options.some((o) => o.by === value.by) ? value.by : 'title';
  const asc = value.dir === 'asc';
  return (
    <div className={s.sortMenu} role="group" aria-label="Sort">
      <label className={s.sortLabel}>
        <span>Sort</span>
        <select
          className={s.sortSelect}
          value={current}
          onChange={(e) => onChange({ by: e.target.value, dir: defaultDir(e.target.value) })}
        >
          {options.map((o) => (
            <option key={o.by} value={o.by}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      <button
        type="button"
        className={s.viewBtn}
        aria-label={asc ? 'Ascending, switch to descending' : 'Descending, switch to ascending'}
        title={asc ? 'Ascending' : 'Descending'}
        onClick={() => onChange({ by: current, dir: asc ? 'desc' : 'asc' })}
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.8}
          aria-hidden="true"
        >
          <path d={asc ? 'M12 19V5M6 11l6-6 6 6' : 'M12 5v14M6 13l6 6 6-6'} />
        </svg>
      </button>
    </div>
  );
}
