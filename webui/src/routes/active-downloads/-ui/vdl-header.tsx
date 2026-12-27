/**
 * The video side of the shared header (dl-header.tsx): same tiers, same
 * actions, the video view's own tabs and filters.
 */

import { useTranslation } from '@/i18n';

import type { VdlDownload, VdlFilter, VdlView } from '../-vdl.types';
import type { ActionMenuItem } from '../../artist-detail/-ui/action-menu';

import { videoChipCounts, videoLive, videoQuiet } from '../-dl.header-data';
import { VDL_FILTERS } from '../-vdl.types';
import { DlHeader } from './dl-header';

export interface VdlHeaderProps {
  view: VdlView;
  onView: (view: VdlView) => void;
  filter: VdlFilter;
  onFilter: (filter: VdlFilter) => void;
  downloads: VdlDownload[];
  counts: { active: number; completed: number; failed: number; removable: number; total: number };
  liveSpeedBps: number;
  hasRunningWork: boolean;
  retryableCount: number;
  reviewCount: number | null;
  historyCount: number | null;
  onOpenHistory: () => void;
  onCancelAll: () => void;
  onRetryAll: () => void;
  /** failed rows whose release can be blocked and replaced; 0 hides the item */
  blockableFailedCount?: number;
  onBlockRetryAll?: () => void;
  onClearFinished: () => void;
  onClearFailed: () => void;
  /** completed, failed and cancelled rows; import failures stay for Manual import. */
  onClearEverything: () => void;
  retryAllPending: boolean;
  /** an admin: clearing the list, cancel all and the Review pane (recycle
   * bin + blocklist) are theirs. a member sees their own grabs only. */
  canManage?: boolean;
}

export function VdlHeader({
  view,
  onView,
  filter,
  onFilter,
  downloads,
  counts,
  liveSpeedBps,
  hasRunningWork,
  retryableCount,
  reviewCount,
  historyCount,
  onOpenHistory,
  onCancelAll,
  onRetryAll,
  blockableFailedCount = 0,
  onBlockRetryAll,
  onClearFinished,
  onClearFailed,
  onClearEverything,
  retryAllPending,
  canManage = true,
}: VdlHeaderProps) {
  const { t } = useTranslation();
  const chipCounts = videoChipCounts(downloads);
  // Clear finished takes completed rows only; failed rows go through Clear
  // failed, import failures through Manual import
  const finished = counts.completed;
  const menu: ActionMenuItem[] = [];
  if (retryableCount > 0) {
    menu.push({
      key: 'retry',
      label: t('downloads.vdlHeader.retryFailed', {
        count: retryableCount,
        defaultValue_one: 'Retry failed ({{count}})',
        defaultValue_other: 'Retry failed ({{count}})',
      }),
      title: t('downloads.vdlHeader.retryFailedTitle', {
        defaultValue: 'Re-grab every failed download (same releases)',
      }),
      disabled: retryAllPending,
      onSelect: onRetryAll,
    });
  }
  if (blockableFailedCount > 0 && onBlockRetryAll) {
    menu.push({
      key: 'block-retry',
      label: t('downloads.vdlHeader.blockRetryFailed', {
        count: blockableFailedCount,
        defaultValue_one: 'Block and retry failed ({{count}})',
        defaultValue_other: 'Block and retry failed ({{count}})',
      }),
      title: t('downloads.vdlHeader.blockRetryFailedTitle', {
        defaultValue: 'Block every failed release and grab the next best release for each',
      }),
      disabled: retryAllPending,
      onSelect: onBlockRetryAll,
    });
  }
  const failedCount = Math.max(counts.failed, counts.removable);
  if (failedCount > 0 && canManage) {
    menu.push({
      key: 'clear-failed',
      label: t('downloads.vdlHeader.clearFailed', {
        count: failedCount,
        defaultValue_one: 'Clear failed ({{count}})',
        defaultValue_other: 'Clear failed ({{count}})',
      }),
      title: t('downloads.vdlHeader.clearFailedTitle', {
        defaultValue: 'Remove failed downloads from the list without retrying',
      }),
      onSelect: onClearFailed,
    });
  }
  if (finished > 0 && canManage) {
    menu.push({
      key: 'clear',
      label: t('downloads.vdlHeader.clearFinished', {
        count: finished,
        defaultValue_one: 'Clear finished ({{count}})',
        defaultValue_other: 'Clear finished ({{count}})',
      }),
      onSelect: onClearFinished,
    });
  }
  const everything = counts.completed + counts.removable;
  if (everything > 0 && canManage) {
    menu.push({
      key: 'clear-all',
      label: t('downloads.vdlHeader.clearEverything', {
        count: everything,
        defaultValue_one: 'Clear everything ({{count}})',
        defaultValue_other: 'Clear everything ({{count}})',
      }),
      title: t('downloads.vdlHeader.clearEverythingTitle', {
        defaultValue:
          'Clear finished and failed downloads together. Import failures stay for Manual import.',
      }),
      danger: true,
      onSelect: onClearEverything,
    });
  }
  if (hasRunningWork && canManage) {
    menu.push({
      key: 'cancel',
      label: t('downloads.vdlHeader.cancelAll', {
        count: counts.active,
        defaultValue_one: 'Cancel all ({{count}})',
        defaultValue_other: 'Cancel all ({{count}})',
      }),
      danger: true,
      onSelect: onCancelAll,
    });
  }

  return (
    <DlHeader
      tabs={[
        {
          value: 'downloads',
          label: t('downloads.vdlHeader.tabDownloads', { defaultValue: 'Downloads' }),
        },
        ...(canManage
          ? [
              {
                value: 'review',
                label: t('downloads.vdlHeader.tabReview', { defaultValue: 'Review' }),
                title: t('downloads.vdlHeader.reviewTitle', {
                  defaultValue: 'Recycle bin + release blocklist',
                }),
                badge: reviewCount,
              },
            ]
          : []),
        {
          value: 'clients',
          label: t('downloads.vdlHeader.tabClients', { defaultValue: 'Clients' }),
          title: t('downloads.vdlHeader.clientsTitle', {
            defaultValue: 'Your download clients (torrent, usenet, slskd) in one pane',
          }),
        },
      ]}
      view={view}
      onView={(v) => onView(v as VdlView)}
      chips={
        view === 'downloads'
          ? VDL_FILTERS.map((option) => ({
              value: option.value,
              label: option.label,
              count: chipCounts[option.value] ?? 0,
              bad: option.value === 'failed',
            }))
          : null
      }
      filter={filter}
      onFilter={(v) => onFilter(v as VdlFilter)}
      historyCount={historyCount}
      onOpenHistory={onOpenHistory}
      menu={menu}
      live={videoLive(downloads, liveSpeedBps)}
      quiet={videoQuiet(downloads, Date.now())}
    />
  );
}
