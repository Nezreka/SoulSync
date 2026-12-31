import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import clsx from 'clsx';
import { useEffect, useRef, useState } from 'react';

import { Button, Checkbox, Switch } from '@/components/form/form';
import { Notice } from '@/components/primitives';
import { useTranslation } from '@/i18n';
import { browserSafeImageUrl } from '@/platform/artwork-thumb';

import type { ImportInboxFilter, ImportInboxItem, ImportInboxPayload } from '../-import.types';

import {
  approveAutoImportResult,
  autoImportSettingsQueryOptions,
  clearCompletedAutoImportResults,
  importInboxQueryOptions,
  invalidateAutoImportQueries,
  invalidateImportStagingQueries,
  rejectAutoImportResult,
  removeStagingFiles,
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
  itemTitle,
  methodLabel,
  ownTagsFiles,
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
  TrashIcon,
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
  const remove = useMutation({
    mutationFn: removeStagingFiles,
    onSuccess: ({ removed, kept }) => {
      if (removed > 0)
        window.showToast?.(
          t('import.inbox.toast.removed', {
            count: removed,
            defaultValue_one: 'Removed {{count}} file',
            defaultValue_other: 'Removed {{count}} files',
          }),
          'success',
        );
      // one that was gone already is what they wanted
      const stayed = kept.filter((file) => file.why !== 'gone');
      if (stayed.length > 0)
        window.showToast?.(
          stayed.some((file) => file.why === 'importing')
            ? t('import.inbox.toast.removeImporting', {
                name: stayed[0].name,
                defaultValue: '"{{name}}" is being imported right now, so it stayed',
              })
            : t('import.inbox.toast.removeFailed', {
                name: stayed[0].name,
                defaultValue: 'Could not remove "{{name}}"',
              }),
          'error',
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
  // what the worker has no match for can go in straight from its own tags,
  // loose songs in one go and every album as itself (#3183)
  const selectedOwnTags = selectedItems.filter(
    (item) => ['waiting', 'needs_identify'].includes(item.status) && item.files.length > 0,
  );
  const importFromTags = () => {
    const loose = selectedOwnTags.filter((item) => item.files.length === 1 && !item.history_id);
    for (const item of selectedOwnTags.filter((one) => !loose.includes(one))) {
      addQueueJob({
        type: 'singles',
        label: itemTitle(item),
        sublabel: item.artist,
        imageUrl: null,
        items: ownTagsFiles(item),
        historyId: item.history_id,
      });
    }
    setSelected(new Set());
    if (loose.length === 0) return;
    const files = loose.flatMap(ownTagsFiles);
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
  };

  const approvable = (list: ImportInboxItem[]) =>
    list.filter((item) => inboxActions(item).includes('approve') && item.history_id != null);
  const dismissable = (list: ImportInboxItem[]) =>
    list.filter((item) => inboxActions(item).includes('dismiss') && item.history_id != null);
  const removable = (list: ImportInboxItem[]) =>
    list.filter((item) => inboxActions(item).includes('remove') && item.files.length > 0);

  const askDismiss = async (list: ImportInboxItem[]) => {
    const going = dismissable(list);
    if (going.length === 0) return;
    const ok = await confirmAction({
      title: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
      message:
        going.length === 1
          ? t('import.inbox.confirm.dismissOne', {
              name: itemTitle(going[0]),
              defaultValue: 'Dismiss "{{name}}"? Its files stay in the import folder.',
            })
          : t('import.inbox.confirm.dismissMany', {
              count: going.length,
              defaultValue_one: 'Dismiss 1 item? Its files stay in the import folder.',
              defaultValue_other: 'Dismiss {{count}} items? Their files stay in the import folder.',
            }),
      confirmText: t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' }),
    });
    if (ok) dismiss.mutate(going.map((item) => item.history_id!));
  };
  const askRemove = async (list: ImportInboxItem[]) => {
    const going = removable(list);
    if (going.length === 0) return;
    const files = going.flatMap((item) => item.files.map((file) => file.full_path));
    const ok = await confirmAction({
      title: t('import.inbox.confirm.removeTitle', {
        defaultValue: 'Remove from the import folder',
      }),
      message:
        going.length === 1 && files.length === 1
          ? t('import.inbox.confirm.removeOne', {
              name: itemTitle(going[0]),
              defaultValue:
                'Remove "{{name}}"? An admin can put it back from the deleted files on the Downloads page.',
            })
          : t('import.inbox.confirm.removeMany', {
              count: files.length,
              name: going.length === 1 ? ` (${itemTitle(going[0])})` : '',
              defaultValue_one:
                'Remove {{count}} file{{name}}? An admin can put it back from the deleted files on the Downloads page.',
              defaultValue_other:
                'Remove {{count}} files{{name}}? An admin can put them back from the deleted files on the Downloads page.',
            }),
      confirmText: t('import.inbox.action.remove', { defaultValue: 'Remove' }),
      destructive: true,
    });
    if (ok) remove.mutate(files);
  };

  // j/k move, enter opens the matcher, x ticks. a approves, d dismisses and
  // del removes: the ticked rows, or the one j/k stands on when none is ticked
  // (#3184). only while nothing else has the keyboard.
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
      const meant = selectedItems.length > 0 ? selectedItems : current ? [current] : [];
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
          if (approvable(meant).length > 0 && !approve.isPending)
            approve.mutate(approvable(meant).map((item) => item.history_id!));
          break;
        case 'd':
          void askDismiss(meant);
          break;
        case 'Delete':
          void askRemove(meant);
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
  });
  useEffect(() => {
    if (!focused) return;
    const el = document.querySelector(`[data-inbox-key="${CSS.escape(focused)}"]`);
    // jsdom has no scrollIntoView; a missing method must not take the page down
    if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({ block: 'nearest' });
  }, [focused]);
  const selectedApprovable = approvable(selectedItems);
  const selectedDismissable = dismissable(selectedItems);
  const selectedRemovable = removable(selectedItems);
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
        {selectable.length > 1 || selected.size > 0 ? (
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
            {selectedOwnTags.length > 0 ? (
              <Button
                variant={selectedApprovable.length > 0 ? 'secondary' : 'primary'}
                size="sm"
                title={t('import.inbox.bulk.importSinglesHint', {
                  defaultValue: 'Import these files as they are, tagged from what they carry',
                })}
                onClick={importFromTags}
              >
                {t('import.inbox.bulk.importSingles', {
                  n: selectedOwnTags.length,
                  defaultValue: 'Import {{n}} from tags',
                })}
              </Button>
            ) : null}
            {selectedDismissable.length > 0 ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={dismiss.isPending}
                onClick={() => void askDismiss(selectedItems)}
              >
                {t('import.inbox.bulk.dismiss', {
                  n: selectedDismissable.length,
                  defaultValue: 'Dismiss {{n}}',
                })}
              </Button>
            ) : null}
            {selectedRemovable.length > 0 ? (
              <Button
                variant="secondary"
                size="sm"
                disabled={remove.isPending}
                onClick={() => void askRemove(selectedItems)}
              >
                {t('import.inbox.bulk.remove', {
                  n: selectedRemovable.length,
                  defaultValue: 'Remove {{n}}',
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
                busy={approve.isPending || dismiss.isPending || retry.isPending || remove.isPending}
                onSelectedChange={(next) =>
                  setSelected((current) => {
                    const copy = new Set(current);
                    if (next) copy.add(item.key);
                    else copy.delete(item.key);
                    return copy;
                  })
                }
                onApprove={() => item.history_id != null && approve.mutate([item.history_id])}
                onDismiss={() => void askDismiss([item])}
                onRemove={() => void askRemove([item])}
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
            {t('import.inbox.kbd.dismiss', { defaultValue: 'dismiss' })} · <kbd>del</kbd>{' '}
            {t('import.inbox.kbd.remove', { defaultValue: 'remove' })} · <kbd>↵</kbd>{' '}
            {t('import.inbox.kbd.open', { defaultValue: 'open' })}
            {selected.size > 0
              ? ` · ${t('import.inbox.kbd.ticked', { defaultValue: 'for the ticked rows' })}`
              : null}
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

function InboxRow({
  item,
  focused,
  selectable,
  selected,
  busy,
  onSelectedChange,
  onApprove,
  onDismiss,
  onRemove,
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
  onRemove: () => void;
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
  const displayTitle = itemTitle(item);
  // one song with an album tag: its album is a fact, not a second opinion
  const oneSong = item.kind === 'album' && item.files.length === 1;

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
          {item.kind === 'single' || oneSong ? <NoteIcon /> : <DiscIcon />}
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
            {oneSong
              ? t('import.inbox.row.fromAlbum', {
                  name: item.guessed_name,
                  defaultValue: 'from “{{name}}”',
                })
              : t('import.inbox.row.tagsSay', {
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
            {/* counted from the right edge: remove, identify, dismiss or
                retry, approve. so a button keeps its place from row to row
                without holding one open for what a row can't do (#3184) */}
            {actions.includes('approve') ? (
              <Button variant="primary" size="sm" disabled={busy} onClick={onApprove}>
                {t('import.inbox.action.approve', { defaultValue: 'Approve' })}
              </Button>
            ) : null}
            {actions.includes('retry') ? (
              <Button variant="secondary" size="sm" disabled={busy} onClick={onRetry}>
                {t('import.inbox.action.retry', { defaultValue: 'Retry' })}
              </Button>
            ) : null}
            {actions.includes('dismiss') ? (
              <Button variant="ghost" size="sm" disabled={busy} onClick={onDismiss}>
                {t('import.inbox.action.dismiss', { defaultValue: 'Dismiss' })}
              </Button>
            ) : null}
            {actions.includes('identify') ? (
              <Button
                variant={actions.includes('approve') ? 'secondary' : 'primary'}
                size="sm"
                onClick={openMatcher}
                // "Fix match" is wider than "Identify": one width, or the
                // buttons left of it shift between rows
                style={{ minWidth: 86 }}
              >
                {item.status === 'needs_review' || item.status === 'failed'
                  ? t('import.inbox.action.fixMatch', { defaultValue: 'Fix match' })
                  : t('import.inbox.action.identify', { defaultValue: 'Identify' })}
              </Button>
            ) : null}
            {actions.includes('remove') && item.files.length > 0 ? (
              <Button
                variant="ghost"
                size="sm"
                className={styles.removeButton}
                disabled={busy}
                aria-label={t('import.inbox.action.removeNamed', {
                  name: displayTitle,
                  defaultValue: 'Remove {{name}} from the import folder',
                })}
                title={t('import.inbox.confirm.removeTitle', {
                  defaultValue: 'Remove from the import folder',
                })}
                onClick={onRemove}
              >
                <TrashIcon />
              </Button>
            ) : null}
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
