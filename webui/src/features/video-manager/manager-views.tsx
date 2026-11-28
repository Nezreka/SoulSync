/** the three views of the library: posters, a table of titles, a table of files. */

import clsx from 'clsx';
import { useEffect, useRef, useState, type ReactNode } from 'react';

import { cardGridStyle } from '@/components/card-size';
import {
  movieHref,
  openInPlayer,
  showHref,
  usePlayable,
} from '@/features/video-library/play-in-player';
import { cardFadeIn } from '@/routes/library/-ui/card-fade';

import type { Facets, FileRow, ShelfLife, Side, Sort, TitleRow } from './types';

import {
  channelsLabel,
  codecName,
  formatDate,
  formatRuntime,
  formatSize,
  languageCodes,
  shortPath,
} from './format';
import { openTitle } from './manager-page';
import s from './video-manager.module.css';

const POSTER_W = 342;

/** someone who asked their system for less motion gets the cards without the rise */
const STILL =
  typeof window !== 'undefined' &&
  Boolean(window.matchMedia?.('(prefers-reduced-motion: reduce)').matches);

/** ``version`` (an overlay's applied time, #2491) changes the address when
 *  the poster changes, so the browser asks for the new one at once */
export function posterUrl(
  kind: 'movie' | 'show',
  id: number,
  width = POSTER_W,
  version?: string | null,
) {
  return (
    `/api/video/poster/${kind}/${id}?w=${width}` +
    (version ? `&v=${encodeURIComponent(version)}` : '')
  );
}

function Poster({ row, small = false }: { row: TitleRow; small?: boolean }) {
  const [failed, setFailed] = useState(false);
  // a poster fades in when it has arrived, so a slow one never pops
  const [shown, setShown] = useState(false);
  if (!row.has_poster || failed) {
    return (
      <div className={clsx(s.posterEmpty, small && s.posterSmall)} aria-hidden="true">
        {row.title.slice(0, 1).toUpperCase()}
      </div>
    );
  }
  return (
    <img
      className={clsx(s.posterImg, small && s.posterSmall)}
      src={posterUrl(row.kind, row.id, small ? 92 : POSTER_W, row.overlay_at)}
      alt=""
      loading="lazy"
      decoding="async"
      data-shown={shown || undefined}
      // an image already in the cache is complete before React attaches onLoad
      ref={(img) => {
        if (img?.complete && img.naturalWidth > 0) setShown(true);
      }}
      onLoad={() => setShown(true)}
      onError={() => setFailed(true)}
    />
  );
}

/** resolution as a quiet badge; the top tier gets the accent */
export function ResBadge({ label }: { label: string }) {
  if (!label) return null;
  return <span className={clsx(s.res, label === '4K' && s.resTop)}>{label}</span>;
}

function Check({
  checked,
  label,
  onChange,
}: {
  checked: boolean;
  label: string;
  onChange: (on: boolean) => void;
}) {
  return (
    <label className={s.check} onClick={(e) => e.stopPropagation()}>
      <input
        type="checkbox"
        checked={checked}
        aria-label={label}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span aria-hidden="true" />
    </label>
  );
}

/** what a title needs, as small flags beside its name */
function Flags({ row }: { row: TitleRow }) {
  const flags: [string, string][] = [];
  if (!row.matched) flags.push(['Unmatched', 'SoulSync could not identify this']);
  if (row.below_cutoff) flags.push(['Below quality', `Its profile asks for ${row.cutoff}`]);
  if (row.extra_copies) flags.push([`+${row.extra_copies}`, 'Extra copies on disk']);
  if (!row.monitored) flags.push(['Off', 'Not monitored']);
  if (row.locked)
    flags.push(['Locked', 'Reviewed and locked: automation leaves it and its files alone']);
  if (!flags.length) return null;
  return (
    <span className={s.flags}>
      {flags.map(([text, title]) => (
        <span key={text} className={s.flag} title={title}>
          {text}
        </span>
      ))}
    </span>
  );
}

/**
 * the Shelf Life job's verdict on a title: its score in a colour band against
 * the job's threshold (red = flagged for cleanup, amber = just above the line,
 * green = clear), or a shield when a gate protects it. nothing when unscored.
 */
export function ShelfBadge({ value, threshold }: { value?: ShelfLife; threshold: number }) {
  if (!value) return null;
  if (value.gate) {
    const why = `Shelf Life: protected, ${value.gate_text || 'kept'}`;
    return (
      <span className={clsx(s.shelf, s.shelfGate)} title={why} aria-label={why} role="img">
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.9}>
          <path d="M12 3l7 3v5c0 4.5-3 8.2-7 10-4-1.8-7-5.5-7-10V6z" strokeLinejoin="round" />
        </svg>
      </span>
    );
  }
  if (value.score == null) return null;
  const band = value.score < threshold ? 'low' : value.score < threshold + 15 ? 'mid' : 'ok';
  return (
    <span
      className={s.shelf}
      data-band={band}
      title={`Shelf Life ${value.score}${band === 'low' ? ', flagged for cleanup' : ''}`}
    >
      {value.score}
    </span>
  );
}

/* ── posters ──────────────────────────────────────────────────────────────── */

/**
 * #2492: SoulSync's own quality badge on a poster. Off over a poster with an
 * overlay, its own logos would sit under the badge; or off everywhere. It's
 * the page's decoration only: the poster, its overlay and the title's quality
 * are untouched. Kept per browser, like the poster size.
 */
export type PosterBadge = 'always' | 'overlay' | 'never';

const BADGE_KEY = 'vmgr:posterBadge';

export function rememberedPosterBadge(): PosterBadge {
  try {
    const got = window.localStorage.getItem(BADGE_KEY);
    return got === 'overlay' || got === 'never' ? got : 'always';
  } catch {
    return 'always';
  }
}

export function rememberPosterBadge(value: PosterBadge) {
  try {
    window.localStorage.setItem(BADGE_KEY, value);
  } catch {
    /* private mode: it just isn't kept */
  }
}

/** the quality badge shows on this poster */
export function showsQualityBadge(row: Pick<TitleRow, 'overlay'>, badge: PosterBadge): boolean {
  return badge === 'always' || (badge === 'overlay' && !row.overlay);
}

export function PosterBadgeMenu({
  value,
  onChange,
}: {
  value: PosterBadge;
  onChange: (next: PosterBadge) => void;
}) {
  return (
    <label className={s.sortLabel} title="SoulSync's quality badge on each poster">
      <span>Quality badge</span>
      <select
        className={s.sortSelect}
        value={value}
        onChange={(e) => onChange(e.target.value as PosterBadge)}
      >
        <option value="always">On every poster</option>
        <option value="overlay">Not over overlays</option>
        <option value="never">Off</option>
      </select>
    </label>
  );
}

export function PosterGrid({
  rows,
  side,
  selected,
  selecting,
  loading,
  cardSize = null,
  onToggle,
  onEdit,
  shelfThreshold = null,
  badge = 'always',
}: {
  rows: TitleRow[];
  side: Side;
  selected: Set<number>;
  selecting: boolean;
  loading: boolean;
  /** #2108: the chosen poster width, or null for the grid's own */
  cardSize?: number | null;
  onToggle: (id: number, on?: boolean) => void;
  onEdit: (row: TitleRow) => void;
  /** the Shelf Life job's threshold, only while it is on and has scored */
  shelfThreshold?: number | null;
  /** #2492: where SoulSync's own quality badge shows */
  badge?: PosterBadge;
}) {
  // Play / Resume in soulsync's player for the owned ones this profile can play (#2525)
  const playable = usePlayable(
    rows.filter((r) => r.owned).map((r) => ({ kind: r.kind, id: r.id })),
  );
  return (
    <div
      className={clsx(s.grid, loading && s.dim)}
      style={cardGridStyle(cardSize)}
      data-selecting={selecting || undefined}
    >
      {rows.map((row, index) => {
        const picked = selected.has(row.id);
        const play = !selecting ? playable.get(`${row.kind}:${row.id}`) : undefined;
        const owned = row.episodes_owned ?? 0;
        const total = row.episodes_total ?? 0;
        return (
          <article
            key={row.id}
            className={clsx(s.card, picked && s.cardPicked)}
            // the same rise and fade the music library's artist and album
            // cards arrive with, one after another
            style={STILL ? undefined : { animation: cardFadeIn(index) }}
          >
            <a
              className={s.cardArt}
              aria-label={row.title}
              href={`/video-detail/library/${row.kind}/${row.id}`}
              onClick={(e) => {
                if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
                e.preventDefault();
                if (selecting) onToggle(row.id);
                else openTitle(row.kind, row.id);
              }}
            >
              <Poster row={row} />
              {row.resolution ? (
                showsQualityBadge(row, badge) ? (
                  <span className={s.cardRes}>
                    <ResBadge label={row.resolution} />
                  </span>
                ) : null
              ) : !row.owned ? (
                <span className={s.cardRes}>
                  <span className={s.res}>Wanted</span>
                </span>
              ) : null}
              {shelfThreshold != null && row.shelf_life ? (
                <span className={s.cardShelf}>
                  <ShelfBadge value={row.shelf_life} threshold={shelfThreshold} />
                </span>
              ) : null}
            </a>
            {play?.play ? (
              <button
                type="button"
                className={clsx(s.cardPlay, play.resume && s.cardPlayResume)}
                aria-label={`${play.resume ? 'Resume' : 'Play'} ${row.title} in the player`}
                title={`${play.resume ? 'Resume' : 'Play'} in the SoulSync player`}
                onClick={() =>
                  openInPlayer(row.kind === 'movie' ? movieHref(row.id) : showHref(row.id))
                }
              >
                <svg viewBox="0 0 24 24" aria-hidden="true">
                  <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
                </svg>
              </button>
            ) : null}
            <span className={s.cardCheck}>
              <Check
                checked={picked}
                label={`Select ${row.title}`}
                onChange={(on) => onToggle(row.id, on)}
              />
            </span>
            <button
              type="button"
              className={s.cardEdit}
              aria-label={`Edit ${row.title}`}
              title="Edit"
              onClick={() => onEdit(row)}
            >
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth={1.9}
                aria-hidden="true"
              >
                <path
                  d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                />
              </svg>
            </button>
            <div className={s.cardBody}>
              <h3 className={s.cardTitle} title={row.display_title ?? row.title}>
                {row.display_title ?? row.title}
              </h3>
              <p className={s.cardMeta}>
                {[
                  row.year,
                  side !== 'movies' ? `${owned}/${total} episodes` : null,
                  formatSize(row.size_bytes),
                ]
                  .filter(Boolean)
                  .join(' · ')}
              </p>
              {side !== 'movies' && total ? (
                <div className={s.progress} aria-hidden="true">
                  <span style={{ width: `${Math.min(100, Math.round((100 * owned) / total))}%` }} />
                </div>
              ) : null}
            </div>
          </article>
        );
      })}
    </div>
  );
}

/* ── the table of titles ──────────────────────────────────────────────────── */

export type ColumnId =
  | 'year'
  | 'quality'
  | 'video'
  | 'audio'
  | 'subtitles'
  | 'size'
  | 'files'
  | 'episodes'
  | 'missing'
  | 'drive'
  | 'profile'
  | 'added'
  | 'rating'
  | 'runtime'
  | 'genres'
  | 'status'
  | 'shelf_life';

interface Column {
  id: ColumnId;
  label: string;
  /** the server sort it maps to, when it has one */
  sort?: string;
  align?: 'right';
  sides?: Side[];
  /** a list that gives way when the table runs out of room: cut short, in full on hover */
  clip?: (row: TitleRow) => string;
  /** only offered while the Shelf Life job is on and has scored */
  shelfLife?: boolean;
  render: (row: TitleRow, facets: Facets | null, shelfThreshold: number | null) => ReactNode;
}

function MixBar({ row }: { row: TitleRow }) {
  const total = row.file_count || 1;
  const order = ['4K', '1080p', '720p', 'SD'];
  const parts = order.filter((label) => row.resolution_mix[label]);
  if (parts.length <= 1) return <ResBadge label={row.resolution} />;
  return (
    <span className={s.mix} title={parts.map((p) => `${row.resolution_mix[p]} × ${p}`).join(', ')}>
      <span className={s.mixBar} aria-hidden="true">
        {parts.map((label) => (
          <span
            key={label}
            data-res={label}
            style={{ width: `${(100 * row.resolution_mix[label]) / total}%` }}
          />
        ))}
      </span>
      <span className={s.mixText}>{parts.join(' · ')}</span>
    </span>
  );
}

const COLUMNS: Column[] = [
  { id: 'year', label: 'Year', sort: 'year', render: (r) => r.year ?? '' },
  {
    id: 'episodes',
    label: 'Episodes',
    sort: 'episodes',
    sides: ['shows'],
    render: (r) => {
      const owned = r.episodes_owned ?? 0;
      const total = r.episodes_total ?? 0;
      return (
        <span className={s.episodes}>
          <span className={s.progress} aria-hidden="true">
            <span style={{ width: total ? `${Math.min(100, (100 * owned) / total)}%` : 0 }} />
          </span>
          <span>
            {owned} / {total}
          </span>
        </span>
      );
    },
  },
  {
    id: 'missing',
    label: 'Missing',
    sort: 'missing',
    align: 'right',
    sides: ['shows'],
    render: (r) => (r.episodes_missing ? <span className={s.warn}>{r.episodes_missing}</span> : ''),
  },
  {
    id: 'quality',
    label: 'Quality',
    sort: 'resolution',
    render: (r) => (r.kind === 'show' ? <MixBar row={r} /> : <ResBadge label={r.resolution} />),
  },
  {
    id: 'video',
    label: 'Video',
    // the codec and the picture; the sound has a column of its own
    render: (r) =>
      [r.video_codecs.map(codecName).slice(0, 2).join(' / '), r.dynamic_range[0]]
        .filter(Boolean)
        .join(' · '),
  },
  {
    id: 'audio',
    label: 'Audio',
    clip: (r) =>
      [
        r.audio_languages.map((c) => c.toUpperCase()).join(', '),
        r.atmos ? 'Atmos' : channelsLabel(r.audio_channels),
      ]
        .filter(Boolean)
        .join(' · '),
    render: (r) =>
      [languageCodes(r.audio_languages), r.atmos ? 'Atmos' : channelsLabel(r.audio_channels)]
        .filter(Boolean)
        .join(' · '),
  },
  {
    id: 'subtitles',
    label: 'Subtitles',
    clip: (r) => r.subtitle_languages.map((c) => c.toUpperCase()).join(', '),
    render: (r) =>
      r.subtitle_languages.length ? (
        languageCodes(r.subtitle_languages, 4)
      ) : r.owned && r.unprobed_files < r.file_count ? (
        <span className={s.muted}>None</span>
      ) : (
        ''
      ),
  },
  {
    id: 'size',
    label: 'Size',
    sort: 'size',
    align: 'right',
    render: (r) => formatSize(r.size_bytes),
  },
  { id: 'files', label: 'Files', sort: 'files', align: 'right', render: (r) => r.file_count || '' },
  {
    id: 'drive',
    label: 'Drive',
    render: (r) => (r.drive ? <span title={r.path ?? undefined}>{r.drive}</span> : ''),
  },
  {
    id: 'profile',
    label: 'Profile',
    render: (r, facets) =>
      r.quality_profile_id
        ? (facets?.quality_profiles.find((p) => p.id === r.quality_profile_id)?.name ?? 'Custom')
        : 'Default',
  },
  {
    id: 'rating',
    label: 'Rating',
    sort: 'rating',
    align: 'right',
    render: (r) => (r.rating ? r.rating.toFixed(1) : ''),
  },
  {
    id: 'runtime',
    label: 'Runtime',
    sort: 'runtime',
    align: 'right',
    render: (r) => formatRuntime((r.runtime_minutes || 0) * 60),
  },
  { id: 'genres', label: 'Genres', render: (r) => r.genres.slice(0, 3).join(', ') },
  { id: 'status', label: 'Status', render: (r) => r.status ?? '' },
  { id: 'added', label: 'Added', sort: 'added', render: (r) => formatDate(r.added_at) },
  {
    id: 'shelf_life',
    label: 'Shelf Life',
    sort: 'shelf_life',
    align: 'right',
    shelfLife: true,
    render: (r, _facets, threshold) =>
      threshold != null ? <ShelfBadge value={r.shelf_life} threshold={threshold} /> : '',
  },
];

/** the columns this side can show, the Shelf Life one only while it has scores */
function columnsFor(side: Side, shelfThreshold: number | null): Column[] {
  // anime is shows underneath: it has the shows' columns
  const as: Side = side === 'anime' ? 'shows' : side;
  return COLUMNS.filter(
    (c) => (!c.sides || c.sides.includes(as)) && (!c.shelfLife || shelfThreshold != null),
  );
}

export function defaultColumns(side: Side): ColumnId[] {
  return side !== 'movies'
    ? ['episodes', 'missing', 'quality', 'size', 'drive', 'shelf_life']
    : ['year', 'quality', 'video', 'audio', 'subtitles', 'size', 'drive', 'shelf_life'];
}

function SortHead({
  label,
  sortKey,
  sort,
  onSort,
  align,
}: {
  label: string;
  sortKey?: string;
  sort: Sort;
  onSort: (by: string) => void;
  align?: 'right';
}) {
  if (!sortKey) return <th className={clsx(align === 'right' && s.right)}>{label}</th>;
  const on = sort.by === sortKey;
  return (
    <th
      className={clsx(align === 'right' && s.right)}
      aria-sort={on ? (sort.dir === 'asc' ? 'ascending' : 'descending') : 'none'}
    >
      <button
        type="button"
        className={clsx(s.sortBtn, on && s.sortOn)}
        onClick={() => onSort(sortKey)}
      >
        {label}
        <svg viewBox="0 0 12 12" aria-hidden="true" data-dir={on ? sort.dir : undefined}>
          <path d="M3 5l3-3 3 3M3 7l3 3 3-3" fill="none" stroke="currentColor" strokeWidth={1.4} />
        </svg>
      </button>
    </th>
  );
}

function ColumnPicker({
  side,
  value,
  onChange,
  shelfThreshold,
}: {
  side: Side;
  value: ColumnId[];
  onChange: (next: ColumnId[]) => void;
  shelfThreshold: number | null;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', close);
    return () => document.removeEventListener('mousedown', close);
  }, [open]);
  const available = columnsFor(side, shelfThreshold);
  return (
    <div className={s.picker} ref={ref}>
      <button
        type="button"
        className={s.iconBtn}
        aria-label="Choose columns"
        aria-expanded={open}
        title="Columns"
        onClick={() => setOpen((o) => !o)}
      >
        <svg
          viewBox="0 0 24 24"
          fill="none"
          stroke="currentColor"
          strokeWidth={1.9}
          aria-hidden="true"
        >
          <path d="M5 4v16M12 4v16M19 4v16" strokeLinecap="round" />
        </svg>
      </button>
      {open ? (
        <div className={s.pickerMenu} role="menu">
          <p className={s.pickerTitle}>Columns</p>
          {available.map((column) => {
            const on = value.includes(column.id);
            return (
              <label key={column.id} className={s.pickerItem}>
                <input
                  type="checkbox"
                  checked={on}
                  onChange={() =>
                    onChange(
                      on
                        ? value.filter((id) => id !== column.id)
                        : available
                            .filter((c) => c.id === column.id || value.includes(c.id))
                            .map((c) => c.id),
                    )
                  }
                />
                {column.label}
              </label>
            );
          })}
          <button
            type="button"
            className={s.linkBtn}
            onClick={() => onChange(defaultColumns(side))}
          >
            Reset
          </button>
        </div>
      ) : null}
    </div>
  );
}

export function TitleTable({
  rows,
  side,
  facets,
  columns,
  onColumns,
  sort,
  onSort,
  selected,
  onToggle,
  onTogglePage,
  loading,
  onEdit,
  shelfThreshold = null,
}: {
  rows: TitleRow[];
  side: Side;
  facets: Facets | null;
  columns: ColumnId[];
  onColumns: (next: ColumnId[]) => void;
  sort: Sort;
  onSort: (by: string) => void;
  selected: Set<number>;
  onToggle: (id: number, on?: boolean) => void;
  onTogglePage: (on: boolean) => void;
  loading: boolean;
  onEdit: (row: TitleRow) => void;
  /** the Shelf Life job's threshold, only while it is on and has scored */
  shelfThreshold?: number | null;
}) {
  const shown = columnsFor(side, shelfThreshold).filter((c) => columns.includes(c.id));
  const allPicked = rows.length > 0 && rows.every((r) => selected.has(r.id));
  return (
    <div className={clsx(s.tableWrap, loading && s.dim)}>
      <table className={s.table}>
        <thead>
          <tr>
            <th className={s.checkCell}>
              <Check checked={allPicked} label="Select this page" onChange={onTogglePage} />
            </th>
            <SortHead label="Title" sortKey="title" sort={sort} onSort={onSort} />
            {shown.map((c) => (
              <SortHead
                key={c.id}
                label={c.label}
                sortKey={c.sort}
                sort={sort}
                onSort={onSort}
                align={c.align}
              />
            ))}
            <th className={s.endCell}>
              <ColumnPicker
                side={side}
                value={columns}
                onChange={onColumns}
                shelfThreshold={shelfThreshold}
              />
            </th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const picked = selected.has(row.id);
            return (
              <tr key={row.id} className={clsx(picked && s.rowPicked, !row.owned && s.rowWanted)}>
                <td className={s.checkCell}>
                  <Check
                    checked={picked}
                    label={`Select ${row.title}`}
                    onChange={(on) => onToggle(row.id, on)}
                  />
                </td>
                <td className={s.titleCell}>
                  <a
                    className={s.titleLink}
                    href={`/video-detail/library/${row.kind}/${row.id}`}
                    onClick={(e) => {
                      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
                        return;
                      e.preventDefault();
                      openTitle(row.kind, row.id);
                    }}
                  >
                    <Poster row={row} small />
                    <span className={s.titleText}>
                      <span className={s.titleName} title={row.display_title ?? row.title}>
                        {row.display_title ?? row.title}
                      </span>
                      <Flags row={row} />
                    </span>
                  </a>
                </td>
                {shown.map((c) => (
                  <td
                    key={c.id}
                    className={clsx(c.align === 'right' && s.right, c.clip && s.clipCell)}
                  >
                    {c.clip ? (
                      <span className={s.clip} title={c.clip(row) || undefined}>
                        {c.render(row, facets, shelfThreshold)}
                      </span>
                    ) : (
                      c.render(row, facets, shelfThreshold)
                    )}
                  </td>
                ))}
                <td className={s.endCell}>
                  <button
                    type="button"
                    className={s.iconBtn}
                    aria-label={`Edit ${row.title}`}
                    title="Edit"
                    onClick={() => onEdit(row)}
                  >
                    <svg
                      viewBox="0 0 24 24"
                      fill="none"
                      stroke="currentColor"
                      strokeWidth={1.9}
                      aria-hidden="true"
                    >
                      <path
                        d="M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4"
                        strokeLinecap="round"
                        strokeLinejoin="round"
                      />
                    </svg>
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/* ── the table of files ───────────────────────────────────────────────────── */

export function FilesTable({
  rows,
  side,
  sort,
  onSort,
  selected,
  onToggle,
  onTogglePage,
  loading,
}: {
  rows: FileRow[];
  side: Side;
  sort: Sort;
  onSort: (by: string) => void;
  selected: Set<number>;
  onToggle: (id: number, on?: boolean) => void;
  onTogglePage: (on: boolean) => void;
  loading: boolean;
}) {
  const allPicked = rows.length > 0 && rows.every((r) => selected.has(r.id));
  return (
    <div className={clsx(s.tableWrap, loading && s.dim)}>
      <table className={clsx(s.table, s.filesTable)}>
        <thead>
          <tr>
            <th className={s.checkCell}>
              <Check checked={allPicked} label="Select this page" onChange={onTogglePage} />
            </th>
            <SortHead
              label={side !== 'movies' ? 'Episode' : 'Movie'}
              sortKey="title"
              sort={sort}
              onSort={onSort}
            />
            <SortHead label="File" sortKey="path" sort={sort} onSort={onSort} />
            <SortHead label="Quality" sortKey="resolution" sort={sort} onSort={onSort} />
            <SortHead label="Video" sortKey="codec" sort={sort} onSort={onSort} />
            <th>Audio</th>
            <th>Subtitles</th>
            <SortHead label="Size" sortKey="size" sort={sort} onSort={onSort} align="right" />
            <SortHead label="Added" sortKey="added" sort={sort} onSort={onSort} />
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => {
            const picked = selected.has(row.id);
            const episode =
              row.season_number != null && row.episode_number != null
                ? `S${String(row.season_number).padStart(2, '0')}E${String(row.episode_number).padStart(2, '0')}`
                : '';
            return (
              <tr key={row.id} className={clsx(picked && s.rowPicked)}>
                <td className={s.checkCell}>
                  <Check
                    checked={picked}
                    label={`Select ${row.filename}`}
                    onChange={(on) => onToggle(row.id, on)}
                  />
                </td>
                <td className={s.fileTitle}>
                  <a
                    className={s.fileTitleLink}
                    href={`/video-detail/library/${row.kind}/${row.title_id}`}
                    onClick={(e) => {
                      if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey)
                        return;
                      e.preventDefault();
                      openTitle(row.kind, row.title_id);
                    }}
                  >
                    <span className={s.titleName} title={row.title}>
                      {row.title}
                    </span>
                    <span className={s.muted}>
                      {episode
                        ? [episode, row.episode_title].filter(Boolean).join(' · ')
                        : row.year}
                    </span>
                  </a>
                </td>
                <td className={s.filePath} title={row.path}>
                  <span className={s.fileName}>{row.filename}</span>
                  <span className={s.muted}>
                    {shortPath(row.path.slice(0, -row.filename.length), 2)}
                  </span>
                </td>
                <td>
                  <ResBadge label={row.resolution} />
                  {row.dynamic_range ? <span className={s.hdr}>{row.dynamic_range}</span> : null}
                </td>
                <td>
                  {[codecName(row.video_codec), row.release_source].filter(Boolean).join(' · ')}
                </td>
                <td>
                  {row.probed ? (
                    [
                      languageCodes(row.audio_languages),
                      codecName(row.audio_codec),
                      row.atmos ? 'Atmos' : channelsLabel(row.audio_channels),
                    ]
                      .filter(Boolean)
                      .join(' · ')
                  ) : (
                    <span className={s.muted}>Not read yet</span>
                  )}
                </td>
                <td>
                  {row.subtitle_languages.length ? (
                    languageCodes(row.subtitle_languages, 4)
                  ) : row.probed ? (
                    <span className={s.muted}>None</span>
                  ) : (
                    ''
                  )}
                </td>
                <td className={s.right}>{formatSize(row.size_bytes)}</td>
                <td>{formatDate(row.added_at)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
