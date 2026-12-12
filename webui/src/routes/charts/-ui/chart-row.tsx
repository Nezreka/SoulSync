/** the pieces every chart entry shares: how it moved, whether you own it,
 *  its cover with a play button, and the compact numbered row */

import { useState } from 'react';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { useMusicGet } from '@/platform/shell/download-rights';

import { type ChartRow, moveLabel, moveTone } from '../-charts.api';
import { openSearchTrack } from '../../search/-search.actions';
import { canWishlistChartRow, chartSearchTrack, wishlistChartRow } from './chart-play';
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

/**
 * #2545: a chart song's own actions, the ones search rows have: add to a
 * playlist, and for one you don't own, wishlist it or get it now through the
 * same download modal. a profile that asks first gets one Request (the
 * wishlist add, which is the request); one that can't get music (#2166) has
 * neither. a song with no known album (the apple feed) skips the wishlist and
 * goes through the modal, which matches it first.
 */
export function ChartSongActions({ row, className }: { row: ChartRow; className?: string }) {
  const { verb, asksFirst, cantRequest } = useMusicGet();
  // per row: one post at a time, and a song already added says so
  const [wish, setWish] = useState<'idle' | 'pending' | 'done'>('idle');
  const missing = row.owned !== true;
  const canWish = missing && !cantRequest && canWishlistChartRow(row);
  const canGet = missing && !cantRequest && (!asksFirst || !canWishlistChartRow(row));
  const wishVerb =
    wish === 'done'
      ? asksFirst
        ? 'Requested'
        : 'In wishlist'
      : asksFirst
        ? 'Request'
        : 'Add to wishlist';
  return (
    <span className={className ? `${s.rowActions} ${className}` : s.rowActions}>
      <AddToPlaylistButton
        track={{
          track_name: row.title,
          artist_name: row.artist,
          album_name: row.album ?? '',
          image_url: row.image ?? null,
          ...(row.deezer_id ? { source: 'deezer', source_id: String(row.deezer_id) } : {}),
        }}
        className={s.action}
        size={15}
      />
      {canWish ? (
        <button
          type="button"
          className={s.action}
          title={wishVerb}
          aria-label={`${wishVerb} ${row.title}`}
          aria-busy={wish === 'pending' || undefined}
          disabled={wish !== 'idle'}
          data-done={wish === 'done' ? '' : undefined}
          onClick={(e) => {
            e.stopPropagation();
            if (wish !== 'idle') return;
            setWish('pending');
            void wishlistChartRow(row).then((ok) => setWish(ok ? 'done' : 'idle'));
          }}
        >
          <svg className={s.glyph} viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z" />
          </svg>
        </button>
      ) : null}
      {canGet ? (
        <button
          type="button"
          className={s.action}
          title={verb}
          aria-label={`${verb} ${row.title}`}
          onClick={(e) => {
            e.stopPropagation();
            // the modal reopens a running download of this song, never a second
            void openSearchTrack(chartSearchTrack(row));
          }}
        >
          <svg className={s.glyph} viewBox="0 0 24 24" aria-hidden="true">
            <path d="M12 3v12M8 11l4 4 4-4M5 21h14" />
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
        {kind === 'songs' ? <ChartSongActions row={row} /> : null}
      </span>
    </li>
  );
}
