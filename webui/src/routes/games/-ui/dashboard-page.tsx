/**
 * The Games dashboard (/games): identical visual architecture to SoulSync's
 * Music and Video dashboards (#dashboard-page.dash-room).
 *
 * Hero (greeting, library numbers, library console strip, Games service orb
 * stage) -> room-top (setup checklist, BIOS alerts, watching now, continue
 * playing) -> the board (your systems as compact rows, the empty ones behind a
 * toggle; watchlist/wishlist counts and downloads & play stacked beside it,
 * sized to their content) -> room-shelves (recently imported, one art card per
 * game) -> the quiet look-and-feel footer (members).
 */

import type { CSSProperties, ReactNode } from 'react';

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useEffect, useRef, useState } from 'react';

import { Badge, Skeleton } from '@/components/primitives';
import { FinishSetupCard } from '@/features/onboarding/checklist-card';
import { useMyPermissions } from '@/platform/shell/my-permissions';
import { appURL } from '@/platform/url-base';
import { greetingForHour } from '@/routes/dashboard/-dash.hello';
import { DashboardFooter } from '@/routes/dashboard/-ui/automations-card';
import { MORE_ICON, useDismiss } from '@/routes/dashboard/-ui/library-card';
import { useWorkerSheet, WorkerSheet } from '@/routes/dashboard/-ui/worker-sheet';
import { videoWorkerAction } from '@/routes/dashboard/-video/video-hero';

import type { GamesDashboard, GamesRecentImport, GamesSetup } from '../-games.types';

import {
  fetchGamesDashboard,
  fetchGamesSetup,
  fetchGamesWatchlist,
  fetchGamesWorkers,
  type GamesWorkerState,
  runGamesWorkerAction,
  startGameSession,
} from '../-games.api';
import { completenessPct, formatBytes } from '../-games.format';
import { CONSOLE_BRAND_RGB, ConsoleLogo, ConsoleWordmark } from './console-logos';
import styles from './games-dashboard.module.css';
import { RemotePlayShelf } from './remote-play-shelf';

function resolveArt(raw: string | null | undefined): string | null {
  if (!raw) return null;
  if (/^https?:\/\//i.test(raw)) return raw;
  return appURL(raw);
}

/**
 * A rail card's picture: the boxart (or cover, or title screen: the server
 * picks) contained over a blurred copy of itself, so a portrait box fills a
 * 16:9 tile without cropping the logo off. No art, or art that fails to load:
 * the console's own logo on its brand tint, never a lone letter.
 */
function GameArt({
  url,
  system,
  children,
}: {
  url: string | null | undefined;
  system: string;
  children?: ReactNode;
}) {
  const [failed, setFailed] = useState<string | null>(null);
  const src = resolveArt(url);
  const show = src && failed !== src ? src : null;
  const brand = CONSOLE_BRAND_RGB[system] ?? 'var(--accent-rgb)';
  return (
    <span
      className={`vcw-art ${styles.art}`}
      style={{ '--brand-rgb': brand } as CSSProperties}
      data-art={show ? 'image' : 'console'}
    >
      {show ? (
        <>
          <img className={styles.artBlur} src={show} alt="" aria-hidden="true" />
          <img
            className={styles.artImg}
            src={show}
            alt=""
            loading="lazy"
            decoding="async"
            onError={() => setFailed(show)}
          />
        </>
      ) : (
        <span className={styles.artConsole}>
          <ConsoleWordmark code={system} className={styles.artConsoleLogo} />
        </span>
      )}
      {children}
    </span>
  );
}

function recentExtra(entry: GamesRecentImport): string | null {
  const parts: string[] = [];
  if ((entry.discs ?? 1) > 1) parts.push(`${entry.discs} discs`);
  if ((entry.versions ?? 1) > 1) {
    const more = (entry.versions ?? 1) - 1;
    parts.push(`+${more} ${more === 1 ? 'version' : 'versions'}`);
  }
  return parts.length ? parts.join(' · ') : null;
}

function SystemsCard({
  data,
  pending,
  onLibrary,
}: {
  data: GamesDashboard | undefined;
  pending: boolean;
  onLibrary: () => void;
}) {
  const [showAll, setShowAll] = useState(false);
  const systems = data?.systems ?? [];
  const collected = systems
    .filter((sys) => sys.owned_games > 0 || sys.partial_games > 0)
    .sort((a, b) => b.owned_games - a.owned_games || b.partial_games - a.partial_games);
  const rest = systems.filter((sys) => sys.owned_games === 0 && sys.partial_games === 0);
  // nothing collected yet: the systems are the way in, show them all
  const restOpen = showAll || collected.length === 0;

  return (
    <article className={styles.panel} data-card="systems">
      <header className={styles.panelHead}>
        <div className={styles.panelTitleBlock}>
          <h3 className={styles.panelTitle}>Systems</h3>
          {systems.length ? (
            <span className={styles.panelSub}>
              {collected.length
                ? `${collected.length} of ${systems.length} in your collection`
                : `${systems.length} catalogs ready to fill`}
            </span>
          ) : null}
        </div>
        <button type="button" className="dash-side-link" onClick={onLibrary}>
          Library
        </button>
      </header>
      {pending ? (
        <Skeleton style={{ height: 140, borderRadius: 14 }} />
      ) : systems.length === 0 ? (
        <p className={styles.emptyNote}>
          No game catalogs are loaded yet. The DAT catalogs ship with SoulSync — once one is present
          its systems appear here.
        </p>
      ) : (
        <>
          {collected.length ? (
            <div className={styles.sysRows}>
              {collected.map((sys) => {
                const pct = Math.round(sys.completeness * 1000) / 10;
                return (
                  <Link
                    key={sys.code}
                    className={styles.sysRow}
                    to="/games/$system"
                    params={{ system: sys.code }}
                    style={
                      {
                        '--brand-rgb': CONSOLE_BRAND_RGB[sys.code] ?? 'var(--accent-rgb)',
                      } as CSSProperties
                    }
                  >
                    <span className={styles.sysLogo}>
                      <ConsoleLogo code={sys.code} size={22} />
                    </span>
                    <span className={styles.sysText}>
                      <span className={styles.sysName}>{sys.name}</span>
                      <span className={styles.sysMeta}>
                        {sys.owned_games.toLocaleString()} of {sys.games.toLocaleString()} games
                        owned
                        {sys.partial_games > 0
                          ? ` · ${sys.partial_games.toLocaleString()} partial`
                          : ''}
                      </span>
                    </span>
                    <span className={styles.sysPct}>
                      {sys.owned_games > 0 && sys.completeness < 0.01
                        ? '<1%'
                        : completenessPct(sys.completeness)}
                    </span>
                    <span className={styles.sysBar} aria-hidden="true">
                      <span
                        className={styles.sysBarFill}
                        style={{ width: sys.owned_games > 0 ? `max(4px, ${pct}%)` : 0 }}
                      />
                    </span>
                  </Link>
                );
              })}
            </div>
          ) : null}
          {rest.length ? (
            <div className={styles.restBlock}>
              {collected.length ? (
                <button
                  type="button"
                  className={styles.restToggle}
                  aria-expanded={restOpen}
                  onClick={() => setShowAll((v) => !v)}
                >
                  {restOpen
                    ? 'Hide systems with nothing yet'
                    : `${rest.length} more ${rest.length === 1 ? 'system' : 'systems'} with nothing yet`}
                  <span
                    className={styles.restChevron}
                    data-open={restOpen || undefined}
                    aria-hidden="true"
                  >
                    ›
                  </span>
                </button>
              ) : null}
              {restOpen ? (
                <div className={styles.chips}>
                  {rest.map((sys) => (
                    <Link
                      key={sys.code}
                      className={styles.chip}
                      to="/games/$system"
                      params={{ system: sys.code }}
                      title={`${sys.games.toLocaleString()} games in the catalog`}
                    >
                      <ConsoleLogo code={sys.code} size={13} />
                      <span>{sys.name}</span>
                      <span className={styles.chipCount}>{sys.games.toLocaleString()}</span>
                    </Link>
                  ))}
                </div>
              ) : null}
            </div>
          ) : null}
        </>
      )}
    </article>
  );
}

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
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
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
    onError: (err) =>
      window.showToast?.(err instanceof Error ? err.message : 'That didn’t work.', 'error'),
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

  const workers = useQuery({
    queryKey: ['games', 'workers'],
    queryFn: fetchGamesWorkers,
    retry: false,
  }).data?.services;
  const enriching = Boolean(workers?.igdb.running || workers?.screenscraper.running);

  const enrichMut = useMutation({
    // the server works through your games by itself, the orbs show how far it is
    mutationFn: () => runGamesWorkerAction('igdb', 'run'),
    onSuccess: (payload) => {
      queryClient.setQueryData(['games', 'workers'], payload);
      window.showToast?.('Looking up what your games are missing.', 'success');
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
      ? `${owned.toLocaleString()} owned across ${sysCount} ${sysCount === 1 ? 'system' : 'systems'}${(data?.totals.completeness ?? 0) >= 0.01 ? ` · ${completenessPct(data?.totals.completeness ?? 0)} complete` : ''}`
      : 'DAT catalogs ready — open Import to verify and file ROMs';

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
            <div className="library-status-menu" role="menu" hidden={!menuOpen}>
              <button
                type="button"
                role="menuitem"
                className="library-status-menu-item"
                onClick={() => {
                  setMenuOpen(false);
                  void navigate({ to: '/games/import' });
                }}
              >
                Import ROMs
                <span className="library-status-menu-hint">DAT hash-verify folder</span>
              </button>
              <button
                type="button"
                role="menuitem"
                className="library-status-menu-item"
                disabled={enrichMut.isPending || enriching}
                onClick={() => {
                  setMenuOpen(false);
                  enrichMut.mutate();
                }}
              >
                {enrichMut.isPending || enriching
                  ? 'Filling in details…'
                  : 'Fill in missing details'}
                <span className="library-status-menu-hint">IGDB &amp; ScreenScraper</span>
              </button>
              <button
                type="button"
                role="menuitem"
                className="library-status-menu-item"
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
                className="library-status-menu-item"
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
          </div>
        </div>
      </div>
    </div>
  );
}

export function GamesDashboardPage() {
  const navigate = useNavigate();
  const profileName = useProfileName();
  const { isAdmin } = useMyPermissions();
  const [workersOpen, setWorkersOpen] = useState(false);
  const setup = useQuery({ queryKey: ['games', 'setup'], queryFn: fetchGamesSetup });
  const dashboard = useQuery({
    queryKey: ['games', 'dashboard'],
    queryFn: fetchGamesDashboard,
    // who's playing and what's downloading, while the page is looked at
    refetchInterval: 15_000,
  });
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
  const systemNames = new Map((data?.systems ?? []).map((sys) => [sys.code, sys.name]));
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
                  {/* --name-len shrinks a long name to fit, never splitting it */}
                  <span
                    className="hello-greet-name"
                    style={
                      { '--name-len': profileName.length + (question ? 1 : 0) } as CSSProperties
                    }
                  >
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

        <RemotePlayShelf />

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
                  <GameArt url={entry.boxart_url} system={entry.system}>
                    {entry.has_instant_resume ? (
                      <span className="vcw-badge">Instant Resume</span>
                    ) : null}
                  </GameArt>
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

      {/* the board: your systems on the left, the counts stacked on the right */}
      <div className={styles.boardWrap}>
        <section className={styles.board} aria-label="Your collection">
          <SystemsCard
            data={data}
            pending={dashboard.isPending}
            onLibrary={() => void navigate({ to: '/games/library' })}
          />
          <div className={styles.side}>
            <div className={styles.countPair}>
              <Link className={styles.countCard} to="/games/watchlist" data-count="watchlist">
                <span className={styles.countValue} data-zero={watchlistCount === 0 || undefined}>
                  {watchlistCount.toLocaleString()}
                </span>
                <span className={styles.countLabel}>On your watchlist</span>
                <span className={styles.countSub}>Followed franchises, series and systems</span>
              </Link>
              <Link className={styles.countCard} to="/games/wishlist" data-count="wishlist">
                <span className={styles.countValue} data-zero={wishlistTotal === 0 || undefined}>
                  {wishlistTotal.toLocaleString()}
                </span>
                <span className={styles.countLabel}>On your wishlist</span>
                <span className={styles.countSub}>
                  {data?.wishlist?.downloading
                    ? `${data.wishlist.downloading} downloading now`
                    : 'Wanted titles waiting for DAT-verified grabs'}
                </span>
              </Link>
            </div>

            <article className={styles.panel} data-card="downloads">
              <header className={styles.panelHead}>
                <h3 className={styles.panelTitle}>Downloads &amp; play</h3>
                <button
                  type="button"
                  className="dash-side-link"
                  onClick={() =>
                    void navigate({ to: '/active-downloads', search: { media: 'games' } })
                  }
                >
                  Downloads
                </button>
              </header>
              <dl className={styles.metrics}>
                <div className={styles.metric}>
                  <dt>Active grabs</dt>
                  <dd>{(data?.downloads?.active ?? 0).toLocaleString()}</dd>
                </div>
                <div className={styles.metric}>
                  <dt>Verified</dt>
                  <dd>
                    {(data?.downloads?.verifications_passed ?? 0).toLocaleString()}
                    {data?.downloads?.verifications_failed ? (
                      <span className={styles.metricBad}>
                        {' '}
                        · {data.downloads.verifications_failed} failed
                      </span>
                    ) : null}
                  </dd>
                </div>
                <div className={styles.metric}>
                  <dt>Play sessions</dt>
                  <dd>
                    {data?.server_load?.active_sessions ?? 0}
                    <span className={styles.metricOf}>
                      {' '}
                      /{' '}
                      {data?.server_load?.max_concurrent_sessions ??
                        setup.data?.play?.max_concurrent_sessions ??
                        2}
                    </span>
                    {data?.server_load?.cpu_load_pct ? (
                      <span className={styles.metricOf}>
                        {' '}
                        · {data.server_load.cpu_load_pct}% CPU
                      </span>
                    ) : null}
                  </dd>
                </div>
              </dl>
            </article>
          </div>
        </section>
      </div>

      {/* Bottom full-width shelf: Recently imported, one card per game */}
      {data && data.recently_imported.length > 0 ? (
        <div className="room-shelves room-shelves--last">
          <article className="dash-card dash-card--rail" data-card="recent">
            <div className="dash-rail-head">
              <div className="dash-rail-titleblock">
                <h2 className="dash-rail-title">Recently imported</h2>
                <span className="dash-rail-subtitle">
                  The newest DAT-verified games filed into your library.
                </span>
              </div>
              <button
                type="button"
                className="dash-side-link"
                onClick={() => void navigate({ to: '/games/library' })}
              >
                View all
              </button>
            </div>
            <div className="vcw-rail">
              {data.recently_imported.map((entry) => {
                const extra = recentExtra(entry);
                return (
                  <Link
                    key={entry.id}
                    className="vcw-card"
                    to="/games/library/$gameId"
                    params={{ gameId: String(entry.game_id) }}
                  >
                    <GameArt url={entry.boxart_url} system={entry.system}>
                      {extra ? <span className="vcw-badge">{extra}</span> : null}
                    </GameArt>
                    <span className="vcw-meta">
                      <span className="vcw-name">{entry.game_name}</span>
                      <span className={styles.recentSub}>
                        <span className={styles.systemChip}>
                          <ConsoleLogo code={entry.system} size={12} />
                          {systemNames.get(entry.system) ?? entry.system.toUpperCase()}
                        </span>
                        {entry.size ? (
                          <span className={styles.recentSize}>{formatBytes(entry.size)}</span>
                        ) : null}
                      </span>
                    </span>
                  </Link>
                );
              })}
            </div>
          </article>
        </div>
      ) : null}

      <DashboardFooter isAdmin={isAdmin} />
    </div>
  );
}
