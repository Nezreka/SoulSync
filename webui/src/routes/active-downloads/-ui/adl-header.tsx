import type { TFunction } from 'i18next';

import { useTranslation } from '@/i18n';

import type { AdlFilter } from '../-adl.types';
import type { ActionMenuItem } from '../../artist-detail/-ui/action-menu';
import type { DlLive } from './dl-header';

import { ADL_FILTERS } from '../-adl.types';
import { DlHeader } from './dl-header';

/** The Review tab's copy when the unverified queue can exist. */
function getReviewTab(t: TFunction) {
  return {
    label: t('downloads.adlHeader.reviewTabLabel', { defaultValue: 'Review' }),
    title: t('downloads.adlHeader.reviewTabTitle', {
      defaultValue:
        'Review queue: imported-but-unconfirmed downloads (unverified / force-imported) and quarantined files that were never imported.',
    }),
  };
}

/**
 * ...and when it cannot.
 *
 * Without an AcoustID key (or with require-verified on) nothing ever lands
 * unverified, so the tab is honest about being quarantine-only.
 */
function getQuarantineOnlyTab(t: TFunction) {
  return {
    label: t('downloads.adlHeader.quarantineOnlyTabLabel', { defaultValue: 'Quarantine' }),
    title: t('downloads.adlHeader.quarantineOnlyTabTitle', {
      defaultValue:
        'Files that failed import checks and were NOT imported. (AcoustID is not configured or require-verified is on, so there is no unverified review queue.)',
    }),
  };
}

/** Which of the three top-level views a filter value belongs to. */
export function viewOf(filter: AdlFilter): 'downloads' | 'review' | 'clients' {
  if (filter === 'unverified') return 'review';
  if (filter === 'clients') return 'clients';
  return 'downloads';
}

export interface AdlHeaderProps {
  filter: AdlFilter;
  counts: {
    active: number;
    queued: number;
    failed: number;
    total: number;
    failedClearable: number;
    finished: number;
    completedOrFailed: number;
  };
  /** how many rows each filter chip would show, keyed by filter value. */
  chipCounts: Record<string, number>;
  hasRunningWork: boolean;
  /** False when the review queue is quarantine-only. */
  acoustidEnabled: boolean;
  /**
   * How many files are waiting on a human, from the server. Null until the
   * first count lands, and the badge stays hidden until then rather than
   * flashing a 0 at someone who has 72 waiting.
   */
  reviewCount: number | null;
  /** the live strip's numbers, or null when nothing moves. */
  live: DlLive | null;
  /** the one line shown when nothing moves. */
  quiet: string;
  historyCount: number | null;
  onOpenHistory: () => void;
  onFilter: (filter: AdlFilter) => void;
  onCancelAll: () => void;
  /** completed rows only; the review queue and failed rows stay. */
  onClearFinished: () => void;
  /** failed, not-found and cancelled rows only; nothing is retried. */
  onClearFailed: () => void;
  /** everything finished or failed, review queue included (upstream's clear-all). */
  onClearEverything: () => void;
  cancelAllPending: boolean;
}

/**
 * The music side of the shared header (dl-header.tsx). The view tabs map
 * onto the old filter values, so "Review" is still filter 'unverified' and
 * every caller and automation selector keeps working.
 */
export function AdlHeader({
  filter,
  counts,
  chipCounts,
  hasRunningWork,
  acoustidEnabled,
  reviewCount,
  live,
  quiet,
  historyCount,
  onOpenHistory,
  onFilter,
  onCancelAll,
  onClearFinished,
  onClearFailed,
  onClearEverything,
  cancelAllPending,
}: AdlHeaderProps) {
  const view = viewOf(filter);
  const { t } = useTranslation();
  const reviewTab = acoustidEnabled ? getReviewTab(t) : getQuarantineOnlyTab(t);
  const menu: ActionMenuItem[] = [];
  if (counts.finished > 0) {
    menu.push({
      key: 'clear',
      label: t('downloads.adlHeader.clearFinished', {
        count: counts.finished,
        defaultValue_one: 'Clear finished ({{count}})',
        defaultValue_other: 'Clear finished ({{count}})',
      }),
      className: 'dlh-act-clear',
      title: t('downloads.adlHeader.clearFinishedTitle', {
        defaultValue: 'Clear completed downloads. Failed ones and the review queue stay.',
      }),
      onSelect: onClearFinished,
    });
  }
  if (counts.failedClearable > 0) {
    menu.push({
      key: 'clear-failed',
      label: t('downloads.adlHeader.clearFailed', {
        count: counts.failedClearable,
        defaultValue_one: 'Clear failed ({{count}})',
        defaultValue_other: 'Clear failed ({{count}})',
      }),
      className: 'dlh-act-clear-failed',
      title: t('downloads.adlHeader.clearFailedTitle', {
        defaultValue: 'Take failed downloads off the list without retrying them',
      }),
      onSelect: onClearFailed,
    });
  }
  if (counts.completedOrFailed > 0) {
    menu.push({
      key: 'clear-all',
      label: t('downloads.adlHeader.clearEverything', {
        count: counts.completedOrFailed,
        defaultValue_one: 'Clear everything ({{count}})',
        defaultValue_other: 'Clear everything ({{count}})',
      }),
      className: 'dlh-act-clear-all',
      danger: true,
      title: t('downloads.adlHeader.clearEverythingTitle', {
        defaultValue: 'Clear every finished and failed download, including the review queue',
      }),
      onSelect: onClearEverything,
    });
  }
  if (hasRunningWork) {
    menu.push({
      key: 'cancel',
      label: t('downloads.adlHeader.cancelAll', {
        count: counts.active + counts.queued,
        defaultValue_one: 'Cancel all ({{count}})',
        defaultValue_other: 'Cancel all ({{count}})',
      }),
      className: 'dlh-act-cancel-all',
      danger: true,
      disabled: cancelAllPending,
      title: t('downloads.adlHeader.cancelAllTitle', {
        defaultValue: 'Cancel all active and queued downloads',
      }),
      onSelect: onCancelAll,
    });
  }

  return (
    <DlHeader
      tabs={[
        // data-filter="all" so "back to the list" automation keeps one selector
        {
          value: 'downloads',
          label: t('downloads.adlHeader.tabDownloads', { defaultValue: 'Downloads' }),
          dataFilter: 'all',
        },
        {
          value: 'review',
          label: reviewTab.label,
          title: reviewTab.title,
          badge: reviewCount,
          dataFilter: 'unverified',
        },
        {
          value: 'clients',
          label: t('downloads.adlHeader.tabClients', { defaultValue: 'Clients' }),
          title: t('downloads.adlHeader.clientsTabTitle', {
            defaultValue: 'Your external download clients (slskd, torrent, usenet) in one pane',
          }),
          dataFilter: 'clients',
        },
      ]}
      view={view}
      onView={(v) => onFilter(v === 'review' ? 'unverified' : v === 'clients' ? 'clients' : 'all')}
      chips={
        view === 'downloads'
          ? ADL_FILTERS.map((option) => ({
              value: option.value,
              label: option.label,
              count: chipCounts[option.value] ?? 0,
              bad: option.value === 'failed',
            }))
          : null
      }
      filter={filter}
      onFilter={(v) => onFilter(v as AdlFilter)}
      historyCount={historyCount}
      onOpenHistory={onOpenHistory}
      menu={menu}
      live={live}
      quiet={quiet}
    />
  );
}
