/**
 * The socket → React seam for the sync page.
 *
 * Same rule as the dashboard and tools arcs: the re-broadcast is dispatched
 * INSIDE the handler function, never at the socket binding, so every transport
 * that reaches the handler reaches React too. For logs that handler is
 * `updateLogsFromData` (api-monitor.js), which both the `tool:logs` socket
 * push (core.js 924) and the 3s `/api/logs` poll call — one seam covers both.
 */

import { useEffect } from 'react';

import { t as i18nT } from '@/i18n';

export const SYNC_LOGS_EVENT = 'ss:sync-logs';

/** Told when mirrored playlists are deleted, so every source tab's "In
 *  SoulSync" index re-reads (#1979: a tab kept its stale index, and its Open
 *  and Edit buttons pointed at a playlist that was gone). */
export const MIRRORS_CHANGED_EVENT = 'soulsync:mirrored-changed';

export interface SyncLogsFrame {
  logs?: unknown;
}

export function useSyncLogsEvent(onFrame: (frame: SyncLogsFrame) => void): void {
  useEffect(() => {
    const handler = (event: Event) => {
      const detail = (event as CustomEvent<SyncLogsFrame>).detail;
      if (detail) onFrame(detail);
    };
    window.addEventListener(SYNC_LOGS_EVENT, handler);
    return () => window.removeEventListener(SYNC_LOGS_EVENT, handler);
  }, [onFrame]);
}

/**
 * Deezer playlist load progress.
 *
 * Resolving a playlist means one rate-limited request per unique album for
 * real track numbers — ~1,000 of them on a 1500-track playlist, so minutes
 * during which the only feedback was a button reading "Loading...". The
 * server emits `deezer:playlist_progress` and core.js re-broadcasts it here.
 *
 * Declared in this module rather than in whichever component happened to
 * consume it first: both the account tab and the paste-a-link tab listen for
 * the same frames, and a shared event that lives inside one component's file
 * is how the two quietly drift apart.
 */
export const DEEZER_PLAYLIST_PROGRESS_EVENT = 'ss:deezer-playlist-progress';

export interface DeezerPlaylistProgressFrame {
  playlist_id: string;
  done: number;
  total: number;
  /** 'release dates' or 'track numbers' — the passes over the albums. */
  phase: string;
}

/**
 * A human label for one frame, or null when it says nothing useful yet.
 * Pure so the wording is testable without rendering anything.
 */
export function deezerProgressLabel(
  frame: DeezerPlaylistProgressFrame | null | undefined,
  playlistId: string,
): string | null {
  if (!frame || String(frame.playlist_id) !== String(playlistId)) return null;
  if (!frame.total) return null;
  const pct = Math.min(100, Math.round((frame.done / frame.total) * 100));
  // both passes count ALBUMS, and there are two of them, so the counter runs
  // to the album total twice. said plainly or a 1582-track playlist reads as
  // "only counting up to 1291 tracks" and "goes up, then down again"
  const phase =
    frame.phase === 'track numbers'
      ? i18nT('sync.events.phaseTrackNumbers', { defaultValue: 'track numbers' })
      : frame.phase === 'release dates'
        ? i18nT('sync.events.phaseReleaseDates', { defaultValue: 'release dates' })
        : frame.phase;
  return i18nT('sync.events.deezerProgress', {
    defaultValue: '{{phase}} {{done}}/{{total}} albums ({{percent}}%), pass {{pass}} of 2',
    phase,
    done: frame.done,
    total: frame.total,
    percent: pct,
    pass: frame.phase === 'track numbers' ? 2 : 1,
  });
}
