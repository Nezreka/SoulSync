/**
 * Games Import page (/games/import): mirrors Music's /import and Video's
 * /video-import as its own dedicated page instead of living on the dashboard.
 *
 * Scans a user-supplied folder against ONE explicit system's DAT catalog (no
 * auto-detection) and files only hash-verified dumps into the Games library.
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge } from '@/components/primitives';

import type { GamesImportReport } from '../-games.types';

import { fetchGamesSetup, importGamesFolder } from '../-games.api';
import styles from './games.module.css';

export function GamesImportPage() {
  const queryClient = useQueryClient();
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  const [folder, setFolder] = useState('');
  // An import matches against ONE system's DAT — there is no auto-detection —
  // so the picker always names a system outright, starting at SNES.
  const [system, setSystem] = useState('snes');
  const [lastReport, setLastReport] = useState<GamesImportReport | null>(null);

  const systems = setup.data?.dat.systems ?? [];
  const systemOptions = systems.some((entry) => entry.code === 'snes')
    ? systems
    : [{ code: 'snes', name: 'SNES' }, ...systems];

  const run = useMutation({
    mutationFn: () => importGamesFolder(folder.trim(), system),
    onSuccess: (report) => {
      setLastReport(report);
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Import finished: ${report.counts.imported} filed, ${report.counts.already_present} already present, ${report.counts.skipped + report.counts.failed} skipped.`,
        'success',
      );
    },
    onError: (error) => {
      window.showToast?.(
        error instanceof Error ? error.message : 'The import could not run.',
        'error',
      );
    },
  });

  const libraryFolder = setup.data?.folders.library_folder;

  return (
    <PageFrame>
      <PageHeader
        title="Import"
        subtitle="Hash-verify ROM files against the DAT catalog and file exact matches into your Games library."
      />
      <div className={styles.page}>
        {setup.data && !libraryFolder ? (
          <div className={styles.warningBanner}>
            No Games library folder is configured yet.{' '}
            <Link
              to="/settings"
              search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
            >
              Set Games library folder
            </Link>
          </div>
        ) : null}

        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>Import ROMs from folder</h3>
          <p className={styles.fieldGroupSub}>
            Point at a folder of ROM files and pick the system they belong to. Every file is hashed
            and matched against that system&apos;s DAT — bad dumps, hacks, and unverified files are
            never filed as verified copies.
          </p>
          <div className={styles.controls}>
            <input
              className={styles.searchInput}
              type="text"
              value={folder}
              onChange={(event) => setFolder(event.target.value)}
              placeholder="/path/to/roms"
              aria-label="Folder to import from"
            />
            <select
              className={styles.select}
              value={system}
              onChange={(event) => setSystem(event.target.value)}
              aria-label="System"
            >
              {systemOptions.map((entry) => (
                <option key={entry.code} value={entry.code}>
                  {entry.name}
                </option>
              ))}
            </select>
            <button
              className={styles.button}
              type="button"
              disabled={!folder.trim() || run.isPending}
              onClick={() => run.mutate()}
            >
              {run.isPending ? 'Importing…' : 'Import'}
            </button>
          </div>
        </section>

        {lastReport ? (
          <section className={styles.fieldGroup} aria-label="Import results">
            <h3 className={styles.fieldGroupTitle}>Last import result</h3>
            <div className={styles.summaryStats}>
              <span>
                Filed: <b>{lastReport.counts.imported}</b>
              </span>
              <span>
                Already owned: <b>{lastReport.counts.already_present}</b>
              </span>
              <span>
                Skipped: <b>{lastReport.counts.skipped}</b>
              </span>
              <span>
                Failed: <b>{lastReport.counts.failed}</b>
              </span>
            </div>

            {lastReport.imported.length > 0 ? (
              <ul className={styles.recentList}>
                {lastReport.imported.map((item, idx) => (
                  <li key={`${item.filed_as}-${idx}`} className={styles.recentRow}>
                    <span className={styles.recentGame}>{item.filed_as}</span>
                    <span className={styles.recentMeta}>
                      {item.source} · <Badge tone="success">Verified</Badge>
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}

            {lastReport.skipped.length > 0 ? (
              <ul className={styles.recentList}>
                {lastReport.skipped.map((item, idx) => (
                  <li key={`${item.entry}-${idx}`} className={styles.recentRow}>
                    <span className={styles.recentGame}>{item.entry || item.source}</span>
                    <span className={styles.recentMeta}>
                      {item.reason} · <Badge tone="warning">{item.status}</Badge>
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}

            {lastReport.failed.length > 0 ? (
              <ul className={styles.recentList}>
                {lastReport.failed.map((item, idx) => (
                  <li key={`${item.entry}-${idx}`} className={styles.recentRow}>
                    <span className={styles.recentGame}>{item.entry || item.source}</span>
                    <span className={styles.recentMeta}>
                      {item.error} · <Badge tone="danger">Failed</Badge>
                    </span>
                  </li>
                ))}
              </ul>
            ) : null}
          </section>
        ) : null}
      </div>
    </PageFrame>
  );
}
