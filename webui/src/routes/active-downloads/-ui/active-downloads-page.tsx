import { useNavigate } from '@tanstack/react-router';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

import { SoulseekLoginBanner } from '@/features/downloads/soulseek-login';
import { useTranslation } from '@/i18n';

import type { AdlBatch, AdlDeletedEntry, AdlDownload, AdlQuarantineEntry } from '../-adl.types';
import type { ReviewActionHandlers } from './adl-review';

import {
  QUARANTINE_PAGE_SIZE,
  cancelBatch,
  cancelTask,
  cancelWaiting,
  clearCompleted,
  downloadBatchNext,
  downloadTaskNext,
  fetchMusicHistoryCount,
  removeDownload,
  setDeletedRetention,
} from '../-adl.api';
import { batchSummary, isTerminalPhase } from '../-adl.batch';
import { quarantineKinds, verificationHistoryId, unverifiedKey } from '../-adl.helpers';
import { useAdlDownloads } from '../-adl.use-downloads';
import { groupQuarantine, useAdlVerification } from '../-adl.use-verification';
import {
  approveAllQuarantine,
  approveAllUnverified,
  cleanOrphans,
  clearAllQuarantine,
  deleteAllUnverified,
  deleteQuarantineKind,
  emptyDeletedBin,
  purgeDeletedEntry,
  restoreAllDeleted,
  restoreDeletedEntry,
  quarantineApproveEntry,
  quarantineAudit,
  quarantineCompare,
  quarantineDeleteEntry,
  quarantineDeleteGroup,
  quarantinePlayEntry,
  quarantineRecoverEntry,
  reviewableHistoryIds,
  unverifiedApprove,
  unverifiedAudit,
  unverifiedCompare,
  unverifiedDelete,
  unverifiedWrongSong,
  unverifiedPlay,
} from '../-adl.verif-actions';
import { musicChipCounts, musicLive, musicQuiet } from '../-dl.header-data';
import { AdlClientsTab } from './adl-clients';
import { AdlGroupedList } from './adl-groups';
import { AdlHeader } from './adl-header';
import { BatchFilterBanner } from './adl-list';
import {
  AdlDeletedList,
  AdlQuarantineList,
  AdlReviewBanner,
  AdlReviewExplainer,
  AdlReviewSelectionBar,
  AdlUnverifiedRow,
} from './adl-review';
import { useReportActive } from './dl-header';
import { useOpenFromAddress } from './use-open-from-address';

const toast = (message: string, type: string) => window.showToast?.(message, type);

/** How many unverified rows render at once — rendering is windowed, bulk logic is not. */
export const UNVERIFIED_RENDER_STEP = 100;

export function ActiveDownloadsPage() {
  const navigate = useNavigate();
  const { t } = useTranslation();
  const verification = useAdlVerification();
  const [cancelAllPending, setCancelAllPending] = useState(false);
  /**
   * Checked unverified rows, by history id. Kept as raw checks and
   * intersected with what is on screen — a row that ages out of the list
   * silently drops out of the selection instead of ghost-acting.
   */
  const [checkedUnverified, setCheckedUnverified] = useState<ReadonlySet<string>>(new Set());
  const [unverifiedRenderLimit, setUnverifiedRenderLimit] = useState(UNVERIFIED_RENDER_STEP);
  const approveAllBusyRef = useRef(false);
  const deleteKindBusyRef = useRef(false);

  // The downloads poll drives the quarantine refresh on its 7th tick, so the
  // review queue picks up entries created mid-batch without a click.
  const downloads = useAdlDownloads({
    onQuarantineRefresh: () => {
      // Only force-refresh a single-page list: when the user has loaded more
      // than one page, the tick skips the list refresh so it does not snap
      // back to page 1 (the summary poll still refreshes counts every 15s;
      // a tab click still force-refreshes via setSubView).
      if (verification.state.quarantineOffset <= QUARANTINE_PAGE_SIZE) {
        void verification.loadQuarantine(true);
      }
    },
  });

  const { state, visible, counts, hasRunningWork } = downloads;
  // the Music | Video switch shows this side's live count
  useReportActive('music', counts.active);
  const [historyCount, setHistoryCount] = useState<number | null>(null);
  useEffect(() => {
    let alive = true;
    void fetchMusicHistoryCount().then((n) => alive && setHistoryCount(n));
    return () => {
      alive = false;
    };
  }, []);
  const reviewing = state.filter === 'unverified';
  // #2128: the Library's recycle bin button: Review, then Deleted. the
  // dashboard's row opens Review on the list that has something in it
  const openReview = (view: 'unverified' | 'quarantine' | 'deleted') => {
    downloads.setFilter('unverified');
    verification.setSubView(view);
  };
  useOpenFromAddress({
    recycle: () => openReview('deleted'),
    review: () => openReview('unverified'),
    quarantine: () => openReview('quarantine'),
  });

  const refresh = useCallback(() => void downloads.refresh(), [downloads]);
  const refreshQuarantine = useCallback(
    () => void verification.loadQuarantine(true),
    [verification],
  );
  const refreshDeleted = useCallback(() => void verification.loadDeleted(true), [verification]);
  const onKeepDays = useCallback(
    async (days: number) => {
      try {
        const data = await setDeletedRetention(days);
        if (data.success) {
          toast(
            days
              ? t('downloads.page.autoDeleteAfter', {
                  defaultValue: 'Auto-delete after {{days}} days',
                  days,
                })
              : t('downloads.page.keepDeletedForever', {
                  defaultValue: 'Keeping deleted files forever',
                }),
            'success',
          );
        } else {
          toast(
            data.error ||
              t('downloads.page.saveRetentionFailed', { defaultValue: 'Could not save retention' }),
            'error',
          );
        }
      } catch {
        toast(
          t('downloads.page.saveRetentionFailed', { defaultValue: 'Could not save retention' }),
          'error',
        );
      }
      refreshDeleted();
    },
    [refreshDeleted, t],
  );
  const deletedHandlers = useCallback(
    (entry: AdlDeletedEntry) => ({
      onRestore: () => void restoreDeletedEntry(entry, refreshDeleted),
      onPurge: () => void purgeDeletedEntry(entry, refreshDeleted),
    }),
    [refreshDeleted],
  );

  const onCancelRow = useCallback(
    async (dl: AdlDownload) => {
      if (dl.waiting) {
        // a track waiting for a cooled source has no batch (#2414)
        try {
          const data = await cancelWaiting(dl.waiting.id);
          if (data.success) {
            toast(
              t('downloads.page.noLongerWaiting', {
                defaultValue: '"{{title}}" is no longer waiting',
                title: dl.title || t('downloads.page.trackFallback', { defaultValue: 'Track' }),
              }),
              'info',
            );
            refresh();
          } else
            toast(
              data.error || t('downloads.page.cancelFailed', { defaultValue: 'Cancel failed' }),
              'error',
            );
        } catch {
          toast(
            t('downloads.page.cancelRequestFailed', { defaultValue: 'Cancel request failed' }),
            'error',
          );
        }
        return;
      }
      if (!dl.playlist_id || dl.track_index === undefined || dl.track_index === null) {
        toast(
          t('downloads.page.cannotCancelMissingCoords', {
            defaultValue: 'Cannot cancel — missing task coordinates',
          }),
          'error',
        );
        return;
      }
      try {
        const data = await cancelTask(dl.playlist_id, dl.track_index);
        if (data.success) {
          toast(
            t('downloads.page.cancelledTrack', {
              defaultValue: 'Cancelled "{{title}}"',
              title:
                data.task_info?.track_name ||
                t('downloads.page.trackFallback', { defaultValue: 'Track' }),
            }),
            'info',
          );
          refresh();
        } else
          toast(
            data.error || t('downloads.page.cancelFailed', { defaultValue: 'Cancel failed' }),
            'error',
          );
      } catch {
        toast(
          t('downloads.page.cancelRequestFailed', { defaultValue: 'Cancel request failed' }),
          'error',
        );
      }
    },
    [refresh, t],
  );

  const onDownloadNext = useCallback(
    async (dl: AdlDownload) => {
      try {
        const data = await downloadTaskNext(dl.task_id);
        if (data.success) {
          toast(
            t('downloads.page.willDownloadNext', {
              defaultValue: '"{{title}}" will download next',
              title: dl.title || t('downloads.page.trackFallback', { defaultValue: 'Track' }),
            }),
            'success',
          );
          refresh();
        } else
          toast(
            data.error ||
              t('downloads.page.couldNotMoveTrack', { defaultValue: 'Could not move track' }),
            'error',
          );
      } catch {
        toast(
          t('downloads.page.couldNotMoveTrack', { defaultValue: 'Could not move track' }),
          'error',
        );
      }
    },
    [refresh, t],
  );

  const onDownloadBatchNext = useCallback(
    async (batch: AdlBatch) => {
      try {
        const data = await downloadBatchNext(batch.batch_id);
        if (data.success) {
          toast(
            t('downloads.page.batchWillDownloadNext', {
              defaultValue: '"{{batch}}" will download next',
              batch:
                batch.batch_name || t('downloads.page.batchFallback', { defaultValue: 'Batch' }),
            }),
            'success',
          );
          refresh();
        } else
          toast(
            data.error ||
              t('downloads.page.couldNotPrioritizeBatch', {
                defaultValue: 'Could not prioritize batch',
              }),
            'error',
          );
      } catch {
        toast(
          t('downloads.page.couldNotPrioritizeBatch', {
            defaultValue: 'Could not prioritize batch',
          }),
          'error',
        );
      }
    },
    [refresh, t],
  );
  /**
   * Clear finished takes completed rows and their history tail; failed rows
   * and the review queue stay. Clear failed takes failed rows, which live only
   * in memory, so it is instant. Clear everything is upstream's clear-all:
   * the review queue goes too, so it is the one that asks first.
   */
  const runClear = useCallback(
    async (scope: 'finished' | 'failed' | undefined) => {
      try {
        const data = await clearCompleted(scope);
        if (data.success) {
          toast(
            t('downloads.page.clearedDownloads', {
              count: data.total_cleared ?? data.cleared ?? 0,
              defaultValue_one: 'Cleared {{count}} downloads',
              defaultValue_other: 'Cleared {{count}} downloads',
            }),
            'success',
          );
          refresh();
        } else
          toast(
            data.error ||
              t('downloads.page.clearDownloadsFailed', {
                defaultValue: 'Failed to clear downloads',
              }),
            'error',
          );
      } catch {
        toast(
          t('downloads.page.clearDownloadsFailed', { defaultValue: 'Failed to clear downloads' }),
          'error',
        );
      }
    },
    [refresh, t],
  );

  const onClearFinished = useCallback(async () => {
    const confirmed = await window.showConfirmDialog?.({
      title: t('downloads.page.clearFinishedTitle', { defaultValue: 'Clear Finished' }),
      message: t('downloads.page.clearFinishedMessage', {
        defaultValue:
          'Remove completed downloads from the list and history? Failed downloads and anything waiting in Review stay. Your files stay in the library — only the download-history rows are removed.',
      }),
      confirmText: t('downloads.page.clear', { defaultValue: 'Clear' }),
    });
    if (!confirmed) return;
    await runClear('finished');
  }, [runClear, t]);

  const onClearFailed = useCallback(() => runClear('failed'), [runClear]);

  const onClearEverything = useCallback(async () => {
    // This also wipes the persisted history tail and the review queue, so it
    // is confirmed rather than instant.
    const confirmed = await window.showConfirmDialog?.({
      title: t('downloads.page.clearEverythingTitle', { defaultValue: 'Clear Everything' }),
      message: t('downloads.page.clearEverythingMessage', {
        defaultValue:
          'Remove ALL completed and failed downloads from the list and history? This also clears unverified items from the verification queue. Your files stay in the library — only the download-history rows are removed.',
      }),
      confirmText: t('downloads.page.clear', { defaultValue: 'Clear' }),
      destructive: true,
    });
    if (!confirmed) return;
    await runClear(undefined);
  }, [runClear, t]);

  /** One failed row off the list. Nothing is retried. */
  const onRemoveRow = useCallback(
    async (dl: AdlDownload) => {
      try {
        const data = await removeDownload(dl.task_id);
        if (data.success) {
          toast(
            t('downloads.page.removedFromList', { defaultValue: 'Removed from the list' }),
            'success',
          );
          refresh();
        } else
          toast(
            data.error ||
              t('downloads.page.couldNotRemove', {
                defaultValue: 'Could not remove that download',
              }),
            'error',
          );
      } catch (err) {
        toast(
          err instanceof Error && err.message
            ? err.message
            : t('downloads.page.couldNotRemove', {
                defaultValue: 'Could not remove that download',
              }),
          'error',
        );
      }
    },
    [refresh, t],
  );

  const onCancelBatch = useCallback(
    async (batch: AdlBatch) => {
      const confirmed = await window.showConfirmDialog?.({
        title: t('downloads.page.cancelBatch', { defaultValue: 'Cancel Batch' }),
        message: t('downloads.page.cancelBatchMessage', {
          defaultValue:
            'Cancel "{{batch}}"? All active and queued downloads in this batch will be stopped.',
          batch:
            batch.batch_name ||
            t('downloads.page.cancelBatchFallback', { defaultValue: 'this batch' }),
        }),
        confirmText: t('downloads.page.cancelBatch', { defaultValue: 'Cancel Batch' }),
        destructive: true,
      });
      if (!confirmed) return;
      try {
        const data = await cancelBatch(batch.batch_id);
        if (data.success) {
          toast(
            t('downloads.page.cancelledDownloads', {
              count: data.cancelled_tasks ?? 0,
              defaultValue_one: 'Cancelled {{count}} downloads',
              defaultValue_other: 'Cancelled {{count}} downloads',
            }),
            'info',
          );
          refresh();
        } else
          toast(
            data.error ||
              t('downloads.page.cancelBatchFailed', { defaultValue: 'Failed to cancel batch' }),
            'error',
          );
      } catch {
        toast(
          t('downloads.page.cancelBatchFailed', { defaultValue: 'Failed to cancel batch' }),
          'error',
        );
      }
    },
    [refresh, t],
  );

  /**
   * Cancel every batch with work in it.
   *
   * Sequential on purpose: cancel_batch takes a server-side lock, so parallel
   * calls would serialise anyway while making the failure reporting muddier.
   */
  const onCancelAll = useCallback(async () => {
    const running = state.batches.filter((b) => (b.active || 0) > 0 || (b.queued || 0) > 0);
    if (!running.length) {
      toast(
        t('downloads.page.noActiveBatches', { defaultValue: 'No active batches to cancel' }),
        'info',
      );
      return;
    }
    const totalTasks = running.reduce((sum, b) => sum + (b.active || 0) + (b.queued || 0), 0);
    const tasks = t('downloads.page.cancelAllTasks', {
      count: totalTasks,
      defaultValue_one: '{{count}} task',
      defaultValue_other: '{{count}} tasks',
    });
    const batches = t('downloads.page.cancelAllBatches', {
      count: running.length,
      defaultValue_one: '{{count}} batch',
      defaultValue_other: '{{count}} batches',
    });
    const confirmed = await window.showConfirmDialog?.({
      title: t('downloads.page.cancelAllDownloadsTitle', {
        defaultValue: 'Cancel All Downloads',
      }),
      message: t('downloads.page.cancelAllMessage', {
        defaultValue:
          'Cancel {{tasks}} across {{batches}}? Active and queued downloads will be stopped and added to the wishlist.',
        tasks,
        batches,
      }),
      confirmText: t('downloads.page.cancelAll', { defaultValue: 'Cancel All' }),
      destructive: true,
    });
    if (!confirmed) return;

    setCancelAllPending(true);
    let cancelled = 0;
    let failed = 0;
    for (const batch of running) {
      try {
        const data = await cancelBatch(batch.batch_id);
        if (data.success) cancelled += data.cancelled_tasks ?? 0;
        else failed += 1;
      } catch {
        failed += 1;
      }
    }
    setCancelAllPending(false);

    if (cancelled > 0 && failed === 0)
      toast(
        t('downloads.page.cancelledDownloads', {
          count: cancelled,
          defaultValue_one: 'Cancelled {{count}} downloads',
          defaultValue_other: 'Cancelled {{count}} downloads',
        }),
        'success',
      );
    else if (cancelled > 0)
      toast(
        t('downloads.page.cancelledWithFailures', {
          defaultValue: 'Cancelled {{cancelled}} downloads ({{failed}} batches failed)',
          cancelled,
          failed,
        }),
        'info',
      );
    else
      toast(
        t('downloads.page.cancelFailedAny', { defaultValue: 'Failed to cancel any downloads' }),
        'error',
      );
    refresh();
  }, [state.batches, refresh, t]);

  /** Handlers for one unverified row, or null when it has no id to act on. */
  const unverifiedHandlers = useCallback(
    (dl: AdlDownload): ReviewActionHandlers | null => {
      const historyId = verificationHistoryId(dl);
      if (!historyId) return null;
      return {
        onPlay: () => void unverifiedPlay(dl, historyId),
        onCompare: (setBusy) => void unverifiedCompare(historyId, setBusy),
        onAudit: () => void unverifiedAudit(historyId),
        onApprove: () => void unverifiedApprove(historyId, refresh),
        onDelete: () => void unverifiedDelete(historyId, refresh, dl.file_path),
        // only when we know what was asked for: that's what it searches for
        ...(dl.expected_title
          ? {
              onWrongSong: () =>
                void unverifiedWrongSong(
                  historyId,
                  dl.expected_artist
                    ? t('downloads.page.wrongSongWithArtist', {
                        defaultValue: '"{{title}}" by {{artist}}',
                        title: dl.expected_title,
                        artist: dl.expected_artist,
                      })
                    : t('downloads.page.wrongSongTitleOnly', {
                        defaultValue: '"{{title}}"',
                        title: dl.expected_title,
                      }),
                  refresh,
                ),
            }
          : {}),
      };
    },
    [refresh, t],
  );

  const quarantineHandlers = useCallback(
    (entry: AdlQuarantineEntry): ReviewActionHandlers => ({
      onPlay: () => void quarantinePlayEntry(entry),
      onCompare: (setBusy) => void quarantineCompare(entry, setBusy),
      onAudit: () => void quarantineAudit(entry),
      // Legacy sidecars have no context to re-import from; recovery is it.
      onApprove: () =>
        void (entry.has_full_context
          ? quarantineApproveEntry(entry, refreshQuarantine)
          : quarantineRecoverEntry(entry, refreshQuarantine)),
      onDelete: () => void quarantineDeleteEntry(entry, refreshQuarantine),
    }),
    [refreshQuarantine],
  );

  const filteredBatch = state.filterBatchId
    ? state.batches.find((b) => b.batch_id === state.filterBatchId)
    : null;

  // Hero sub-line: combined live speed off the 2s narration payloads, and the
  // combined ETA off the same per-batch rate samples the old panel strip used.
  const liveSpeed = state.downloads.reduce(
    (sum, d) => sum + (d.status === 'downloading' ? (d.live_detail?.speed ?? 0) : 0),
    0,
  );
  const activeBatches = state.batches.filter((b) => !isTerminalPhase(b.phase));
  const summary = batchSummary(activeBatches, downloads.rateSamplesFor, Date.now());

  const showClients = state.filter === 'clients';
  const visibleUnverifiedIds = useMemo(
    () =>
      reviewing
        ? visible.map((dl) => verificationHistoryId(dl)).filter((id): id is string => Boolean(id))
        : [],
    [reviewing, visible],
  );
  const selectedIds = visibleUnverifiedIds.filter((id) => checkedUnverified.has(id));
  const toggleChecked = useCallback((id: string) => {
    setCheckedUnverified((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }, []);
  const clearChecked = useCallback(() => setCheckedUnverified(new Set()), []);
  const showQuarantine = reviewing && verification.state.subView === 'quarantine';
  const showDeleted = reviewing && verification.state.subView === 'deleted';
  const quarantineGroups = showQuarantine ? groupQuarantine(verification.state.quarantine) : [];
  const quarantineHasMore =
    verification.state.quarantineTotal != null &&
    verification.state.quarantineOffset < verification.state.quarantineTotal;

  // Re-entering Review (or switching back to the unverified sub-view)
  // restarts the render window at one step.
  useEffect(() => {
    if (reviewing && verification.state.subView === 'unverified') {
      setUnverifiedRenderLimit(UNVERIFIED_RENDER_STEP);
    }
  }, [reviewing, verification.state.subView, state.filterBatchId]);
  const deletedEntries = verification.state.deleted?.entries ?? [];

  return (
    <div className="pgf-page adl-layout">
      <div className="adl-main">
        <div className="adl-container">
          <AdlHeader
            filter={state.filter}
            counts={counts}
            hasRunningWork={hasRunningWork}
            acoustidEnabled={verification.acoustidEnabled}
            reviewCount={
              // only what the review views can actually show: with no
              // unverified queue possible, hundreds of unverified rows
              // inflated a pill that opened an empty quarantine list
              verification.acoustidEnabled
                ? (verification.state.summary?.total ?? null)
                : (verification.state.summary?.quarantine ?? null)
            }
            chipCounts={musicChipCounts(state.downloads)}
            live={musicLive(
              state.downloads,
              activeBatches,
              liveSpeed,
              // "~4m left" reads as "about 4m left" in a sentence
              (summary?.eta ?? '').replace(
                /^~/,
                `${t('downloads.page.etaAbout', { defaultValue: 'about' })} `,
              ),
            )}
            quiet={musicQuiet(state.downloads, Date.now())}
            historyCount={historyCount}
            onOpenHistory={() => window.openLibraryHistoryModal?.()}
            onFilter={downloads.setFilter}
            onCancelAll={() => void onCancelAll()}
            onClearFinished={() => void onClearFinished()}
            onClearFailed={() => void onClearFailed()}
            onClearEverything={() => void onClearEverything()}
            cancelAllPending={cancelAllPending}
          />

          <SoulseekLoginBanner />

          {state.filterBatchId ? (
            <BatchFilterBanner
              batchId={state.filterBatchId}
              batchName={
                filteredBatch?.batch_name ||
                t('downloads.page.unknownBatch', { defaultValue: 'Unknown batch' })
              }
              onClear={() => downloads.toggleBatchFilter(state.filterBatchId as string)}
            />
          ) : null}

          {reviewing ? (
            <AdlReviewBanner
              subView={verification.state.subView}
              acoustidEnabled={verification.acoustidEnabled}
              unverifiedCount={visible.length}
              quarantineCount={
                verification.state.summary?.quarantine ?? verification.state.quarantine.length
              }
              quarantineLoaded={
                verification.state.quarantineLoaded || verification.state.summary !== null
              }
              quarantineTrackCount={
                quarantineHasMore
                  ? null
                  : verification.state.quarantineLoaded
                    ? groupQuarantine(verification.state.quarantine).length
                    : null
              }
              quarantineKinds={quarantineKinds(verification.state.quarantine).map(
                // a partial list would understate: the confirm counts the whole one
                ({ kind, count }) => ({ kind, count: quarantineHasMore ? null : count }),
              )}
              onQuarantineDeleteKind={async (kind) => {
                if (deleteKindBusyRef.current) return;
                deleteKindBusyRef.current = true;
                try {
                  const { entries: all, complete } = await verification.loadAllQuarantine();
                  if (!complete) {
                    toast(
                      t('downloads.page.quarantineLoadFailedNothingDeleted', {
                        defaultValue:
                          "Couldn't load the full quarantine list, nothing was deleted. Try again in a moment.",
                      }),
                      'error',
                    );
                    return;
                  }
                  await deleteQuarantineKind(kind, all, refreshQuarantine);
                } finally {
                  deleteKindBusyRef.current = false;
                }
              }}
              onSubView={verification.setSubView}
              onApproveAll={() =>
                void approveAllUnverified(reviewableHistoryIds(state.downloads), refresh)
              }
              onCleanOrphans={() => void cleanOrphans(refresh)}
              onDeleteAll={() =>
                void deleteAllUnverified(reviewableHistoryIds(state.downloads), refresh)
              }
              onQuarantineApproveAll={async () => {
                if (approveAllBusyRef.current) return;
                approveAllBusyRef.current = true;
                try {
                  const { entries: all, complete } = await verification.loadAllQuarantine();
                  if (!complete) {
                    toast(
                      t('downloads.page.quarantineLoadFailedApproveCancelled', {
                        defaultValue:
                          "Couldn't load the full quarantine list — Approve All cancelled. Try again in a moment.",
                      }),
                      'error',
                    );
                    return;
                  }
                  await approveAllQuarantine(all, refreshQuarantine);
                } finally {
                  approveAllBusyRef.current = false;
                }
              }}
              onQuarantineClearAll={() =>
                void clearAllQuarantine(
                  verification.state.quarantine,
                  refreshQuarantine,
                  // The summary poll and the list total can disagree (one
                  // is staler than the other) — a destructive confirm must
                  // never understate how much it is about to delete.
                  Math.max(
                    verification.state.summary?.quarantine ?? 0,
                    verification.state.quarantineTotal ?? 0,
                  ) || undefined,
                )
              }
              deletedCount={verification.state.deletedLoaded ? deletedEntries.length : null}
              onRestoreAllDeleted={() => void restoreAllDeleted(deletedEntries, refreshDeleted)}
              onEmptyDeleted={() => void emptyDeletedBin(deletedEntries.length, refreshDeleted)}
            />
          ) : null}

          {reviewing ? <AdlReviewExplainer subView={verification.state.subView} /> : null}

          {showClients ? (
            <AdlClientsTab />
          ) : showDeleted ? (
            <div className="adl-list dlc-stack" id="adl-list">
              <AdlDeletedList
                entries={deletedEntries}
                totalSize={verification.state.deleted?.total_size ?? 0}
                loaded={verification.state.deletedLoaded}
                keepDays={verification.state.deleted?.keep_days ?? 0}
                handlersFor={deletedHandlers}
                onKeepDays={(days) => void onKeepDays(days)}
              />
            </div>
          ) : showQuarantine ? (
            <div className="adl-list dlc-stack" id="adl-list">
              {verification.state.quarantineError ? (
                <div className="adl-client-empty adl-client-empty-error">
                  {t('downloads.page.quarantineLoadError', {
                    defaultValue: "couldn't load the quarantine list — {{error}}",
                    error: verification.state.quarantineError,
                  })}
                </div>
              ) : null}
              {!verification.state.quarantineLoaded ? (
                <div className="dlc-loading">
                  {t('downloads.page.loadingQuarantine', { defaultValue: 'Loading quarantine…' })}
                </div>
              ) : quarantineGroups.length === 0 ? (
                <div className="dlc-empty-line" id="adl-empty">
                  {t('downloads.page.quarantineEmpty', {
                    defaultValue: 'Nothing in quarantine. Every download passed its checks.',
                  })}
                </div>
              ) : (
                <>
                  <AdlQuarantineList
                    groups={quarantineGroups}
                    partial={quarantineHasMore}
                    openDetails={verification.state.openQuarantine}
                    openGroups={verification.state.openGroups}
                    onToggleDetails={verification.toggleQuarantine}
                    onToggleGroup={verification.toggleGroup}
                    handlersFor={quarantineHandlers}
                    onDeleteGroup={(entry, count) =>
                      void quarantineDeleteGroup(
                        entry,
                        quarantineHasMore ? null : count,
                        refreshQuarantine,
                      )
                    }
                  />
                  {quarantineHasMore ? (
                    <div>
                      <button
                        type="button"
                        className="dlc-more-link"
                        onClick={() => void verification.loadMoreQuarantine()}
                      >
                        {t('downloads.page.showMoreOf', {
                          defaultValue: 'Show more ({{have}} of {{total}})',
                          have: verification.state.quarantine.length,
                          total: verification.state.quarantineTotal,
                        })}
                      </button>
                    </div>
                  ) : null}
                </>
              )}
            </div>
          ) : reviewing ? (
            <div className="adl-list dlc-stack" id="adl-list">
              {visible.length === 0 ? (
                <div className="dlc-empty-line" id="adl-empty">
                  {t('downloads.page.unverifiedEmpty', {
                    defaultValue: 'Nothing waiting. Every import was confirmed.',
                  })}
                </div>
              ) : (
                <>
                  <div className="dlc-list">
                    {visible.slice(0, unverifiedRenderLimit).map((dl) => {
                      const historyId = verificationHistoryId(dl);
                      return (
                        <AdlUnverifiedRow
                          key={unverifiedKey(dl)}
                          dl={dl}
                          open={verification.state.openUnverified.has(unverifiedKey(dl))}
                          onToggle={() => verification.toggleUnverified(unverifiedKey(dl))}
                          handlers={unverifiedHandlers(dl)}
                          selected={historyId ? checkedUnverified.has(historyId) : false}
                          onSelect={historyId ? () => toggleChecked(historyId) : undefined}
                        />
                      );
                    })}
                  </div>
                  {visible.length > unverifiedRenderLimit ? (
                    <div>
                      <button
                        type="button"
                        className="dlc-more-link"
                        onClick={() => setUnverifiedRenderLimit((n) => n + UNVERIFIED_RENDER_STEP)}
                      >
                        {t('downloads.page.showMoreRemaining', {
                          defaultValue: 'Show more ({{n}} remaining)',
                          n: visible.length - unverifiedRenderLimit,
                        })}
                      </button>
                    </div>
                  ) : null}
                  <AdlReviewSelectionBar
                    count={selectedIds.length}
                    onApprove={() =>
                      void approveAllUnverified(selectedIds, () => {
                        clearChecked();
                        refresh();
                      })
                    }
                    onDelete={() =>
                      void deleteAllUnverified(selectedIds, () => {
                        clearChecked();
                        refresh();
                      })
                    }
                    onClear={clearChecked}
                  />
                </>
              )}
            </div>
          ) : (
            // Passed through, not wrapped in `void`: the row awaits it to keep
            // its cancel button locked until the request settles.
            <AdlGroupedList
              rows={visible}
              allRows={state.downloads}
              batches={downloads.visibleBatches}
              history={state.batchHistory}
              filterBatchId={state.filterBatchId}
              statusFiltered={state.filter !== 'all'}
              batchOpacity={downloads.batchOpacity}
              samplesFor={downloads.rateSamplesFor}
              onFilterBatch={downloads.toggleBatchFilter}
              onCancelBatch={(batch) => void onCancelBatch(batch)}
              onOpenBatchModal={(batch) =>
                window.openDownloadBatchModal?.(
                  batch.batch_id,
                  batch.playlist_id || '',
                  batch.batch_name || 'Download',
                )
              }
              onOpenFullHistory={() => window.openLibraryHistoryModal?.()}
              onCancelRow={onCancelRow}
              onRemoveRow={onRemoveRow}
              onDownloadNext={onDownloadNext}
              onDownloadBatchNext={onDownloadBatchNext}
              // The empty-state links are in-app routes; the router owns those,
              // not the legacy shell navigator.
              onNavigate={(page) => void navigate({ to: `/${page}` })}
            />
          )}
        </div>
      </div>
    </div>
  );
}
