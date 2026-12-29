import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import clsx from 'clsx';
import { useEffect, useRef, useState } from 'react';

import { Button, Checkbox, Switch } from '@/components/form/form';
import { Notice } from '@/components/primitives';
import { useTranslation } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type {
  ImportInboxFilter,
  ImportInboxItem,
  ImportInboxPayload,
  ImportStagingFile,
} from '../-import.types';

import {
  approveAutoImportResult,
  autoImportSettingsQueryOptions,
  clearCompletedAutoImportResults,
  importInboxQueryOptions,
  invalidateAutoImportQueries,
  invalidateImportStagingQueries,
  rejectAutoImportResult,
  retryAutoImportResult,
  toggleAutoImport,
  triggerAutoImportScan,
} from '../-import.api';
import { formatImportBytes } from '../-import.helpers';
import {
  confidencePercent,
  confidenceTone,
  countInbox,
  describeFile,
  describeItemFiles,
  describeImportOutcome,
  describeItemMatch,
  everythingWasOwned,
  filterInboxItems,
  importOutcomeLines,
  INBOX_STATUS_META,
  inboxActions,
  type ImportOutcomeLine,
  itemSubtitle,
  methodLabel,
  secondsToNextScan,
  timeAgo,
  TRACK_OUTCOME_META,
} from '../-import.inbox';
import { FinishedCleanup } from './finished-cleanup';
import styles from './import-page.module.css';
import {
  confirmAction,
  DiscIcon,
  fallbackImage,
  FolderIcon,
  getErrorMessage,
  NoteIcon,
  RefreshIcon,
  useImportQueueActions,
} from './import-shared';
import { UploadZone } from './upload-zone';

/** live states poll fast; a quiet inbox with the worker off can wait */
function pollInterval(payload: ImportInboxPayload | undefined): number | false {
  if (!payload) return false;
  if (payload.scanning) return 1500;
  const busy = payload.items?.some((item) =>
    ['identifying', 'importing', 'queued'].includes(item.status),
  );
  if (busy || payload.worker?.current_status !== 'idle') return 3000;
  return payload.worker?.running ? 8000 : 20000;
}

export function Inbox({
  filter,
  onFilterChange,
}: {
  filter: ImportInboxFilter;
  onFilterChange: (next: ImportInboxFilter) => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { addQueueJob } = useImportQueueActions();
  const inbox = useQuery({
    ...importInboxQueryOptions(),
    refetchInterval: (query) => pollInterval(query.state.data),
  });
  const [selected, setSelected] = useState<Set<string>>(() => new Set());
  const [focused, setFocused] = useState<string | null>(null);
  const [cleanupOpen, setCleanupOpen] = useState(false);

  const payload = inbox.data;

  // #1671: a re-scan must not blank the page. While the server reads the
  // folder again, the scanning reply carries only the history rows; keep
  // showing the last complete list under a progress banner instead of
  // dropping every count to zero until the scan lands.
  const [snapshot, setSnapshot] = useState<ImportInboxPayload | null>(null);
  useEffect(() => {
    if (payload && !payload.scanning) setSnapshot(payload);
  }, [payload]);
  const scanning = Boolean(payload?.scanning);
  // A snapshot only ever stands in for its own folder: after a staging-path
  // change it would show the old folder's rows under the new path.
  const snapshotForPath =
    snapshot && payload && snapshot.staging_path === payload.staging_path ? snapshot : null;
  const display: ImportInboxPayload | undefined = (() => {
    if (!scanning || !payload || !snapshotForPath) return payload;
    // Merge, never snapshot-wins: fresh rows cover the snapshot rows they
    // describe (the worker may have finished an item since the snapshot),
    // snapshot rows fill in the staging rows the scan cannot see yet.
    // Identity is not just the row key: a folder's hash is content-derived,
    // so the same history row can return under a new key after a file
    // changes — history_id identifies it across the rehash. (Folder path is
    // NOT identity: a settled history row and a new staged row can share a
    // path while being different records.)
    const fresh = payload.items ?? [];
    const covered = (snap: ImportInboxItem) =>
      fresh.some(
        (item) =>
          item.key === snap.key || (snap.history_id != null && item.history_id === snap.history_id),
      );
    const items = [...fresh, ...(snapshotForPath.items ?? []).filter((item) => !covered(item))];
    const problems = [...(payload.problems ?? [])];
    for (const problem of snapshotForPath.problems ?? []) {
      if (!problems.some((p) => p.path === problem.path && p.error === problem.error)) {
        problems.push(problem);
      }
    }
    // #1874: the server now carries the last complete build's summary in
    // its scanning reply too. Neither it nor this tab's snapshot is
    // blindly fresher — a build the server skipped remembering (its
    // records predated an invalidation) still reached this tab — so the
    // two are ordered by the build sequence the server stamps into each
    // summary ("seq"); a summary without one (older server) loses to one
    // with one, and ties go to the server's.
    const serverSummary = payload.summary;
    const snapshotSummary = snapshotForPath.summary;
    let summary =
      serverSummary && snapshotSummary
        ? (serverSummary.seq ?? -1) >= (snapshotSummary.seq ?? -1)
          ? serverSummary
          : snapshotSummary
        : (serverSummary ?? snapshotSummary);
    // A clear the tab has not seen (a later build counted the folder
    // empty) supersedes a snapshot taken before it: the server now
    // sends the clear's build seq precisely so this tab does not keep
    // showing the cleared batch's numbers.
    if (
      summary &&
      summary === snapshotSummary &&
      payload.summary_cleared_seq != null &&
      (snapshotSummary?.seq ?? -1) < payload.summary_cleared_seq
    ) {
      summary = undefined;
    }
    return { ...payload, items, summary, problems };
  })();

  // #1671: the "import complete" notice the reporter asked for. It has to
  // prove the worker did the work: files can leave the folder without being
  // imported (deleted over the network, moved by hand, the staging path
  // changed in settings), so an empty folder alone proves nothing. Arm when
  // a batch is first seen staged, remembering the folder and how much the
  // worker had already imported; fire only when the same folder later reads
  // empty, nothing is live, the worker is idle, and its own imported count
  // has moved past the arm point.
  const toastArm = useRef<{ path: string | undefined; processed: number } | null>(null);
  useEffect(() => {
    if (!payload || payload.scanning) return;
    const processed = payload.worker?.stats?.auto_processed;
    if ((payload.summary?.files ?? 0) > 0) {
      if (!toastArm.current || toastArm.current.path !== payload.staging_path) {
        toastArm.current = { path: payload.staging_path, processed: processed ?? 0 };
      }
      return;
    }
    const arm = toastArm.current;
    if (!arm) return;
    if (arm.path !== payload.staging_path) {
      toastArm.current = null;
      return;
    }
    const live = (payload.items ?? []).some((item) =>
      ['identifying', 'importing', 'queued'].includes(item.status),
    );
    if (live || (payload.worker?.available && payload.worker.current_status !== 'idle')) return;
    if (processed != null && processed <= arm.processed) {
      // The folder emptied with nothing live and the worker idle, but the
      // worker imported no more than when the batch was first seen — the
      // files left some other way, or the worker restarted and its counter
      // reset. Either way this batch is over: disarm so the next batch arms
      // against a fresh baseline instead of a stale one.
      toastArm.current = null;
      return;
    }
    if (processed == null) return;
    toastArm.current = null;
    window.showToast?.(
      t('import.inbox.toast.complete', {
        defaultValue: 'Import complete — nothing left to import',
      }),
      'success',
    );
  }, [payload, t]);

  const items = display?.items ?? [];
  const workerRunning = Boolean(display?.worker?.running);
  const visible = filterInboxItems(items, filter, workerRunning);
  const counts = countInbox(items, workerRunning);

  // a selection that outlives its rows (the worker imported them) is dropped
  useEffect(() => {
    setSelected((current) => {
      const keep = new Set([...current].filter((key) => visible.some((item) => item.key === key)));
      return keep.size === current.size ? current : keep;
    });
  }, [visible]);

  const refreshAll = () => {
    void invalidateImportStagingQueries(queryClient);
    void invalidateAutoImportQueries(queryClient);
  };
  const onError = (error: unknown) => window.showToast?.(getErrorMessage(error), 'error');

  const approve = useMutation({
    mutationFn: async (ids: number[]) => {
      // one attempt per history row: a duplicated id would throw on its
      // second approve ("not pending review") and strand the rest of the loop
      const unique = [...new Set(ids)];
      for (const id of unique) await approveAutoImportResult(id);
      return unique.length;
    },
    onSuccess: (n) => {
      window.showToast?.(
        t('import.inbox.toast.approved', {
          count: n,
          defaultValue_one: 'Approved, importing',
          defaultValue_other: 'Approved {{count}}, importing',
        }),
        'success',
      );
      setSelected(new Set());
      refreshAll();
    },
    onError,
  });
  const dismiss = useMutation({
    mutationFn: async (ids: number[]) => {
      const unique = [...new Set(ids)];
      for (const id of unique) await rejectAutoImportResult(id);
      return unique.length;
    },
    onSuccess: (n) => {
      window.showToast?.(
        t('import.inbox.toast.dismissed', {
          count: n,
          defaultValue_one: 'Dismissed',
          defaultValue_other: 'Dismissed {{count}}',
        }),
        'success',
      );
      setSelected(new Set());
      refreshAll();
    },
    onError,
  });
  const clearHistory = useMutation({
    mutationFn: async () => {
      const ok = await confirmAction({
        title: t('import.inbox.clearHistory', { defaultValue: 'Clear history' }),
        message: t('import.inbox.confirm.clearHistoryMessage', {
          defaultValue:
            'Forget every imported, failed and dismissed record? Items still in the import folder are kept.',
        }),
        confirmText: t('import.inbox.confirm.clear', { defaultValue: 'Clear' }),
      });
      return ok ? await clearCompletedAutoImportResults() : null;
    },
    onSuccess: (n) => {
      if (n === null) return;
      window.showToast?.(
        t('import.inbox.toast.cleared', {
          count: n,
          defaultValue_one: 'Cleared {{count}} record',
          defaultValue_other: 'Cleared {{count}} records',
        }),
        'success',
      );
      refreshAll();
    },
    onError,
  });
  const retry = useMutation({
    mutationFn: retryAutoImportResult,
    onSuccess: () => {
      window.showToast?.(
        t('import.inbox.toast.retryQueued', {
          defaultValue: 'Will be looked at again on the next scan',
        }),
        'success',
      );
      refreshAll();
    },
    onError,
  });

  const selectedItems = visible.filter((item) => selected.has(item.key));
  // loose files with no worker verdict can go in straight from their own tags,
  // which is what the old singles tab did with one button
  const selectedSingles = selectedItems.filter(
    (item) => item.kind === 'single' && item.status === 'waiting' && item.files.length === 1,
  );
  const importSinglesFromTags = () => {
    if (selectedSingles.length === 0) return;
    const files: ImportStagingFile[] = selectedSingles.map((item) => {
      const f = item.files[0];
      return {
        filename: f.filename,
        rel_path: f.rel_path,
        full_path: f.full_path,
        title: f.title,
        artist: f.artist,
        album: f.album,
        track_number: f.track_number,
        disc_number: f.disc_number,
        extension: f.extension,
        size: f.size,
        duration_ms: f.duration_ms,
        bitrate: f.bitrate,
        // "from tags" is a promise: no catalogue lookup on the server (#1772)
        from_own_tags: true,
      };
    });
    addQueueJob({
      type: 'singles',
      label: t('import.inbox.singlesFromTags', {
        count: files.length,
        defaultValue_one: '{{count}} single from tags',
        defaultValue_other: '{{count}} singles from tags',
      }),
      sublabel:
        files
          .map((f) => f.title || f.filename)
          .slice(0, 3)
          .join(', ') + (files.length > 3 ? '…' : ''),
      imageUrl: null,
      items: files,
    });
    setSelected(new Set());
  };

  // j/k move, enter opens the matcher, a approves, d dismisses, x ticks.
  // only while nothing else has the keyboard.
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && ['INPUT', 'TEXTAREA', 'SELECT'].includes(target.tagName)) return;
      if (target?.isContentEditable || event.metaKey || event.ctrlKey || event.altKey) return;
      // a window over the list has its own keys: a and d would answer behind it
      if (target?.closest?.('[role="dialog"]')) return;
      if (visible.length === 0) return;
      const index = focused ? visible.findIndex((item) => item.key === focused) : -1;
      const current = index >= 0 ? visible[index] : null;
      switch (event.key) {
        case 'j':
        case 'ArrowDown':
          event.preventDefault();
          setFocused(visible[Math.min(visible.length - 1, index + 1)].key);
          break;
        case 'k':
        case 'ArrowUp':
          event.preventDefault();
          setFocused(visible[Math.max(0, index - 1)].key);
          break;
        case 'Enter':
          if (current && inboxActions(current).includes('identify')) {
            event.preventDefault();
            void navigate({ to: '/import/match/$key', params: { key: current.key } });
          }
          break;
        case 'a':
          if (current && inboxActions(current).includes('approve') && current.history_id != null) {
            approve.mutate([current.history_id]);
          }
          break;
        case 'd':
          if (current && inboxActions(current).includes('dismiss') && current.history_id != null) {
            void (async () => {
              const ok = await confirmAction({
                title: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
                message: t('import.inbox.confirm.dismissOne', {
                  name: current.name,
                  defaultValue: 'Dismiss "{{name}}"? Its files stay in the import folder.',
                }),
                confirmText: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
              });
              if (ok) dismiss.mutate([current.history_id!]);
            })();
          }
          break;
        case 'x':
          if (current && inboxActions(current).length > 0) {
            setSelected((prev) => {
              const next = new Set(prev);
              if (next.has(current.key)) next.delete(current.key);
              else next.add(current.key);
              return next;
            });
          }
          break;
        default:
          return;
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [visible, focused, navigate, approve, dismiss, t]);
  useEffect(() => {
    if (!focused) return;
    const el = document.querySelector(`[data-inbox-key="${CSS.escape(focused)}"]`);
    // jsdom has no scrollIntoView; a missing method must not take the page down
    if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest' });
  }, [focused]);
  const selectedApprovable = selectedItems.filter(
    (item) => item.status === 'needs_review' && item.history_id != null,
  );
  const selectedDismissable = selectedItems.filter(
    (item) => inboxActions(item).includes('dismiss') && item.history_id != null,
  );
  const selectable = visible.filter((item) => inboxActions(item).length > 0);

  return (
    <>
      <StatusStrip payload={display} error={inbox.error} loading={inbox.isLoading} />

      {display?.problems?.length ? (
        <Notice tone="warning" role="alert">
          {t('import.inbox.problems.unreadable', {
            count: display.problems.length,
            list:
              display.problems
                .slice(0, 3)
                .map((problem) => `${problem.path} (${problem.error})`)
                .join('; ') + (display.problems.length > 3 ? '; …' : ''),
            defaultValue_one:
              'A folder in the import folder could not be read, so files inside will not appear: {{list}}.',
            defaultValue_other:
              '{{count}} folders in the import folder could not be read, so files inside will not appear: {{list}}.',
          })}{' '}
          {t('import.inbox.problems.bindMount', {
            defaultValue:
              "If this is a bind mount, check the folder's owner against the container's PUID/PGID.",
          })}
        </Notice>
      ) : null}

      <div className={styles.toolbar}>
        <div
          className={styles.pills}
          role="tablist"
          aria-label={t('import.inbox.tabs.aria', { defaultValue: 'Show' })}
        >
          <FilterPill
            active={filter === 'attention'}
            count={counts.attention}
            warn={counts.attention > 0}
            onClick={() => onFilterChange('attention')}
          >
            {t('import.inbox.tabs.attention', { defaultValue: 'Needs attention' })}
          </FilterPill>
          <FilterPill
            active={filter === 'all'}
            count={counts.all}
            onClick={() => onFilterChange('all')}
          >
            {t('import.inbox.tabs.all', { defaultValue: 'Everything' })}
          </FilterPill>
          <FilterPill
            active={filter === 'history'}
            count={counts.history}
            onClick={() => onFilterChange('history')}
          >
            {t('import.inbox.tabs.history', { defaultValue: 'History' })}
          </FilterPill>
        </div>
        <div className={styles.toolbarSpacer} />
        {filter === 'history' && counts.history > 0 ? (
          <Button variant="ghost" size="sm" onClick={() => setCleanupOpen(true)}>
            {t('import.cleanup.open', { defaultValue: 'Clean up finished folders…' })}
          </Button>
        ) : null}
        {filter === 'history' && counts.history > 0 ? (
          <Button
            variant="ghost"
            size="sm"
            id="auto-import-clear-completed"
            disabled={clearHistory.isPending}
            onClick={() => clearHistory.mutate()}
          >
            {t('import.inbox.clearHistory', { defaultValue: 'Clear history' })}
          </Button>
        ) : null}
        {selectable.length > 1 ? (
          <div className={styles.toolbarActions}>
            {selected.size > 0 ? (
              <span className={styles.selectionNote}>
                {t('import.inbox.selected', { n: selected.size, defaultValue: '{{n}} selected' })}
              </span>
            ) : null}
            <Button
              variant="ghost"
              size="sm"
              onClick={() =>
                setSelected(
                  selected.size === selectable.length
                    ? new Set()
                    : new Set(selectable.map((item) => item.key)),
                )
              }
            >
              {selected.size === selectable.length
                ? t('import.inbox.selectNone', { defaultValue: 'Select none' })
                : t('import.inbox.selectAll', { defaultValue: 'Select all' })}
            </Button>
            {selectedApprovable.length > 0 ? (
              <Button
                variant="primary"
                size="sm"
                disabled={approve.isPending}
                onClick={() => approve.mutate(selectedApprovable.map((item) => item.history_id!))}
              >
                {t('import.inbox.bulk.approve', {
                  n: selectedApprovable.length,
                  defaultValue: 'Approve {{n}}',
                })}
              </Button>
            ) : null}
            {selectedSingles.length > 0 ? (
              <Button
                variant={selectedApprovable.length > 0 ? 'secondary' : 'primary'}
                size="sm"
                title={t('import.inbox.bulk.importSinglesHint', {
                  defaultValue: 'Import these files as they are, tagged from what they carry',
                })}
                onClick={importSinglesFromTags}
              >
                {t('import.inbox.bulk.importSingles', {
                  n: selectedSingles.length,
                  defaultValue: 'Import {{n}} from tags',
                })}
              </Button>
            ) : null}
            {selectedDismissable.length > 0 ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={dismiss.isPending}
                onClick={async () => {
                  const ok = await confirmAction({
                    title: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
                    message: t('import.inbox.confirm.dismissMany', {
                      count: selectedDismissable.length,
                      defaultValue_one: 'Dismiss 1 item? Its files stay in the import folder.',
                      defaultValue_other:
                        'Dismiss {{count}} items? Their files stay in the import folder.',
                    }),
                    confirmText: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
                  });
                  if (ok) dismiss.mutate(selectedDismissable.map((item) => item.history_id!));
                }}
              >
                {t('import.inbox.bulk.dismiss', {
                  n: selectedDismissable.length,
                  defaultValue: 'Dismiss {{n}}',
                })}
              </Button>
            ) : null}
          </div>
        ) : null}
      </div>

      <UploadZone>
        {scanning && items.length > 0 ? (
          <div className={styles.scanBanner} role="status">
            <span className={styles.liveDot} aria-hidden="true" />
            {t('import.inbox.scan.reading', { defaultValue: 'Reading the import folder…' })}
            {payload?.progress && payload.progress.total > 0
              ? ` ${t('import.inbox.scan.progress', {
                  scanned: payload.progress.scanned,
                  total: payload.progress.total,
                  defaultValue: '{{scanned}} of {{total}} files',
                })}`
              : null}
          </div>
        ) : null}
        {inbox.error && !payload ? (
          <Notice tone="danger" role="alert">
            {getErrorMessage(inbox.error)}
          </Notice>
        ) : scanning && items.length === 0 ? (
          <div className={styles.empty}>
            <div className={styles.emptyTitle}>
              {t('import.inbox.scan.reading', { defaultValue: 'Reading the import folder…' })}
            </div>
            {payload?.progress && payload.progress.total > 0
              ? t('import.inbox.scan.progress', {
                  scanned: payload.progress.scanned,
                  total: payload.progress.total,
                  defaultValue: '{{scanned}} of {{total}} files',
                })
              : null}
          </div>
        ) : !inbox.isLoading && visible.length === 0 ? (
          <EmptyState filter={filter} total={counts.all} stagingPath={display?.staging_path} />
        ) : (
          <div className={styles.list} id="import-inbox-list">
            {visible.map((item) => (
              <InboxRow
                key={item.key}
                item={item}
                focused={focused === item.key}
                selectable={inboxActions(item).length > 0}
                selected={selected.has(item.key)}
                busy={approve.isPending || dismiss.isPending || retry.isPending}
                onSelectedChange={(next) =>
                  setSelected((current) => {
                    const copy = new Set(current);
                    if (next) copy.add(item.key);
                    else copy.delete(item.key);
                    return copy;
                  })
                }
                onApprove={() => item.history_id != null && approve.mutate([item.history_id])}
                onDismiss={async () => {
                  if (item.history_id == null) return;
                  const ok = await confirmAction({
                    title: 'Dismiss',
                    message: `Dismiss "${item.name}"? Its files stay in the import folder.`,
                    confirmText: 'Dismiss',
                  });
                  if (ok) dismiss.mutate([item.history_id]);
                }}
                onRetry={() => item.history_id != null && retry.mutate(item.history_id)}
              />
            ))}
          </div>
        )}
        {visible.length > 1 ? (
          <div className={styles.kbdHint}>
            <kbd>j</kbd> <kbd>k</kbd> {t('import.inbox.kbd.move', { defaultValue: 'move' })} ·{' '}
            <kbd>x</kbd> {t('import.inbox.kbd.tick', { defaultValue: 'tick' })} · <kbd>a</kbd>{' '}
            {t('import.inbox.kbd.approve', { defaultValue: 'approve' })} · <kbd>d</kbd>{' '}
            {t('import.inbox.kbd.dismiss', { defaultValue: 'dismiss' })} · <kbd>↵</kbd>{' '}
            {t('import.inbox.kbd.open', { defaultValue: 'open' })}
          </div>
        ) : null}
      </UploadZone>
      <FinishedCleanup open={cleanupOpen} onOpenChange={setCleanupOpen} />
    </>
  );
}

function FilterPill({
  active,
  children,
  count,
  warn,
  onClick,
}: {
  active: boolean;
  children: string;
  count: number;
  warn?: boolean;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      role="tab"
      aria-selected={active}
      data-import-page-pill
      className={clsx(styles.pill, { [styles.active]: active })}
      onClick={onClick}
    >
      {children}
      <span className={clsx(styles.pillCount, { [styles.warn]: warn && !active })}>{count}</span>
    </button>
  );
}

/**
 * The strip under the header: where the folder is, what is in it, and the
 * worker's switch with its countdown. The switch is the same toggle the old
 * Auto tab had; the countdown is new, because "is it going to look at this
 * or not" was the question every waiting row raised.
 */
function StatusStrip({
  payload,
  error,
  loading,
}: {
  payload: ImportInboxPayload | undefined;
  error: unknown;
  loading: boolean;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const settings = useQuery(autoImportSettingsQueryOptions());
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);

  const worker = payload?.worker;
  const toggle = useMutation({
    mutationFn: toggleAutoImport,
    onSuccess: (_, enabled) => {
      window.showToast?.(
        enabled
          ? t('import.inbox.worker.autoOn', { defaultValue: 'Auto-import on' })
          : t('import.inbox.worker.autoOff', { defaultValue: 'Auto-import off' }),
        'success',
      );
      void invalidateAutoImportQueries(queryClient);
    },
    onError: (err) => window.showToast?.(getErrorMessage(err), 'error'),
  });
  const scan = useMutation({
    mutationFn: triggerAutoImportScan,
    onSuccess: () => {
      window.showToast?.(
        t('import.inbox.worker.scanning', { defaultValue: 'Scanning' }),
        'success',
      );
      void invalidateAutoImportQueries(queryClient);
    },
    onError: (err) => window.showToast?.(getErrorMessage(err), 'error'),
  });

  const live = worker && worker.current_status !== 'idle';
  const nextIn = worker?.running
    ? secondsToNextScan(worker.last_scan_time, settings.data?.scan_interval ?? 60, now)
    : null;
  const summary = payload?.summary;

  return (
    <div className={styles.strip} id="import-staging-bar">
      <span
        className={styles.stripPath}
        id="import-page-staging-path"
        title={payload?.staging_path}
      >
        <FolderIcon />
        {error && !payload
          ? t('import.inbox.worker.folderError', {
              error: getErrorMessage(error),
              defaultValue: 'Import folder: {{error}}',
            })
          : loading || (payload?.scanning && !payload?.staging_path)
            ? t('import.inbox.worker.readingFolder', { defaultValue: 'Reading import folder…' })
            : payload?.staging_path ||
              t('import.inbox.worker.notConfigured', {
                defaultValue: 'Import folder not configured',
              })}
      </span>
      {summary ? (
        <span className={styles.stripStat} id="import-page-staging-stats">
          <strong>{summary.items}</strong>{' '}
          {t('import.inbox.worker.items', {
            count: summary.items,
            defaultValue_one: 'item',
            defaultValue_other: 'items',
          })}{' '}
          · <strong>{summary.files}</strong>{' '}
          {t('import.inbox.worker.files', {
            count: summary.files,
            defaultValue_one: 'file',
            defaultValue_other: 'files',
          })}
          {summary.size ? (
            <>
              {' '}
              · <strong>{formatImportBytes(summary.size, t)}</strong>
            </>
          ) : null}
        </span>
      ) : null}
      {worker?.available ? (
        <span className={styles.stripWorker}>
          <span className={styles.stripWorkerLabel}>
            <Switch
              checked={worker.running}
              disabled={toggle.isPending}
              aria-label={t('import.inbox.worker.autoImport', { defaultValue: 'Auto-import' })}
              id="auto-import-enabled"
              onCheckedChange={(checked) => toggle.mutate(checked)}
            />
            {t('import.inbox.worker.autoImport', { defaultValue: 'Auto-import' })}
            {live ? <span className={styles.liveDot} aria-hidden="true" /> : null}
          </span>
          {worker.running ? (
            <span className={styles.stripCountdown} id="auto-import-status-text">
              {live
                ? worker.current_status === 'processing'
                  ? t('import.inbox.worker.statusImporting', { defaultValue: 'importing' })
                  : t('import.inbox.worker.statusScanning', { defaultValue: 'scanning' })
                : nextIn == null
                  ? t('import.inbox.worker.waitingFirstScan', {
                      defaultValue: 'waiting for first scan',
                    })
                  : nextIn === 0
                    ? t('import.inbox.worker.scanningSoon', { defaultValue: 'scanning soon' })
                    : t('import.inbox.worker.nextScanIn', {
                        seconds: nextIn,
                        defaultValue: 'next scan in {{seconds}}s',
                      })}
            </span>
          ) : (
            <span className={styles.stripCountdown} id="auto-import-status-text">
              {t('import.inbox.worker.off', { defaultValue: 'off' })}
            </span>
          )}
          {worker.running ? (
            <button
              type="button"
              className={styles.iconButton}
              id="auto-import-scan-now"
              title={t('import.inbox.worker.scanNow', { defaultValue: 'Scan now' })}
              aria-label={t('import.inbox.worker.scanNow', { defaultValue: 'Scan now' })}
              aria-busy={scan.isPending || Boolean(live)}
              disabled={scan.isPending}
              onClick={() => scan.mutate()}
            >
              <RefreshIcon />
            </button>
          ) : null}
        </span>
      ) : null}
    </div>
  );
}

function EmptyState({
  filter,
  total,
  stagingPath,
}: {
  filter: ImportInboxFilter;
  total: number;
  stagingPath: string | undefined;
}) {
  const { t } = useTranslation();
  if (total === 0) {
    return (
      <div className={styles.empty} id="import-inbox-empty">
        <div className={styles.emptyTitle}>
          {t('import.inbox.empty.nothingToImport', { defaultValue: 'Nothing to import' })}
        </div>
        <div>
          {t('import.inbox.empty.nothingHint', {
            defaultValue:
              'Drop album folders or single tracks into the import folder and they show up here.',
          })}
        </div>
        {stagingPath ? <div className={styles.emptyPath}>{stagingPath}</div> : null}
      </div>
    );
  }
  return (
    <div className={styles.empty} id="import-inbox-empty">
      <div className={styles.emptyTitle}>
        {filter === 'attention'
          ? t('import.inbox.empty.nothingNeedsYou', { defaultValue: 'Nothing needs you' })
          : filter === 'history'
            ? t('import.inbox.empty.noHistory', { defaultValue: 'No history yet' })
            : t('import.inbox.empty.nothingHere', { defaultValue: 'Nothing here' })}
      </div>
      {filter === 'attention' ? (
        <div>
          {t('import.inbox.empty.handled', {
            defaultValue:
              'Everything in the import folder is being handled. Check Everything to watch it.',
          })}
        </div>
      ) : null}
    </div>
  );
}

/**
 * Static action slot: an inapplicable action renders an invisible,
 * non-focusable placeholder of identical size, so Approve / Retry /
 * Identify / Dismiss keep the same home on every row instead of
 * shifting with each row's action set.
 */
function ActionPlaceholder({
  variant,
  label,
  minWidth,
}: {
  variant: 'primary' | 'secondary' | 'ghost';
  label: string;
  minWidth?: number;
}) {
  return (
    <span aria-hidden="true" className={styles.actionPlaceholder}>
      <Button
        variant={variant}
        size="sm"
        disabled
        tabIndex={-1}
        style={minWidth ? { minWidth } : undefined}
      >
        {label}
      </Button>
    </span>
  );
}

function InboxRow({
  item,
  focused,
  selectable,
  selected,
  busy,
  onSelectedChange,
  onApprove,
  onDismiss,
  onRetry,
}: {
  item: ImportInboxItem;
  focused: boolean;
  selectable: boolean;
  selected: boolean;
  busy: boolean;
  onSelectedChange: (next: boolean) => void;
  onApprove: () => void;
  onDismiss: () => void;
  onRetry: () => void;
}) {
  const { t } = useTranslation();
  const navigate = useNavigate();
  const [expanded, setExpanded] = useState(false);
  const [outcomeOpen, setOutcomeOpen] = useState(false);
  const meta =
    item.status === 'imported' && everythingWasOwned(item)
      ? {
          label: t('import.inbox.row.alreadyInLibrary', { defaultValue: 'Already in library' }),
          tone: 'neutral' as const,
          hint: t('import.inbox.row.alreadyInLibraryHint', {
            defaultValue: 'Nothing new to import',
          }),
        }
      : INBOX_STATUS_META[item.status];
  const actions = inboxActions(item);
  const percent = confidencePercent(item);
  const outcome = describeImportOutcome(item);
  const outcomeLines = importOutcomeLines(item);
  // once it ran, what it did says more than how many tracks matched
  const matchLine = outcome || describeItemMatch(item);
  const when = timeAgo(item.processed_at || item.created_at);
  const method = methodLabel(item.identification_method);
  const isLive = item.status === 'importing' || item.status === 'identifying';
  const liveFraction =
    item.live && item.live.track_total > 0
      ? (item.live.track_index / item.live.track_total) * 100
      : null;
  const openMatcher = () => void navigate({ to: '/import/match/$key', params: { key: item.key } });
  // #1289: singles lead with the title tag (the prettiest signal); the
  // filename stays as the subtitle below. Albums keep the folder-name
  // primary from fix 1. guessed_name is the *album* guess, not the title —
  // the title tag lives on files[0].
  const singleTitle = item.kind === 'single' ? item.files[0]?.title : null;
  const displayTitle = singleTitle || item.name || item.folder_name;

  return (
    <article
      className={clsx(styles.row, {
        [styles.selected]: selected,
        [styles.history]: !item.in_staging,
        [styles.focused]: focused,
      })}
      data-status={item.status}
      data-inbox-key={item.key}
      data-testid="import-inbox-row"
    >
      <div className={clsx(styles.rowCheck, { [styles.empty]: !selectable })}>
        <Checkbox
          checked={selected}
          disabled={!selectable}
          aria-label={t('import.inbox.row.select', {
            name: displayTitle,
            defaultValue: 'Select {{name}}',
          })}
          onCheckedChange={(next) => onSelectedChange(Boolean(next))}
        />
      </div>

      {item.image_url ? (
        <img
          className={styles.rowArt}
          src={browserSafeImageUrl(item.image_url)}
          alt=""
          loading="lazy"
          onError={fallbackImage}
        />
      ) : (
        <div className={styles.rowArtEmpty} aria-hidden="true">
          {item.kind === 'single' ? <NoteIcon /> : <DiscIcon />}
        </div>
      )}

      <div className={styles.rowBody}>
        <div className={styles.rowTitleLine}>
          <span className={styles.rowTitle} title={displayTitle}>
            {displayTitle}
          </span>
        </div>
        {item.guessed_name && item.guessed_name !== displayTitle ? (
          <span className={styles.rowGuessed} title={item.guessed_name}>
            {t('import.inbox.row.tagsSay', {
              name: item.guessed_name,
              defaultValue: 'tags say “{{name}}”',
            })}
          </span>
        ) : null}
        {item.artist ? (
          <span className={styles.rowArtist} title={item.artist}>
            {item.artist}
          </span>
        ) : null}
        <div className={styles.rowMeta}>
          <span>{describeItemFiles(item, t)}</span>
          {item.in_staging ? <code title={item.folder_path}>{itemSubtitle(item)}</code> : null}
          {matchLine ? <span>{matchLine}</span> : null}
          {method ? (
            <span>
              {t('import.inbox.row.identified', {
                method,
                defaultValue: 'identified {{method}}',
              })}
            </span>
          ) : null}
          {when ? <span>{when}</span> : null}
          {item.in_staging && item.files.length > 0 ? (
            <button
              type="button"
              className={styles.expandButton}
              aria-expanded={expanded}
              onClick={() => setExpanded((open) => !open)}
            >
              {expanded
                ? t('import.inbox.row.hideFiles', { defaultValue: 'Hide files' })
                : t('import.inbox.row.showFiles', {
                    count: item.files.length,
                    defaultValue_one: 'Show {{count}} file',
                    defaultValue_other: 'Show {{count}} files',
                  })}
            </button>
          ) : null}
          {outcomeLines.length > 0 ? (
            <button
              type="button"
              className={styles.expandButton}
              aria-expanded={outcomeOpen}
              onClick={() => setOutcomeOpen((open) => !open)}
            >
              {outcomeOpen
                ? t('import.inbox.row.hideOutcome', { defaultValue: 'Hide what happened' })
                : t('import.inbox.row.whatHappened', { defaultValue: 'What happened' })}
            </button>
          ) : null}
        </div>
        {item.error_message ? (
          <div className={styles.rowError} title={item.error_message}>
            {item.error_message}
          </div>
        ) : null}
      </div>

      <div className={styles.rowSide}>
        <div className={styles.rowSideTop}>
          {percent != null && !isLive ? (
            <span
              className={styles.confidence}
              title={t('import.inbox.row.confidenceHint', {
                defaultValue: 'How sure the match is',
              })}
            >
              <span className={styles.confidenceBar}>
                <span
                  className={styles.confidenceFill}
                  data-tone={confidenceTone(percent)}
                  style={{ width: `${percent}%`, display: 'block' }}
                />
              </span>
              {percent}%
            </span>
          ) : null}
          <span className={styles.status} data-tone={meta.tone} title={meta.hint}>
            {meta.label}
          </span>
        </div>
        {isLive ? (
          <div className={styles.progress} aria-hidden="true">
            <div
              className={clsx(styles.progressFill, {
                [styles.indeterminate]: liveFraction == null,
              })}
              style={liveFraction == null ? undefined : { width: `${liveFraction}%` }}
            />
          </div>
        ) : null}
        {actions.length > 0 ? (
          <div className={styles.rowActions}>
            {/* Static homes: all four slots render in the same order on every
                row; inapplicable actions are invisible placeholders so the
                visible buttons never shift. */}
            {actions.includes('approve') ? (
              <Button variant="primary" size="sm" disabled={busy} onClick={onApprove}>
                {t('import.inbox.action.approve', { defaultValue: 'Approve' })}
              </Button>
            ) : (
              <ActionPlaceholder
                variant="primary"
                label={t('import.inbox.action.approve', { defaultValue: 'Approve' })}
              />
            )}
            {actions.includes('retry') ? (
              <Button variant="secondary" size="sm" disabled={busy} onClick={onRetry}>
                {t('import.inbox.action.retry', { defaultValue: 'Retry' })}
              </Button>
            ) : (
              <ActionPlaceholder
                variant="secondary"
                label={t('import.inbox.action.retry', { defaultValue: 'Retry' })}
              />
            )}
            {actions.includes('identify') ? (
              <Button
                variant={actions.includes('approve') ? 'secondary' : 'primary'}
                size="sm"
                onClick={openMatcher}
                // Static home: "Fix match" is wider than "Identify" — pin the
                // width so Dismiss never shifts between rows.
                style={{ minWidth: 86 }}
              >
                {item.status === 'needs_review' || item.status === 'failed'
                  ? t('import.inbox.action.fixMatch', { defaultValue: 'Fix match' })
                  : t('import.inbox.action.identify', { defaultValue: 'Identify' })}
              </Button>
            ) : (
              <ActionPlaceholder
                variant="primary"
                label={t('import.inbox.action.identify', { defaultValue: 'Identify' })}
                minWidth={86}
              />
            )}
            {actions.includes('dismiss') ? (
              <Button variant="ghost" size="sm" disabled={busy} onClick={onDismiss}>
                {t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' })}
              </Button>
            ) : (
              <ActionPlaceholder
                variant="ghost"
                label={t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' })}
              />
            )}
          </div>
        ) : null}
      </div>

      {outcomeOpen && outcomeLines.length > 0 ? (
        <div className={styles.rowDetail} data-testid="import-outcome">
          <div className={styles.fileTable}>
            {outcomeLines.map((line, index) => (
              <OutcomeLine key={line.key} index={index} line={line} />
            ))}
          </div>
        </div>
      ) : null}

      {expanded && item.files.length > 0 ? (
        <div className={styles.rowDetail}>
          <div className={styles.fileTable}>
            {item.files.map((file, index) => (
              <FileLine key={file.full_path} index={index} file={file} />
            ))}
          </div>
          {item.in_staging ? (
            <div style={{ marginTop: 8 }}>
              <Link
                to="/import/match/$key"
                params={{ key: item.key }}
                className={styles.matcherBack}
              >
                {t('import.inbox.row.openInMatcher', { defaultValue: 'Open in the matcher →' })}
              </Link>
            </div>
          ) : null}
        </div>
      ) : null}
    </article>
  );
}

function OutcomeLine({ line, index }: { line: ImportOutcomeLine; index: number }) {
  const meta = TRACK_OUTCOME_META[line.outcome];
  return (
    <>
      <span className={styles.fileNum}>{line.number || index + 1}</span>
      <span
        className={styles.fileName}
        title={line.why ? `${line.track}\n${line.why}` : line.track}
      >
        {line.track}
        {line.why ? <small>{line.why}</small> : null}
      </span>
      <span className={clsx(styles.status, styles.outcomePill)} data-tone={meta?.tone ?? 'neutral'}>
        {meta?.label ?? line.outcome}
      </span>
    </>
  );
}

function FileLine({ file, index }: { file: ImportInboxItem['files'][number]; index: number }) {
  const { t } = useTranslation();
  const num = file.track_number ? String(file.track_number) : String(index + 1);
  return (
    <>
      <span className={styles.fileNum}>{num}</span>
      <span className={styles.fileName} title={file.full_path}>
        {file.title || file.filename}
        {file.title && file.title !== file.filename ? <small>{file.filename}</small> : null}
      </span>
      <span className={styles.fileFacts}>{describeFile(file, t)}</span>
    </>
  );
}
