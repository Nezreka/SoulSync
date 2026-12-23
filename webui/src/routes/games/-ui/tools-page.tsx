/**
 * Games Tools (§4, §10, §12): Library Audit, 1G1R Collapser, Deduper,
 * Frontend Migration (EmulationStation / LaunchBox), LRPS2 Spike diagnostic,
 * and Client Capability Matrix (Desktop / Android / Roku).
 */

import { useMutation, useQuery } from '@tanstack/react-query';
import { Link } from '@tanstack/react-router';
import { useState } from 'react';

import { PageFrame, PageHeader } from '@/components/page-header';
import { Badge, Skeleton } from '@/components/primitives';

import {
  fetchGames1G1R,
  fetchGamesAudit,
  fetchGamesClients,
  fetchGamesDashboard,
  fetchGamesDuplicates,
  fetchGamesLrps2Spike,
  migrateGamesFrontend,
} from '../-games.api';
import styles from './games.module.css';

export function GamesToolsPage() {
  const [auditVerify, setAuditVerify] = useState(false);
  const [g1rSystem, setG1rSystem] = useState('snes');
  const [xmlPath, setXmlPath] = useState('');
  const [migrateSystem, setMigrateSystem] = useState('snes');
  const [frontend, setFrontend] = useState('emulationstation');

  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const audit = useQuery({
    queryKey: ['games', 'tools', 'audit', auditVerify],
    queryFn: () => fetchGamesAudit(auditVerify),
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
        subtitle="Library audit, 1G1R collapser, deduper, frontend migration, PS2 spike, and client capabilities"
      />
      <div className={styles.page}>
        <section className={styles.fieldGroup}>
          <div className={styles.wishlistTitleRow}>
            <h3 className={styles.fieldGroupTitle}>Library audit &amp; hash integrity</h3>
            {audit.data ? (
              <Badge tone={audit.data.healthy ? 'success' : 'danger'}>
                {audit.data.healthy ? 'Healthy' : 'Issues found'}
              </Badge>
            ) : null}
          </div>
          <label className={styles.checkboxRow}>
            <input
              type="checkbox"
              checked={auditVerify}
              onChange={(e) => setAuditVerify(e.target.checked)}
            />
            <span>Re-hash filed copies on disk to detect hash drift</span>
          </label>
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
          ) : null}
        </section>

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
          <h3 className={styles.fieldGroupTitle}>Bring in existing metadata</h3>
          <p className={styles.fieldGroupSub}>
            Reuse what Batocera, EmulationStation, ES-DE or RomM already scraped: titles,
            descriptions, artwork, videos and manuals, previewed against your library first. The
            source priority, bulk locks and the gaps count are there too.
          </p>
          <Link className={styles.button} to="/games/metadata">
            Open
          </Link>
        </section>

        <section className={styles.fieldGroup}>
          <h3 className={styles.fieldGroupTitle}>
            Frontend migration (EmulationStation / LaunchBox)
          </h3>
          <p className={styles.fieldGroupSub}>
            Reads your existing gamelist.xml or LaunchBox platform XML and hash-verifies every ROM
            against SoulSync&apos;s DATs before filing.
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
              <h3 className={styles.fieldGroupTitle}>PS2 (LRPS2) server viability check</h3>
              <Badge tone={spike.data.viable ? 'success' : 'warning'}>
                {spike.data.viable ? 'Ready' : 'Deferred / setup needed'}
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
            <h3 className={styles.fieldGroupTitle}>Client capability matrix</h3>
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
