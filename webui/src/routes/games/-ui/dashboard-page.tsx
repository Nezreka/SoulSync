/**
 * The games dashboard: one card per system with its completeness and
 * counts, the recent imports, and the import action (scan a folder,
 * file whatever verifies against the DATs).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';

import {
  fetchGamesDashboard,
  fetchGamesSetup,
  importGamesFolder,
  startGameSession,
} from '../-games.api';
import { completenessPct } from '../-games.format';
import styles from './games.module.css';

function ImportPanel() {
  const queryClient = useQueryClient();
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  const [folder, setFolder] = useState('');
  // An import matches against ONE system's DAT — there is no
  // auto-detection — so the picker always names a system outright,
  // starting at SNES.
  const [system, setSystem] = useState('snes');
  const systems = setup.data?.dat.systems ?? [];
  const systemOptions = systems.some((entry) => entry.code === 'snes')
    ? systems
    : [{ code: 'snes', name: 'SNES' }, ...systems];

  const run = useMutation({
    mutationFn: () => importGamesFolder(folder.trim(), system),
    onSuccess: (report) => {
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

  return (
    <section className={styles.fieldGroup}>
      <h3 className={styles.fieldGroupTitle}>Import roms</h3>
      <p className={styles.fieldGroupSub}>
        Point at a folder of rom files. Each file is hashed and matched against the DAT catalog —
        only exact, verified matches are filed into the library.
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
  );
}

export function GamesDashboardPage() {
  const navigate = useNavigate();
  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const data = dashboard.data;

  const resumeMut = useMutation({
    mutationFn: (gameId: number) =>
      startGameSession({ game_id: gameId, client_kind: 'desktop', instant_resume: true }),
    onSuccess: (res) => {
      if (res.toast) window.showToast?.(res.toast, 'info');
      void navigate({ to: '/games/play/$sessionId', params: { sessionId: res.session.id } });
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error
          ? err.message
          : 'Could not resume game — check Cores and BIOS in Settings.',
        'error',
      );
    },
  });

  return (
    <PageFrame>
      <PageHeader
        title="Games"
        subtitle={
          data
            ? `${data.totals.owned_games.toLocaleString()} of ${data.totals.games.toLocaleString()} games fully owned`
            : undefined
        }
      />
      <div className={styles.page}>
        {dashboard.isPending ? (
          <Skeleton style={{ height: 180, borderRadius: 14 }} />
        ) : !data || data.systems.length === 0 ? (
          <p className={styles.empty}>
            No game catalogs are loaded yet. The DAT catalogs ship with SoulSync — once one is
            present its systems appear here.
          </p>
        ) : (
          <div className={styles.systemGrid}>
            {data.systems.map((system) => (
              <article key={system.code} className={styles.systemCard}>
                <h3 className={styles.systemName}>{system.name}</h3>
                <span className={styles.systemPct}>{completenessPct(system.completeness)}</span>
                <div className={styles.bar} aria-hidden="true">
                  <div
                    className={styles.barFill}
                    style={{ width: `${Math.round(system.completeness * 100)}%` }}
                  />
                </div>
                <p className={styles.systemMeta}>
                  {system.owned_games.toLocaleString()} of {system.games.toLocaleString()} games
                  owned
                  {system.partial_games > 0
                    ? ` · ${system.partial_games.toLocaleString()} partial`
                    : ''}
                  <br />
                  {system.roms.toLocaleString()} roms in the catalog
                </p>
              </article>
            ))}
          </div>
        )}

        {data && data.bios_warnings && data.bios_warnings.length > 0 ? (
          <div className={styles.warningBanner}>
            Missing or unverified BIOS for{' '}
            <b>{data.bios_warnings.map((w) => w.system_name).join(', ')}</b>.{' '}
            <Link to="/games/settings">Open BIOS checklist</Link>
          </div>
        ) : null}

        {data && data.watching_now && data.watching_now.length > 0 ? (
          <>
            <h2 className={styles.sectionTitle}>Watching now</h2>
            <ul className={styles.recentList}>
              {data.watching_now.map((sess) => (
                <li key={sess.id} className={styles.recentRow}>
                  <span className={styles.recentGame}>
                    {sess.game_name} · <Badge tone="success">{sess.state}</Badge>
                  </span>
                  <div className={styles.actionRow}>
                    <span className={styles.recentMeta}>
                      {sess.viewer_count} watching · CPU {sess.cpu_cost_pct}%
                    </span>
                    <Link
                      className={styles.buttonPlain}
                      to="/games/watch/$sessionId"
                      params={{ sessionId: sess.id }}
                    >
                      Watch
                    </Link>
                    <Link
                      className={styles.button}
                      to="/games/play/$sessionId"
                      params={{ sessionId: sess.id }}
                    >
                      Open
                    </Link>
                  </div>
                </li>
              ))}
            </ul>
          </>
        ) : null}

        {data && data.continue_playing && data.continue_playing.length > 0 ? (
          <>
            <h2 className={styles.sectionTitle}>Continue playing</h2>
            <ul className={styles.recentList}>
              {data.continue_playing.map((entry) => (
                <li key={entry.game_id} className={styles.recentRow}>
                  <Link
                    className={styles.recentGame}
                    to="/games/library/$gameId"
                    params={{ gameId: String(entry.game_id) }}
                  >
                    {entry.game_name}
                  </Link>
                  <div className={styles.actionRow}>
                    <span className={styles.recentMeta}>
                      {entry.system.toUpperCase()}
                      {entry.has_instant_resume ? ' · Instant Resume ready' : ' · Battery save'}
                    </span>
                    <button
                      className={styles.button}
                      type="button"
                      disabled={resumeMut.isPending}
                      onClick={() => resumeMut.mutate(entry.game_id)}
                    >
                      Continue
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </>
        ) : null}

        {data && (data.wishlist || data.downloads || data.server_load) ? (
          <div className={styles.summaryStrip}>
            <div className={styles.summaryStats}>
              {data.wishlist ? (
                <span>
                  Wishlist: <b>{data.wishlist.wanted + data.wishlist.not_found}</b> wanted
                  {data.wishlist.downloading ? ` · ${data.wishlist.downloading} downloading` : ''}
                </span>
              ) : null}
              {data.downloads ? (
                <span>
                  Downloads: <b>{data.downloads.active}</b> active ·{' '}
                  <b>{data.downloads.verifications_passed}</b> verified
                  {data.downloads.verifications_failed
                    ? ` · ${data.downloads.verifications_failed} hash failed`
                    : ''}
                </span>
              ) : null}
              {data.server_load ? (
                <span>
                  Sessions: <b>{data.server_load.active_sessions}</b>/
                  {data.server_load.max_concurrent_sessions} · CPU{' '}
                  <b>{data.server_load.cpu_load_pct}%</b>
                </span>
              ) : null}
            </div>
            <div className={styles.actionRow}>
              <Link className={styles.buttonPlain} to="/games/wishlist">
                Open wishlist
              </Link>
              <Link
                className={styles.buttonPlain}
                to="/active-downloads"
                search={{ media: 'games' }}
              >
                Games downloads
              </Link>
            </div>
          </div>
        ) : null}

        <h2 className={styles.sectionTitle}>Recently imported</h2>
        {dashboard.isPending ? (
          <Skeleton style={{ height: 90, borderRadius: 14 }} />
        ) : !data || data.recently_imported.length === 0 ? (
          <p className={styles.empty}>Nothing imported yet.</p>
        ) : (
          <ul className={styles.recentList}>
            {data.recently_imported.map((entry) => (
              <li key={entry.id} className={styles.recentRow}>
                <Link
                  className={styles.recentGame}
                  to="/games/library/$gameId"
                  params={{ gameId: String(entry.game_id) }}
                >
                  {entry.game_name}
                </Link>
                <span className={styles.recentMeta}>
                  {entry.system.toUpperCase()} · {entry.rom_name}
                </span>
              </li>
            ))}
          </ul>
        )}

        <ImportPanel />
      </div>
    </PageFrame>
  );
}
