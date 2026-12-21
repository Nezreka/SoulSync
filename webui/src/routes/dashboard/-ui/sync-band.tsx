/**
 * The Sync band (dash-card data-card="sync") — Auto Sync and Recent Syncs
 * merged into one full-width section: one row per playlist carrying its art,
 * schedule (cadence + countdown), latest run result, ownership coverage, and
 * live pipeline state. Boulder's call: the two cards were the same system
 * explained twice.
 *
 * Inherits BOTH predecessors' behavior:
 * - schedule side: the shared native board state builder,
 *   Manage/empty-CTA opening the real board
 *   modal, Run Now via the board's pipeline run path, a refresh loop only
 *   while a pipeline is in flight, minute countdown tick (render-only);
 * - history side: loadDashboardSyncHistory's 30s cycle with the app-locked
 *   guard and 401 → unlock-screen handling, row click → openSyncDetailModal,
 *   Listen resolving the playlist against the library, delete with the 200ms
 *   fade (manual rows only — a scheduled playlist's history belongs to the
 *   board), and the live "N syncing now" pill.
 *
 * The rows container keeps the #sync-history-cards id — the tour and helper
 * entries anchor to it, and pages-extra.js documents it as React-owned DOM.
 */

import type { CSSProperties } from 'react';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { AutoSyncSeamState } from '../-dash.autosync';
import type { SyncProgressFrame } from '../-dash.events';
import type { SyncBandRow } from '../-dash.syncband';

import { fetchDashboardSyncHistory } from '../-dash.api';
import { autoSyncCardRows } from '../-dash.autosync';
import { useDashboardStatsEvent, useSyncProgressEvent } from '../-dash.events';
import { syncCardView } from '../-dash.library';
import { syncBandRows } from '../-dash.syncband';
import {
  buildAutoSyncScheduleState,
  type AutomationRow,
  type MirroredRow,
} from '../../sync/-sync.autosync';

type SeamPhase = 'loading' | 'ready' | 'error';
type LiveSync = {
  phase: string;
  progress: number;
  playlistId: string;
  playlistName: string;
  updatedAt: number;
};

function normName(value: string | null | undefined): string {
  return (value || '').trim().toLowerCase();
}

function liveSyncFromFrame(frame: SyncProgressFrame): LiveSync | null {
  const progress = frame.progress || {};
  const playlistId = frame.playlist_id != null ? String(frame.playlist_id) : '';
  const playlistName = frame.playlist_name || progress.playlist_name || '';
  const rawPct = progress.progress;
  const matched = progress.matched_tracks || 0;
  const failed = progress.failed_tracks || 0;
  const total = progress.total_tracks || 0;
  const computed = total > 0 ? Math.round(((matched + failed) / total) * 100) : 0;
  const pct = rawPct != null ? Math.round(rawPct) : computed;
  const step =
    progress.current_step ||
    frame.status ||
    i18nT('dashboard.sync.syncingPhase', { defaultValue: 'Syncing' });
  const track = progress.current_track || '';
  if (!playlistId && !playlistName) return null;
  return {
    playlistId,
    playlistName,
    progress: Math.min(100, Math.max(0, pct)),
    phase: track ? `${step} · ${track}` : step,
    updatedAt: Date.now(),
  };
}

function useSyncBand() {
  const [seam, setSeam] = useState<AutoSyncSeamState | null>(null);
  const [seamPhase, setSeamPhase] = useState<SeamPhase>('loading');
  const [entries, setEntries] = useState<ReturnType<typeof syncCardView>[] | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [busyId, setBusyId] = useState<number | string | null>(null);
  const [fadingIds, setFadingIds] = useState<Set<number | string>>(new Set());
  const [liveSyncs, setLiveSyncs] = useState<Record<string, LiveSync>>({});
  const mountedRef = useRef(true);
  // one load at a time. while a sync runs the band reloads every 4s, and on a
  // busy server one load took longer than that, so they stacked up and added
  // to the load the sync was already under
  const scheduleInFlight = useRef(false);
  const historyInFlight = useRef(false);

  const loadSchedule = useCallback(async () => {
    // Same app-locked guard as the history cycle — every endpoint here is
    // auth-gated, and a locked tab shouldn't probe any of them.
    if (document.body.classList.contains('app-locked')) return;
    if (scheduleInFlight.current) return;
    scheduleInFlight.current = true;
    try {
      const [playlistsRes, automationsRes, historyRes] = await Promise.all([
        fetch('/api/mirrored-playlists'),
        fetch('/api/automations'),
        fetch('/api/playlist-pipeline/history?limit=40'),
      ]);
      if (!playlistsRes.ok || !automationsRes.ok || !historyRes.ok) throw new Error('load failed');
      const playlists = (await playlistsRes.json()) as unknown[];
      const automations = (await automationsRes.json()) as unknown[];
      const history = (await historyRes.json()) as Record<string, unknown>;
      if (!Array.isArray(playlists) || !Array.isArray(automations)) throw new Error('bad shape');
      const state = buildAutoSyncScheduleState(
        playlists as MirroredRow[],
        automations as AutomationRow[],
        history,
      ) as unknown as AutoSyncSeamState;
      if (!mountedRef.current) return;
      setSeam(state);
      setNowMs(Date.now());
      setSeamPhase('ready');
    } catch {
      if (mountedRef.current) setSeamPhase('error');
    } finally {
      scheduleInFlight.current = false;
    }
  }, []);

  const loadHistory = useCallback(async () => {
    // The vanilla guard: don't poll the auth-gated endpoint while locked.
    if (document.body.classList.contains('app-locked')) return;
    if (historyInFlight.current) return;
    historyInFlight.current = true;
    let result: Awaited<ReturnType<typeof fetchDashboardSyncHistory>>;
    try {
      result = await fetchDashboardSyncHistory();
    } finally {
      historyInFlight.current = false;
    }
    if (result.status === 'unauthorized') {
      if (result.loginRequired && window.showLoginScreen) window.showLoginScreen();
      else window.showLaunchPinScreen?.();
      return;
    }
    if (result.status !== 'ok') return; // failures keep the previous rows
    if (!mountedRef.current) return;
    const now = Date.now();
    setEntries(result.entries.map((e) => syncCardView(e, now)));
  }, []);

  const loadAll = useCallback(() => {
    void loadSchedule();
    void loadHistory();
  }, [loadHistory, loadSchedule]);

  useEffect(() => {
    mountedRef.current = true;
    loadAll();
    const historyTimer = setInterval(() => void loadHistory(), 30000);
    const tick = window.setInterval(() => {
      if (mountedRef.current) setNowMs(Date.now());
    }, 60_000);
    const onFocus = () => loadAll();
    window.addEventListener('focus', onFocus);
    return () => {
      mountedRef.current = false;
      clearInterval(historyTimer);
      window.clearInterval(tick);
      window.removeEventListener('focus', onFocus);
    };
  }, [loadAll, loadHistory]);

  const scheduleRows = useMemo(() => (seam ? autoSyncCardRows(seam, nowMs) : []), [seam, nowMs]);
  const rows = useMemo(() => syncBandRows(scheduleRows, entries ?? []), [scheduleRows, entries]);
  const playlistRows = useMemo(
    () => (seam ? syncBandRows(scheduleRows, entries ?? [], seam.playlists) : rows),
    [seam, scheduleRows, entries, rows],
  );

  const liveForRow = useCallback(
    (row: SyncBandRow): LiveSync | null => {
      const ids = [
        row.last?.playlistId,
        row.last?.id != null ? `history_${row.last.id}` : null,
        row.last?.id != null ? `resync_${row.last.id}` : null,
        row.mirrorId != null
          ? `auto_mirror_${row.mirrorId}`
          : row.schedule
            ? `auto_mirror_${row.schedule.key}`
            : null,
      ].filter(Boolean) as string[];
      for (const id of ids) {
        const live = liveSyncs[id];
        if (live) return live;
      }
      const rowName = normName(row.name);
      return (
        Object.values(liveSyncs).find((live) => normName(live.playlistName) === rowName) || null
      );
    },
    [liveSyncs],
  );

  useSyncProgressEvent(
    useCallback(
      (frame) => {
        const frames = Array.isArray(frame.syncs) ? frame.syncs : [frame];
        const terminals = frames.some((item) =>
          ['finished', 'complete', 'error', 'cancelled'].includes(item.status || ''),
        );
        setLiveSyncs((prev) => {
          const next = { ...prev };
          for (const item of frames) {
            const live = liveSyncFromFrame(item);
            if (!live) continue;
            const status = item.status || '';
            const key = live.playlistId || normName(live.playlistName);
            if (['finished', 'complete', 'error', 'cancelled'].includes(status)) {
              delete next[key];
            } else {
              next[key] = live;
            }
          }
          return next;
        });
        if (terminals) {
          setTimeout(() => {
            if (mountedRef.current) loadAll();
          }, 800);
        }
      },
      [loadAll],
    ),
  );

  useEffect(() => {
    if (!Object.keys(liveSyncs).length) return;
    const timer = window.setInterval(() => {
      const now = Date.now();
      let removed = false;
      setLiveSyncs((prev) => {
        const next = { ...prev };
        for (const [key, live] of Object.entries(next)) {
          if (now - live.updatedAt > 8000) {
            delete next[key];
            removed = true;
          }
        }
        return removed ? next : prev;
      });
      if (removed && mountedRef.current) loadAll();
    }, 2000);
    return () => window.clearInterval(timer);
  }, [liveSyncs, loadAll]);

  // While a pipeline runs its phase/progress must move — a short loop that
  // exists ONLY while a running row is present.
  const anyRunning = scheduleRows.some((r) => r.running) || Object.keys(liveSyncs).length > 0;
  useEffect(() => {
    if (!anyRunning) return;
    const h = window.setInterval(() => loadAll(), 4000);
    return () => window.clearInterval(h);
  }, [anyRunning, loadAll]);

  const runNow = useCallback(
    async (row: SyncBandRow, skipWishlist: boolean) => {
      const sched = row.schedule;
      const mirrorId = row.mirrorId ?? sched?.key;
      if (mirrorId == null) return;
      setBusyId(sched?.automationId ?? `mirror-${mirrorId}`);
      try {
        // The board's run path — the ONLY one that registers the pipeline
        // progress state the board modal and this band's running UI read.
        // skipWishlist is an explicit per-click choice (#1455): true = sync
        // only, false = sync and queue missing tracks for download.
        const res = await fetch(`/api/mirrored-playlists/${mirrorId}/pipeline/run`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ skip_wishlist: skipWishlist }),
        });
        const data = (await res.json().catch(() => ({}))) as { error?: string };
        if (!res.ok)
          window.showToast?.(
            data.error ||
              i18nT('dashboard.sync.couldNotRun', {
                defaultValue: 'Could not run {{name}}',
                name: row.name,
              }),
            'error',
          );
        else
          window.showToast?.(
            i18nT('dashboard.sync.pipelineStarted', {
              defaultValue: '{{name}} pipeline started',
              name: row.name,
            }),
            'success',
          );
      } catch {
        window.showToast?.(
          i18nT('dashboard.sync.couldNotRun', {
            defaultValue: 'Could not run {{name}}',
            name: row.name,
          }),
          'error',
        );
      } finally {
        if (mountedRef.current) setBusyId(null);
        setTimeout(() => {
          if (mountedRef.current) loadAll();
        }, 1500);
      }
    },
    [loadAll],
  );

  /** Sync again — a manual row re-triggered from its history entry's cached
   *  track list (GET /api/sync/history/<id> is documented "for re-trigger")
   *  through the same /api/sync/start the sync page uses. The snapshot is
   *  the tracks AS OF that run — honest for "retry this sync"; a playlist
   *  that changed upstream still wants the sync page (or a schedule). */
  const syncAgain = useCallback(
    async (row: SyncBandRow) => {
      const id = row.last?.id;
      if (id === undefined) return;
      setBusyId(`resync-${id}`);
      try {
        const res = await fetch(`/api/sync/history/${id}`);
        const data = (await res.json()) as {
          success?: boolean;
          entry?: {
            playlist_id?: string;
            playlist_name?: string;
            thumb_url?: string;
            tracks?: unknown[];
          };
        };
        const entry = data.success ? data.entry : null;
        const tracks = entry?.tracks;
        if (!entry || !Array.isArray(tracks) || tracks.length === 0) {
          window.showToast?.(
            i18nT('dashboard.sync.noCachedTracks', {
              defaultValue: 'No cached tracks for that run',
            }),
            'error',
          );
          return;
        }
        const startRes = await fetch('/api/sync/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            playlist_id: entry.playlist_id || `history_${id}`,
            playlist_name: entry.playlist_name || row.name,
            tracks,
            image_url: entry.thumb_url || '',
            sync_mode: '', // empty = the Settings default, like the sync page
          }),
        });
        const started = (await startRes.json().catch(() => ({}))) as {
          success?: boolean;
          error?: string;
        };
        if (!started.success) throw new Error(started.error || 'failed');
        window.showToast?.(
          i18nT('dashboard.sync.syncStarted', {
            defaultValue: 'Sync started for "{{name}}"',
            name: row.name,
          }),
          'success',
        );
      } catch {
        window.showToast?.(
          i18nT('dashboard.sync.couldNotResync', {
            defaultValue: 'Could not resync {{name}}',
            name: row.name,
          }),
          'error',
        );
      } finally {
        if (mountedRef.current) setBusyId(null);
        setTimeout(() => {
          if (mountedRef.current) loadAll();
        }, 1500);
      }
    },
    [loadAll],
  );

  /** Listen — the playlist resolved against the LIBRARY server-side. */
  const listen = useCallback(async (id: number | string, name: string) => {
    try {
      window.showToast?.(
        i18nT('dashboard.sync.loadingPlaylist', {
          defaultValue: 'Loading {{name}}…',
          name,
        }),
        'info',
      );
      const resp = await fetch(`/api/sync/history/${id}/play`);
      const data = (await resp.json()) as {
        success?: boolean;
        error?: string;
        name?: string;
        total?: number;
        tracks?: unknown[];
        queue_tracks?: unknown[];
      };
      if (!data.success) throw new Error(data.error || 'failed');
      const tracks = data.queue_tracks || data.tracks || [];
      if (!tracks.length) {
        window.showToast?.(
          i18nT('dashboard.sync.noTrackMetadata', {
            defaultValue: 'That playlist has no usable track metadata',
          }),
          'info',
        );
        return;
      }
      const ownedCount = data.tracks?.length || 0;
      if (data.total && ownedCount < data.total) {
        window.showToast?.(
          i18nT('dashboard.sync.queuedTracks', {
            defaultValue: 'Queued {{total}} tracks — preloading {{missing}} missing',
            total: data.total,
            missing: data.total - ownedCount,
          }),
          'info',
        );
      }
      await window.playTrackList?.(tracks, data.name || name);
    } catch {
      window.showToast?.(
        i18nT('dashboard.sync.couldNotLoadPlaylist', {
          defaultValue: 'Could not load that playlist',
        }),
        'error',
      );
    }
  }, []);

  /** Delete a manual run's history entry — the 200ms fade, state-driven. */
  const removeEntry = useCallback(async (id: number | string) => {
    setFadingIds((prev) => new Set(prev).add(id));
    const unfade = () =>
      setFadingIds((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    try {
      const resp = await fetch(`/api/sync/history/${id}`, { method: 'DELETE' });
      if (resp.ok) {
        setTimeout(() => {
          setEntries((prev) => (prev ? prev.filter((v) => v.id !== id) : prev));
          unfade();
        }, 200);
      } else {
        unfade();
      }
    } catch {
      unfade();
    }
  }, []);

  return {
    seamPhase,
    entries,
    rows,
    playlistRows,
    busyId,
    fadingIds,
    runNow,
    syncAgain,
    listen,
    removeEntry,
    loadAll,
    liveForRow,
  };
}

function openBoard(reload: () => void) {
  void window.openAutoSyncScheduleModal?.();
  const watch = window.setInterval(() => {
    if (!document.getElementById('auto-sync-schedule-modal')) {
      window.clearInterval(watch);
      reload();
    }
  }, 1000);
}

function RowArt({ row }: { row: SyncBandRow }) {
  const [thumbFailed, setThumbFailed] = useState(false);
  const [logoFailed, setLogoFailed] = useState(false);
  const glyph = (row.name || '?').charAt(0).toUpperCase();
  return (
    <div className="syncband-art">
      {row.thumbUrl && !thumbFailed ? (
        <img src={row.thumbUrl} alt="" loading="lazy" onError={() => setThumbFailed(true)} />
      ) : (
        <span className="syncband-art-glyph">{glyph}</span>
      )}
      {row.logo && !logoFailed ? (
        <img
          className={`syncband-art-badge syncband-art-badge--${row.sourceKey}`}
          src={row.logo}
          alt=""
          title={row.sourceLabel}
          onError={() => setLogoFailed(true)}
        />
      ) : null}
    </div>
  );
}

/** Exported for tests: the row is where the click behaviour lives. */
export function Row({
  row,
  busy,
  fading,
  live,
  onRun,
  onSyncAgain,
  onListen,
  onRemove,
}: {
  row: SyncBandRow;
  busy: boolean;
  fading: boolean;
  live: LiveSync | null;
  onRun: (row: SyncBandRow, skipWishlist: boolean) => void;
  onSyncAgain: (row: SyncBandRow) => void;
  onListen: (id: number | string, name: string) => void;
  onRemove: (id: number | string) => void;
}) {
  const { t } = useTranslation();
  const sched = row.schedule;
  const running = sched?.running ?? live;
  const classes = ['syncband-row'];
  if (running) classes.push('syncband-row--live');
  if (sched && !sched.enabled) classes.push('syncband-row--off');

  const lastId = row.last?.id;
  const onOpen = rowOpener(row);
  const clickable = onOpen !== null;

  return (
    <div
      className={classes.join(' ')}
      style={fading ? { opacity: 0, transform: 'scale(0.97)' } : undefined}
      onClick={onOpen ?? undefined}
      role={clickable ? 'button' : undefined}
    >
      <RowArt row={row} />

      <div className="syncband-main">
        <span className="syncband-name" title={row.name}>
          {row.name}
        </span>
        <span className="syncband-sub">
          {sched ? sched.cadence : row.sourceLabel}
          {sched && row.sourceLabel ? ` · ${row.sourceLabel}` : ''}
          {!sched && row.last?.typeLabel ? ` · ${row.last.typeLabel}` : ''}
        </span>
      </div>

      <div className="syncband-result">
        {running ? (
          <span className="syncband-phase" title={running.phase}>
            {running.phase}
          </span>
        ) : row.last ? (
          <>
            {/* No download chip. A successful download is ALREADY on this row —
                it is what made the coverage bar fill, so "⬇ 8" sitting beside
                "8/10 in library" read as the same fact stated twice. The bar is
                the better of the two: it carries the total as well as the win.
                The failure chip stays because nothing else on the row conveys
                it, and it is the only number here you would act on. (Same
                reasoning retired the "matched" chip earlier.) */}
            {row.last.failed > 0 ? (
              <span className="syncband-chip syncband-chip--fail">✗ {row.last.failed}</span>
            ) : null}
            <span className="syncband-ago">{row.last.timeStr}</span>
          </>
        ) : (
          <span className="syncband-ago syncband-ago--none">
            {t('dashboard.sync.noRunsYet', { defaultValue: 'no runs yet' })}
          </span>
        )}
      </div>

      <div className="syncband-owned">
        {running ? (
          <>
            <span className="syncband-owned-bar">
              <span
                className="syncband-owned-fill syncband-owned-fill--live"
                style={{ width: `${running.progress}%` }}
              ></span>
            </span>
            <span className="syncband-owned-text">{running.progress}%</span>
          </>
        ) : row.coverage ? (
          <>
            <span
              className="syncband-owned-bar"
              title={
                (row.coverageFromRun ?? (row.last && !row.schedule?.coverage))
                  ? t('dashboard.sync.matchedAtLastSync', {
                      defaultValue: '{{inLibrary}} of {{total}} tracks matched at the last sync',
                      inLibrary: row.coverage.inLibrary,
                      total: row.coverage.total,
                    })
                  : t('dashboard.sync.tracksInLibrary', {
                      defaultValue: '{{inLibrary}} of {{total}} tracks in your library',
                      inLibrary: row.coverage.inLibrary,
                      total: row.coverage.total,
                    })
              }
            >
              <span
                className="syncband-owned-fill"
                style={{ width: `${row.coverage.pct}%` }}
              ></span>
            </span>
            <span className="syncband-owned-text">
              {t('dashboard.sync.inLibraryFraction', {
                defaultValue: '{{inLibrary}}/{{total}} in library',
                inLibrary: row.coverage.inLibrary,
                total: row.coverage.total,
              })}
            </span>
          </>
        ) : null}
      </div>

      <div className="syncband-when">
        {running ? (
          <span className="syncband-live-pill">
            {t('dashboard.sync.running', { defaultValue: 'running' })}
          </span>
        ) : sched ? (
          sched.enabled ? (
            <span className="syncband-next">{sched.nextRun ?? ''}</span>
          ) : (
            <span className="syncband-paused">
              {t('dashboard.sync.paused', { defaultValue: 'paused' })}
            </span>
          )
        ) : (
          <span className="syncband-manual">
            {t('dashboard.sync.manual', { defaultValue: 'manual' })}
          </span>
        )}
      </div>

      <div className="syncband-actions" onClick={(e) => e.stopPropagation()}>
        {sched && !running ? (
          <>
            <button
              type="button"
              className="syncband-btn"
              disabled={busy}
              title={t('dashboard.sync.syncNowTitle', {
                defaultValue:
                  'Sync now — updates the playlist without adding missing tracks to the wishlist',
              })}
              onClick={() => onRun(row, true)}
            >
              {busy ? '…' : t('dashboard.sync.sync', { defaultValue: 'Sync' })}
            </button>
            <button
              type="button"
              className="syncband-btn"
              disabled={busy}
              title={t('dashboard.sync.syncDownloadTitle', {
                defaultValue: 'Sync now and download missing tracks',
              })}
              onClick={() => onRun(row, false)}
            >
              {busy ? '…' : t('dashboard.sync.syncDownload', { defaultValue: 'Sync + download' })}
            </button>
          </>
        ) : null}
        {row.kind === 'manual' && lastId !== undefined && row.last?.typeLabel !== 'album' ? (
          <button
            type="button"
            className="syncband-btn"
            disabled={busy}
            title={t('dashboard.sync.syncAgainTitle', {
              defaultValue: 'Sync this playlist again from its last track list',
            })}
            onClick={() => onSyncAgain(row)}
          >
            {busy ? '…' : t('dashboard.sync.sync', { defaultValue: 'Sync' })}
          </button>
        ) : null}
        {lastId !== undefined ? (
          <button
            type="button"
            className="syncband-btn"
            title={t('dashboard.sync.listenTitle', {
              defaultValue: 'Listen — play this playlist from your library',
            })}
            onClick={() => onListen(lastId, row.name)}
          >
            ▶
          </button>
        ) : null}
        {row.kind === 'manual' && lastId !== undefined ? (
          <button
            type="button"
            className="syncband-btn syncband-btn--x"
            title={t('dashboard.sync.removeFromHistory', { defaultValue: 'Remove from history' })}
            onClick={() => onRemove(lastId)}
          >
            ×
          </button>
        ) : null}
      </div>
    </div>
  );
}

export function SyncBand() {
  const { t } = useTranslation();
  const {
    seamPhase,
    entries,
    rows,
    busyId,
    fadingIds,
    runNow,
    syncAgain,
    listen,
    removeEntry,
    loadAll,
    liveForRow,
  } = useSyncBand();

  const scheduled = rows.filter((r) => r.schedule?.enabled).length;
  const [activeSyncs, setActiveSyncs] = useState(0);
  useDashboardStatsEvent(
    useCallback((data) => {
      if (typeof data.active_syncs === 'number') setActiveSyncs(data.active_syncs);
    }, []),
  );

  const loaded = seamPhase !== 'loading' || entries !== null;

  return (
    <article className="dash-card" data-card="sync">
      <header className="dash-card__head">
        <h3 className="dash-card__title">
          {t('dashboard.sync.title', { defaultValue: 'Sync' })}
          {scheduled > 0 ? (
            <span className="autosync-count-pill">
              {t('dashboard.sync.scheduled', {
                defaultValue: '{{count}} scheduled',
                count: scheduled,
              })}
            </span>
          ) : null}
          {activeSyncs > 0 ? (
            <span className="dash-syncs-live">
              {t('dashboard.sync.syncingNow', {
                defaultValue: '{{count}} syncing now',
                count: activeSyncs,
              })}
            </span>
          ) : null}
        </h3>
        <p className="dash-card__sub">
          {t('dashboard.sync.sub', {
            defaultValue: "Your playlists — what's scheduled, what ran, what you own.",
          })}
        </p>
        <button type="button" className="autosync-manage-btn" onClick={() => openBoard(loadAll)}>
          {t('dashboard.sync.manage', { defaultValue: 'Manage' })}
        </button>
      </header>
      <div className="dash-card__body">
        <div className="syncband-rows" id="sync-history-cards">
          {!loaded ? null : rows.length === 0 ? (
            <div className="autosync-empty">
              <strong>
                {t('dashboard.sync.emptyTitle', { defaultValue: 'Nothing syncing yet' })}
              </strong>
              <span>
                {t('dashboard.sync.emptyText', {
                  defaultValue:
                    'Auto-Sync refreshes a playlist, hunts its missing tracks, and pushes it to your server — on a schedule you set.',
                })}
              </span>
              <button
                type="button"
                className="autosync-empty-cta"
                onClick={() => openBoard(loadAll)}
              >
                {t('dashboard.sync.emptyCta', { defaultValue: 'Set one up' })}
              </button>
            </div>
          ) : (
            rows.map((row) => (
              <Row
                key={row.rowKey}
                row={row}
                busy={
                  busyId !== null &&
                  (busyId === row.schedule?.automationId ||
                    (row.last?.id !== undefined && busyId === `resync-${row.last.id}`))
                }
                fading={row.last?.id !== undefined && fadingIds.has(row.last.id)}
                live={liveForRow(row)}
                onRun={(r, skipWishlist) => void runNow(r, skipWishlist)}
                onSyncAgain={(r) => void syncAgain(r)}
                onListen={(id, name) => void listen(id, name)}
                onRemove={(id) => void removeEntry(id)}
              />
            ))
          )}
        </div>
      </div>
    </article>
  );
}

/** how many of a playlist's tracks are still not in the library. */
/** what clicking a playlist row opens, or null when there's nothing to open.
 *  A scheduled row can always open ITS PLAYLIST, run or no run. It used to
 *  open only the sync-detail modal, keyed on a history entry, so a playlist
 *  with no run in the fetched window was simply inert: clicking Discover
 *  Weekly did nothing while Release Radar opened (Boulder, Aug 2026). The
 *  schedule's board key IS the mirrored playlist id. */
export function rowOpener(row: SyncBandRow): (() => void) | null {
  const lastId = row.last?.id;
  const playlistId = Number(row.mirrorId ?? row.schedule?.key);
  const openPlaylist = Number.isFinite(playlistId) && playlistId > 0;
  // The run detail is the better answer when there is one: it shows what that
  // sync actually did. The playlist is the fallback, not the preference.
  if (lastId !== undefined) return () => void window.openSyncDetailModal?.(Number(lastId));
  if (openPlaylist) return () => void window.openMirroredPlaylistModal?.(playlistId);
  return null;
}

function missingOf(row: SyncBandRow): number {
  return row.coverage ? Math.max(0, row.coverage.total - row.coverage.inLibrary) : 0;
}

/** the whole sync picture in one number: tracks in the library across every
 *  playlist with a known total. null until a playlist has one. */
export function syncHealth(rows: SyncBandRow[]): {
  inLibrary: number;
  total: number;
  pct: number;
  short: number;
  /** playlists with every track in the library */
  complete: number;
} | null {
  const known = rows.filter((r) => r.coverage && r.coverage.total > 0);
  if (!known.length) return null;
  const inLibrary = known.reduce((n, r) => n + (r.coverage?.inLibrary ?? 0), 0);
  const total = known.reduce((n, r) => n + (r.coverage?.total ?? 0), 0);
  return {
    inLibrary,
    total,
    pct: Math.floor((inLibrary / total) * 100),
    short: known.filter((r) => missingOf(r) > 0).length,
    complete: known.filter((r) => missingOf(r) === 0).length,
  };
}

/** how many playlists the board's rail lists before See all */
export const RAIL_ROWS = 5;

export type RailSort = 'missing' | 'recent' | 'next' | 'name';

/** The row actions as drawn icons: the ▶ ⟳ ⤓ glyphs they replace came out of
 *  whatever font had them, at three different weights. */
function RailIcon({ name }: { name: 'play' | 'sync' | 'download' }) {
  return (
    <svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true" focusable="false">
      {name === 'play' ? (
        <path d="M8 5.5v13l11-6.5z" fill="currentColor" />
      ) : (
        <path
          d={
            name === 'sync'
              ? 'M20 5v5h-5M4 19v-5h5M19.2 10A7.5 7.5 0 0 0 6 7.5L4 10m.8 4A7.5 7.5 0 0 0 18 16.5l2-2.5'
              : 'M12 4v11m0 0l-4.5-4.5M12 15l4.5-4.5M5 19.5h14'
          }
          fill="none"
          stroke="currentColor"
          strokeWidth="1.8"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      )}
    </svg>
  );
}

export const RAIL_SORTS: { id: RailSort; label: string }[] = [
  { id: 'missing', label: 'Most missing' },
  { id: 'recent', label: 'Last synced' },
  { id: 'next', label: 'Next run' },
  { id: 'name', label: 'Name' },
];

// paused and unscheduled playlists have no next run, they go last
const nextRunKey = (r: SyncBandRow) =>
  r.schedule?.enabled && r.schedule.nextRunAt !== null ? r.schedule.nextRunAt : Infinity;

/** which playlists the rail lists and in what order. collapsed it's the top
 *  three, and "most missing" skips the complete ones since those need
 *  nothing. rows arrive newest sync first, so "last synced" is that order
 *  as is (the sort is stable, ties keep it too). a sync that's running
 *  right now always sits on top and always shows, whatever the sort, so you
 *  can watch it without opening anything. */
export function railRows(
  rows: SyncBandRow[],
  showAll: boolean,
  sort: RailSort = 'missing',
  isLive: (row: SyncBandRow) => boolean = () => false,
  /** how many the collapsed rail lists */
  limit = 3,
): SyncBandRow[] {
  const ranked = [...rows];
  if (sort === 'missing') ranked.sort((a, b) => missingOf(b) - missingOf(a));
  else if (sort === 'next') ranked.sort((a, b) => nextRunKey(a) - nextRunKey(b));
  else if (sort === 'name') ranked.sort((a, b) => a.name.localeCompare(b.name));
  const live = ranked.filter(isLive);
  const rest = ranked.filter((r) => !isLive(r));
  if (showAll) return [...live, ...rest];
  const fill = (sort === 'missing' ? rest.filter((r) => missingOf(r) > 0) : rest).slice(
    0,
    Math.max(0, limit - live.length),
  );
  return [...live, ...fill];
}

const SORT_KEY = 'ss.dash.syncRailSort';

// the sort is a per-viewer convenience, so browser storage, and it can fail
function useRailSort(): [RailSort, (s: RailSort) => void] {
  const [sort, setSort] = useState<RailSort>(() => {
    try {
      const saved = window.localStorage.getItem(SORT_KEY);
      if (RAIL_SORTS.some((s) => s.id === saved)) return saved as RailSort;
    } catch {
      // storage blocked, the default it is
    }
    return 'missing';
  });
  const choose = useCallback((next: RailSort) => {
    setSort(next);
    try {
      window.localStorage.setItem(SORT_KEY, next);
    } catch {
      // storage blocked, it just won't be remembered
    }
  }, []);
  return [sort, choose];
}

/**
 * The Sync band as the dashboard rail's health card: one number for how much
 * of your playlists you own, the three playlists missing the most, and "See
 * all" for the rest. Same hook, same actions as the full band (sync again,
 * run now, listen, on hover), same board behind Manage.
 */
export function SyncRail() {
  const { t } = useTranslation();
  const {
    seamPhase,
    entries,
    playlistRows: rows,
    busyId,
    runNow,
    syncAgain,
    listen,
    loadAll,
    liveForRow,
  } = useSyncBand();
  const [showAll, setShowAll] = useState(false);
  const [sort, setSort] = useRailSort();
  const loaded = seamPhase !== 'loading' || entries !== null;
  const health = syncHealth(rows);
  const sortLabels: Record<RailSort, string> = {
    missing: t('dashboard.sync.sortMissing', { defaultValue: 'Most missing' }),
    recent: t('dashboard.sync.sortRecent', { defaultValue: 'Last synced' }),
    next: t('dashboard.sync.sortNext', { defaultValue: 'Next run' }),
    name: t('dashboard.sync.sortName', { defaultValue: 'Name' }),
  };
  const shown = railRows(
    rows,
    showAll,
    sort,
    (row) => Boolean(row.schedule?.running ?? liveForRow(row)),
    RAIL_ROWS,
  );
  const rest = rows.length - shown.length;

  return (
    <article className="dash-card dash-side-card" data-card="sync">
      <header className="dash-side-head">
        <h3 className="dash-side-title">
          {t('dashboard.sync.railTitle', { defaultValue: 'Playlist sync' })}
        </h3>
        <button type="button" className="dash-side-link" onClick={() => openBoard(loadAll)}>
          {t('dashboard.sync.manage', { defaultValue: 'Manage' })}
        </button>
      </header>
      {!loaded ? null : rows.length === 0 ? (
        <div className="dash-side-empty">
          <span>
            {t('dashboard.sync.railEmpty', {
              defaultValue: 'Keep a playlist in your library, on a schedule you set.',
            })}
          </span>
          <button type="button" className="dash-side-cta" onClick={() => openBoard(loadAll)}>
            {t('dashboard.sync.emptyCta', { defaultValue: 'Set one up' })}
          </button>
        </div>
      ) : (
        <>
          {health ? (
            <div className="dash-sync-health">
              <div
                className="dash-sync-ring"
                role="progressbar"
                aria-label={t('dashboard.sync.railHealthLabel', {
                  defaultValue: 'Playlist tracks in your library',
                })}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={health.pct}
                style={{ '--pct': `${health.pct}%` } as CSSProperties}
              >
                <span className="dash-sync-pct">{health.pct}%</span>
              </div>
              <div className="dash-sync-say">
                <p className="dash-sync-of">
                  <b>
                    {t('dashboard.sync.railCountOf', {
                      defaultValue: '{{inLibrary}} of {{total}}',
                      inLibrary: health.inLibrary.toLocaleString(),
                      total: health.total.toLocaleString(),
                    })}
                  </b>
                  {t('dashboard.sync.railCountText', {
                    count: rows.length,
                    defaultValue_one:
                      'playlist tracks are in your library, across {{count}} playlist',
                    defaultValue_other:
                      'playlist tracks are in your library, across {{count}} playlists',
                  })}
                </p>
                {/* how the playlists themselves stand: whole, or short of tracks */}
                <div className="dash-sync-mix" aria-hidden="true">
                  <i className="dash-sync-mix-whole" style={{ flexGrow: health.complete }} />
                  <i className="dash-sync-mix-short" style={{ flexGrow: health.short }} />
                </div>
                <p className="dash-sync-mixkey">
                  <span className="dash-sync-mixkey-whole">
                    {t('dashboard.sync.completeCount', {
                      defaultValue: '{{count}} complete',
                      count: health.complete,
                    })}
                  </span>
                  {health.short > 0 ? (
                    <span className="dash-sync-mixkey-short">
                      {t('dashboard.sync.missingTracks', {
                        defaultValue: '{{count}} missing tracks',
                        count: health.short,
                      })}
                    </span>
                  ) : null}
                </p>
              </div>
            </div>
          ) : null}
          <div
            className="dash-sync-sortbar"
            role="group"
            aria-label={t('dashboard.sync.sortLabel', { defaultValue: 'Sort playlists' })}
          >
            {RAIL_SORTS.map((s) => (
              <button
                key={s.id}
                type="button"
                className="dash-sync-sort"
                aria-pressed={sort === s.id}
                onClick={() => setSort(s.id)}
              >
                {sortLabels[s.id]}
              </button>
            ))}
          </div>
          <div className="dash-sync-rows">
            {shown.map((row) => {
              const open = rowOpener(row);
              const missing = missingOf(row);
              const live = liveForRow(row);
              const busy =
                busyId !== null &&
                (busyId === row.schedule?.automationId ||
                  (row.mirrorId != null && busyId === `mirror-${row.mirrorId}`) ||
                  (row.last?.id !== undefined && busyId === `resync-${row.last.id}`));
              return (
                <div
                  key={row.rowKey}
                  className={open ? 'dash-sync-row dash-sync-row--open' : 'dash-sync-row'}
                  role={open ? 'button' : undefined}
                  tabIndex={open ? 0 : undefined}
                  title={
                    open
                      ? t('dashboard.sync.openPlaylist', {
                          defaultValue: 'Open {{name}}',
                          name: row.name,
                        })
                      : undefined
                  }
                  onClick={open ?? undefined}
                  onKeyDown={
                    open
                      ? (e) => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            open();
                          }
                        }
                      : undefined
                  }
                >
                  <RowArt row={row} />
                  <span className="dash-sync-text">
                    <span className="dash-sync-name" title={row.name}>
                      {row.name}
                    </span>
                    <span className="dash-sync-sub">
                      {live ? (
                        <span className="dash-sync-live">
                          {live.progress > 0
                            ? `${live.progress}%`
                            : t('dashboard.sync.syncing', { defaultValue: 'syncing' })}
                        </span>
                      ) : missing > 0 ? (
                        <span className="dash-sync-missing">
                          {t('dashboard.sync.missingCount', {
                            defaultValue: '{{count}} missing',
                            count: missing,
                          })}
                        </span>
                      ) : (
                        <span className="dash-sync-done">
                          {t('dashboard.sync.allIn', { defaultValue: 'all in' })}
                        </span>
                      )}
                      {!live && row.schedule?.enabled && row.schedule.nextRun ? (
                        <span className="dash-sync-next">
                          {row.schedule.nextRun ===
                          t('dashboard.sync.nextRunDue', { defaultValue: 'due now' })
                            ? t('dashboard.sync.syncsNow', { defaultValue: 'syncs now' })
                            : t('dashboard.sync.syncsAt', {
                                defaultValue: 'syncs {{when}}',
                                when: row.schedule.nextRun,
                              })}
                        </span>
                      ) : null}
                    </span>
                    {/* how much of this playlist is in the library */}
                    {row.coverage && row.coverage.total > 0 ? (
                      <span
                        className="dash-sync-cover"
                        title={t('dashboard.sync.coverageTitle', {
                          defaultValue: '{{inLibrary}} of {{total}} in your library',
                          inLibrary: row.coverage.inLibrary.toLocaleString(),
                          total: row.coverage.total.toLocaleString(),
                        })}
                      >
                        <i>
                          <u
                            style={{
                              width: `${Math.min(100, Math.round((row.coverage.inLibrary / row.coverage.total) * 100))}%`,
                            }}
                          />
                        </i>
                        <em>
                          {t('dashboard.sync.coverageOf', {
                            defaultValue: '{{inLibrary}} of {{total}}',
                            inLibrary: row.coverage.inLibrary.toLocaleString(),
                            total: row.coverage.total.toLocaleString(),
                          })}
                        </em>
                      </span>
                    ) : null}
                  </span>
                  <span className="dash-sync-actions" onClick={(e) => e.stopPropagation()}>
                    {row.last?.id !== undefined ? (
                      <button
                        type="button"
                        className="dash-sync-act"
                        title={t('dashboard.sync.listen', { defaultValue: 'Listen' })}
                        aria-label={t('dashboard.sync.listenTo', {
                          defaultValue: 'Listen to {{name}}',
                          name: row.name,
                        })}
                        onClick={() => void listen(row.last!.id!, row.name)}
                      >
                        <RailIcon name="play" />
                      </button>
                    ) : null}
                    {row.schedule || row.mirrorId != null ? (
                      <>
                        <button
                          type="button"
                          className="dash-sync-act"
                          disabled={busy || !!live}
                          title={t('dashboard.sync.syncRailTitle', {
                            defaultValue:
                              'Sync — updates the playlist without adding missing tracks to the wishlist',
                          })}
                          aria-label={t('dashboard.sync.syncRailAria', {
                            defaultValue:
                              'Sync {{name}} without adding missing tracks to the wishlist',
                            name: row.name,
                          })}
                          onClick={() => void runNow(row, true)}
                        >
                          <RailIcon name="sync" />
                        </button>
                        <button
                          type="button"
                          className="dash-sync-act"
                          disabled={busy || !!live}
                          title={t('dashboard.sync.syncDownloadRailTitle', {
                            defaultValue: 'Sync + download — syncs and downloads missing tracks',
                          })}
                          aria-label={t('dashboard.sync.syncDownloadAria', {
                            defaultValue: 'Sync {{name}} and download missing tracks',
                            name: row.name,
                          })}
                          onClick={() => void runNow(row, false)}
                        >
                          <RailIcon name="download" />
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="dash-sync-act"
                        disabled={busy || !!live}
                        title={t('dashboard.sync.syncAgain', { defaultValue: 'Sync again' })}
                        aria-label={t('dashboard.sync.syncNowAria', {
                          defaultValue: 'Sync {{name}} now',
                          name: row.name,
                        })}
                        onClick={() => void syncAgain(row)}
                      >
                        <RailIcon name="sync" />
                      </button>
                    )}
                  </span>
                </div>
              );
            })}
          </div>
          {rows.length > 0 && (rest > 0 || showAll) ? (
            <button type="button" className="dash-side-more" onClick={() => setShowAll((v) => !v)}>
              {showAll
                ? t('dashboard.sync.showLess', { defaultValue: 'Show less' })
                : sort === 'missing' && health && health.short === 0
                  ? t('dashboard.sync.allFullyInLibrary', {
                      defaultValue: 'All {{count}} playlists fully in your library',
                      count: rows.length,
                    })
                  : t('dashboard.sync.seeAll', {
                      defaultValue: 'See all {{count}} playlists',
                      count: rows.length,
                    })}
            </button>
          ) : null}
        </>
      )}
    </article>
  );
}
