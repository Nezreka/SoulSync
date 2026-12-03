/**
 * play a song chart from a row on, through the normal queue. owned songs
 * carry their library file so they play straight away; missing ones only go
 * in when the queue's auto-download is on (otherwise the player would stop on
 * the first one with "auto-download is disabled").
 */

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
    window.showToast?.(
      `${start.title} isn't in your library yet. Get it first, or turn on auto-download in the queue`,
      'info',
    );
    return;
  }
  const tracks = chartTracks(rows, from, auto);
  if (!tracks.length) return;
  await window.playTrackList?.(tracks, label);
}
