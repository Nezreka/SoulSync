/**
 * The Library card (dash-card data-card="library") — the smart status card
 * with its five states and the two scan flows. Markup 1:1 from index.html
 * (artefact differential pins it, SVGs included).
 *
 * State machine: -dash.library.ts libraryCardView, fed by
 * - dbStats: fetchDatabaseStats on mount + ss:dashboard-db-stats pushes. The
 *   vanilla dashboard had NO db-stats interval (only the initial load and the
 *   socket) — none here either.
 * - the /status payload: ss:service-status + one mount fetch.
 * Until the first dbStats answer the card shows the markup's "Checking
 * status..." shell — the machine first runs when db stats arrive, exactly
 * when the vanilla first calls updateLibraryStatusCard.
 *
 * The scan flows are dashboardLibraryScan / dashboardLibraryDeepScan
 * transcribed: toggle-to-stop, start + toasts, the 2s progress poll writing
 * phase/bar/detail, the terminal statuses, the stats refetch. Scan start
 * CLEARS dbStats (the vanilla renders with null until the next payload).
 * The progress poll raw-fetches /api/database/update/status on purpose: the
 * vanilla keeps polling on a non-ok response but STOPS (and unsticks the
 * card) on a thrown fetch — the api layer's null-on-everything fetcher
 * cannot tell those apart.
 */

import type { RefObject } from 'react';

import { useCallback, useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { getShellBridge } from '@/platform/shell/bridge';
import { fetchReviewQueueSummary } from '@/routes/active-downloads/-adl.api';

import type { ServiceStatusPayload } from '../-dash.api';
import type { DbStats, LibraryCardView, ScanHistory } from '../-dash.library';

import {
  fetchDatabaseStats,
  fetchServiceStatus,
  startLibraryDeepScan,
  startLibraryScan,
  stopLibraryScan,
} from '../-dash.api';
import { useDashboardDbStatsEvent, useServiceStatusEvent } from '../-dash.events';
import { libraryCardView, publishDbStats, scanHistoryRows } from '../-dash.library';

interface ScanProgress {
  phase: string;
  width: number;
  detail: string;
}

function idleProgress(): ScanProgress {
  return {
    phase: i18nT('dashboard.library.scanning', { defaultValue: 'Scanning...' }),
    width: 0,
    detail: '0 / 0',
  };
}

export function useLibraryCard() {
  const [dbStats, setDbStats] = useState<DbStats | null>(null);
  const [dbStatsSeen, setDbStatsSeen] = useState(false);
  const [status, setStatus] = useState<ServiceStatusPayload | null>(null);
  const [scanning, setScanning] = useState(false);
  const [progress, setProgress] = useState<ScanProgress>(() => idleProgress());
  const pollRef = useRef<ReturnType<typeof setInterval> | null>(null);
  const scanningRef = useRef(false);
  const mountedRef = useRef(true);

  const setScanningBoth = useCallback((value: boolean) => {
    scanningRef.current = value;
    if (mountedRef.current) setScanning(value);
  }, []);

  const applyDbStats = useCallback((stats: DbStats | null) => {
    if (!mountedRef.current) return;
    setDbStats(stats);
    setDbStatsSeen(true);
    // The header's status strip shows these same numbers; publishing here
    // covers every arrival path (initial fetch, socket push, post-scan
    // refresh) without a second /api/database/stats call.
    publishDbStats(stats);
  }, []);

  useDashboardDbStatsEvent(useCallback((frame) => applyDbStats(frame as DbStats), [applyDbStats]));
  useServiceStatusEvent(
    useCallback((payload) => {
      if (mountedRef.current) setStatus(payload);
    }, []),
  );

  useEffect(() => {
    mountedRef.current = true;
    void fetchDatabaseStats().then((stats) => {
      if (mountedRef.current && stats) applyDbStats(stats as DbStats);
    });
    void fetchServiceStatus().then((payload) => {
      if (mountedRef.current && payload) setStatus(payload);
    });
    return () => {
      mountedRef.current = false;
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [applyDbStats]);

  const refreshStats = useCallback(async () => {
    // The vanilla's post-scan refresh: GET /api/database/stats, apply if ok.
    try {
      const stats = await fetchDatabaseStats();
      if (stats) applyDbStats(stats as DbStats);
    } catch {
      // swallowed, like the vanilla's empty catch
    }
  }, [applyDbStats]);

  /** The shared 2s progress poll; the phase default and terminal toasts are
   *  the two flows' only differences, passed as literals. */
  const startPoll = useCallback(
    (phaseDefault: string, completeToast: string, errorPrefix: string) => {
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = setInterval(async () => {
        try {
          const statusResp = await fetch('/api/database/update/status');
          if (!statusResp.ok) return; // keep polling, like the vanilla
          const scanStatus = (await statusResp.json()) as {
            status?: string;
            phase?: string;
            progress?: number;
            processed?: number;
            total?: number;
            error_message?: string;
          };

          if (mountedRef.current) {
            setProgress((prev) => ({
              phase: scanStatus.phase || phaseDefault,
              width: scanStatus.progress || 0,
              detail:
                scanStatus.processed !== undefined
                  ? `${scanStatus.processed} / ${scanStatus.total || '?'}`
                  : prev.detail,
            }));
          }

          if (
            scanStatus.status === 'completed' ||
            scanStatus.status === 'finished' ||
            scanStatus.status === 'error' ||
            scanStatus.status === 'idle'
          ) {
            if (pollRef.current) clearInterval(pollRef.current);
            pollRef.current = null;
            setScanningBoth(false);

            if (scanStatus.status === 'completed' || scanStatus.status === 'finished') {
              window.showToast?.(completeToast, 'success');
            } else if (scanStatus.status === 'error') {
              window.showToast?.(
                i18nT('dashboard.library.scanErrorDetail', {
                  defaultValue: '{{prefix}}: {{message}}',
                  prefix: errorPrefix,
                  message:
                    scanStatus.error_message ||
                    i18nT('dashboard.library.unknown', { defaultValue: 'Unknown' }),
                }),
                'error',
              );
            }
            await refreshStats();
          }
        } catch {
          // A THROWN fetch stops the poll and unsticks the card (vanilla).
          if (pollRef.current) clearInterval(pollRef.current);
          pollRef.current = null;
          setScanningBoth(false);
        }
      }, 2000);
    },
    [refreshStats, setScanningBoth],
  );

  /** dashboardLibraryScan (wishlist-tools.js:7312), verbatim flow. */
  const scan = useCallback(
    async (fullRefresh: boolean) => {
      // If already scanning, stop it
      if (scanningRef.current) {
        try {
          await stopLibraryScan();
          if (pollRef.current) {
            clearInterval(pollRef.current);
            pollRef.current = null;
          }
          setScanningBoth(false);
          window.showToast?.(
            i18nT('dashboard.library.scanStopped', { defaultValue: 'Library scan stopped' }),
            'info',
          );
          await refreshStats();
        } catch {
          window.showToast?.(
            i18nT('dashboard.library.stopScanFailed', { defaultValue: 'Failed to stop scan' }),
            'error',
          );
        }
        return;
      }

      try {
        setScanningBoth(true);
        applyDbStats(null); // the vanilla renders the scanning state with null stats
        setProgress(idleProgress());

        const response = await startLibraryScan(fullRefresh);
        const data = (await response.json()) as { success?: boolean; error?: string };
        if (!data.success) {
          setScanningBoth(false);
          window.showToast?.(
            data.error ||
              i18nT('dashboard.library.scanStartFailed', { defaultValue: 'Failed to start scan' }),
            'error',
          );
          return;
        }

        window.showToast?.(
          i18nT('dashboard.library.scanStarted', { defaultValue: 'Library scan started' }),
          'success',
        );
        startPoll(
          i18nT('dashboard.library.scanning', { defaultValue: 'Scanning...' }),
          i18nT('dashboard.library.scanComplete', { defaultValue: 'Library scan complete' }),
          i18nT('dashboard.library.scanError', { defaultValue: 'Scan error' }),
        );
      } catch (error) {
        setScanningBoth(false);
        window.showToast?.(
          i18nT('dashboard.library.scanFailedDetail', {
            defaultValue: 'Scan failed: {{message}}',
            message: (error as Error).message,
          }),
          'error',
        );
      }
    },
    [applyDbStats, refreshStats, setScanningBoth, startPoll],
  );

  /** dashboardLibraryDeepScan (wishlist-tools.js:7400), verbatim flow —
   *  incl. the confirm dialog and the failed-start stats refetch the
   *  incremental flow does NOT do. */
  const deepScan = useCallback(async () => {
    if (scanningRef.current) {
      window.showToast?.(
        i18nT('dashboard.library.scanAlreadyRunning', {
          defaultValue: 'A scan is already running',
        }),
        'warning',
      );
      return;
    }

    const confirmed = await window.showConfirmDialog?.({
      title: i18nT('dashboard.library.deepScanTitle', { defaultValue: 'Deep Scan Library' }),
      message: i18nT('dashboard.library.deepScanMessage', {
        defaultValue:
          'A deep scan re-checks every track in your library.\n\n• Catches what the regular scans missed\n• Removes tracks that are no longer there\n• Preserves all existing metadata and enrichment data\n\nThis may take a while for large libraries. Continue?',
      }),
    });
    if (!confirmed) return;

    try {
      setScanningBoth(true);
      applyDbStats(null);
      setProgress({
        ...idleProgress(),
        phase: i18nT('dashboard.library.deepScanning', { defaultValue: 'Deep scanning...' }),
      });

      const response = await startLibraryDeepScan();
      const data = (await response.json()) as { success?: boolean; error?: string };
      if (!data.success) {
        setScanningBoth(false);
        window.showToast?.(
          data.error ||
            i18nT('dashboard.library.deepScanStartFailed', {
              defaultValue: 'Failed to start deep scan',
            }),
          'error',
        );
        await refreshStats();
        return;
      }

      window.showToast?.(
        i18nT('dashboard.library.deepScanStarted', {
          defaultValue: 'Deep scan started — this may take a while',
        }),
        'success',
      );
      startPoll(
        i18nT('dashboard.library.deepScanning', { defaultValue: 'Deep scanning...' }),
        i18nT('dashboard.library.deepScanComplete', { defaultValue: 'Deep scan complete' }),
        i18nT('dashboard.library.deepScanError', { defaultValue: 'Deep scan error' }),
      );
    } catch (error) {
      setScanningBoth(false);
      window.showToast?.(
        i18nT('dashboard.library.deepScanFailedDetail', {
          defaultValue: 'Deep scan failed: {{message}}',
          message: (error as Error).message,
        }),
        'error',
      );
    }
  }, [applyDbStats, refreshStats, setScanningBoth, startPoll]);

  return { dbStats, dbStatsSeen, status, scanning, progress, scan, deepScan };
}

/** The markup's pre-data shell — shown until the first dbStats payload. */
function checkingView(): LibraryCardView {
  return {
    cardClass: 'library-status-card',
    title: i18nT('dashboard.library.title', { defaultValue: 'Library' }),
    subtitle: i18nT('dashboard.library.checkingStatus', { defaultValue: 'Checking status...' }),
    scanVisible: false,
    scanScanning: false,
    scanLabel: i18nT('dashboard.library.scanQuick', { defaultValue: 'Quick Scan' }),
    deepVisible: false,
    statsVisible: false,
    stats: null,
    progressVisible: false,
    message: null,
  };
}

/** How often the dashboard re-checks the review queue. */
const REVIEW_POLL_MS = 30000;

/**
 * How many downloads are sitting waiting on a human.
 *
 * There was no way to know without opening the downloads page and clicking
 * into the tab, so people had files waiting for days. TheHomeGuy asked for
 * exactly this. Slower poll than the downloads page uses, nothing here moves
 * fast and the dashboard is already busy.
 */
function useReviewCount(): number | null {
  const [count, setCount] = useState<number | null>(null);

  useEffect(() => {
    let live = true;
    const pull = async () => {
      const summary = await fetchReviewQueueSummary();
      // null means the fetch failed. leave the last number up rather than
      // claiming there is nothing to review.
      if (live && summary) setCount(summary.total);
    };
    void pull();
    const timer = setInterval(() => void pull(), REVIEW_POLL_MS);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);

  return count;
}

function SettingsLink() {
  const { t } = useTranslation();
  return (
    <span className="link" onClick={() => void window.navigateToPage?.('settings')}>
      {t('dashboard.library.settings', { defaultValue: 'Settings' })}
    </span>
  );
}

/** One-click db backup — the same POST the Tools backup manager makes, with
 *  the strip's own confirm + toasts. Never window.confirm (house rule). */
async function backupNow(): Promise<void> {
  const confirmed = await window.showConfirmDialog?.({
    title: i18nT('dashboard.library.backupTitle', { defaultValue: 'Back Up Database' }),
    message: i18nT('dashboard.library.backupConfirmMessage', {
      defaultValue:
        'Creates a snapshot of the SoulSync database (library, wishlist, history, enrichment).\n\nBackups are managed on the Tools page. Continue?',
    }),
  });
  if (!confirmed) return;
  window.showToast?.(
    i18nT('dashboard.library.backupStarted', { defaultValue: 'Backup started...' }),
    'info',
  );
  try {
    const response = await fetch('/api/database/backup', { method: 'POST' });
    const data = (await response.json()) as { success?: boolean; error?: string };
    if (data.success)
      window.showToast?.(
        i18nT('dashboard.library.backupCreated', { defaultValue: 'Database backup created' }),
        'success',
      );
    else
      window.showToast?.(
        data.error || i18nT('dashboard.library.backupFailed', { defaultValue: 'Backup failed' }),
        'error',
      );
  } catch (error) {
    window.showToast?.(
      i18nT('dashboard.library.backupFailedDetail', {
        defaultValue: 'Backup failed: {{message}}',
        message: (error as Error).message,
      }),
      'error',
    );
  }
}

export const MORE_ICON = (
  <svg width="16" height="16" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
    <circle cx="5" cy="12" r="1.8" />
    <circle cx="12" cy="12" r="1.8" />
    <circle cx="19" cy="12" r="1.8" />
  </svg>
);

/** Closes an open menu on an outside click or Escape. */
export function useDismiss(open: boolean, close: () => void, ref: RefObject<HTMLElement | null>) {
  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) close();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') close();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, close, ref]);
}

/**
 * The hero's library line. An admin's is the server's status and its
 * management; a member's is only the pages they may open from it (#2207).
 */
export function LibraryCard({ admin }: { admin: boolean }) {
  return admin ? <AdminLibraryCard /> : <MemberLibraryCard />;
}

/**
 * A member's library line (#2207). The server's name and state, the
 * database's size, the scans and the review queue are the admin's: what is
 * left is a way into the pages this member may open. They get the size of
 * their own library for the hero from /api/database/stats (the counts and
 * nothing else, for a member), once: the live db-stats push is the admins'.
 * Nothing they may open, no line at all.
 */
function MemberLibraryCard() {
  const { t } = useTranslation();
  const bridge = getShellBridge();
  const libraryAllowed = bridge?.isPageAllowed('library') ?? false;
  // Repair opens Tools, which an admin can give a member
  const toolsAllowed = bridge?.isPageAllowed('tools') ?? false;

  useEffect(() => {
    let live = true;
    void fetchDatabaseStats().then((stats) => {
      if (live && stats) publishDbStats(stats as DbStats);
    });
    return () => {
      live = false;
    };
  }, []);

  if (!libraryAllowed && !toolsAllowed) return null;
  return (
    <div className="dash-hero-library" data-card="library">
      <div className="library-status-card" id="library-status-card">
        <div className="library-status-header">
          <div className="library-status-info">
            {/* no status dot: the server's state is the admin's */}
            <h4 className="library-status-title" id="library-status-title">
              {t('dashboard.library.title', { defaultValue: 'Library' })}
            </h4>
          </div>
          <div className="library-status-actions" id="library-status-actions">
            {libraryAllowed ? (
              <button
                className="library-status-btn"
                id="library-status-browse-btn"
                onClick={() => void window.navigateToPage?.('library')}
              >
                <span>
                  {t('dashboard.library.browseLibrary', { defaultValue: 'Browse library' })}
                </span>
              </button>
            ) : null}
            {toolsAllowed ? (
              <button
                className="library-status-btn"
                id="library-status-repair-btn"
                title={t('dashboard.library.openToolsCenter', {
                  defaultValue: 'Open the Tools maintenance center',
                })}
                onClick={() => void window.navigateToPage?.('tools')}
              >
                <span>{t('dashboard.library.repair', { defaultValue: 'Repair' })}</span>
              </button>
            ) : null}
          </div>
        </div>
      </div>
    </div>
  );
}

/** When each scan kind last finished for this server, and how its newest
 * run went (#2721). Information, not menu items. */
function ScanHistoryList({ history }: { history: ScanHistory | null | undefined }) {
  const { t } = useTranslation();
  if (history === undefined) return null; // a member's stats carry none
  const rows = scanHistoryRows(history, new Date());
  return (
    <div
      className="library-status-history"
      role="group"
      aria-label={t('dashboard.library.scanHistory', { defaultValue: 'Scan history' })}
    >
      <div className="library-status-history-title">
        {t('dashboard.library.scanHistory', { defaultValue: 'Scan history' })}
      </div>
      {rows.map((row) => (
        <div className="library-status-history-row" key={row.kind} data-scan-kind={row.kind}>
          <span className="library-status-history-kind">{row.label}</span>
          <span className="library-status-history-when" title={row.exact ?? undefined}>
            {row.when}
          </span>
          {row.attempt ? (
            <span
              className={
                row.attemptTone === 'running'
                  ? 'library-status-history-attempt is-running'
                  : 'library-status-history-attempt is-bad'
              }
            >
              {row.attempt}
            </span>
          ) : null}
        </div>
      ))}
    </div>
  );
}

/**
 * The library, as the hero's status line: whose library, how fresh, one
 * primary action (Scan) and everything else behind "⋯". The page links that
 * only repeated the sidebar (wishlist, downloads, discover, sync) are gone.
 * Every id the state machine and the scan flows write into is kept; the menu
 * stays mounted (just hidden) so those ids always resolve.
 */
function AdminLibraryCard() {
  const { t } = useTranslation();
  const { dbStats, dbStatsSeen, status, scanning, progress, scan, deepScan } = useLibraryCard();
  const reviewCount = useReviewCount();
  const view = dbStatsSeen
    ? libraryCardView(dbStats, status, scanning, new Date())
    : checkingView();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement | null>(null);
  const closeMenu = useCallback(() => setMenuOpen(false), []);
  useDismiss(menuOpen, closeMenu, menuRef);
  const reviewWaiting = reviewCount !== null && reviewCount > 0;

  const pick = (action: () => void) => () => {
    setMenuOpen(false);
    action();
  };

  return (
    <div className="dash-hero-library" data-card="library">
      <div className={view.cardClass} id="library-status-card">
        <div className="library-status-header">
          <div className="library-status-info">
            <span className="library-status-dot" aria-hidden="true"></span>
            <h4 className="library-status-title" id="library-status-title">
              {view.title}
            </h4>
            <p className="library-status-subtitle" id="library-status-subtitle">
              {view.subtitle}
            </p>
          </div>
          <div className="library-status-actions" id="library-status-actions" ref={menuRef}>
            <button
              className={view.scanScanning ? 'library-status-btn scanning' : 'library-status-btn'}
              id="library-status-scan-btn"
              style={view.scanVisible ? undefined : { display: 'none' }}
              onClick={() => void scan(false)}
            >
              <svg
                width="14"
                height="14"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="2.5"
              >
                <polyline points="23 4 23 10 17 10" />
                <path d="M20.49 15a9 9 0 1 1-2.12-9.36L23 10" />
              </svg>
              <span id="library-status-scan-label">{view.scanLabel}</span>
            </button>
            <button
              type="button"
              className={
                reviewWaiting
                  ? 'library-status-more library-status-more--attention'
                  : 'library-status-more'
              }
              aria-label={t('dashboard.library.moreActionsAria', {
                defaultValue: 'More library actions',
              })}
              aria-haspopup="menu"
              aria-expanded={menuOpen}
              onClick={() => setMenuOpen((open) => !open)}
            >
              {MORE_ICON}
            </button>
            <div className="library-status-menu" role="menu" hidden={!menuOpen}>
              <button
                role="menuitem"
                className="library-status-menu-item"
                id="library-status-deep-btn"
                style={view.deepVisible ? undefined : { display: 'none' }}
                onClick={pick(() => void deepScan())}
              >
                {t('dashboard.library.deepScan', { defaultValue: 'Deep scan' })}
                <span className="library-status-menu-hint">
                  {t('dashboard.library.deepScanHint', { defaultValue: 're-read every file' })}
                </span>
              </button>
              <button
                role="menuitem"
                className="library-status-menu-item"
                id="library-status-browse-btn"
                onClick={pick(() => void window.navigateToPage?.('library'))}
              >
                {t('dashboard.library.browseLibrary', { defaultValue: 'Browse library' })}
              </button>
              <button
                role="menuitem"
                className="library-status-menu-item"
                id="library-status-verify-btn"
                title={t('dashboard.library.verifyMatchesTitle', {
                  defaultValue: "Open the enrichment manager's Verify Matches repair flow",
                })}
                onClick={pick(() => window.openEnrichmentManager?.())}
              >
                {t('dashboard.library.verifyMatches', { defaultValue: 'Verify matches' })}
              </button>
              <button
                role="menuitem"
                className="library-status-menu-item"
                id="library-status-repair-btn"
                title={t('dashboard.library.openToolsCenter', {
                  defaultValue: 'Open the Tools maintenance center',
                })}
                onClick={pick(() => void window.navigateToPage?.('tools'))}
              >
                {t('dashboard.library.repair', { defaultValue: 'Repair' })}
              </button>
              <button
                role="menuitem"
                className="library-status-menu-item"
                id="library-status-backup-btn"
                title={t('dashboard.library.backupNowTitle', {
                  defaultValue: 'Back up the SoulSync database now',
                })}
                onClick={pick(() => void backupNow())}
              >
                {t('dashboard.library.backupNow', { defaultValue: 'Back up now' })}
              </button>
              <button
                role="menuitem"
                className={
                  reviewWaiting
                    ? 'library-status-menu-item library-status-btn-attention'
                    : 'library-status-menu-item'
                }
                id="library-status-review-btn"
                title={
                  reviewWaiting
                    ? t('dashboard.library.reviewWaitingTitle', {
                        defaultValue: '{{count}} downloads waiting for you to look at them',
                        count: reviewCount,
                      })
                    : t('dashboard.library.reviewTitle', {
                        defaultValue: 'Downloads waiting for review',
                      })
                }
                onClick={pick(() => void window.navigateToPage?.('active-downloads'))}
              >
                {t('dashboard.library.reviewDownloads', { defaultValue: 'Review downloads' })}
                {reviewWaiting ? (
                  <span className="library-status-btn-badge">{reviewCount}</span>
                ) : null}
              </button>
              <ScanHistoryList history={dbStats?.scan_history} />
            </div>
          </div>
        </div>
        <div
          className="library-status-progress"
          id="library-status-progress"
          style={view.progressVisible ? undefined : { display: 'none' }}
        >
          <div className="library-status-phase" id="library-status-phase">
            {progress.phase}
          </div>
          <div className="library-status-bar">
            <div
              className="library-status-bar-fill"
              id="library-status-bar-fill"
              style={{ width: `${progress.width}%` }}
            ></div>
          </div>
          <div className="library-status-progress-detail" id="library-status-progress-detail">
            {progress.detail}
          </div>
        </div>
        <div
          className="library-status-message"
          id="library-status-message"
          style={view.message ? undefined : { display: 'none' }}
        >
          {view.message?.kind === 'no-server' ? (
            <>
              {t('dashboard.library.messageNoServerPrefix', {
                defaultValue: 'SoulSync needs a media server to manage your library. Go to',
              })}{' '}
              <SettingsLink />{' '}
              {t('dashboard.library.messageNoServerSuffix', {
                defaultValue: 'to connect Plex, Jellyfin, or Navidrome.',
              })}
            </>
          ) : view.message?.kind === 'disconnected' ? (
            <>
              {t('dashboard.library.messageDisconnected', {
                defaultValue:
                  "Your {{server}} server is configured but not responding. Check that it's running and the connection details are correct in",
                server: view.message.serverName,
              })}{' '}
              <SettingsLink />.
            </>
          ) : view.message?.kind === 'empty' ? (
            <>
              {t('dashboard.library.messageEmptyPrefix', {
                defaultValue:
                  "Your server is connected but SoulSync hasn't imported your library yet. Click",
              })}{' '}
              <strong>{t('dashboard.library.scanNow', { defaultValue: 'Scan Now' })}</strong>{' '}
              {t('dashboard.library.messageEmptySuffix', {
                defaultValue: 'to pull your artists, albums, and tracks into SoulSync.',
              })}
            </>
          ) : null}
        </div>
      </div>
    </div>
  );
}
