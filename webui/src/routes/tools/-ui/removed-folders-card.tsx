/**
 * Removed Library Folders (#2827): for a music folder taken out before
 * Settings asked about it.
 *
 * Find lists the folders the library's records still point into that aren't
 * in Settings any more and aren't on disk. Check on one counts what's still
 * there, what has a copy in your other libraries and which wanted songs would
 * be looked for again, then asks before marking anything missing
 * (reviewRemovedFolder, the same flow Settings uses).
 */

import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { RemovedFolder, RemovedFolderState } from '../-removed-folders.api';

import { fetchRemovedFolders, reviewRemovedFolder } from '../-removed-folders.api';
import styles from './file-locations-card.module.css';
import { ToolCard, ToolProgress } from './tool-card';

const files = (n: number) =>
  i18nT('tools.removedFolders.files', {
    count: n,
    formatted: n.toLocaleString(),
    defaultValue_one: '{{formatted}} file',
    defaultValue_other: '{{formatted}} files',
  });
const songs = (n: number) =>
  i18nT('tools.removedFolders.songs', {
    count: n,
    formatted: n.toLocaleString(),
    defaultValue_one: '{{formatted}} song',
    defaultValue_other: '{{formatted}} songs',
  });

export function RemovedFoldersCard() {
  const { t } = useTranslation();
  const [folders, setFolders] = useState<RemovedFolder[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<RemovedFolderState | null>(null);

  const find = async () => {
    setBusy(true);
    try {
      const found = await fetchRemovedFolders();
      if (found === null)
        window.showToast?.(
          i18nT('tools.removedFolders.toast.findError', {
            defaultValue: 'Could not look for removed folders',
          }),
          'error',
        );
      else setFolders(found);
    } finally {
      setBusy(false);
    }
  };

  const check = async (folder: RemovedFolder) => {
    setBusy(true);
    try {
      const done = await reviewRemovedFolder(folder.root, setJob);
      if (done) setFolders(await fetchRemovedFolders());
    } finally {
      setBusy(false);
      setJob(null);
    }
  };

  const running = job?.status === 'running';
  const phase = running
    ? job.action === 'reconcile'
      ? t('tools.removedFolders.phase.marking', {
          defaultValue: 'Marking files under {{root}} missing…',
          root: job.root,
        })
      : t('tools.removedFolders.phase.checking', {
          defaultValue: 'Checking {{root}}…',
          root: job.root,
        })
    : folders === null
      ? t('tools.removedFolders.phase.ready', { defaultValue: 'Ready to look' })
      : folders.length
        ? t('tools.removedFolders.phase.found', {
            count: folders.length,
            defaultValue_one: '{{count}} removed folder found',
            defaultValue_other: '{{count}} removed folders found',
          })
        : t('tools.removedFolders.phase.none', {
            defaultValue: 'No removed folders with live records',
          });

  return (
    <ToolCard
      id="removed-folders-card"
      icon="block"
      title={t('tools.removedFolders.title', { defaultValue: 'Removed Library Folders' })}
      info={t('tools.removedFolders.info', {
        defaultValue:
          'Took a music folder out of SoulSync, your media server and your docker mount? Its songs stay in your library until you say the folder is gone on purpose, because an unplugged drive looks the same. This finds those folders, shows what would change, and marks the files that are really gone as missing. Files elsewhere are found, songs you still have elsewhere keep that copy, and nothing on disk is touched.',
      })}
      stats={[
        {
          label: t('tools.removedFolders.stats.folders', { defaultValue: 'Folders:' }),
          value: folders ? folders.length : '—',
        },
        {
          label: t('tools.removedFolders.stats.files', { defaultValue: 'Files:' }),
          value: folders ? folders.reduce((sum, f) => sum + f.files, 0) : '—',
        },
      ]}
      controls={
        <button type="button" id="removed-folders-find" disabled={busy} onClick={() => void find()}>
          {t('tools.removedFolders.button.find', { defaultValue: 'Find Removed Folders' })}
        </button>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={
            running && job.total
              ? t('tools.removedFolders.progress.details', {
                  checked: job.checked.toLocaleString(),
                  files: files(job.total),
                  defaultValue: '{{checked}} / {{files}}',
                })
              : ''
          }
          percent={running && job.total ? (job.checked / job.total) * 100 : 0}
          phaseId="removed-folders-phase"
          barId="removed-folders-bar"
          detailsId="removed-folders-details"
        />
      }
    >
      {folders && folders.length > 0 ? (
        <ul
          className={styles.runs}
          aria-label={t('tools.removedFolders.aria.removedFolders', {
            defaultValue: 'Removed folders',
          })}
        >
          {folders.map((folder) => (
            <li key={folder.root} className={styles.group}>
              <span className={styles.run}>
                <span>
                  <strong>{folder.root}</strong>
                  <span className={styles.roots}>
                    {' '}
                    {files(folder.files)}, {songs(folder.tracks)}
                  </span>
                </span>
                <button type="button" disabled={busy} onClick={() => void check(folder)}>
                  {t('tools.removedFolders.button.check', { defaultValue: 'Check' })}
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </ToolCard>
  );
}
