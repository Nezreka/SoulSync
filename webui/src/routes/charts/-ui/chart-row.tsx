/** one chart row: rank, how it moved, cover, title and artist, and whether
 *  you own it (or its days at #1) */

import { type ChartRow, moveLabel, moveTone } from '../-charts.api';
import s from './charts.module.css';

export function ChartRowView({ row, kind }: { row: ChartRow; kind: 'songs' | 'albums' }) {
  const label = moveLabel(row.move);
  const tone = moveTone(row.move);
  return (
    <li className={s.row} data-chart-row={row.rank}>
      <span className={s.rank}>{row.rank}</span>
      <span
        className={s.move}
        data-tone={tone}
        title={
          tone === 'new'
            ? row.move === 'back'
              ? 'Back on the chart'
              : 'New on the chart'
            : tone === 'same'
              ? 'No change'
              : `${tone === 'up' ? 'Up' : 'Down'} ${Math.abs(Number(row.move))} since yesterday`
        }
      >
        {label || '–'}
      </span>
      {row.image ? (
        <img className={s.cover} src={row.image} alt="" loading="lazy" />
      ) : (
        <span className={s.cover} aria-hidden />
      )}
      <span className={s.text}>
        <span className={s.title}>{row.title}</span>
        <span className={s.sub}>
          {row.artist}
          {kind === 'songs' && row.album ? ` · ${row.album}` : ''}
        </span>
      </span>
      <span className={s.chips}>
        {row.days_at_1 > 1 ? (
          <span className={s.chip} data-tone="crown" title="Days at #1 in the last two weeks">
            #1 for {row.days_at_1} days
          </span>
        ) : row.peak < row.rank ? (
          <span className={s.chip} title="Its best place in the last 30 days">
            Peak {row.peak}
          </span>
        ) : null}
        {row.owned === true ? (
          <span className={s.chip} data-tone="owned">
            In your library
          </span>
        ) : row.owned === false ? (
          <span className={s.chip}>Missing</span>
        ) : null}
      </span>
    </li>
  );
}
