/**
 * Reorganize (library.js: showReorganizeModal 5845, loadReorganizePreview
 * 5983, executeReorganize 6087, reorganize-all 6174-6325, status panel
 * 6339-6781). The pure preview/outcome classification, the requests, and the
 * queue poll controller; the modal + panel UIs live in
 * -ui/reorganize-modal.tsx and -ui/reorganize-status-panel.tsx.
 *
 * The controller is module state, as the vanilla's was: the queue outlives any
 * one component, the per-album Reorganize buttons consult the last snapshot
 * before opening the modal, and executeReorganize wakes the panel from
 * outside it.
 */

import { t as i18nT } from '@/i18n';

export interface ReorganizePreviewTrack {
  track_number?: number | string;
  title?: string;
  current_path?: string;
  new_path?: string;
  reason?: string;
  unchanged?: boolean;
  file_exists?: boolean;
  collision?: boolean;
  matched?: boolean;
}

export interface PreviewRowView {
  rowClass: string;
  arrow: string;
  /** The "New Path" cell: a path, an italic reason, or nothing (no file). */
  newCell: { kind: 'path' | 'reason' | 'none'; text: string; collision: boolean };
  currentMissing: boolean;
}

/** Row classification, exactly the vanilla's flag precedence (6024-6055). */
export function classifyPreviewTrack(t: ReorganizePreviewTrack): PreviewRowView {
  const noFile = !t.file_exists;
  const collision = Boolean(t.collision);
  const unmatched = t.matched === false;
  const missingPath = !unmatched && !noFile && !t.new_path;

  const rowClass = collision
    ? 'reorganize-row-collision'
    : noFile || unmatched || missingPath
      ? 'reorganize-row-missing'
      : t.unchanged
        ? 'reorganize-row-unchanged'
        : 'reorganize-row-changed';

  const arrow = collision
    ? '!!'
    : t.unchanged
      ? '='
      : noFile || unmatched || missingPath
        ? '⊘'
        : '→';

  const newCell: PreviewRowView['newCell'] = noFile
    ? { kind: 'none', text: '', collision: false }
    : unmatched
      ? {
          kind: 'reason',
          text:
            t.reason ||
            i18nT('artist.reorganize.notPlaced', { defaultValue: 'Not placed on the release' }),
          collision: false,
        }
      : missingPath
        ? {
            kind: 'reason',
            text:
              t.reason ||
              i18nT('artist.reorganize.noDestination', {
                defaultValue: "Couldn't compute destination path",
              }),
            collision: false,
          }
        : { kind: 'path', text: String(t.new_path), collision };

  return { rowClass, arrow, newCell, currentMissing: noFile };
}

export interface PreviewSummary {
  chips: { className: string; text: string }[];
  /** Movable tracks exist AND nothing collides (6078). */
  canApply: boolean;
}

/** The summary chip row + apply gate (6060-6078). */
export function summarizeReorganizePreview(tracks: ReorganizePreviewTrack[]): PreviewSummary {
  const changed = tracks.filter(
    (t) => !t.unchanged && t.file_exists && !t.collision && t.matched !== false && t.new_path,
  ).length;
  const skipped = tracks.filter((t) => t.unchanged).length;
  const missing = tracks.filter((t) => !t.file_exists).length;
  const collisions = tracks.filter((t) => t.collision).length;
  const unmatched = tracks.filter((t) => t.file_exists && t.matched === false).length;
  const noPath = tracks.filter(
    (t) => t.file_exists && t.matched !== false && !t.new_path && !t.collision,
  ).length;

  const chips: PreviewSummary['chips'] = [];
  if (changed > 0)
    chips.push({
      className: 'changed',
      text: i18nT('artist.reorganize.chipMove', {
        count: changed,
        defaultValue_one: '{{count}} will move',
        defaultValue_other: '{{count}} will move',
      }),
    });
  if (skipped > 0)
    chips.push({
      className: 'unchanged',
      text: i18nT('artist.reorganize.chipUnchanged', {
        count: skipped,
        defaultValue_one: '{{count}} unchanged',
        defaultValue_other: '{{count}} unchanged',
      }),
    });
  if (unmatched > 0)
    chips.push({
      className: 'missing',
      text: i18nT('artist.reorganize.chipNotPlaced', {
        count: unmatched,
        defaultValue_one: '{{count}} not placed',
        defaultValue_other: '{{count}} not placed',
      }),
    });
  if (noPath > 0)
    chips.push({
      className: 'missing',
      text: i18nT('artist.reorganize.chipNoPath', {
        count: noPath,
        defaultValue_one: "{{count}} couldn't compute destination",
        defaultValue_other: "{{count}} couldn't compute destination",
      }),
    });
  if (missing > 0)
    chips.push({
      className: 'missing',
      text: i18nT('artist.reorganize.chipMissing', {
        count: missing,
        defaultValue_one: '{{count}} missing on disk',
        defaultValue_other: '{{count}} missing on disk',
      }),
    });
  if (collisions > 0) {
    chips.push({
      className: 'collision',
      text: i18nT('artist.reorganize.chipCollision', {
        count: collisions,
        defaultValue_one: '{{count}} collision — two files would get the same path',
        defaultValue_other: '{{count}} collisions — two files would get the same path',
      }),
    });
  }

  // hasChanges deliberately counts colliding rows (a collision IS a change) —
  // the gate then vetoes on hasCollisions, matching 6030/6078.
  const hasChanges = tracks.some(
    (t) => !t.unchanged && t.file_exists && t.matched !== false && Boolean(t.new_path),
  );
  return { chips, canApply: hasChanges && collisions === 0 };
}

/**
 * kettui PR #377 review: distinguish 'completed' from non-completed outcomes
 * so zero-failure skips don't get a green checkmark (6139).
 */
export function classifyReorganizeOutcome(state: {
  result_status?: string;
  failed?: number;
}): 'success' | 'warning' {
  if (state.result_status && state.result_status !== 'completed') return 'warning';
  if ((state.failed || 0) > 0) return 'warning';
  return 'success';
}

export function formatReorganizeResultMessage(state: {
  result_status?: string;
  moved?: number;
  skipped?: number;
  failed?: number;
  errors?: { error?: string }[];
}): string {
  const status = state.result_status;
  if (status === 'no_album')
    return i18nT('artist.reorganize.skippedNoAlbum', {
      defaultValue: 'Reorganize skipped — album not found in DB.',
    });
  if (status === 'no_tracks')
    return i18nT('artist.reorganize.skippedNoTracks', {
      defaultValue: 'Reorganize skipped — album has no tracks.',
    });
  if (status === 'setup_failed')
    return i18nT('artist.reorganize.failedPathBuilder', {
      defaultValue: 'Reorganize failed — the path builder is unavailable.',
    });
  if (status === 'error')
    return i18nT('artist.reorganize.failedLogs', {
      defaultValue: 'Reorganize failed — see server logs for details.',
    });
  let msg = i18nT('artist.reorganize.resultMoved', {
    defaultValue: 'Reorganized: {{moved}} moved',
    moved: state.moved || 0,
  });
  if ((state.skipped || 0) > 0)
    msg += i18nT('artist.reorganize.resultSkipped', {
      defaultValue: ', {{skipped}} skipped',
      skipped: state.skipped,
    });
  if ((state.failed || 0) > 0)
    msg += i18nT('artist.reorganize.resultFailed', {
      defaultValue: ', {{failed}} failed',
      failed: state.failed,
    });
  if ((state.failed || 0) > 0 && state.errors && state.errors.length > 0) {
    msg += i18nT('artist.reorganize.resultError', {
      defaultValue: ' ({{error}})',
      error: state.errors[0].error ?? '',
    });
  }
  return msg;
}

// ---- Requests ----
// The plan comes from the catalogue, so no request names a source or a mode.

export async function fetchReorganizePreview(
  albumId: unknown,
): Promise<{ tracks: ReorganizePreviewTrack[]; error?: string }> {
  const response = await fetch(`/api/library/album/${albumId}/reorganize/preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  const result = await response.json();
  if (!result.success)
    return {
      tracks: [],
      error:
        result.error ||
        i18nT('artist.reorganize.previewFailed', { defaultValue: 'Preview failed' }),
    };
  return { tracks: result.tracks || [] };
}

/** Queue one album; returns the vanilla's toast line (6113-6120). Throws on failure. */
export async function queueReorganizeRequest(
  albumId: unknown,
  albumTitle: string,
): Promise<string> {
  const response = await fetch(`/api/library/album/${albumId}/reorganize`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  const result = await response.json();
  if (!result.success) throw new Error(result.error);
  if (result.queued) {
    const posLabel =
      result.position && result.position > 1
        ? i18nT('artist.reorganize.queuePosition', {
            defaultValue: ' (#{{position}} in queue)',
            position: result.position,
          })
        : '';
    return i18nT('artist.reorganize.queued', {
      defaultValue: 'Queued: {{album}}{{position}}',
      album: albumTitle,
      position: posLabel,
    });
  }
  if (result.reason === 'already_queued')
    return i18nT('artist.reorganize.alreadyQueued', {
      defaultValue: 'Already queued: {{album}}',
      album: albumTitle,
    });
  return i18nT('artist.reorganize.queuedSimple', { defaultValue: 'Reorganize queued' });
}

/** Queue every album for an artist; toast line combos from 6305-6315. */
export async function queueReorganizeAllRequest(
  artistId: unknown,
  artistName: string,
): Promise<{ message: string; tone: 'info' | 'warning' }> {
  const response = await fetch(`/api/library/artist/${artistId}/reorganize-all`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: '{}',
  });
  const result = await response.json();
  if (!result.success)
    throw new Error(
      result.error ||
        i18nT('artist.reorganize.queueRequestFailed', { defaultValue: 'Queue request failed' }),
    );
  const enqueued = result.enqueued || 0;
  const already = result.already_queued || 0;
  if (enqueued > 0 && already > 0) {
    return {
      message: i18nT('artist.reorganize.allQueuedBoth', {
        count: enqueued,
        already,
        defaultValue_one: 'Queued {{count}} album; {{already}} already in queue',
        defaultValue_other: 'Queued {{count}} albums; {{already}} already in queue',
      }),
      tone: 'info',
    };
  }
  if (enqueued > 0) {
    return {
      message: i18nT('artist.reorganize.allQueuedFor', {
        count: enqueued,
        artist: artistName,
        defaultValue_one: 'Queued {{count}} album for {{artist}}',
        defaultValue_other: 'Queued {{count}} albums for {{artist}}',
      }),
      tone: 'info',
    };
  }
  if (already > 0) {
    return {
      message: i18nT('artist.reorganize.allAlready', {
        count: already,
        defaultValue_one: 'All {{count}} album already in queue',
        defaultValue_other: 'All {{count}} albums already in queue',
      }),
      tone: 'info',
    };
  }
  return {
    message: i18nT('artist.reorganize.nothingToQueue', { defaultValue: 'No albums to queue' }),
    tone: 'warning',
  };
}

export async function cancelReorganizeQueueItemRequest(queueId: string): Promise<void> {
  try {
    const response = await fetch(
      `/api/library/reorganize/queue/${encodeURIComponent(queueId)}/cancel`,
      { method: 'POST' },
    );
    const data = await response.json();
    if (data.cancelled) {
      window.showToast?.(
        i18nT('artist.reorganize.cancelledItem', { defaultValue: 'Cancelled queued item' }),
        'info',
      );
    } else if (data.reason === 'running_cant_cancel') {
      window.showToast?.(
        i18nT('artist.reorganize.runningCantCancel', {
          defaultValue: 'Already running — too late to cancel',
        }),
        'warning',
      );
    } else {
      window.showToast?.(
        i18nT('artist.reorganize.couldNotCancel', { defaultValue: 'Could not cancel item' }),
        'warning',
      );
    }
  } catch (error) {
    window.showToast?.(
      i18nT('artist.reorganize.cancelFailed', {
        defaultValue: 'Cancel failed: {{message}}',
        message: (error as Error).message,
      }),
      'error',
    );
  }
  void refreshReorganizeQueue();
}

/** Cancel All: confirm (destructive), then clear; the running item continues. */
export async function clearReorganizeQueueRequest(): Promise<void> {
  const queued = lastSnapshot?.queued?.length || 0;
  if (queued === 0) return;
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('artist.reorganize.cancelAllTitle', { defaultValue: 'Cancel All Queued' }),
    message: i18nT('artist.reorganize.cancelAllConfirm', {
      count: queued,
      defaultValue_one:
        'Cancel {{count}} queued reorganize? The currently-running item will continue.',
      defaultValue_other:
        'Cancel {{count}} queued reorganizes? The currently-running item will continue.',
    }),
    confirmText: i18nT('artist.reorganize.cancelAllButton', { defaultValue: 'Cancel All' }),
    destructive: true,
  });
  if (!confirmed) return;
  try {
    const response = await fetch('/api/library/reorganize/queue/clear', { method: 'POST' });
    const data = await response.json();
    if (data.success) {
      window.showToast?.(
        i18nT('artist.reorganize.cancelledCount', {
          count: data.cancelled,
          defaultValue_one: 'Cancelled {{count}} queued item',
          defaultValue_other: 'Cancelled {{count}} queued items',
        }),
        'info',
      );
    }
  } catch (error) {
    window.showToast?.(
      i18nT('artist.reorganize.clearFailed', {
        defaultValue: 'Clear failed: {{message}}',
        message: (error as Error).message,
      }),
      'error',
    );
  }
  void refreshReorganizeQueue();
}

// ---- Queue poll controller ----

export interface ReorganizeQueueItem {
  queue_id?: string;
  album_id?: unknown;
  album_title?: string;
  artist_id?: unknown;
  artist_name?: string;
  status?: string;
  result_status?: string;
  moved?: number;
  skipped?: number;
  failed?: number;
  error?: string;
  finished_at?: number;
  progress_total?: number;
  progress_processed?: number;
  current_track?: string;
}

export interface ReorganizeSnapshot {
  active?: ReorganizeQueueItem | null;
  queued?: ReorganizeQueueItem[];
  recent?: ReorganizeQueueItem[];
}

const FAST_MS = 1500;
const SLOW_MS = 8000;

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let polling = false;
let inflight = false;
let lastSnapshot: ReorganizeSnapshot | null = null;
let panelArtistId: string | null = null;
let onSnapshotCb: ((snapshot: ReorganizeSnapshot | null) => void) | null = null;
let onReloadCb: (() => void) | null = null;

/**
 * The panel component starts polling on mount and stops on unmount — that
 * replaces the vanilla's document.body.contains unmount detection.
 */
export function startReorganizeQueuePolling(
  artistId: unknown,
  callbacks: { onSnapshot: (snapshot: ReorganizeSnapshot | null) => void; onReload: () => void },
): void {
  stopReorganizeQueuePolling();
  polling = true;
  panelArtistId = artistId == null ? null : String(artistId);
  onSnapshotCb = callbacks.onSnapshot;
  onReloadCb = callbacks.onReload;
  void refreshReorganizeQueue();
}

export function stopReorganizeQueuePolling(): void {
  polling = false;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = null;
  lastSnapshot = null;
  panelArtistId = null;
  onSnapshotCb = null;
  onReloadCb = null;
  if (reloadTimer) clearTimeout(reloadTimer);
  reloadTimer = null;
  pendingReload = false;
  lastActiveId = null;
}

/**
 * One poll: fetch, keep the last snapshot on a network blip, notify, then
 * reschedule fast while there is work in flight and slowly when idle
 * (refreshReorganizeStatusPanel, 6394). Also the exported "wake" the modal
 * calls right after queueing so the new item shows before the next tick.
 */
export async function refreshReorganizeQueue(): Promise<void> {
  if (!polling || inflight) return;
  inflight = true;

  let snapshot: ReorganizeSnapshot | null = null;
  try {
    const response = await fetch('/api/library/reorganize/queue');
    if (response.ok) {
      const data = await response.json();
      if (data.success !== false) snapshot = data;
    } else {
      console.warn('Reorganize queue snapshot HTTP', response.status);
    }
  } catch (error) {
    console.warn('Reorganize queue snapshot failed:', error);
  } finally {
    inflight = false;
  }

  if (!polling) return;
  if (snapshot) lastSnapshot = snapshot;
  onSnapshotCb?.(lastSnapshot);
  maybeReloadAfterCompletion(lastSnapshot);

  const active = lastSnapshot?.active;
  const queuedCount = lastSnapshot?.queued?.length || 0;
  const next = active || queuedCount > 0 ? FAST_MS : SLOW_MS;
  if (pollTimer) clearTimeout(pollTimer);
  pollTimer = setTimeout(() => {
    pollTimer = null;
    void refreshReorganizeQueue();
  }, next);
}

/** The modal short-circuit: is this album already running or queued? (6542) */
export function reorganizeStateForAlbum(albumId: unknown): 'running' | 'queued' | null {
  if (!lastSnapshot) return null;
  const id = String(albumId);
  if (lastSnapshot.active && String(lastSnapshot.active.album_id) === id) return 'running';
  if ((lastSnapshot.queued || []).some((q) => String(q.album_id) === id)) return 'queued';
  return null;
}

/** Cross-artist hint: "Album (other artist)" when the item isn't the page's (6574). */
export function reorgDisplayLabel(item: ReorganizeQueueItem | null | undefined): string {
  if (!item) return '';
  if (panelArtistId && item.artist_id && String(item.artist_id) !== panelArtistId) {
    return `${item.album_title || i18nT('artist.reorganize.unknownAlbum', { defaultValue: 'Unknown album' })} (${item.artist_name || i18nT('artist.reorganize.otherArtist', { defaultValue: 'other artist' })})`;
  }
  return (
    item.album_title || i18nT('artist.reorganize.unknownAlbum', { defaultValue: 'Unknown album' })
  );
}

export function isCrossArtist(item: ReorganizeQueueItem): boolean {
  return Boolean(panelArtistId && item.artist_id && String(item.artist_id) !== panelArtistId);
}

/**
 * Mark the per-album Reorganize buttons running/queued (6551). Deliberately a
 * DOM paint, like the vanilla: the buttons live deep inside album panels that
 * know nothing about the queue. A React re-render can wipe the classes, and
 * the next poll tick repaints them — the same self-heal the vanilla's own full
 * re-renders relied on.
 */
export function paintQueuedAlbumButtons(snapshot: ReorganizeSnapshot | null): void {
  const queuedIds = new Set<string>();
  const runningIds = new Set<string>();
  if (snapshot?.active) runningIds.add(String(snapshot.active.album_id));
  for (const q of snapshot?.queued || []) queuedIds.add(String(q.album_id));

  document.querySelectorAll('.enhanced-reorganize-album-btn[data-album-id]').forEach((btn) => {
    const el = btn as HTMLElement;
    const id = el.dataset.albumId || '';
    if (runningIds.has(id)) {
      el.classList.add('reorg-state-running');
      el.classList.remove('reorg-state-queued');
      el.title = i18nT('artist.reorganize.runningTitle', {
        defaultValue: 'Reorganize already running for this album',
      });
    } else if (queuedIds.has(id)) {
      el.classList.add('reorg-state-queued');
      el.classList.remove('reorg-state-running');
      el.title = i18nT('artist.reorganize.queuedTitle', {
        defaultValue: 'Album already queued for reorganize',
      });
    } else {
      el.classList.remove('reorg-state-queued', 'reorg-state-running');
      el.title = i18nT('artist.reorganize.idleTitle', {
        defaultValue: 'Reorganize album files using your configured download template',
      });
    }
  });
}

// ---- Debounced enhanced-view reload after a completion (6713) ----

let lastActiveId: string | undefined | null = null;
let pendingReload = false;
let reloadTimer: ReturnType<typeof setTimeout> | null = null;

/**
 * Reload the enhanced view when a completion lands for the page's artist, but
 * only once the queue is idle FOR THAT ARTIST, debounced 1.5s — so a 20-album
 * batch triggers one reload at the end, not twenty mid-flight, and a
 * cross-artist batch never triggers one at all.
 */
function maybeReloadAfterCompletion(snapshot: ReorganizeSnapshot | null): void {
  const active = snapshot?.active;
  const recent = snapshot?.recent || [];
  const queued = snapshot?.queued || [];

  if (active) {
    lastActiveId = active.queue_id;
  } else if (lastActiveId && recent.length > 0) {
    const recentTop = recent[0];
    if (recentTop.queue_id === lastActiveId) {
      const finishedRecently = (recentTop.finished_at || 0) >= Date.now() / 1000 - 10;
      const sameArtist =
        panelArtistId && recentTop.artist_id && String(recentTop.artist_id) === panelArtistId;
      if (finishedRecently && sameArtist) pendingReload = true;
      lastActiveId = null;
    }
  }

  if (!pendingReload) return;

  const stillBusyForOurArtist =
    active && panelArtistId && active.artist_id && String(active.artist_id) === panelArtistId;
  const queuedForOurArtist = queued.some(
    (q) => panelArtistId && q.artist_id && String(q.artist_id) === panelArtistId,
  );

  if (stillBusyForOurArtist || queuedForOurArtist) {
    if (reloadTimer) {
      clearTimeout(reloadTimer);
      reloadTimer = null;
    }
    return;
  }

  if (reloadTimer) clearTimeout(reloadTimer);
  reloadTimer = setTimeout(() => {
    reloadTimer = null;
    pendingReload = false;
    onReloadCb?.();
  }, 1500);
}

/** Test hook: module timers and state must not leak between tests. */
export function _resetReorganizePolling(): void {
  stopReorganizeQueuePolling();
}
