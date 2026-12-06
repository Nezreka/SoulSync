/** the pieces every chart entry shares: how it moved, whether you own it,
 *  its cover with a play button, and the compact numbered row */

import { type ChartRow, moveLabel, moveTone } from '../-charts.api';
import s from './charts.module.css';

export function moveTitle(row: ChartRow): string {
  const tone = moveTone(row.move);
  if (tone === 'new') return row.move === 'back' ? 'Back on the chart' : 'New on the chart';
  if (tone === 'same') return row.move === 0 ? 'No change since yesterday' : 'First day we have';
  return `${tone === 'up' ? 'Up' : 'Down'} ${Math.abs(Number(row.move))} since yesterday`;
}

export function Move({ row }: { row: ChartRow }) {
  const label = moveLabel(row.move);
  return (
    <span className={s.move} data-tone={moveTone(row.move)} title={moveTitle(row)}>
      {label || '–'}
    </span>
  );
}

/** a quiet check for owned, nothing for missing (the header counts those) */
export function Owned({ row }: { row: ChartRow }) {
  if (row.owned !== true) return null;
  return (
    <span className={s.owned} title="In your library">
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M3.5 8.5l3 3 6-7" />
      </svg>
      <span className={s.srOnly}>In your library</span>
    </span>
  );
}

export function Art({
  row,
  className,
  onPlay,
  lazy = true,
}: {
  row: ChartRow;
  className: string;
  onPlay?: () => void;
  lazy?: boolean;
}) {
  return (
    <span className={`${s.art} ${className}`}>
      {row.image ? (
        <img src={row.image} alt="" loading={lazy ? 'lazy' : undefined} />
      ) : (
        <span className={s.artBlank} aria-hidden />
      )}
      {onPlay ? (
        <button
          type="button"
          className={s.play}
          aria-label={`Play ${row.title}`}
          onClick={(e) => {
            e.stopPropagation();
            onPlay();
          }}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path d="M5 3.5v9l7.5-4.5z" />
          </svg>
        </button>
      ) : null}
    </span>
  );
}

export function ChartRowView({
  row,
  kind,
  onPlay,
}: {
  row: ChartRow;
  kind: 'songs' | 'albums';
  onPlay?: () => void;
}) {
  return (
    <li className={s.row} data-chart-row={row.rank} data-owned={row.owned ? '' : undefined}>
      <span className={s.rankCol}>
        <span className={s.rank}>{row.rank}</span>
        <Move row={row} />
      </span>
      <Art row={row} className={s.rowArt} onPlay={onPlay} />
      <span className={s.text}>
        <span className={s.title}>{row.title}</span>
        <span className={s.sub}>
          {row.artist}
          {kind === 'songs' && row.album ? ` · ${row.album}` : ''}
        </span>
      </span>
      <span className={s.badges}>
        {row.days_at_1 > 1 ? (
          <span className={s.chip} title="Days at #1 in the last two weeks">
            #1 for {row.days_at_1} days
          </span>
        ) : row.peak < row.rank ? (
          <span className={s.chip} title="Its best place in the last 30 days">
            Peak {row.peak}
          </span>
        ) : null}
        <Owned row={row} />
      </span>
    </li>
  );
}
