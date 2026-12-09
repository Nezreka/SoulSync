/** the top ten: the #1 large, then 2 to 10 as cards */

import type { ChartRow } from '../-charts.api';

import { Art, ChartSongActions, Move, Owned, moveTitle } from './chart-row';
import s from './charts.module.css';

function numberOneNote(top: ChartRow): string {
  if (top.days_at_1 > 1) return `#1 for ${top.days_at_1} of the last 14 days`;
  if (top.move === 'new') return 'New at #1 today';
  return 'At #1 today';
}

export function ChartHero({
  row,
  kind,
  onPlay,
}: {
  row: ChartRow;
  kind: 'songs' | 'albums';
  onPlay?: () => void;
}) {
  return (
    <section className={s.hero} aria-label="Number one" data-chart-row={row.rank}>
      {row.image ? (
        <span
          className={s.heroGlow}
          style={{ backgroundImage: `url("${row.image}")` }}
          aria-hidden
        />
      ) : null}
      <Art row={row} className={s.heroArt} onPlay={onPlay} lazy={false} />
      <div className={s.heroBody}>
        <div className={s.heroRank}>No. 1</div>
        <div className={s.heroTitle}>{row.title}</div>
        <div className={s.heroSub}>
          {row.artist}
          {kind === 'songs' && row.album ? ` · ${row.album}` : ''}
        </div>
        <div className={s.heroFacts}>
          <span>{numberOneNote(row)}</span>
          {typeof row.move === 'number' && row.move !== 0 ? (
            <span title={moveTitle(row)}>
              <Move row={row} />
            </span>
          ) : null}
          {row.owned === true ? <span className={s.factOwned}>In your library</span> : null}
          {row.owned === false ? <span>Not in your library</span> : null}
        </div>
        {/* #2545: the #1 gets the same actions as every row */}
        {kind === 'songs' ? <ChartSongActions row={row} className={s.heroActions} /> : null}
      </div>
    </section>
  );
}

export function ChartCards({
  rows,
  kind,
  onPlay,
}: {
  rows: ChartRow[];
  kind: 'songs' | 'albums';
  onPlay?: (row: ChartRow) => void;
}) {
  if (!rows.length) return null;
  return (
    <ol className={s.cards} aria-label="2 to 10">
      {rows.map((r) => (
        <li
          key={`${r.rank}:${r.title}`}
          className={s.card}
          data-chart-row={r.rank}
          data-owned={r.owned ? '' : undefined}
        >
          <Art row={r} className={s.cardArt} onPlay={onPlay ? () => onPlay(r) : undefined} />
          <span className={s.cardBody}>
            <span className={s.cardTop}>
              <span className={s.cardRank}>{r.rank}</span>
              <Move row={r} />
              <Owned row={r} />
            </span>
            <span className={s.title}>{r.title}</span>
            <span className={s.sub}>
              {r.artist}
              {kind === 'songs' && r.album ? ` · ${r.album}` : ''}
            </span>
          </span>
          {kind === 'songs' ? <ChartSongActions row={r} className={s.cardActions} /> : null}
        </li>
      ))}
    </ol>
  );
}
