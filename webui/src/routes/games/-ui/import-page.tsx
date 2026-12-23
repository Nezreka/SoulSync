/**
 * Games Import page (/games/import).
 *
 * Parity with Music (/import) and Video Import:
 *   - PageHeader with Refresh + Settings gear link to Settings → Library → Folders → Games
 *   - Status strip showing library folder readiness, DAT catalog counts, and unverified queue
 *   - Staging & Dry-Run Hash Scan toolbar: automatic detection or a specific catalog,
 *     Preview scan (read-only DAT checksum verification), and Import verified primary button
 *   - Filterable file verdict inbox (All, Verified, Already owned, Skipped / Unverified, Failed)
 *   - Needs Attention queue backed by game_unverified_files with Wishlist & Dismiss actions
 *   - Two ways in, chosen first (#2768): organize new games into a writable library
 *     (the scan + import above), or connect an existing collection where it sits
 *     (collection-setup.tsx, step by step). A running index job shows on page entry
 *     with its progress and controls, without starting anything (#2766)
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useEffect, useMemo, useRef, useState } from 'react';

import { Button, OptionCard, OptionCardGroup } from '@/components/form/form';
import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Notice, Skeleton } from '@/components/primitives';

import type { GamesScanJob } from '../-games.api';
import type {
  GamesImportReport,
  GamesImportScanItem,
  GamesImportScanPreview,
} from '../-games.types';

import {
  addGameToWishlist,
  deleteGamesUnverifiedFile,
  fetchGamesDashboard,
  fetchGamesSetup,
  fetchGamesUnverifiedFiles,
  importGamesFolder,
  scanGamesImportFolder,
  syncGamesDat,
} from '../-games.api';
import { formatBytes } from '../-games.format';
import { CollectionSetup } from './collection-setup';
import styles from './games-import.module.css';
import { ImportMatch } from './import-match';
import { IndexJobPanel } from './index-job-panel';
import { useActiveGamesJobs } from './use-games-jobs';

type ImportMode = 'organize' | 'connect';
const MODE_KEY = 'games.import.mode';
const ROWS = 100;

function savedMode(): ImportMode | null {
  try {
    const v = window.localStorage.getItem(MODE_KEY);
    return v === 'organize' || v === 'connect' ? v : null;
  } catch {
    return null;
  }
}

type InboxFilter = 'all' | 'verified' | 'already_owned' | 'skipped' | 'failed';

const DEFAULT_SYSTEMS: Array<{ code: string; name: string }> = [
  { code: 'snes', name: 'Super Nintendo' },
  { code: 'nes', name: 'Nintendo Entertainment System' },
  { code: 'n64', name: 'Nintendo 64' },
  { code: 'gba', name: 'Game Boy Advance' },
  { code: 'gbc', name: 'Game Boy Color' },
  { code: 'gb', name: 'Game Boy' },
  { code: 'nds', name: 'Nintendo DS' },
  { code: 'gamecube', name: 'Nintendo GameCube' },
  { code: 'genesis', name: 'Sega Genesis / Mega Drive' },
  { code: 'dreamcast', name: 'Sega Dreamcast' },
  { code: 'saturn', name: 'Sega Saturn' },
  { code: 'segacd', name: 'Sega CD' },
  { code: 'psx', name: 'Sony PlayStation' },
  { code: 'ps2', name: 'Sony PlayStation 2' },
  { code: 'ps3', name: 'Sony PlayStation 3' },
  { code: 'psp', name: 'PlayStation Portable' },
  { code: 'xbox', name: 'Microsoft Xbox' },
  { code: 'xbox360', name: 'Microsoft Xbox 360' },
];

function RefreshIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <polyline points="23 4 23 10 17 10" />
      <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
    </svg>
  );
}

function GearIcon() {
  return (
    <svg
      width="15"
      height="15"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="3" />
      <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.604.852.997 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
    </svg>
  );
}

function FolderIcon() {
  return (
    <svg
      width="14"
      height="14"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d="M22 19a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h5l2 3h9a2 2 0 0 1 2 2z" />
    </svg>
  );
}

export function scanStatusBadge(status: GamesImportScanItem['status']): {
  label: string;
  tone: 'success' | 'warning' | 'danger' | 'neutral';
} {
  switch (status) {
    case 'addon':
      return { label: 'Add-on', tone: 'success' };
    case 'verified':
      return { label: 'Verified match', tone: 'success' };
    case 'sheet':
      // a .cue whose tracks all verified: it files beside them
      return { label: 'Goes with its tracks', tone: 'success' };
    case 'already_owned':
      return { label: 'Already owned', tone: 'neutral' };
    case 'bad_dump':
      return { label: 'Different copy', tone: 'warning' };
    case 'hack':
      return { label: 'ROM hack', tone: 'warning' };
    case 'translation':
      return { label: 'Translation', tone: 'warning' };
    case 'trained':
      return { label: 'Trained', tone: 'warning' };
    default:
      return { label: 'Needs review', tone: 'warning' };
  }
}

export function GamesImportPage() {
  const queryClient = useQueryClient();
  const [folder, setFolder] = useState('');
  const [customFolderOpen, setCustomFolderOpen] = useState(false);
  const [system, setSystem] = useState('auto');
  const [filter, setFilter] = useState<InboxFilter>('all');
  const [scanPreview, setScanPreview] = useState<GamesImportScanPreview | null>(null);
  const [importReport, setImportReport] = useState<GamesImportReport | null>(null);
  const [mode, setModeState] = useState<ImportMode | null>(savedMode);
  const [focusCollection, setFocusCollection] = useState<{ id: number; at: number } | null>(null);
  const setMode = (next: ImportMode) => {
    setModeState(next);
    try {
      window.localStorage.setItem(MODE_KEY, next);
    } catch {
      /* private mode: the choice lasts this visit */
    }
  };
  // a running (or paused) index job is shown on entry, whatever the mode (#2766)
  const activeJobs = useActiveGamesJobs('index');

  const setup = useQuery({
    queryKey: ['games', 'setup'],
    queryFn: fetchGamesSetup,
  });

  const configuredImportFolder = setup.data?.folders.import_folder ?? '';
  const activeFolder =
    configuredImportFolder && !customFolderOpen ? configuredImportFolder : folder.trim();

  const dashboard = useQuery({
    queryKey: ['games', 'dashboard'],
    queryFn: fetchGamesDashboard,
  });

  const unverified = useQuery({
    queryKey: ['games', 'import', 'unverified'],
    queryFn: () => fetchGamesUnverifiedFiles(),
  });

  // the scan runs on the server; this follows it (#2736)
  const [scanJob, setScanJob] = useState<GamesScanJob | null>(null);
  const scanAbort = useRef<AbortController | null>(null);
  const scanStop = useRef<AbortController | null>(null);
  // leaving the page stops following the scan; it keeps running on the server
  useEffect(() => () => scanStop.current?.abort(), []);
  const scanMut = useMutation({
    mutationFn: (override?: {
      folder: string;
      system: string;
      silent?: boolean;
      afterImport?: boolean;
    }) => {
      scanStop.current?.abort();
      const ctl = new AbortController();
      const stop = new AbortController();
      scanAbort.current = ctl;
      scanStop.current = stop;
      setScanJob(null);
      return scanGamesImportFolder(override?.folder ?? activeFolder, override?.system ?? system, {
        // opening the page joins a running scan or shows one that just finished
        reuse: Boolean(override?.silent),
        onProgress: (job) => {
          if (!ctl.signal.aborted && !stop.signal.aborted) setScanJob(job);
        },
        signal: ctl.signal,
        stop: stop.signal,
      });
    },
    onSettled: () => setScanJob(null),
    onSuccess: (preview, vars) => {
      setScanPreview(preview);
      if (!vars?.afterImport) setImportReport(null);
      setFilter('all');
      if (!vars?.silent) {
        window.showToast?.(
          `Scanned ${preview.counts.total} file(s): ${preview.counts.verified + (preview.counts.addon ?? 0)} ready to file.`,
          'info',
        );
      }
    },
  });

  // Automatically read the configured Import folder (just like Music & Video Import)
  // whenever the page opens or the user switches console systems.
  useEffect(() => {
    if (mode !== 'organize' || !configuredImportFolder || customFolderOpen) return;
    scanMut.mutate({ folder: configuredImportFolder, system, silent: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [mode, configuredImportFolder, customFolderOpen, system]);

  const importMut = useMutation({
    mutationFn: () => importGamesFolder(activeFolder, system),
    onSuccess: (report) => {
      setImportReport(report);
      setScanPreview(null);
      if (report.counts.skipped)
        scanMut.mutate({ folder: activeFolder, system, afterImport: true });
      setFilter('all');
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Imported ${report.counts.imported} game file(s).`,
        report.counts.imported > 0 ? 'success' : 'info',
      );
    },
  });

  const syncDatMut = useMutation({
    mutationFn: (force: boolean) => syncGamesDat(system, force),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const entry = res.systems[0];
      window.showToast?.(
        entry?.games
          ? `${entry.system.toUpperCase()} DAT ready (${entry.games.toLocaleString()} titles).`
          : `DAT catalog synced for ${system.toUpperCase()}.`,
        'success',
      );
      if (activeFolder) {
        scanMut.mutate({ folder: activeFolder, system });
      }
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : `Could not sync ${system.toUpperCase()} DAT catalog.`,
        'error',
      );
    },
  });

  const dismissUnverifiedMut = useMutation({
    mutationFn: (id: number) => deleteGamesUnverifiedFile(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'import', 'unverified'] });
      window.showToast?.('Dismissed unverified entry.', 'info');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const wishlistFromUnverifiedMut = useMutation({
    mutationFn: (gameId: number) => addGameToWishlist({ game_id: gameId, search_now: false }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games', 'wishlist'] });
      window.showToast?.('Added game to Wishlist to find a verified DAT copy.', 'success');
    },
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
  });

  const systemOptions = useMemo(() => {
    const installed = dashboard.data?.systems ?? [];
    const merged = new Map<string, string>();
    for (const s of installed) merged.set(s.code, s.name);
    for (const s of DEFAULT_SYSTEMS) {
      if (!merged.has(s.code)) merged.set(s.code, s.name);
    }
    return Array.from(merged.entries()).map(([code, name]) => ({ code, name }));
  }, [dashboard.data]);

  // a folder of thousands drew them all, and again at every tick of a scan
  const [rowsShown, setRowsShown] = useState(ROWS);
  useEffect(() => setRowsShown(ROWS), [filter]);
  const filteredScanItems = useMemo(() => {
    const items = scanPreview?.items ?? [];
    if (filter === 'all') return items;
    if (filter === 'verified')
      return items.filter(
        (i) => i.status === 'verified' || i.status === 'addon' || i.status === 'sheet',
      );
    if (filter === 'already_owned') return items.filter((i) => i.status === 'already_owned');
    if (filter === 'skipped') {
      return items.filter(
        (i) =>
          i.status !== 'verified' &&
          i.status !== 'addon' &&
          i.status !== 'sheet' &&
          i.status !== 'already_owned',
      );
    }
    return [];
  }, [scanPreview, filter]);

  const reportRows = useMemo(() => {
    if (!importReport) return [];
    const out: Array<{
      key: string;
      bucket: 'verified' | 'already_owned' | 'skipped' | 'failed';
      badgeLabel: string;
      tone: 'success' | 'neutral' | 'warning' | 'danger';
      title: string;
      sub: string;
    }> = [];
    for (const row of importReport.imported) {
      out.push({
        key: `imp-${row.filed_as}`,
        bucket: 'verified',
        badgeLabel: 'Filed & verified',
        tone: 'success',
        title: row.filed_as.split(/[/\\]/).pop() || row.filed_as,
        sub: `From ${row.source.split(/[/\\]/).pop() || row.source}`,
      });
    }
    for (const dest of importReport.already_present) {
      out.push({
        key: `own-${dest}`,
        bucket: 'already_owned',
        badgeLabel: 'Already owned',
        tone: 'neutral',
        title: dest.split(/[/\\]/).pop() || dest,
        sub: 'Already verified in your library',
      });
    }
    for (const skip of importReport.skipped) {
      out.push({
        key: `skip-${skip.source}-${skip.entry}`,
        bucket: 'skipped',
        badgeLabel: skip.status.replace(/_/g, ' '),
        tone: skip.status === 'bad_dump' || skip.status === 'unknown' ? 'danger' : 'warning',
        title: skip.entry || skip.source.split(/[/\\]/).pop() || skip.source,
        sub: skip.reason,
      });
    }
    for (const fail of importReport.failed) {
      out.push({
        key: `fail-${fail.source}-${fail.entry}`,
        bucket: 'failed',
        badgeLabel: 'Failed',
        tone: 'danger',
        title: fail.entry || fail.source.split(/[/\\]/).pop() || fail.source,
        sub: fail.error || fail.reason,
      });
    }
    return out;
  }, [importReport]);

  const visibleReportRows = useMemo(() => {
    if (filter === 'all') return reportRows;
    return reportRows.filter((r) => r.bucket === filter);
  }, [reportRows, filter]);

  const libraryReady = Boolean(setup.data?.folders.library_folder);
  const unverifiedItems = unverified.data?.items ?? [];
  const totalSystems = dashboard.data?.systems.length ?? 0;
  const totalCatalogGames = dashboard.data?.totals.games ?? 0;
  const busy = scanMut.isPending || importMut.isPending;

  const skippedScanCount = scanPreview
    ? scanPreview.counts.bad_dump +
      scanPreview.counts.hack +
      scanPreview.counts.translation +
      scanPreview.counts.trained +
      scanPreview.counts.unknown
    : 0;

  return (
    <PageFrame id="games-import-page">
      <PageHeader
        title="Import"
        subtitle="What is in your ROM import folder, verified against No-Intro & Redump DAT catalogs."
        actions={
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <Button
              size="sm"
              variant="secondary"
              disabled={syncDatMut.isPending || system === 'auto'}
              title={`Download or refresh the No-Intro / Redump DAT catalog for ${system.toUpperCase()}`}
              onClick={() => syncDatMut.mutate(true)}
            >
              {syncDatMut.isPending
                ? 'Syncing DAT…'
                : system === 'auto'
                  ? 'Select a system to sync'
                  : `Sync ${system.toUpperCase()} DAT`}
            </Button>
            <button
              type="button"
              className={styles.iconButton}
              title="Re-read the import folder"
              aria-label="Refresh"
              onClick={() => {
                void queryClient.invalidateQueries({ queryKey: ['games'] });
                if (activeFolder && mode === 'organize') {
                  scanMut.mutate({ folder: activeFolder, system });
                }
              }}
            >
              <RefreshIcon />
            </button>
            <Link
              to="/settings"
              search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
              className={styles.iconButton}
              title="Games folder settings"
              aria-label="Games import settings"
            >
              <GearIcon />
            </Link>
          </div>
        }
      />

      <div className={styles.stack}>
        <div className={styles.strip}>
          <span className={styles.stripPath}>
            <FolderIcon />
            {configuredImportFolder ? (
              <span>
                Import folder: <strong>{configuredImportFolder}</strong>{' '}
                <Link
                  to="/settings"
                  search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
                  style={{ marginLeft: 6 }}
                >
                  Change
                </Link>
              </span>
            ) : (
              <span>
                No Import folder set —{' '}
                <Link
                  to="/settings"
                  search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
                >
                  set it in Settings → Library → Folders
                </Link>
              </span>
            )}
          </span>
          <span className={styles.stripPath}>
            <FolderIcon />
            {libraryReady && setup.data?.folders.library_writable === false ? (
              <span>Library folder is read-only: SoulSync can preview, not file</span>
            ) : libraryReady ? (
              <span>Library ready</span>
            ) : (
              <span>
                No library folder —{' '}
                <Link
                  to="/settings"
                  search={{ media: 'games', tab: 'library', view: 'folders', kind: 'games' }}
                >
                  configure in Settings
                </Link>
              </span>
            )}
          </span>
          <span
            className={styles.stripStat}
            title="Every catalog on this server, all consoles. A multi-disc game counts once."
          >
            <strong>{totalCatalogGames.toLocaleString()}</strong> catalog titles in{' '}
            <strong>{totalSystems}</strong> console catalog{totalSystems === 1 ? '' : 's'}
          </span>
          <span className={styles.stripStat}>
            <strong>{unverifiedItems.length}</strong> unverified in queue
          </span>
        </div>

        {activeJobs.data?.jobs.length && mode !== 'connect'
          ? activeJobs.data.jobs.map((job) => (
              <IndexJobPanel
                key={job.job_id}
                job={job}
                compact
                onOpen={() => {
                  setMode('connect');
                  if (job.collection_id != null) {
                    setFocusCollection({ id: job.collection_id, at: Date.now() });
                  }
                }}
              />
            ))
          : null}

        <section className={styles.panel} aria-label="How to add games">
          <div className={styles.panelHead}>
            <h2 className={styles.panelTitle}>How do you want to add games?</h2>
            <p className={styles.panelSub}>
              You can use both: they work side by side, and you can switch at any time.
            </p>
          </div>
          <OptionCardGroup>
            <OptionCard
              selected={mode === 'organize'}
              onClick={() => setMode('organize')}
              title="Organize new games into my library"
              description="Move new games from the Import folder into your library. Review uncertain matches before you file them."
            />
            <OptionCard
              selected={mode === 'connect'}
              onClick={() => setMode('connect')}
              title="Use a collection where it sits"
              description="For a Batocera, RomM or EmulationStation folder kept by other apps. SoulSync records the verified games where they are and plays them from there. It only reads: a read-only mount is fine."
            />
          </OptionCardGroup>
        </section>

        {mode === 'organize' ? (
          <>
            <section className={styles.panel}>
              <div className={styles.panelHead}>
                <h2 className={styles.panelTitle}>
                  {configuredImportFolder && !customFolderOpen
                    ? 'Verify & import from your Import folder'
                    : 'Scan & verify a ROM folder'}
                </h2>
                <p className={styles.panelSub}>
                  Auto-detect checks all installed catalogs. Bulk import accepts only exact matches.{' '}
                  {configuredImportFolder && activeFolder === configuredImportFolder
                    ? 'New files move out of the Import folder after the library copy is checked.'
                    : 'Files from other folders are copied and the originals stay in place.'}{' '}
                  Review other games below and choose a match to import them as unverified.
                </p>
              </div>

              <form
                className={styles.formRow}
                onSubmit={(e) => {
                  e.preventDefault();
                  if (!activeFolder) return;
                  importMut.mutate();
                }}
              >
                {!configuredImportFolder || customFolderOpen ? (
                  <div className={styles.field}>
                    <label className={styles.fieldLabel} htmlFor="games-import-folder">
                      ROM folder path{' '}
                      {configuredImportFolder ? (
                        <button
                          type="button"
                          style={{
                            marginLeft: 8,
                            padding: 0,
                            border: 0,
                            background: 'none',
                            color: 'var(--accent-light)',
                            font: 'inherit',
                            fontSize: 12,
                            cursor: 'pointer',
                          }}
                          onClick={() => setCustomFolderOpen(false)}
                        >
                          Use configured Import folder
                        </button>
                      ) : null}
                    </label>
                    <input
                      id="games-import-folder"
                      className={styles.input}
                      type="text"
                      value={folder}
                      onChange={(e) => {
                        setFolder(e.target.value);
                        setScanPreview(null);
                      }}
                      placeholder="/path/to/roms"
                      aria-label="Folder to import from"
                    />
                  </div>
                ) : null}

                <div className={styles.field}>
                  <label className={styles.fieldLabel} htmlFor="games-import-system">
                    System
                  </label>
                  <select
                    id="games-import-system"
                    className={styles.select}
                    value={system}
                    onChange={(e) => {
                      setSystem(e.target.value);
                      setScanPreview(null);
                      setImportReport(null);
                    }}
                    aria-label="System"
                  >
                    <option value="auto">Auto-detect system</option>
                    {systemOptions.map((s) => (
                      <option key={s.code} value={s.code}>
                        {s.name} ({s.code.toUpperCase()})
                      </option>
                    ))}
                  </select>
                </div>

                <Button
                  type="button"
                  variant="secondary"
                  disabled={!activeFolder || busy || syncDatMut.isPending}
                  onClick={() => scanMut.mutate({ folder: activeFolder, system })}
                >
                  {scanMut.isPending ? 'Scanning…' : 'Preview scan'}
                </Button>

                <Button
                  type="submit"
                  variant="primary"
                  disabled={!activeFolder || busy || syncDatMut.isPending}
                >
                  {importMut.isPending ? 'Importing…' : 'Import'}
                </Button>
              </form>

              {configuredImportFolder && !customFolderOpen ? (
                <div style={{ marginTop: 8 }}>
                  <button
                    type="button"
                    style={{
                      padding: 0,
                      border: 0,
                      background: 'none',
                      color: 'var(--text-3)',
                      font: 'inherit',
                      fontSize: 12,
                      cursor: 'pointer',
                    }}
                    onClick={() => {
                      setFolder(configuredImportFolder);
                      setCustomFolderOpen(true);
                    }}
                  >
                    Scan a different folder instead…
                  </button>
                </div>
              ) : null}

              {scanMut.isError ? (
                <Notice tone="danger">
                  {scanMut.error instanceof Error ? scanMut.error.message : 'Folder scan failed.'}
                </Notice>
              ) : null}

              {importMut.isError ? (
                <Notice tone="danger">
                  {importMut.error instanceof Error
                    ? importMut.error.message
                    : 'ROM import failed.'}
                </Notice>
              ) : null}
            </section>

            {scanMut.isPending ? (
              <Notice tone="info">
                <span>
                  {scanJob
                    ? `${scanJob.phase}${
                        scanJob.total
                          ? `: ${scanJob.processed.toLocaleString()} of ${scanJob.total.toLocaleString()} files`
                          : ''
                      } · ${Math.round(scanJob.elapsed_s)}s`
                    : 'Starting the scan…'}{' '}
                  The scan keeps going if you leave this page; coming back picks it up.
                </span>{' '}
                <Button
                  type="button"
                  variant="secondary"
                  onClick={() => scanAbort.current?.abort()}
                >
                  Cancel scan
                </Button>
              </Notice>
            ) : null}
            {scanMut.isPending || importMut.isPending ? (
              <Skeleton style={{ height: 180, borderRadius: 12 }} />
            ) : null}

            {scanPreview ? (
              <section className={styles.stack}>
                <div className={styles.statsRow}>
                  <div className={styles.statCard}>
                    <span className={styles.statValue}>
                      {scanPreview.counts.verified + (scanPreview.counts.addon ?? 0)}
                    </span>
                    <span className={styles.statLabel}>
                      {scanPreview.counts.addon
                        ? 'Games and add-ons ready'
                        : 'Verified ready to file'}
                    </span>
                  </div>
                  <div className={styles.statCard}>
                    <span className={styles.statValue}>{scanPreview.counts.already_owned}</span>
                    <span className={styles.statLabel}>Already owned</span>
                  </div>
                  <div className={styles.statCard}>
                    <span className={styles.statValue}>{skippedScanCount}</span>
                    <span className={styles.statLabel}>Needs review</span>
                  </div>
                  <div className={styles.statCard}>
                    <span className={styles.statValue}>{scanPreview.counts.total}</span>
                    <span className={styles.statLabel}>Total entries scanned</span>
                  </div>
                </div>

                <div className={styles.toolbar}>
                  <div className={styles.pills} role="group" aria-label="Filter scan preview">
                    {(
                      [
                        ['all', 'All', scanPreview.counts.total],
                        [
                          'verified',
                          scanPreview.counts.addon ? 'Ready to file' : 'Verified',
                          scanPreview.counts.verified + (scanPreview.counts.addon ?? 0),
                        ],
                        ['already_owned', 'Already owned', scanPreview.counts.already_owned],
                        ['skipped', 'Needs review', skippedScanCount],
                      ] as Array<[InboxFilter, string, number]>
                    ).map(([key, label, count]) => (
                      <button
                        key={key}
                        type="button"
                        className={styles.pill}
                        aria-pressed={filter === key}
                        onClick={() => setFilter(key)}
                      >
                        {label}
                        <span className={styles.pillCount}>{count}</span>
                      </button>
                    ))}
                  </div>
                  {scanPreview.counts.verified + (scanPreview.counts.addon ?? 0) > 0 ? (
                    <Button
                      variant="primary"
                      disabled={importMut.isPending || !libraryReady}
                      onClick={() => importMut.mutate()}
                    >
                      {scanPreview.counts.addon
                        ? 'Import games and add-ons'
                        : 'File ' +
                          scanPreview.counts.verified +
                          ' verified ROM' +
                          (scanPreview.counts.verified === 1 ? '' : 's')}
                    </Button>
                  ) : null}
                </div>

                {filteredScanItems.length === 0 ? (
                  <div className={styles.empty}>
                    <h3 className={styles.emptyTitle}>Nothing in this filter</h3>
                    <p className={styles.emptySub}>
                      Switch filters above to inspect other scanned ROM entries.
                    </p>
                  </div>
                ) : (
                  <div className={styles.list}>
                    {filteredScanItems.slice(0, rowsShown).map((item, idx) => {
                      const badge =
                        item.relative_path && item.game_id
                          ? { label: 'Likely match', tone: 'warning' as const }
                          : scanStatusBadge(item.status);
                      const code = item.system ?? scanPreview.system;
                      return (
                        <div key={`${item.filename}-${item.entry}-${idx}`} className={styles.row}>
                          <Badge tone={badge.tone}>{badge.label}</Badge>
                          <div className={styles.rowMain}>
                            <div className={styles.rowTitle}>
                              {item.game_id != null && item.game_name ? (
                                <Link
                                  to="/games/$system/$titleId"
                                  params={{
                                    system: code,
                                    titleId: String(item.game_id),
                                  }}
                                  style={{ color: 'inherit', textDecoration: 'none' }}
                                >
                                  {item.game_name}
                                </Link>
                              ) : (
                                item.entry || item.filename
                              )}
                              {code !== 'auto' ? (
                                <Badge tone="neutral">
                                  {systemOptions.find((s) => s.code === code)?.name ??
                                    code.toUpperCase()}
                                </Badge>
                              ) : null}
                              {item.region ? <Badge tone="neutral">{item.region}</Badge> : null}
                              {item.header_stripped ? (
                                <Badge tone="neutral">512B header stripped</Badge>
                              ) : null}
                            </div>
                            <div className={styles.rowSub}>
                              <span>File: {item.relative_path || item.entry || item.filename}</span>
                              {item.size ? <span>· {formatBytes(item.size)}</span> : null}
                              <span>· {item.reason}</span>
                            </div>
                            {item.relative_path && item.sha1 ? (
                              <ImportMatch
                                key={item.relative_path + item.sha1}
                                item={item}
                                folder={activeFolder}
                                system={scanPreview.system}
                                systems={systemOptions}
                                disabled={busy || !libraryReady}
                                onDone={() => {
                                  void queryClient.invalidateQueries({ queryKey: ['games'] });
                                  scanMut.mutate({ folder: activeFolder, system });
                                }}
                              />
                            ) : null}
                          </div>
                          <div className={styles.rowActions}>
                            {item.sha1 ? (
                              <span className={styles.mono} title={`SHA-1: ${item.sha1}`}>
                                SHA1 {item.sha1.slice(0, 10)}
                              </span>
                            ) : null}
                          </div>
                        </div>
                      );
                    })}
                    {filteredScanItems.length > rowsShown ? (
                      <Button variant="ghost" onClick={() => setRowsShown((n) => n + ROWS)}>
                        Show more ({(filteredScanItems.length - rowsShown).toLocaleString()} left)
                      </Button>
                    ) : null}
                  </div>
                )}
              </section>
            ) : null}

            {importReport ? (
              <section className={styles.stack}>
                <Notice tone={importReport.counts.failed > 0 ? 'warning' : 'success'}>
                  Imported <strong>{importReport.counts.imported}</strong> game file(s) ·{' '}
                  <strong>{importReport.counts.already_present}</strong> already owned ·{' '}
                  <strong>{importReport.counts.skipped}</strong> skipped (unverified)
                  {importReport.moved ? <span> · {importReport.moved} originals moved</span> : null}
                  {importReport.warnings?.map((message) => (
                    <div key={message}>{message}</div>
                  ))}
                  {importReport.counts.failed > 0 ? (
                    <>
                      {' '}
                      · <strong>{importReport.counts.failed}</strong> failed
                    </>
                  ) : null}
                  .
                </Notice>

                <div className={styles.toolbar}>
                  <div className={styles.pills} role="group" aria-label="Filter import report">
                    {(
                      [
                        ['all', 'All', reportRows.length],
                        ['verified', 'Filed', importReport.counts.imported],
                        ['already_owned', 'Already owned', importReport.counts.already_present],
                        ['skipped', 'Skipped', importReport.counts.skipped],
                        ['failed', 'Failed', importReport.counts.failed],
                      ] as Array<[InboxFilter, string, number]>
                    ).map(([key, label, count]) => (
                      <button
                        key={key}
                        type="button"
                        className={styles.pill}
                        aria-pressed={filter === key}
                        onClick={() => setFilter(key)}
                      >
                        {label}
                        <span className={styles.pillCount}>{count}</span>
                      </button>
                    ))}
                  </div>
                </div>

                {visibleReportRows.length > 0 ? (
                  <div className={styles.list}>
                    {visibleReportRows.map((row) => (
                      <div key={row.key} className={styles.row}>
                        <Badge tone={row.tone}>{row.badgeLabel}</Badge>
                        <div className={styles.rowMain}>
                          <div className={styles.rowTitle}>{row.title}</div>
                          <div className={styles.rowSub}>{row.sub}</div>
                        </div>
                        <div className={styles.rowActions} />
                      </div>
                    ))}
                  </div>
                ) : null}
              </section>
            ) : null}
          </>
        ) : null}

        {mode === 'connect' ? (
          <section className={styles.panel}>
            <CollectionSetup
              defaultRoot={setup.data?.folders.library_folder ?? ''}
              focus={focusCollection}
            />
          </section>
        ) : null}

        <section className={styles.stack}>
          <div className={styles.panelHead}>
            <h2 className={styles.panelTitle}>Previously flagged files</h2>
            <p className={styles.panelSub}>
              These older reports are separate from your current scan. Use Preview scan above to
              match a file.
            </p>
          </div>

          {unverified.isPending ? (
            <Skeleton style={{ height: 100, borderRadius: 12 }} />
          ) : unverifiedItems.length === 0 ? (
            <div className={styles.empty}>
              <h3 className={styles.emptyTitle}>No previous reports</h3>
              <p className={styles.emptySub}>
                No loose or unverified ROM files need attention. Point the scanner above at any ROM
                folder to preview DAT hashes before filing.
              </p>
            </div>
          ) : (
            <div className={styles.list}>
              {unverifiedItems.map((item) => (
                <div key={item.id} className={styles.row}>
                  <Badge tone="warning">{item.system.toUpperCase()}</Badge>
                  <div className={styles.rowMain}>
                    <div className={styles.rowTitle}>
                      {item.filename || item.game_name || 'Unverified ROM'}
                      {item.game_name ? <Badge tone="neutral">{item.game_name}</Badge> : null}
                    </div>
                    <div className={styles.rowSub}>
                      {item.size ? <span>{formatBytes(item.size)}</span> : null}
                      {item.sha1 ? (
                        <span className={styles.mono}>SHA1 {item.sha1.slice(0, 10)}</span>
                      ) : null}
                      {item.reason ? <span>· {item.reason}</span> : null}
                    </div>
                  </div>
                  <div className={styles.rowActions}>
                    {item.game_id != null ? (
                      <Button
                        variant="secondary"
                        disabled={wishlistFromUnverifiedMut.isPending}
                        onClick={() => wishlistFromUnverifiedMut.mutate(item.game_id as number)}
                      >
                        Wishlist verified
                      </Button>
                    ) : null}
                    <Button
                      variant="ghost"
                      disabled={dismissUnverifiedMut.isPending}
                      onClick={() => dismissUnverifiedMut.mutate(item.id)}
                    >
                      Dismiss
                    </Button>
                  </div>
                </div>
              ))}
            </div>
          )}
        </section>
      </div>
    </PageFrame>
  );
}
