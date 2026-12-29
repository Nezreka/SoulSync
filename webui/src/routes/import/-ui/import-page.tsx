import type { TFunction } from 'i18next';

import { useQuery } from '@tanstack/react-query';
import { Outlet } from '@tanstack/react-router';
import clsx from 'clsx';
import { useState } from 'react';

import { Button } from '@/components/form/form';
import { PageFrame, PageHeader } from '@/components/page-header';
import { t as i18nT, useTranslation } from '@/i18n';
import { useReactPageShell } from '@/platform/shell/route-controllers';

import type { ImportQueueEntry } from '../-import.types';

import { importInboxQueryOptions } from '../-import.api';
import { getQueueProgressPercent, getQueueStatusText } from '../-import.helpers';
import { useImportQueueWorkflow } from '../-import.store';
import { FinishedCleanup } from './finished-cleanup';
import styles from './import-page.module.css';
import { fallbackImage, GearIcon, RefreshIcon, useInboxRefresh } from './import-shared';
import { SettingsDrawer } from './settings-drawer';

/**
 * The page shell: header, the client-side processing jobs, and whichever
 * child is showing (the inbox, or the matcher for one item). The header's
 * refresh re-reads the import folder; the gear opens the worker's settings,
 * which used to sit inline above the results and get scrolled past.
 */
export function ImportPage() {
  useReactPageShell('import');
  const { t } = useTranslation();
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [cleanupOpen, setCleanupOpen] = useState(false);
  const inbox = useQuery(importInboxQueryOptions());
  const { refresh, refreshing } = useInboxRefresh();

  return (
    <>
      <PageFrame id="import-page" data-testid="import-page">
        <PageHeader
          title={t('import.page.title', { defaultValue: 'Import' })}
          subtitle={t('import.page.subtitle', {
            defaultValue: 'What is in your import folder, and what to do about it',
          })}
          actions={
            <>
              <Button
                variant="secondary"
                title={t('import.page.refreshTitle', { defaultValue: 'Re-read the import folder' })}
                aria-busy={refreshing || inbox.isFetching}
                disabled={refreshing}
                onClick={refresh}
              >
                <RefreshIcon />
                {refreshing
                  ? t('import.page.refreshing', { defaultValue: 'Refreshing…' })
                  : t('import.page.refresh', { defaultValue: 'Refresh' })}
              </Button>
              <button
                type="button"
                className={styles.iconButton}
                id="import-page-settings"
                title={t('import.page.settings', { defaultValue: 'Auto-import settings' })}
                aria-label={t('import.page.settings', { defaultValue: 'Auto-import settings' })}
                onClick={() => setSettingsOpen(true)}
              >
                <GearIcon />
              </button>
            </>
          }
        />
        <ImportJobs />
        <Outlet />
      </PageFrame>
      <SettingsDrawer
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        onCleanup={() => {
          setSettingsOpen(false);
          setCleanupOpen(true);
        }}
      />
      <FinishedCleanup open={cleanupOpen} onOpenChange={setCleanupOpen} />
    </>
  );
}

/** Imports the page itself is running (the matcher's "Import N tracks"). */
function ImportJobs() {
  const { t } = useTranslation();
  const { clearFinishedJobs, queue } = useImportQueueWorkflow();
  if (queue.length === 0) return null;
  const hasFinished = queue.some((entry) => entry.status !== 'running');

  return (
    <section
      className={styles.jobs}
      id="import-page-queue"
      aria-label={t('import.jobs.aria', { defaultValue: 'Imports in progress' })}
    >
      <div className={styles.jobsHead}>
        <span className={styles.paneTitle}>
          {t('import.jobs.title', { defaultValue: 'Importing' })}
        </span>
        {hasFinished ? (
          <Button
            variant="ghost"
            size="sm"
            id="import-page-queue-clear"
            onClick={clearFinishedJobs}
          >
            {t('import.jobs.clearFinished', { defaultValue: 'Clear finished' })}
          </Button>
        ) : null}
      </div>
      {queue.map((entry) => (
        <ImportJob key={entry.id} entry={entry} />
      ))}
    </section>
  );
}

function ImportJob({ entry }: { entry: ImportQueueEntry }) {
  const { t } = useTranslation();
  const failed = entry.status === 'error' || (entry.status === 'done' && entry.errors.length > 0);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detailFilter, setDetailFilter] = useState<string>('all');
  const dispositions = entry.dispositions ?? [];
  const filtered =
    detailFilter === 'all' ? dispositions : dispositions.filter((d) => d.decision === detailFilter);
  const filterOptions = ['all', ...Array.from(new Set(dispositions.map((d) => d.decision)))];
  return (
    <div className={styles.job}>
      {entry.imageUrl ? (
        <img className={styles.jobArt} src={entry.imageUrl} alt="" onError={fallbackImage} />
      ) : (
        <div className={styles.jobArt} />
      )}
      <div className={styles.jobBody}>
        <div className={styles.jobTitle}>{entry.label}</div>
        <div className={styles.jobDetail}>{entry.sublabel}</div>
        {entry.blockedByMediaServer ? (
          <ul className={styles.jobErrors}>
            <li title={entry.errors[0]}>
              {entry.errors[0]}{' '}
              <a href="/settings">
                {t('import.jobs.goToSettings', { defaultValue: 'Go to Settings' })}
              </a>
            </li>
          </ul>
        ) : entry.errors.length > 0 ? (
          <ul className={styles.jobErrors}>
            {entry.errors.map((err, i) => (
              <li key={i} title={err}>
                {err}
              </li>
            ))}
          </ul>
        ) : null}
        {dispositions.length > 0 ? (
          <div>
            <button
              type="button"
              className={styles.jobDetailToggle}
              onClick={() => setDetailOpen((open) => !open)}
              aria-expanded={detailOpen}
            >
              {detailOpen
                ? t('import.jobs.hideDetails', { defaultValue: 'Hide track details' })
                : t('import.jobs.showDetails', {
                    n: dispositions.length,
                    defaultValue: 'Show track details ({{n}})',
                  })}
            </button>
            {detailOpen ? (
              <div className={styles.jobDetailList}>
                <div
                  className={styles.jobDetailFilters}
                  role="group"
                  aria-label={t('import.jobs.filterAria', {
                    defaultValue: 'Filter tracks by outcome',
                  })}
                >
                  {filterOptions.map((option) => (
                    <button
                      key={option}
                      type="button"
                      className={clsx(styles.jobDetailFilter, {
                        [styles.active]: detailFilter === option,
                      })}
                      onClick={() => setDetailFilter(option)}
                    >
                      {option === 'all'
                        ? t('import.jobs.filterAll', { defaultValue: 'All' })
                        : dispositionLabel(option, t)}
                    </button>
                  ))}
                </div>
                <ul>
                  {filtered.map((d, i) => (
                    <li key={i} className={styles.jobDetailRow} title={d.reason}>
                      <span className={clsx(styles.jobDetailBadge, styles[`badge_${d.decision}`])}>
                        {dispositionLabel(d.decision, t)}
                      </span>
                      <span className={styles.jobDetailTrack}>{d.track_name}</span>
                      <span className={styles.jobDetailFile}>{d.file_name}</span>
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        ) : null}
      </div>
      <div className={styles.jobSide}>
        <div className={styles.progress}>
          <div
            className={styles.progressFill}
            style={{ width: `${getQueueProgressPercent(entry)}%` }}
          />
        </div>
        <div
          className={clsx(styles.jobStatus, {
            [styles.error]: failed,
            [styles.done]: entry.status === 'done' && !failed,
          })}
        >
          {getQueueStatusText(entry, t)}
        </div>
      </div>
    </div>
  );
}

function dispositionLabel(decision: string, t: TFunction = i18nT): string {
  switch (decision) {
    case 'imported':
      return t('import.jobs.disposition.imported', { defaultValue: 'Imported' });
    case 'skipped_owned':
      return t('import.jobs.disposition.alreadyOwned', { defaultValue: 'Already owned' });
    case 'upgraded':
      return t('import.jobs.disposition.upgraded', { defaultValue: 'Upgraded' });
    case 'error':
      return t('import.jobs.disposition.failed', { defaultValue: 'Failed' });
    default:
      return decision;
  }
}
