/**
 * play a song chart from a row on, through the normal queue. owned songs
 * carry their library file so they play straight away; missing ones only go
 * in when the queue's auto-download is on (otherwise the player would stop on
 * the first one with "auto-download is disabled").
 *
 * #2545: a missing song with auto-download off plays on its own from the
 * stream and preview source in settings, the way search and artist pages do.
 */

import { playTrackByMetadata } from '@/features/playback/play-track';
import { t as i18nT } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';

import type { ChartRow } from '../-charts.api';

import { enrichSingleTrack } from '../../search/-search.actions';

export function chartTracks(rows: ChartRow[], from: number, autoDownload: boolean) {
  return rows
    .slice(from)
    .filter((r) => Boolean(r.file_path) || autoDownload)
    .map((r) => ({
      title: r.title,
      name: r.title,
      artist: r.artist,
      artists: [{ name: r.artist }],
      album: r.album ?? '',
      image_url: r.image ?? null,
      ...(r.file_path ? { file_path: r.file_path, is_library: true } : {}),
    }));
}

export async function playChart(rows: ChartRow[], from: number, label: string) {
  const auto = Boolean(window.isQueueAutoDownloadEnabled?.());
  const start = rows[from];
  if (!start) return;
  if (!start.file_path && !auto) {
    // library first (it may have landed since the chart was read), then the
    // configured preview or stream
    await playTrackByMetadata(getShellBridge(), start.title, start.artist, start.album ?? '');
    return;
  }
  const tracks = chartTracks(rows, from, auto);
  if (!tracks.length) return;
  await window.playTrackList?.(tracks, label);
}

/** #2545: a song can go on the wishlist only with its real album. the apple
 *  feed names none, and a made up "single" files the song wrong; those rows
 *  go through Download, whose modal matches the metadata first */
export function canWishlistChartRow(row: ChartRow): boolean {
  return Boolean(row.album_id);
}

/** the body /api/add-album-to-wishlist takes for one chart song: the same
 *  track and album the download modal gets, so both file it the same way */
export function chartWishlistBody(row: ChartRow) {
  const track = enrichSingleTrack(chartSearchTrack(row));
  const album = track.album as { id: string | null; name: string };
  return {
    track,
    artist: { id: '', name: row.artist },
    album,
    source_type: 'chart',
    source_context: {
      artist_name: row.artist,
      album_name: album.name,
    },
  };
}

/** wishlist one chart song, the same route and toasts as artist top tracks */
export async function wishlistChartRow(row: ChartRow): Promise<boolean> {
  if (!canWishlistChartRow(row)) return false;
  if (window.checkMusicRequestQuota && !(await window.checkMusicRequestQuota())) return false;
  try {
    const response = await fetch('/api/add-album-to-wishlist', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(chartWishlistBody(row)),
    });
    const data = (await response.json()) as { success?: boolean; error?: string; message?: string };
    if (data?.success) {
      if (!window.announceWishlistRequest?.())
        window.showToast?.(
          data.message ||
            i18nT('charts.play.addedWishlist', {
              title: row.title,
              defaultValue: 'Added "{{title}}" to wishlist',
            }),
          'success',
        );
      return true;
    }
    window.showToast?.(
      i18nT('charts.play.wishlistFailed', {
        title: row.title,
        error: data?.error || i18nT('charts.play.unknown', { defaultValue: 'unknown' }),
        defaultValue: 'Failed to wishlist "{{title}}": {{error}}',
      }),
      'error',
    );
  } catch {
    window.showToast?.(
      i18nT('charts.play.addFailed', { defaultValue: 'Failed to add track to wishlist' }),
      'error',
    );
  }
  return false;
}

/** the search page's single track download modal, fed a chart song */
export function chartSearchTrack(row: ChartRow) {
  return {
    id: row.deezer_id ?? `chart_${row.rank}_${row.artist}_${row.title}`,
    name: row.title,
    artist: row.artist,
    artists: [row.artist],
    album: row.album ?? '',
    // the real album when deezer gave one: the download looks it up for the
    // right artist and track count instead of calling the song a single
    album_id: row.album_id ?? null,
    image_url: row.image ?? undefined,
    source: row.deezer_id ? 'deezer' : undefined,
  };
}
