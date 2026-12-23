/** the pieces every chart entry shares: how it moved, whether you own it,
 *  its cover with a play button, and the compact numbered row */

import { useState } from 'react';

import { AddToPlaylistButton } from '@/features/playlists/add-to-playlist';
import { t as i18nT, useTranslation } from '@/i18n';
import { useMusicGet } from '@/platform/shell/download-rights';

import { type ChartRow, moveLabel, moveTone } from '../-charts.api';
import { openSearchTrack } from '../../search/-search.actions';
import { canWishlistChartRow, chartSearchTrack, wishlistChartRow } from './chart-play';
import s from './charts.module.css';

export function moveTitle(row: ChartRow): string {
  const tone = moveTone(row.move);
  if (tone === 'new')
    return row.move === 'back'
      ? i18nT('charts.row.titleBack', { defaultValue: 'Back on the chart' })
      : i18nT('charts.row.titleNew', { defaultValue: 'New on the chart' });
  if (tone === 'same')
    return row.move === 0
      ? i18nT('charts.row.titleSame', { defaultValue: 'No change since yesterday' })
      : i18nT('charts.row.titleFirst', { defaultValue: 'First day we have' });
  const count = Math.abs(Number(row.move));
  return tone === 'up'
    ? i18nT('charts.row.titleUp', { count, defaultValue: 'Up {{count}} since yesterday' })
    : i18nT('charts.row.titleDown', { count, defaultValue: 'Down {{count}} since yesterday' });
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
  const { t } = useTranslation();
  if (row.owned !== true) return null;
  return (
    <span
      className={s.owned}
      title={t('charts.row.inLibrary', { defaultValue: 'In your library' })}
    >
      <svg viewBox="0 0 16 16" aria-hidden="true">
        <path d="M3.5 8.5l3 3 6-7" />
      </svg>
      <span className={s.srOnly}>
        {t('charts.row.inLibrary', { defaultValue: 'In your library' })}
      </span>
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
  const { t } = useTranslation();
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
          aria-label={t('charts.row.playItem', {
            title: row.title,
            defaultValue: 'Play {{title}}',
          })}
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
  const { t } = useTranslation();
  const { verb, asksFirst, cantRequest } = useMusicGet();
  // per row: one post at a time, and a song already added says so
  const [wish, setWish] = useState<'idle' | 'pending' | 'done'>('idle');
  const missing = row.owned !== true;
  const canWish = missing && !cantRequest && canWishlistChartRow(row);
  const canGet = missing && !cantRequest && (!asksFirst || !canWishlistChartRow(row));
  const wishVerb =
    wish === 'done'
      ? asksFirst
        ? t('charts.row.wishRequested', { defaultValue: 'Requested' })
        : t('charts.row.wishInWishlist', { defaultValue: 'In wishlist' })
      : asksFirst
        ? t('charts.row.wishRequest', { defaultValue: 'Request' })
        : t('charts.row.wishAdd', { defaultValue: 'Add to wishlist' });
  const verbLabel =
    verb === 'Request'
      ? t('charts.row.verbRequest', { defaultValue: 'Request' })
      : t('charts.row.verbDownload', { defaultValue: 'Download' });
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
          aria-label={t('charts.row.actionOnTrack', {
            action: wishVerb,
            title: row.title,
            defaultValue: '{{action}} {{title}}',
          })}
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
          title={verbLabel}
          aria-label={t('charts.row.actionOnTrack', {
            action: verbLabel,
            title: row.title,
            defaultValue: '{{action}} {{title}}',
          })}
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
  const { t } = useTranslation();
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
          <span
            className={s.chip}
            title={t('charts.row.daysAtOneTitle', {
              defaultValue: 'Days at #1 in the last two weeks',
            })}
          >
            {t('charts.row.daysAtOne', {
              count: row.days_at_1,
              defaultValue: '#1 for {{count}} days',
            })}
          </span>
        ) : row.peak < row.rank ? (
          <span
            className={s.chip}
            title={t('charts.row.peakTitle', {
              defaultValue: 'Its best place in the last 30 days',
            })}
          >
            {t('charts.row.peak', { peak: row.peak, defaultValue: 'Peak {{peak}}' })}
          </span>
        ) : null}
        <Owned row={row} />
        {kind === 'songs' ? <ChartSongActions row={row} /> : null}
      </span>
    </li>
  );
}
