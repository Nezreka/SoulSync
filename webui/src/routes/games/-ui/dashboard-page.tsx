/**
 * The Games dashboard (/games): identical visual architecture to SoulSync's
 * Music and Video dashboards (#dashboard-page.dash-room).
 *
 * Hero (greeting, library numbers, library console strip, Games service orb
 * stage) -> room-top (setup checklist, BIOS alerts, watching now, continue
 * playing) -> 12-column room-board (systems completeness, watchlist/wishlist
 * count tiles, import ROMs, downloads & server load) -> room-shelves (recently
 * imported) -> quiet QuickSettings footer.
 */

import type { CSSProperties } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';

import { Badge, Skeleton } from '@/components/primitives';
import { FinishSetupCard } from '@/features/onboarding/checklist-card';
import { greetingForHour } from '@/routes/dashboard/-dash.hello';
import { QuickSettings } from '@/routes/dashboard/-ui/automations-card';
import { MORE_ICON, useDismiss } from '@/routes/dashboard/-ui/library-card';
import { useWorkerSheet, WorkerSheet } from '@/routes/dashboard/-ui/worker-sheet';
import { videoWorkerAction } from '@/routes/dashboard/-video/video-hero';

import type { GamesDashboard, GamesSetup } from '../-games.types';

import {
  enrichGamesCatalog,
  fetchGamesDashboard,
  fetchGamesSetup,
  fetchGamesWatchlist,
  fetchGamesWorkers,
  type GamesWorkerState,
  importGamesFolder,
  runGamesWorkerAction,
  startGameSession,
} from '../-games.api';
import { completenessPct, formatBytes } from '../-games.format';
import styles from './games-dashboard.module.css';

function useProfileName() {
  const [name, setName] = useState((window._currentProfileName ?? '').trim());
  useEffect(() => {
    const onChange = () => setName((window._currentProfileName ?? '').trim());
    window.addEventListener('ss:webui-profile-context-changed', onChange);
    return () => window.removeEventListener('ss:webui-profile-context-changed', onChange);
  }, []);
  return name;
}

interface GamesWorkerDef {
  svc: 'igdb' | 'screenscraper';
  accent: string;
  title: string;
  header: string;
  glyph: string;
  idle: string;
}

const GAMES_WORKERS: GamesWorkerDef[] = [
  {
    svc: 'igdb',
    accent: '145, 70, 255',
    title: 'IGDB Enrichment',
    header: 'IGDB Enrichment',
    glyph: '🎮',
    idle: 'No active matches',
  },
  {
    svc: 'screenscraper',
    accent: '56, 189, 248',
    title: 'ScreenScraper Art',
    header: 'ScreenScraper Art',
    glyph: '🖼',
    idle: 'No active matches',
  },
];

type GamesOrbsWindow = Window & {
  gamesWorkerOrbs?: {
    refresh?: () => void;
    onStatus?: (id: string, data: unknown) => void;
  };
};

function workerStatusText(w: GamesWorkerState | undefined): string {
  if (!w) return 'Idle';
  if (!w.enabled) return 'Not configured';
  if (w.idle) return 'Complete';
  if (w.running && !w.paused) return 'Running';
  if (w.paused) return 'Paused';
  return 'Idle';
}

function workerBtnClass(w: GamesWorkerState | undefined): string {
  if (!w) return 'video-enrich-button';
  if (!w.enabled) return 'video-enrich-button disabled';
  if (w.idle) return 'video-enrich-button complete';
  if (w.running && !w.paused) return 'video-enrich-button active';
  if (w.paused) return 'video-enrich-button paused';
  return 'video-enrich-button';
}

function GamesOrbStage({
  setup,
  onOpenManage,
}: {
  setup: GamesSetup | undefined;
  onOpenManage: () => void;
}) {
  const ref = useRef<HTMLDivElement | null>(null);
  const queryClient = useQueryClient();
  const sheet = useWorkerSheet(ref);

  const workersQuery = useQuery({
    queryKey: ['games', 'workers'],
    queryFn: fetchGamesWorkers,
    retry: false,
    refetchInterval: (q) => {
      const s = q.state.data?.services;
      return s?.igdb.running || s?.screenscraper.running ? 2500 : false;
    },
  });

  const toggleMut = useMutation({
    mutationFn: ({
      svc,
      action,
    }: {
      svc: 'igdb' | 'screenscraper';
      action: 'pause' | 'resume' | 'run';
    }) => runGamesWorkerAction(svc, action),
    onSuccess: (payload) => {
      queryClient.setQueryData(['games', 'workers'], payload);
    },
  });

  const services = workersQuery.data?.services;

  // Anchor games-worker-orbs.js onto [data-games-orb-stage] — identical to VideoDashboardPage
  useEffect(() => {
    const w = window as GamesOrbsWindow;
    w.gamesWorkerOrbs?.refresh?.();
    document.dispatchEvent(new CustomEvent('soulsync:games-page-shown'));
  }, []);

  // Push worker telemetry into the floating orb simulation (pulses/ripples)
  useEffect(() => {
    if (!services) return;
    const w = window as GamesOrbsWindow;
    w.gamesWorkerOrbs?.onStatus?.('igdb', services.igdb);
    w.gamesWorkerOrbs?.onStatus?.('screenscraper', services.screenscraper);
  }, [services]);

  const fallbackState = (svc: 'igdb' | 'screenscraper'): GamesWorkerState => ({
    service: svc,
    enabled:
      svc === 'igdb' ? Boolean(setup?.configured.igdb) : Boolean(setup?.configured.screenscraper),
    running: false,
    paused: false,
    idle: false,
    current_item: null,
    progress: { games: { matched: 0, total: 0 } },
    stats: { matched: 0, not_found: 0, errors: 0 },
  });

  const states = {
    igdb: services?.igdb ?? fallbackState('igdb'),
    screenscraper: services?.screenscraper ?? fallbackState('screenscraper'),
  };

  const busy = GAMES_WORKERS.filter((w) => states[w.svc].running && !states[w.svc].paused).length;

  const handleToggle = (svc: 'igdb' | 'screenscraper') => {
    const st = states[svc];
    if (!st.enabled) return;
    toggleMut.mutate({ svc, action: st.paused ? 'resume' : 'pause' });
  };

  return (
    <div className="orb-stage" data-games-orb-stage="" data-foreign-orbs="" ref={ref}>
      <div className="header-actions">
        {GAMES_WORKERS.map((w) => {
          const st = states[w.svc];
          const matched = st.progress.games?.matched ?? 0;
          const total = st.progress.games?.total ?? 0;
          const currentText = st.current_item?.name
            ? `${st.current_item.type || 'game'}: ${st.current_item.name}`
            : st.idle
              ? 'All matched'
              : w.idle;
          return (
            <div
              key={w.svc}
              className="video-enrich-container"
              style={{ '--ve-accent': w.accent } as CSSProperties}
            >
              <button
                className={workerBtnClass(st)}
                type="button"
                data-games-enrich={w.svc}
                title={w.title}
                onClick={() => handleToggle(w.svc)}
              >
                <span className="video-enrich-glyph" aria-hidden="true">
                  {w.glyph}
                </span>
                <span className="video-enrich-spinner" aria-hidden="true"></span>
              </button>
              <div className="video-enrich-tooltip" data-games-enrich-tooltip={w.svc}>
                <div className="tooltip-content">
                  <div className="tooltip-header">{w.header}</div>
                  <div className="tooltip-body">
                    <div className="tooltip-status">
                      Status: <span>{workerStatusText(st)}</span>
                    </div>
                    <div className="tooltip-current">{currentText}</div>
                    <div className="tooltip-progress">
                      Progress: {matched} / {total}
                    </div>
                  </div>
                </div>
              </div>
            </div>
          );
        })}
        <span className="orb-stage-break" aria-hidden="true"></span>
        <button
          className="em-manage-btn"
          type="button"
          data-games-manage-workers=""
          title="Manage Games enrichment workers"
          onClick={onOpenManage}
        >
          <span className="em-manage-btn-icon">
            <img src="/static/trans2.png" alt="SoulSync" className="em-manage-btn-logo" />
          </span>
          <span className="em-manage-btn-label">Manage Workers</span>
        </button>
      </div>
      <div className="orb-stage-caption" aria-live="polite">
        <span className={busy > 0 ? 'orb-stage-dot orb-stage-dot--busy' : 'orb-stage-dot'}></span>
        {busy === 0 ? 'Workers resting' : busy === 1 ? '1 worker busy' : `${busy} workers busy`}
      </div>
      <WorkerSheet
        button={sheet.button}
        describe={videoWorkerAction}
        onClose={sheet.close}
        onManage={onOpenManage}
      />
    </div>
  );
}

function GamesWorkersModal({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const workersQuery = useQuery({
    queryKey: ['games', 'workers'],
    queryFn: fetchGamesWorkers,
    retry: false,
  });
  const actionMut = useMutation({
    mutationFn: ({
      svc,
      action,
    }: {
      svc: 'igdb' | 'screenscraper';
      action: 'pause' | 'resume' | 'run';
    }) => runGamesWorkerAction(svc, action),
    onSuccess: (payload, vars) => {
      queryClient.setQueryData(['games', 'workers'], payload);
      if (vars.action === 'run') {
        window.showToast?.(`Started ${vars.svc.toUpperCase()} enrichment pass.`, 'info');
      }
    },
  });

  const services = workersQuery.data?.services;

  return (
    <div
      className={styles.modalBackdrop}
      role="dialog"
      aria-modal="true"
      aria-label="Games enrichment workers"
    >
      <div className={styles.modalCard}>
        <header className={styles.modalHead}>
          <div>
            <h3 className={styles.modalTitle}>Games Enrichment Workers</h3>
            <p className={styles.modalSub}>
              IGDB metadata and ScreenScraper box art for your DAT catalog.
            </p>
          </div>
          <button type="button" className={styles.pillBtnGhost} onClick={onClose}>
            Close
          </button>
        </header>
        <div className={styles.statRows}>
          {GAMES_WORKERS.map((w) => {
            const st = services?.[w.svc];
            const matched = st?.progress.games?.matched ?? 0;
            const total = st?.progress.games?.total ?? 0;
            return (
              <div key={w.svc} className={styles.workerRow}>
                <div>
                  <div className={styles.workerName}>
                    <span>{w.header}</span>
                    <Badge
                      tone={
                        st?.running
                          ? 'info'
                          : st?.paused
                            ? 'warning'
                            : st?.enabled
                              ? 'success'
                              : 'neutral'
                      }
                    >
                      {workerStatusText(st)}
                    </Badge>
                  </div>
                  <div className={styles.workerMeta}>
                    Progress: {matched.toLocaleString()} / {total.toLocaleString()} games
                  </div>
                </div>
                <div className={styles.liveActions}>
                  <button
                    type="button"
                    className={styles.pillBtnGhost}
                    disabled={!st?.enabled || actionMut.isPending}
                    onClick={() =>
                      actionMut.mutate({ svc: w.svc, action: st?.paused ? 'resume' : 'pause' })
                    }
                  >
                    {st?.paused ? 'Resume' : 'Pause'}
                  </button>
                  <button
                    type="button"
                    className={styles.pillBtn}
                    disabled={!st?.enabled || st?.running || actionMut.isPending}
                    onClick={() => actionMut.mutate({ svc: w.svc, action: 'run' })}
                  >
                    {st?.running ? 'Running…' : 'Run now'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
        <footer className={styles.modalFoot}>
          <button
            type="button"
            className={styles.pillBtnGhost}
            onClick={() => {
              onClose();
              void navigate({
                to: '/settings',
                search: { media: 'games', tab: 'connections', view: 'games' },
              });
            }}
          >
            Open Games Connections
          </button>
        </footer>
      </div>
    </div>
  );
}

function GamesLibraryStrip({
  setup,
  data,
}: {
  setup: GamesSetup | undefined;
  data: GamesDashboard | undefined;
}) {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  useDismiss(menuOpen, () => setMenuOpen(false), menuRef);

  const enrichMut = useMutation({
    mutationFn: () => enrichGamesCatalog(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Enrichment complete: ${res.enriched} enriched, ${res.no_match} unmatched.`,
        'success',
      );
    },
    onError: (err) => {
      window.showToast?.(
        err instanceof Error ? err.message : 'Enrichment could not start.',
        'error',
      );
    },
  });

  const hasFolder = Boolean(setup?.folders.library_folder);
  const owned = data?.totals.owned_games ?? 0;
  const total = data?.totals.games ?? 0;
  const sysCount = data?.systems.length ?? 0;

  const cardClass = !hasFolder
    ? 'library-status-card needs-setup'
    : owned > 0
      ? 'library-status-card has-data'
      : 'library-status-card empty-library';

  const subtitle = !hasFolder
    ? 'Set a Games library folder in Settings to file verified ROMs'
    : total > 0
      ? `${owned.toLocaleString()} owned across ${sysCount} ${sysCount === 1 ? 'system' : 'systems'} · ${completenessPct(data?.totals.completeness ?? 0)} complete`
      : 'DAT catalogs ready — import verified ROMs below';

  return (
    <div className="dash-hero-library" data-card="library">
      <div className={cardClass}>
        <div className="library-status-header">
          <div className="library-status-info">
            <span className="library-status-dot" aria-hidden="true"></span>
            <h4 className="library-status-title">Games Library</h4>
            <p className="library-status-subtitle">{subtitle}</p>
          </div>
          <div className="library-status-actions" ref={menuRef}>
            {hasFolder ? (
              <button
                type="button"
                className="library-status-btn"
                onClick={() => void navigate({ to: '/games/library' })}
              >
                <span>Browse library</span>
              </button>
            ) : (
              <button
                type="button"
                className="library-status-btn"
                onClick={() =>
                  void navigate({
                    to: '/settings',
                    search: { media: 'games', tab: 'library', view: 'folders', kind: 'games' },
                  })
                }
              >
                <span>Set folder</span>
              </button>
            )}
            <button
              type="button"
              className="library-status-more"
              aria-label="More Games library actions"
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((o) => !o)}
            >
              {MORE_ICON}
            </button>
            {menuOpen ? (
              <div className="library-status-menu" role="menu">
                <button
                  type="button"
                  role="menuitem"
                  disabled={enrichMut.isPending}
                  onClick={() => {
                    setMenuOpen(false);
                    enrichMut.mutate();
                  }}
                >
                  {enrichMut.isPending ? 'Enriching catalog…' : 'Enrich catalog'}
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    void navigate({ to: '/games/tools' });
                  }}
                >
                  Tools &amp; BIOS checklist
                </button>
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setMenuOpen(false);
                    void navigate({
                      to: '/settings',
                      search: { media: 'games', tab: 'connections', view: 'games' },
                    });
                  }}
                >
                  Games settings
                </button>
              </div>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

function ImportCard({ setup }: { setup: GamesSetup | undefined }) {
  const queryClient = useQueryClient();
  const [folder, setFolder] = useState('');
  // An import matches against ONE system's DAT — there is no auto-detection —
  // so the picker always names a system outright, starting at SNES.
  const [system, setSystem] = useState('snes');
  const systems = setup?.dat.systems ?? [];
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
    <article className="dash-card dash-side-card" data-card="sync">
      <header className="dash-side-head">
        <h3 className="dash-side-title">Import ROMs</h3>
        <Link className="dash-side-link" to="/games/tools">
          Tools
        </Link>
      </header>
      <p className={styles.importDesc}>
        Point at a folder of ROM files. Each file is hashed and matched against the DAT catalog —
        only exact, verified matches are filed into your library.
      </p>
      <div className={styles.importControls}>
        <input
          className={styles.importInput}
          type="text"
          value={folder}
          onChange={(event) => setFolder(event.target.value)}
          placeholder="/path/to/roms"
          aria-label="Folder to import from"
        />
        <select
          className={styles.importSelect}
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
          className={styles.importBtn}
          type="button"
          disabled={!folder.trim() || run.isPending}
          onClick={() => run.mutate()}
        >
          {run.isPending ? 'Importing…' : 'Import'}
        </button>
      </div>
    </article>
  );
}

export function GamesDashboardPage() {
  const navigate = useNavigate();
  const profileName = useProfileName();
  const [workersOpen, setWorkersOpen] = useState(false);
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  const dashboard = useQuery({ queryKey: ['games', 'dashboard'], queryFn: fetchGamesDashboard });
  const watchlist = useQuery({
    queryKey: ['games', 'watchlist'],
    queryFn: fetchGamesWatchlist,
    retry: false,
  });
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

  const greeting = greetingForHour(new Date().getHours());
  const today = new Date().toLocaleDateString('en-US', {
    weekday: 'long',
    month: 'long',
    day: 'numeric',
  });
  const question = greeting.endsWith('?');
  const lead = question ? greeting.slice(0, -1) : greeting;

  const heroNumbers = data
    ? [
        { id: 'owned', value: data.totals.owned_games.toLocaleString(), label: 'Owned' },
        { id: 'catalog', value: data.totals.games.toLocaleString(), label: 'Catalog' },
        { id: 'systems', value: data.systems.length.toLocaleString(), label: 'Systems' },
        { id: 'roms', value: data.totals.roms.toLocaleString(), label: 'ROMs' },
      ]
    : [];

  const wishlistTotal = (data?.wishlist?.wanted ?? 0) + (data?.wishlist?.not_found ?? 0);
  const watchlistCount = watchlist.data?.items.length ?? 0;

  return (
    <div
      className="page-shell dashboard-container dash-room"
      id="dashboard-page"
      data-media="games"
    >
      <h1 className={styles.srOnly}>Games</h1>

      {/* Hero — identical structure to Music and Video dashboards */}
      <div className="dashboard-header dash-hero" data-foreign-orbs="">
        <div className="dashboard-header-sweep" aria-hidden="true">
          <span></span>
        </div>
        <div className="header-text header-hello dash-hero-main">
          <p className="dash-hero-eyebrow">{today}</p>
          <h2 className="hello-greeting">
            <span>
              {profileName ? (
                <>
                  <span className="hello-greet-lead">{lead}, </span>
                  <span className="hello-greet-name">
                    {profileName}
                    {question ? '?' : null}
                  </span>
                </>
              ) : (
                greeting
              )}
            </span>
          </h2>
          {heroNumbers.length ? (
            <div className="hello-stats dash-hero-numbers">
              {heroNumbers.map((n) => (
                <button
                  key={n.id}
                  type="button"
                  className="hello-stat dash-hero-number"
                  onClick={() => void navigate({ to: '/games/library' })}
                >
                  <span className="dash-hero-number-value">{n.value}</span>
                  <span className="dash-hero-number-label">{n.label}</span>
                </button>
              ))}
            </div>
          ) : null}
          <GamesLibraryStrip setup={setup.data} data={data} />
        </div>
        <GamesOrbStage setup={setup.data} onOpenManage={() => setWorkersOpen(true)} />
      </div>
      {workersOpen ? <GamesWorkersModal onClose={() => setWorkersOpen(false)} /> : null}

      {/* Top full-width shelf: onboarding checklist, BIOS alert, watching now, continue playing */}
      <div className="room-top">
        <FinishSetupCard />

        {data && data.bios_warnings && data.bios_warnings.length > 0 ? (
          <div className={styles.biosAlert} role="status">
            <span>
              Missing or unverified BIOS for{' '}
              <b>{data.bios_warnings.map((w) => w.system_name).join(', ')}</b>.
            </span>
            <Link
              className={styles.biosAlertLink}
              to="/settings"
              search={{ media: 'games', tab: 'library', view: 'import', kind: 'games' }}
            >
              Open BIOS checklist
            </Link>
          </div>
        ) : null}

        {data && data.watching_now && data.watching_now.length > 0 ? (
          <article className="dash-card dash-card--rail" data-card="watching">
            <div className="dash-rail-head">
              <div className="dash-rail-titleblock">
                <h2 className="dash-rail-title">Watching now</h2>
                <span className="dash-rail-subtitle">
                  Live server-hosted play sessions you can spectate or join.
                </span>
              </div>
            </div>
            <div className={styles.liveGrid}>
              {data.watching_now.map((sess) => (
                <div key={sess.id} className={styles.liveCard}>
                  <div>
                    <div className={styles.liveTitle}>
                      <span>{sess.game_name}</span>
                      <Badge tone="success">{sess.state}</Badge>
                    </div>
                    <div className={styles.liveMeta}>
                      {sess.viewer_count} watching · CPU {sess.cpu_cost_pct}%
                    </div>
                  </div>
                  <div className={styles.liveActions}>
                    <Link
                      className={styles.pillBtnGhost}
                      to="/games/watch/$sessionId"
                      params={{ sessionId: sess.id }}
                    >
                      Watch
                    </Link>
                    <Link
                      className={styles.pillBtn}
                      to="/games/play/$sessionId"
                      params={{ sessionId: sess.id }}
                    >
                      Open
                    </Link>
                  </div>
                </div>
              ))}
            </div>
          </article>
        ) : null}

        {data && data.continue_playing && data.continue_playing.length > 0 ? (
          <article className="dash-card dash-card--rail" data-card="continue">
            <div className="dash-rail-head">
              <div className="dash-rail-titleblock">
                <h2 className="dash-rail-title">Continue playing</h2>
                <span className="dash-rail-subtitle">
                  Pick up right where you left off with Instant Resume or battery saves.
                </span>
              </div>
            </div>
            <div className="vcw-rail">
              {data.continue_playing.map((entry) => (
                <div key={entry.game_id} className="vcw-card">
                  <span
                    className="vcw-art"
                    style={
                      entry.boxart_url
                        ? { backgroundImage: `url("${entry.boxart_url}")` }
                        : undefined
                    }
                  >
                    {entry.boxart_url ? null : (
                      <span className="vcw-art-fallback">
                        {(entry.game_name || '?').charAt(0).toUpperCase()}
                      </span>
                    )}
                    {entry.has_instant_resume ? (
                      <span className="vcw-badge">Instant Resume</span>
                    ) : null}
                  </span>
                  <span className="vcw-meta">
                    <Link
                      className="vcw-name"
                      to="/games/library/$gameId"
                      params={{ gameId: String(entry.game_id) }}
                    >
                      {entry.game_name}
                    </Link>
                    <span className="vcw-sub">
                      {entry.system.toUpperCase()} ·{' '}
                      {entry.has_instant_resume ? 'Instant Resume ready' : 'Battery save'}
                    </span>
                    <button
                      type="button"
                      className={styles.pillBtn}
                      style={{ alignSelf: 'flex-start', marginTop: 6 }}
                      disabled={resumeMut.isPending}
                      onClick={() => resumeMut.mutate(entry.game_id)}
                    >
                      Continue
                    </button>
                  </span>
                </div>
              ))}
            </div>
          </article>
        ) : null}
      </div>

      {/* 12-column system board — identical two-by-two geometry to Music & Video */}
      <div className="room-board-wrap">
        <section className="room-board" aria-label="Your system">
          {/* Row 1 Left (span 7): Systems & Completeness */}
          <article className="dash-card dash-side-card" data-card="systems">
            <header className="dash-side-head">
              <h3 className="dash-side-title">Systems</h3>
              <Link className="dash-side-link" to="/games/library">
                Library
              </Link>
            </header>
            {dashboard.isPending ? (
              <Skeleton style={{ height: 140, borderRadius: 14 }} />
            ) : !data || data.systems.length === 0 ? (
              <p className={styles.emptyNote}>
                No game catalogs are loaded yet. The DAT catalogs ship with SoulSync — once one is
                present its systems appear here.
              </p>
            ) : (
              <div className={styles.systemsGrid}>
                {data.systems.map((system) => (
                  <Link
                    key={system.code}
                    className={styles.systemTile}
                    to="/games/library"
                    search={{ system: system.code }}
                  >
                    <div className={styles.systemHead}>
                      <h4 className={styles.systemName}>{system.name}</h4>
                      <span className={styles.systemPct}>
                        {completenessPct(system.completeness)}
                      </span>
                    </div>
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
                  </Link>
                ))}
              </div>
            )}
          </article>

          {/* Row 1 Right (span 5): Watchlist & Wishlist count tiles */}
          <div className={`header-quick-nav dash-tiles ${styles.tiles}`} data-rail="tiles">
            <Link className={`header-button dash-tile ${styles.tile}`} to="/games/watchlist">
              <span className={styles.tileLead}>
                <span
                  className={watchlistCount > 0 ? 'hero-btn-badge has-items' : 'hero-btn-badge'}
                >
                  {watchlistCount.toLocaleString()}
                </span>
                <span className="hero-btn-label">On your watchlist</span>
              </span>
              <span className={styles.tileSub}>Followed franchises, series and systems</span>
            </Link>
            <Link className={`header-button dash-tile ${styles.tile}`} to="/games/wishlist">
              <span className={styles.tileLead}>
                <span className={wishlistTotal > 0 ? 'hero-btn-badge has-items' : 'hero-btn-badge'}>
                  {wishlistTotal.toLocaleString()}
                </span>
                <span className="hero-btn-label">On your wishlist</span>
              </span>
              <span className={styles.tileSub}>
                {data?.wishlist?.downloading
                  ? `${data.wishlist.downloading} downloading now`
                  : 'Monitored titles waiting for DAT-verified grabs'}
              </span>
            </Link>
          </div>

          {/* Row 2 Left (span 7): Import ROMs */}
          <ImportCard setup={setup.data} />

          {/* Row 2 Right (span 5): Downloads & Play capacity */}
          <article className="dash-card dash-side-card" data-card="downloads">
            <header className="dash-side-head">
              <h3 className="dash-side-title">Downloads &amp; play</h3>
              <Link className="dash-side-link" to="/active-downloads" search={{ media: 'games' }}>
                Downloads
              </Link>
            </header>
            <div className={styles.statRows}>
              <div className={styles.statRow}>
                <span>Active grabs</span>
                <b>{(data?.downloads?.active ?? 0).toLocaleString()}</b>
              </div>
              <div className={styles.statRow}>
                <span>DAT verifications</span>
                <b>
                  {(data?.downloads?.verifications_passed ?? 0).toLocaleString()} passed
                  {data?.downloads?.verifications_failed
                    ? ` · ${data.downloads.verifications_failed} failed`
                    : ''}
                </b>
              </div>
              <div className={styles.statRow}>
                <span>Server play sessions</span>
                <b>
                  {data?.server_load?.active_sessions ?? 0} /{' '}
                  {data?.server_load?.max_concurrent_sessions ??
                    setup.data?.play?.max_concurrent_sessions ??
                    2}
                  {data?.server_load?.cpu_load_pct
                    ? ` · ${data.server_load.cpu_load_pct}% CPU`
                    : ''}
                </b>
              </div>
            </div>
          </article>
        </section>
      </div>

      {/* Bottom full-width shelf: Recently imported */}
      {data && data.recently_imported.length > 0 ? (
        <div className="room-shelves room-shelves--last">
          <article className="dash-card dash-card--rail" data-card="recent">
            <div className="dash-rail-head">
              <div className="dash-rail-titleblock">
                <h2 className="dash-rail-title">Recently imported</h2>
                <span className="dash-rail-subtitle">
                  The newest DAT-verified ROMs filed into your library.
                </span>
              </div>
              <Link className="dash-side-link" to="/games/library">
                View all
              </Link>
            </div>
            <div className={styles.recentRail}>
              {data.recently_imported.map((entry) => (
                <Link
                  key={entry.id}
                  className={styles.recentCard}
                  to="/games/library/$gameId"
                  params={{ gameId: String(entry.game_id) }}
                >
                  <span className={styles.recentName}>{entry.game_name}</span>
                  <span className={styles.recentRom}>{entry.rom_name}</span>
                  <span className={styles.recentTag}>
                    {entry.system} · {formatBytes(entry.size)}
                  </span>
                </Link>
              ))}
            </div>
          </article>
        </div>
      ) : null}

      <footer className="dash-footer">
        <QuickSettings />
      </footer>
    </div>
  );
}
