/**
 * The three long-running cards in "Database & Scanning" that share a
 * progress-section shape: Database Updater, Import IDs from File Tags, and
 * Duplicate Cleaner.
 *
 * Every label and threshold below is transcribed from the vanilla UI updaters
 * (`updateDbProgressUI`, `updateReconcileIdsProgressUI`,
 * `updateDuplicateCleanProgressUI`). The button text is load-bearing in the
 * vanilla — it doubles as the state machine, and one handler still branches on
 * it — so the exact strings matter.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { scanHistoryRows } from '@/routes/dashboard/-dash.library';

import type {
  DatabaseStats,
  DbRefreshType,
  DbUpdateState,
  DuplicateCleanState,
  ReconcileIdsState,
} from '../-tools.types';

import {
  fetchDatabaseStats,
  fetchDbUpdateStatus,
  fetchDuplicateCleanStatus,
  fetchReconcileIdsStatus,
  startDatabaseUpdate,
  startDuplicateClean,
  startReconcileIds,
  stopDatabaseUpdate,
  stopDuplicateClean,
} from '../-tools.api';
import { formatFreedSpace } from '../-tools.core';
import { usePolledStatus, useSafetyPoll } from '../-tools.polling';
import { ToolCard, ToolProgress } from './tool-card';

const ACCENT_BAR = 'rgb(var(--accent-rgb))';
const ERROR_BAR = '#ff4444';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const isRunning = (state: { status?: string }) => state.status === 'running';

// ── Database Updater ─────────────────────────────────────────────────────────

/**
 * `handleDbUpdateButtonClick` + `updateDbProgressUI` + `updateDbUpdaterCardInfo`.
 *
 * The button deliberately stays ENABLED while it reads "Starting…" so a wedged
 * start is still clickable — a second click falls through to the stop branch,
 * so there is no double-start risk (#859).
 */
export function DbUpdaterCard() {
  const { t } = useTranslation();
  const [refreshType, setRefreshType] = useState<DbRefreshType>('incremental');
  const [stats, setStats] = useState<DatabaseStats | null>(null);
  const [starting, setStarting] = useState(false);

  const loadStats = useCallback(async () => {
    const next = await fetchDatabaseStats();
    if (next) setStats(next);
  }, []);

  // `initializeToolsPage` hydrated these on load — without it the card renders
  // a confident 0 artists / 0.00 MB over a real library until a run finishes.
  useEffect(() => {
    void loadStats();
  }, [loadStats]);

  const poll = usePolledStatus<DbUpdateState>({
    fetcher: fetchDbUpdateStatus,
    isRunning,
    intervalMs: 1000,
    onState: (state) => {
      setStarting(false);
      // Final stats refresh once the run lands, exactly as the vanilla does.
      if (state.status === 'finished' || state.status === 'error') {
        setTimeout(() => void loadStats(), 500);
      }
    },
  });

  const safety = useSafetyPoll<DbUpdateState>(fetchDbUpdateStatus, isRunning, () =>
    setStarting(false),
  );

  const state = poll.state;
  const running = Boolean(state && isRunning(state));
  // 'Starting…' also counts as busy for the label, but the button stays live.
  const buttonLabel = running
    ? t('tools.scanning.stopUpdate', { defaultValue: 'Stop Update' })
    : starting
      ? t('tools.scanning.starting', { defaultValue: 'Starting...' })
      : t('tools.scanning.updateDatabase', { defaultValue: 'Update Database' });

  const onClick = useCallback(async () => {
    if (
      buttonLabel === i18nT('tools.scanning.updateDatabase', { defaultValue: 'Update Database' })
    ) {
      if (refreshType === 'full') {
        const ok = await window.showConfirmDialog?.({
          title: t('tools.scanning.fullRefresh', { defaultValue: 'Full Refresh' }),
          message: t('tools.scanning.fullRefreshMessage', {
            defaultValue:
              'A full refresh re-reads your whole library and updates what changed. Nothing is cleared first. It can take a long time.\n\nAre you sure you want to proceed?',
          }),
          confirmText: t('tools.scanning.proceed', { defaultValue: 'Proceed' }),
        });
        if (!ok) return;
      } else if (refreshType === 'deep') {
        const ok = await window.showConfirmDialog?.({
          title: t('tools.scanning.deepScan', { defaultValue: 'Deep Scan' }),
          message: t('tools.scanning.deepScanMessage', {
            defaultValue:
              'A deep scan re-checks every track in your library against the database.\n\n• Catches what the regular scans missed\n• Removes tracks that are no longer there\n• Preserves all existing metadata and enrichment data\n\nThis may take a while for large libraries. Proceed?',
          }),
          confirmText: t('tools.scanning.proceed', { defaultValue: 'Proceed' }),
        });
        if (!ok) return;
      }
      setStarting(true);
      try {
        const result = await startDatabaseUpdate(refreshType);
        if (!result.ok) {
          setStarting(false);
          toast(
            t('tools.scanning.errorLine', {
              defaultValue: 'Error: {{message}}',
              message: result.error,
            }),
            'error',
          );
          return;
        }
        toast(
          t('tools.scanning.updateStarted', { defaultValue: 'Database update started!' }),
          'success',
        );
        await poll.refresh();
        poll.arm();
        safety.arm();
      } catch {
        // A network failure must restore the button, not strand it on
        // "Starting…" behind an unhandled rejection.
        setStarting(false);
        toast(
          t('tools.scanning.updateStartFailed', {
            defaultValue: 'Failed to start update process.',
          }),
          'error',
        );
      }
      return;
    }
    // "Stop Update" — and the "Starting…" fall-through that makes a wedged
    // start cancellable.
    try {
      const ok = await stopDatabaseUpdate();
      toast(
        ok
          ? t('tools.scanning.stopRequestSent', { defaultValue: 'Stop request sent.' })
          : t('tools.scanning.stopRequestFailed', { defaultValue: 'Failed to send stop request.' }),
        ok ? 'info' : 'error',
      );
    } catch {
      toast(
        t('tools.scanning.stopRequestError', { defaultValue: 'Error sending stop request.' }),
        'error',
      );
    }
  }, [buttonLabel, poll, refreshType, safety, t]);

  const processed = state?.processed ?? 0;
  const total = state?.total ?? 0;
  const percent = state?.progress ?? 0;

  let phase = t('tools.scanning.idle', { defaultValue: 'Idle' });
  // Matches the markup's initial text until the first status lands; the vanilla
  // only blanks this once its `else` branch runs.
  let details = state
    ? ''
    : t('tools.scanning.dbDetailsInitial', { defaultValue: '0 / 0 artists (0.0%)' });
  let barPercent = 0;
  let barColor: string | undefined;

  if (running) {
    phase = state?.phase || t('tools.scanning.processing', { defaultValue: 'Processing...' });
    // The unit comes from the backend: "artists" while the scan walks the
    // library, "tracks" while the post-scan reconcile reads file tags.
    const rawUnit = state?.unit || 'artists';
    const unit =
      rawUnit === 'tracks'
        ? t('tools.scanning.unitTracks', { defaultValue: 'tracks' })
        : rawUnit === 'artists'
          ? t('tools.scanning.unitArtists', { defaultValue: 'artists' })
          : rawUnit;
    details = t('tools.scanning.dbDetails', {
      defaultValue: '{{processed}} / {{total}} {{unit}} ({{percent}}%)',
      processed,
      total,
      unit,
      percent: percent.toFixed(1),
    });
    barPercent = percent;
  } else if (state?.status === 'error') {
    phase = t('tools.scanning.errorLine', {
      defaultValue: 'Error: {{message}}',
      message: state.error_message,
    });
    barColor = ERROR_BAR;
  } else if (state) {
    phase = state.phase || t('tools.scanning.idle', { defaultValue: 'Idle' });
    barColor = ACCENT_BAR;
    // finished keeps a full bar; every other terminal state clears it, so a
    // completed run doesn't leave a frozen partial bar behind (#859).
    if (state.status === 'finished') barPercent = 100;
  }

  const serverName = stats?.server_source
    ? stats.server_source.charAt(0).toUpperCase() + stats.server_source.slice(1)
    : null;

  return (
    <ToolCard
      id="db-updater-card"
      icon="database"
      feature
      title={
        serverName
          ? t('tools.scanning.dbTitle', {
              defaultValue: '{{server}} Database Updater',
              server: serverName,
            })
          : t('tools.scanning.dbTitlePlain', { defaultValue: 'Database Updater' })
      }
      helpTool="db-updater"
      info={
        // each scan kind's last success, and how its newest run went
        // (#2721). naive LOCAL times from `datetime.now()`: parsed as local,
        // which is already correct. Do NOT normalise them to UTC.
        <span className="db-scan-history" id="db-last-refresh">
          {scanHistoryRows(
            stats?.scan_history ?? {
              deep: {
                last_success: stats?.last_deep_scan ? { finished_at: stats.last_deep_scan } : null,
              },
              full: {
                last_success: stats?.last_full_refresh
                  ? { finished_at: stats.last_full_refresh }
                  : null,
              },
            },
            new Date(),
          ).map((row, i) => (
            <span key={row.kind} data-scan-kind={row.kind}>
              {i ? ' · ' : ''}
              {row.label}: <span title={row.exact ?? undefined}>{row.when}</span>
              {row.attempt ? ` (${row.attempt})` : ''}
            </span>
          ))}
        </span>
      }
      stats={[
        {
          label: t('tools.scanning.statArtists', { defaultValue: 'Artists:' }),
          valueId: 'db-stat-artists',
          value: (stats?.artists ?? 0).toLocaleString(),
        },
        {
          label: t('tools.scanning.statAlbums', { defaultValue: 'Albums:' }),
          valueId: 'db-stat-albums',
          value: (stats?.albums ?? 0).toLocaleString(),
        },
        {
          label: t('tools.scanning.statTracks', { defaultValue: 'Tracks:' }),
          valueId: 'db-stat-tracks',
          value: (stats?.tracks ?? 0).toLocaleString(),
        },
        {
          label: t('tools.scanning.statSize', { defaultValue: 'Size:' }),
          valueId: 'db-stat-size',
          value: formatDatabaseSize(stats?.database_size_mb ?? 0),
        },
      ]}
      controls={
        <>
          <select
            id="db-refresh-type"
            value={refreshType}
            disabled={running}
            onChange={(event) => setRefreshType(event.target.value as DbRefreshType)}
          >
            <option value="incremental">
              {t('tools.scanning.incrementalUpdate', { defaultValue: 'Incremental Update' })}
            </option>
            <option value="full">
              {t('tools.scanning.fullRefresh', { defaultValue: 'Full Refresh' })}
            </option>
            <option value="deep">
              {t('tools.scanning.deepScan', { defaultValue: 'Deep Scan' })}
            </option>
          </select>
          <button type="button" id="db-update-button" onClick={() => void onClick()}>
            {buttonLabel}
          </button>
        </>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={details}
          percent={barPercent}
          barColor={barColor}
          phaseId="db-phase-label"
          barId="db-progress-bar"
          detailsId="db-progress-label"
        />
      }
    />
  );
}

/** "10749.96 MB" is a number to decode. past a gigabyte it is said in GB, and
 *  a megabyte count needs no decimals. */
export function formatDatabaseSize(megabytes: number): string {
  if (megabytes >= 1024) {
    return i18nT('tools.scanning.sizeGb', {
      defaultValue: '{{size}} GB',
      size: (megabytes / 1024).toFixed(1),
    });
  }
  return i18nT('tools.scanning.sizeMb', {
    defaultValue: '{{size}} MB',
    size: Math.round(megabytes),
  });
}

// ── Import IDs from File Tags ────────────────────────────────────────────────

/** `handleReconcileIdsButtonClick` + `updateReconcileIdsProgressUI`. */
export function ReconcileIdsCard() {
  const { t } = useTranslation();
  // The vanilla has THREE button states, not two: 'Scan Library' ->
  // 'Starting...' (set on click) -> 'Scanning…' (set by the UI updater once the
  // status says running). Collapsing the middle one loses the feedback between
  // the click and the first status.
  const [starting, setStarting] = useState(false);
  // The completion toast fires only if we SAW the run in progress — otherwise
  // simply opening the page after a finished scan would announce it again.
  const wasRunningRef = useRef(false);
  const [justFinished, setJustFinished] = useState(false);

  const poll = usePolledStatus<ReconcileIdsState>({
    fetcher: fetchReconcileIdsStatus,
    isRunning,
    intervalMs: 1500,
    onState: (state) => {
      setStarting(false);
      if (isRunning(state)) {
        wasRunningRef.current = true;
        return;
      }
      if (state.status === 'done' && wasRunningRef.current && !justFinished) {
        setJustFinished(true);
        toast(
          state.conflicts
            ? t('tools.scanning.tagImportToastConflicts', {
                defaultValue:
                  'Tag import complete — {{ids}} IDs filled, {{conflicts}} conflicts skipped',
                ids: state.ids_filled,
                conflicts: state.conflicts,
              })
            : t('tools.scanning.tagImportToast', {
                defaultValue: 'Tag import complete — {{ids}} IDs filled',
                ids: state.ids_filled,
              }),
          'success',
        );
      }
    },
  });

  const state = poll.state;
  const running = Boolean(state && isRunning(state));

  const onClick = useCallback(async () => {
    // The vanilla guards on the button text; the equivalent here is the busy
    // flag, which covers the same "already running" case.
    if (running || starting) return;
    const ok = await window.showConfirmDialog?.({
      title: t('tools.scanning.reconcileTitle', { defaultValue: 'Import IDs from File Tags' }),
      message: t('tools.scanning.reconcileConfirmMessage', {
        defaultValue:
          'Scan every library file for embedded provider IDs and fill any that are missing in the database?\n\nEach file is read once. Existing matches are never overwritten. This can take a while on large libraries.',
      }),
      confirmText: t('tools.scanning.scanLibrary', { defaultValue: 'Scan Library' }),
    });
    if (!ok) return;
    setStarting(true);
    try {
      const result = await startReconcileIds();
      if (!result.ok) {
        setStarting(false);
        toast(
          t('tools.scanning.errorLine', {
            defaultValue: 'Error: {{message}}',
            message: result.error,
          }),
          'error',
        );
        return;
      }
      toast(
        t('tools.scanning.tagImportStarted', { defaultValue: 'Tag import started!' }),
        'success',
      );
      setJustFinished(false);
      await poll.refresh();
      poll.arm();
    } catch {
      setStarting(false);
      toast(
        t('tools.scanning.tagImportStartFailed', { defaultValue: 'Failed to start tag import.' }),
        'error',
      );
    }
  }, [poll, running, starting, t]);

  const processed = state?.processed ?? 0;
  const total = state?.total ?? 0;
  const percent = total > 0 ? (processed / total) * 100 : 0;

  let phase = t('tools.scanning.readyToScan', { defaultValue: 'Ready to scan' });
  let details = t('tools.scanning.reconcileDetailsInitial', {
    defaultValue: '0 / 0 files scanned (0.0%)',
  });
  let barPercent = 0;

  if (running) {
    phase = state?.current
      ? t('tools.scanning.scanningWithFile', {
          defaultValue: 'Scanning: {{current}}',
          current: state.current,
        })
      : t('tools.scanning.scanningEllipsis', { defaultValue: 'Scanning…' });
    details = t('tools.scanning.reconcileDetails', {
      defaultValue: '{{processed}} / {{total}} files scanned ({{percent}}%)',
      processed,
      total,
      percent: percent.toFixed(1),
    });
    barPercent = percent;
  } else if (state?.status === 'done') {
    const filled = state.ids_filled ?? 0;
    const updated = state.entities_updated ?? 0;
    const ids = t('tools.scanning.doneIds', {
      count: filled,
      defaultValue_one: '{{count}} ID',
      defaultValue_other: '{{count}} IDs',
    });
    const rows = t('tools.scanning.doneRows', {
      count: updated,
      defaultValue_one: '{{count}} row',
      defaultValue_other: '{{count}} rows',
    });
    phase = t('tools.scanning.doneSummary', {
      defaultValue: 'Done — filled {{ids}} across {{rows}}',
      ids,
      rows,
    });
    details = t('tools.scanning.reconcileDetailsDone', {
      defaultValue: '{{processed}} / {{total}} files scanned (100%)',
      processed,
      total,
    });
    barPercent = 100;
  }

  return (
    <ToolCard
      id="reconcile-ids-card"
      icon="tags"
      title={t('tools.scanning.reconcileTitle', { defaultValue: 'Import IDs from File Tags' })}
      helpTool="reconcile-ids"
      info={t('tools.scanning.reconcileInfo', {
        defaultValue:
          'Read provider IDs (Spotify, MusicBrainz, iTunes, Deezer…) already embedded in your files and fill them into the database — lets enrichment workers skip redundant API lookups. Only fills blanks; never overwrites an existing match.',
      })}
      stats={[
        {
          label: t('tools.scanning.statIdsFilled', { defaultValue: 'IDs Filled:' }),
          valueId: 'reconcile-stat-filled',
          value: state?.ids_filled ?? 0,
        },
        {
          label: t('tools.scanning.statRowsUpdated', { defaultValue: 'Rows Updated:' }),
          valueId: 'reconcile-stat-updated',
          value: state?.entities_updated ?? 0,
        },
        {
          label: t('tools.scanning.statConflicts', { defaultValue: 'Conflicts:' }),
          valueId: 'reconcile-stat-conflicts',
          value: state?.conflicts ?? 0,
        },
        {
          label: t('tools.scanning.statUnreadable', { defaultValue: 'Unreadable:' }),
          valueId: 'reconcile-stat-unreadable',
          value: state?.unreadable ?? 0,
        },
      ]}
      controls={
        <button
          type="button"
          id="reconcile-ids-button"
          disabled={running || starting}
          onClick={() => void onClick()}
        >
          {running
            ? t('tools.scanning.scanningEllipsis', { defaultValue: 'Scanning…' })
            : starting
              ? t('tools.scanning.starting', { defaultValue: 'Starting...' })
              : t('tools.scanning.scanLibrary', { defaultValue: 'Scan Library' })}
        </button>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={details}
          percent={barPercent}
          barColor={running ? undefined : ACCENT_BAR}
          phaseId="reconcile-phase-label"
          barId="reconcile-progress-bar"
          detailsId="reconcile-progress-label"
        />
      }
    />
  );
}

// ── Duplicate Cleaner ────────────────────────────────────────────────────────

/** `handleDuplicateCleanButtonClick` + `updateDuplicateCleanProgressUI`. */
export function DuplicateCleanerCard() {
  const { t } = useTranslation();
  const [starting, setStarting] = useState(false);
  const announcedRef = useRef(false);

  const poll = usePolledStatus<DuplicateCleanState>({
    fetcher: fetchDuplicateCleanStatus,
    isRunning,
    intervalMs: 1000,
    onState: (state) => {
      setStarting(false);
      if (isRunning(state)) {
        announcedRef.current = false;
        return;
      }
      if (state.status === 'finished' && !announcedRef.current) {
        announcedRef.current = true;
        // The toast uses ONE decimal for MB; the stat row uses two.
        const freed = formatFreedSpace(state.space_freed_mb || 0, 1);
        toast(
          t('tools.scanning.duplicateToast', {
            defaultValue: 'Cleaning complete! {{deleted}} files removed, {{freed}} freed',
            deleted: state.deleted,
            freed,
          }),
          'success',
        );
      }
    },
  });

  const state = poll.state;
  const running = Boolean(state && isRunning(state));

  const onClick = useCallback(async () => {
    if (running) {
      try {
        const ok = await stopDuplicateClean();
        toast(
          ok
            ? t('tools.scanning.stopRequestSent', { defaultValue: 'Stop request sent.' })
            : t('tools.scanning.stopRequestFailed', {
                defaultValue: 'Failed to send stop request.',
              }),
          ok ? 'info' : 'error',
        );
      } catch {
        toast(
          t('tools.scanning.stopRequestError', { defaultValue: 'Error sending stop request.' }),
          'error',
        );
      }
      return;
    }
    setStarting(true);
    try {
      const result = await startDuplicateClean();
      if (!result.ok) {
        setStarting(false);
        toast(
          t('tools.scanning.errorLine', {
            defaultValue: 'Error: {{message}}',
            message: result.error,
          }),
          'error',
        );
        return;
      }
      toast(
        t('tools.scanning.duplicateStarted', { defaultValue: 'Duplicate cleaner started!' }),
        'success',
      );
      await poll.refresh();
      poll.arm();
    } catch {
      setStarting(false);
      toast(
        t('tools.scanning.duplicateStartFailed', {
          defaultValue: 'Failed to start duplicate cleaner.',
        }),
        'error',
      );
    }
  }, [poll, running, t]);

  const percent = state?.progress ?? 0;

  let phase = t('tools.scanning.readyToScan', { defaultValue: 'Ready to scan' });
  let details = t('tools.scanning.duplicateDetailsInitial', {
    defaultValue: '0 files scanned (0.0%)',
  });
  let barPercent = 0;
  let barColor: string | undefined;

  if (running) {
    phase = state?.phase || t('tools.scanning.scanningThreeDots', { defaultValue: 'Scanning...' });
    details = t('tools.scanning.duplicateDetails', {
      defaultValue: '{{scanned}} / {{total}} files scanned ({{percent}}%)',
      scanned: state?.files_scanned ?? 0,
      total: state?.total_files ?? 0,
      percent: percent.toFixed(1),
    });
    barPercent = percent;
  } else if (state?.status === 'error') {
    phase = t('tools.scanning.errorLine', {
      defaultValue: 'Error: {{message}}',
      message: state.error_message,
    });
    barColor = ERROR_BAR;
  } else if (state) {
    phase = state.phase || t('tools.scanning.readyToScan', { defaultValue: 'Ready to scan' });
    barColor = ACCENT_BAR;
  }

  return (
    <ToolCard
      id="duplicate-cleaner-card"
      icon="copies"
      title={t('tools.scanning.duplicateTitle', { defaultValue: 'Duplicate Cleaner' })}
      helpTool="duplicate-cleaner"
      info={t('tools.scanning.duplicateInfo', {
        defaultValue: 'Detect and remove duplicate tracks in your music library folder',
      })}
      stats={[
        {
          label: t('tools.scanning.statFilesScanned', { defaultValue: 'Files Scanned:' }),
          valueId: 'duplicate-stat-scanned',
          value: state?.files_scanned ?? 0,
        },
        {
          label: t('tools.scanning.statDuplicatesFound', { defaultValue: 'Duplicates Found:' }),
          valueId: 'duplicate-stat-found',
          value: state?.duplicates_found ?? 0,
        },
        {
          label: t('tools.scanning.statDeleted', { defaultValue: 'Deleted:' }),
          valueId: 'duplicate-stat-deleted',
          value: state?.deleted ?? 0,
        },
        {
          label: t('tools.scanning.statSpaceFreed', { defaultValue: 'Space Freed:' }),
          valueId: 'duplicate-stat-space',
          value: formatFreedSpace(state?.space_freed_mb ?? 0, 2),
        },
      ]}
      controls={
        <button
          type="button"
          id="duplicate-clean-button"
          disabled={starting}
          onClick={() => void onClick()}
        >
          {running
            ? t('tools.scanning.stopCleaning', { defaultValue: 'Stop Cleaning' })
            : starting
              ? t('tools.scanning.starting', { defaultValue: 'Starting...' })
              : t('tools.scanning.cleanDuplicates', { defaultValue: 'Clean Duplicates' })}
        </button>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={details}
          percent={barPercent}
          barColor={barColor}
          phaseId="duplicate-phase-label"
          barId="duplicate-progress-bar"
          detailsId="duplicate-progress-label"
        />
      }
    />
  );
}
