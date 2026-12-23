/**
 * Games Tools (§4, §10, §12): Library Audit, 1G1R Collapser, Deduper,
 * Frontend Migration (EmulationStation / LaunchBox), LRPS2 Spike diagnostic,
 * and Client Capability Matrix (Desktop / Android / Roku).
 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import {
  fetchGames1G1R,
  fetchGamesAudit,
  fetchGamesClients,
  fetchGamesDashboard,
  fetchGamesDuplicates,
  fetchGamesLrps2Spike,
  gamesFileCheck,
  migrateGamesFrontend,
} from '../-games.api';
import styles from './games.module.css';

const PROBLEMS = [
  { kind: 'hash_drift', label: 'Changed since they were filed' },
  { kind: 'missing_on_disk', label: 'Not on the disk any more' },
  { kind: 'unreadable', label: "Can't be read" },
] as const;

/** Reads every game file again. The server does it by itself, so leaving the page is fine. */
function FileCheckSection() {
  const queryClient = useQueryClient();
  const queryKey = ['games', 'tools', 'file-check'];
  const check = useQuery({
    queryKey,
    queryFn: () => gamesFileCheck('get'),
    refetchInterval: (q) => (q.state.data?.status === 'running' ? 2000 : false),
  });
  const act = useMutation({
    mutationFn: (method: 'post' | 'delete') => gamesFileCheck(method),
    onSuccess: (data) => queryClient.setQueryData(queryKey, data),
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'That did not work.', 'error');
    },
  });
  const data = check.data;
  const running = data?.status === 'running';
  const result = running ? null : data?.result;
  return (
    <section className={styles.fieldGroup} data-games-file-check>
      <div className={styles.wishlistTitleRow}>
        <h3 className={styles.fieldGroupTitle}>Check every file</h3>
        {result ? (
          <Badge tone={result.healthy ? 'success' : 'danger'}>
            {result.healthy ? 'All good' : 'Problems found'}
          </Badge>
        ) : null}
      </div>
      <p className={styles.fieldGroupSub}>
        Reads each game again and compares it with what was filed. A big library takes hours; it
        carries on when you leave this page.
      </p>
      <div className={styles.controls}>
        <button
          className={styles.button}
          type="button"
          disabled={act.isPending || check.isPending}
          onClick={() => act.mutate(running ? 'delete' : 'post')}
        >
          {running ? 'Stop' : 'Check files'}
        </button>
        <span className={styles.recentMeta} aria-live="polite">
          {running
            ? data?.total
              ? `${(data.done ?? 0).toLocaleString()} of ${data.total.toLocaleString()} games`
              : 'Starting…'
            : data?.status === 'stopped'
              ? `Stopped after ${(data.done ?? 0).toLocaleString()} games`
              : data?.status === 'done'
                ? `${(data.done ?? 0).toLocaleString()} games checked`
                : (data?.error ?? '')}
        </span>
      </div>
      {result
        ? PROBLEMS.filter((p) => result[`${p.kind}_count`] > 0).map((p) => (
            <div key={p.kind}>
              <p className={styles.fieldGroupSub}>
                {p.label}: {result[`${p.kind}_count`].toLocaleString()}
              </p>
              <ul className={styles.recentList}>
                {result[p.kind].slice(0, 20).map((row) => (
                  <li key={`${row.game_id}-${row.rom_name}`} className={styles.recentRow}>
                    <span className={styles.recentGame}>{row.rom_name || row.game_name}</span>
                    <span className={styles.recentMeta}>{row.system}</span>
                  </li>
                ))}
              </ul>
            </div>
          ))
        : null}
    </section>
  );
}

export function GamesToolsPage() {
  const { isAdmin } = useMyPermissions();
  const [g1rSystem, setG1rSystem] = useState('snes');
  const [xmlPath, setXmlPath] = useState('');
  const [migrateSystem, setMigrateSystem] = useState('snes');
  const [frontend, setFrontend] = useState('emulationstation');

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const audit = useQuery({
    queryKey: ['games', 'tools', 'audit'],
    queryFn: fetchGamesAudit,
  });
  const dupes = useQuery({
    queryKey: ['games', 'tools', 'duplicates'],
    queryFn: fetchGamesDuplicates,
  });
  const g1r = useQuery({
    queryKey: ['games', 'tools', '1g1r', g1rSystem],
    queryFn: () => fetchGames1G1R(g1rSystem),
    enabled: Boolean(g1rSystem),
    retry: false,
  });
  const spike = useQuery({ queryKey: ['games', 'lrps2-spike'], queryFn: fetchGamesLrps2Spike });
  const clients = useQuery({ queryKey: ['games', 'clients'], queryFn: fetchGamesClients });

  const migrate = useMutation({
    mutationFn: () =>
      migrateGamesFrontend({
        xml_path: xmlPath.trim(),
        system: migrateSystem,
        frontend,
      }),
    onSuccess: (res) => {
      window.showToast?.(
        `Migrated ${res.counts.imported} verified ROM(s) from ${res.frontend} (${res.entries_parsed} entries parsed).`,
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(err instanceof Error ? err.message : 'Migration failed.', 'error');
    },
  });

  const systems = dashboard.data?.systems ?? [];

  return (
    <PageFrame>
      <PageHeader
        title="Tools"
        subtitle="Check your files, find doubles, and move from another launcher"
      />
      <div className={styles.page}>
        <section className={styles.fieldGroup}>
          <div className={styles.wishlistTitleRow}>
            <h3 className={styles.fieldGroupTitle}>Library audit</h3>
          </div>
          {audit.isPending ? (
            <Skeleton style={{ height: 80, borderRadius: 10 }} />
          ) : audit.data ? (
            <ul className={styles.recentList}>
              {audit.data.systems.map((sys) => (
                <li key={sys.code} className={styles.recentRow}>
                  <span className={styles.recentGame}>{sys.name}</span>
                  <span className={styles.recentMeta}>
                    {sys.owned_games} owned · {sys.partial_games} partial · {sys.missing_games}{' '}
                    missing
                  </span>
                </li>
              ))}
            </ul>
          ) : audit.isError ? (
            <p className={styles.fieldGroupSub}>
              {audit.error instanceof Error ? audit.error.message : 'The audit could not be read.'}
            </p>
          ) : null}
        </section>

        {isAdmin ? <FileCheckSection /> : null}

        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>1G1R collapser &amp; deduper</h3>
          <div className={styles.controls}>
            <select
              className={styles.select}
              value={g1rSystem}
              onChange={(e) => setG1rSystem(e.target.value)}
              aria-label="1G1R system"
            >
              {(systems.length ? systems : [{ code: 'snes', name: 'SNES' }]).map((s) => (
                <option key={s.code} value={s.code}>
                  {s.name}
                </option>
              ))}
            </select>
            {g1r.data ? (
              <span className={styles.recentMeta}>
                {g1r.data.kept_count} kept · {g1r.data.collapsed_count} regional clones collapsed
              </span>
            ) : null}
            {dupes.data ? (
              <span className={styles.recentMeta}>
                Owned duplicates across library: {dupes.data.duplicate_count}
              </span>
            ) : null}
          </div>
        </section>

        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>Move from another launcher</h3>
          <p className={styles.fieldGroupSub}>
            Reuse what Batocera, EmulationStation, ES-DE or RomM already scraped: titles,
            descriptions, artwork, videos and manuals, previewed against your library first. The
            source priority, bulk locks and the gaps count are there too.
          </p>
          <Link className={styles.button} to="/games/metadata">
            Choose a folder
          </Link>
          <p className={styles.fieldGroupSub}>
            Or file the games themselves from one list file (a gamelist.xml, or a LaunchBox platform
            XML). Every game is checked against the catalog first.
          </p>
          <div className={styles.controls}>
            <select
              className={styles.select}
              value={frontend}
              onChange={(e) => setFrontend(e.target.value)}
              aria-label="Frontend format"
            >
              <option value="emulationstation">EmulationStation (gamelist.xml)</option>
              <option value="launchbox">LaunchBox XML</option>
            </select>
            <input
              className={styles.searchInput}
              type="text"
              value={xmlPath}
              onChange={(e) => setXmlPath(e.target.value)}
              placeholder="/path/to/gamelist.xml"
              aria-label="Migration XML path"
            />
            <select
              className={styles.select}
              value={migrateSystem}
              onChange={(e) => setMigrateSystem(e.target.value)}
              aria-label="Migration system"
            >
              {(systems.length ? systems : [{ code: 'snes', name: 'SNES' }]).map((s) => (
                <option key={s.code} value={s.code}>
                  {s.name}
                </option>
              ))}
            </select>
            <button
              className={styles.button}
              type="button"
              disabled={!xmlPath.trim() || migrate.isPending}
              onClick={() => migrate.mutate()}
            >
              {migrate.isPending ? 'Migrating…' : 'Migrate'}
            </button>
          </div>
        </section>

        {spike.data ? (
          <section className={styles.fieldGroup}>
            <div className={styles.wishlistTitleRow}>
              <h3 className={styles.fieldGroupTitle}>Can this server run PS2 games?</h3>
              <Badge tone={spike.data.viable ? 'success' : 'warning'}>
                {spike.data.viable ? 'Yes' : 'Not yet'}
              </Badge>
            </div>
            <p className={styles.fieldGroupSub}>{spike.data.verdict}</p>
            <ul className={styles.checklist}>
              {spike.data.checks.map((c) => (
                <li key={c.id} className={styles.checkRow}>
                  <span
                    className={`${styles.checkMark} ${c.passed ? styles.checkDone : styles.checkTodo}`}
                  >
                    {c.passed ? '✓' : '○'}
                  </span>
                  <span className={styles.checkLabel}>{c.label}</span>
                  <span className={styles.checkSub}>{c.detail}</span>
                </li>
              ))}
            </ul>
          </section>
        ) : null}

        {clients.data ? (
          <section className={styles.fieldGroup}>
            <h3 className={styles.fieldGroupTitle}>What each device can do</h3>
            <table className={styles.romTable}>
              <thead>
                <tr>
                  <th scope="col">Client</th>
                  <th scope="col">Play</th>
                  <th scope="col">Watch</th>
                  <th scope="col">Manage</th>
                  <th scope="col">Transport</th>
                </tr>
              </thead>
              <tbody>
                {clients.data.clients.map((c) => (
                  <tr key={c.client_kind}>
                    <td>{c.label}</td>
                    <td>
                      <Badge tone={c.play ? 'success' : 'neutral'}>{c.play ? 'Yes' : 'No'}</Badge>
                    </td>
                    <td>Yes</td>
                    <td>Yes</td>
                    <td className={styles.recentMeta}>
                      {c.play_transport
                        ? `${c.play_transport} + ${c.watch_transport}`
                        : c.watch_transport}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </section>
        ) : null}
      </div>
    </PageFrame>
  );
}
