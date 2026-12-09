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
import { getShellBridge } from '@/platform/shell/bridge';

import type { ChartRow } from '../-charts.api';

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

/** the body /api/add-album-to-wishlist takes for one chart song. the album
 *  must be there: the route refuses a track without one */
export function chartWishlistBody(row: ChartRow) {
  const images = row.image ? [{ url: row.image }] : [];
  const album = {
    id: null,
    name: row.album || row.title,
    album_type: row.album ? 'album' : 'single',
    images,
  };
  return {
    track: {
      id: row.deezer_id ?? null,
      name: row.title,
      artists: [{ name: row.artist }],
      album,
      image_url: row.image ?? null,
    },
    artist: { id: '', name: row.artist },
    album,
    source_type: 'chart',
    source_context: {
      artist_name: row.artist,
      album_name: album.name,
      album_type: album.album_type,
    },
  };
}

/** wishlist one chart song, the same route and toasts as artist top tracks */
export async function wishlistChartRow(row: ChartRow): Promise<boolean> {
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
        window.showToast?.(data.message || `Added "${row.title}" to wishlist`, 'success');
      return true;
    }
    window.showToast?.(`Failed to wishlist "${row.title}": ${data?.error || 'unknown'}`, 'error');
  } catch {
    window.showToast?.('Failed to add track to wishlist', 'error');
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
    image_url: row.image ?? undefined,
    source: row.deezer_id ? 'deezer' : undefined,
  };
}
