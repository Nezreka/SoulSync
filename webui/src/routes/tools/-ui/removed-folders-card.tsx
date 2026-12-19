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

import type { RemovedFolder, RemovedFolderState } from '../-removed-folders.api';

import { fetchRemovedFolders, reviewRemovedFolder } from '../-removed-folders.api';
import styles from './file-locations-card.module.css';
import { ToolCard, ToolProgress } from './tool-card';

const files = (n: number) => `${n.toLocaleString()} file${n === 1 ? '' : 's'}`;
const songs = (n: number) => `${n.toLocaleString()} song${n === 1 ? '' : 's'}`;

export function RemovedFoldersCard() {
  const [folders, setFolders] = useState<RemovedFolder[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [job, setJob] = useState<RemovedFolderState | null>(null);

  const find = async () => {
    setBusy(true);
    try {
      const found = await fetchRemovedFolders();
      if (found === null) window.showToast?.('Could not look for removed folders', 'error');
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
      ? `Marking files under ${job.root} missing…`
      : `Checking ${job.root}…`
    : folders === null
      ? 'Ready to look'
      : folders.length
        ? `${folders.length} removed folder${folders.length === 1 ? '' : 's'} found`
        : 'No removed folders with live records';

  return (
    <ToolCard
      id="removed-folders-card"
      icon="block"
      title="Removed Library Folders"
      info={
        <>
          Took a music folder out of SoulSync, your media server and your docker mount? Its songs
          stay in your library until you say the folder is gone on purpose, because an unplugged
          drive looks the same. This finds those folders, shows what would change, and marks the
          files that are really gone as missing. Files elsewhere are found, songs you still have
          elsewhere keep that copy, and nothing on disk is touched.
        </>
      }
      stats={[
        { label: 'Folders:', value: folders ? folders.length : '—' },
        {
          label: 'Files:',
          value: folders ? folders.reduce((sum, f) => sum + f.files, 0) : '—',
        },
      ]}
      controls={
        <button type="button" id="removed-folders-find" disabled={busy} onClick={() => void find()}>
          Find Removed Folders
        </button>
      }
      progress={
        <ToolProgress
          phase={phase}
          details={
            running && job.total ? `${job.checked.toLocaleString()} / ${files(job.total)}` : ''
          }
          percent={running && job.total ? (job.checked / job.total) * 100 : 0}
          phaseId="removed-folders-phase"
          barId="removed-folders-bar"
          detailsId="removed-folders-details"
        />
      }
    >
      {folders && folders.length > 0 ? (
        <ul className={styles.runs} aria-label="Removed folders">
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
                  Check
                </button>
              </span>
            </li>
          ))}
        </ul>
      ) : null}
    </ToolCard>
  );
}
