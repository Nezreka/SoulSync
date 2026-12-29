/**
 * the video side's tool cards, on the music tools chassis.
 *
 * these were vanilla cards inside the video tools subpage (video-scan.js,
 * video-server-scan.js and the tail of video-repair.js). same endpoints, same
 * confirmations, same toasts. two things worth knowing:
 *
 * - the library scan is STARTED through video-scan.js ('soulsync:video-scan-
 *   start'), which is the one scan controller the library page and dashboard
 *   also follow. this card never writes the data-video-scan-* nodes that
 *   file still looks for: a vanilla writer inside a react tree is the trap
 *   the music tools port hit. it reads status on its own poll instead.
 * - studios and rename are admin-only on the server, so they are
 *   not shown to anyone else rather than shown and left to 403.
 */

import { useCallback, useEffect, useRef, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type {
  HeldRemoval,
  RenamePreview,
  VideoLibraryStats,
  VideoMediaTarget,
  VideoScanLibrary,
  VideoScanMode,
  VideoScanStatus,
} from '../-video-tools.api';

import { timeAgo } from '../-tools.core';
import {
  applyRenames,
  confirmHeldRemoval,
  fetchHeldRemovals,
  fetchRenamePreviewStatus,
  fetchServerScanStatus,
  fetchVideoLibraryStats,
  fetchVideoScanLibraries,
  fetchVideoScanStatus,
  formatLibrarySize,
  keepHeldRemoval,
  mediaTargetLabel,
  requestLibraryScan,
  requestServerScan,
  scanCountsLabel,
  serverLabel,
  startRenamePreview,
  stopVideoScan,
} from '../-video-tools.api';
import heldCss from './held-removals.module.css';
import { ToolCard, ToolProgress } from './tool-card';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

const SCAN_POLL_MS = 1500;
const SERVER_POLL_MS = 2000;
const RENAME_POLL_MS = 1500;

function useLibraryStats(refreshToken: number): VideoLibraryStats | null {
  const [stats, setStats] = useState<VideoLibraryStats | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetchVideoLibraryStats().then((next) => {
      if (!cancelled && next) setStats(next);
    });
    return () => {
      cancelled = true;
    };
  }, [refreshToken]);
  return stats;
}

// ── Library scan ─────────────────────────────────────────────────────────────

function isScanning(status: VideoScanStatus | null): boolean {
  return status?.state === 'scanning';
}

/** the phase line and the detail line, from one status frame. */
export function videoScanProgressText(status: VideoScanStatus | null): {
  phase: string;
  details: string;
  percent: number;
} {
  if (!status || status.state === 'idle') {
    return {
      phase: i18nT('tools.videoCards.idle', { defaultValue: 'Idle' }),
      details: '',
      percent: 0,
    };
  }
  // a scan of one library names it, and its kind of scan (#2655)
  const named = status.library
    ? i18nT('tools.videoCards.namedPhrase', {
        kind:
          status.mode === 'deep'
            ? i18nT('tools.videoCards.kindDeep', { defaultValue: 'Deep scan' })
            : status.mode === 'incremental'
              ? i18nT('tools.videoCards.kindIncremental', { defaultValue: 'Incremental update' })
              : i18nT('tools.videoCards.kindFull', { defaultValue: 'Full refresh' }),
        library: status.library,
        defaultValue: '{{kind}} of {{library}}: ',
      })
    : '';
  if (status.state === 'scanning') {
    const phase = named + (status.phase || 'scanning');
    const pct = status.percent;
    return {
      phase: phase.charAt(0).toUpperCase() + phase.slice(1),
      details: scanCountsLabel(status) + (pct != null ? ` · ${pct}%` : ''),
      // a real percentage when we know the total, else a full bar as "working"
      percent: pct != null ? pct : 100,
    };
  }
  if (status.state === 'error') {
    return {
      phase: i18nT('tools.videoCards.failed', { defaultValue: 'Failed' }),
      details:
        status.error || i18nT('tools.videoCards.scanFailed', { defaultValue: 'Scan failed' }),
      percent: 0,
    };
  }
  if (status.state === 'cancelled') {
    return {
      phase: i18nT('tools.videoCards.cancelled', { defaultValue: 'Cancelled' }),
      details: i18nT('tools.videoCards.cancelledDetails', {
        details: scanCountsLabel(status),
        defaultValue: '{{details}} (cancelled)',
      }),
      percent: 0,
    };
  }
  return {
    phase: named
      ? i18nT('tools.videoCards.namedComplete', { named, defaultValue: '{{named}}complete' })
      : i18nT('tools.videoCards.complete', { defaultValue: 'Complete' }),
    details:
      scanCountsLabel(status) +
      (status.removed
        ? i18nT('tools.videoCards.removedPart', {
            count: status.removed,
            formatted: status.removed.toLocaleString(),
            defaultValue: ', {{formatted}} removed',
          })
        : '') +
      (status.kept
        ? i18nT('tools.videoCards.keptPart', {
            count: status.kept,
            formatted: status.kept.toLocaleString(),
            defaultValue: ', {{formatted}} kept for you to review',
          })
        : ''),
    percent: 100,
  };
}

/** "246 movies are gone from Plex", said the way a title count reads */
export function heldRemovalText(hold: HeldRemoval): string {
  const server = hold.server_source.charAt(0).toUpperCase() + hold.server_source.slice(1);
  const formatted = hold.count.toLocaleString();
  if (hold.table === 'shows') {
    return i18nT('tools.videoCards.heldRemovalShows', {
      count: hold.count,
      formatted,
      server,
      defaultValue_one: "{{formatted}} show wasn't in {{server}}'s answer and was kept",
      defaultValue_other: "{{formatted}} shows weren't in {{server}}'s answer and were kept",
    });
  }
  return i18nT('tools.videoCards.heldRemovalMovies', {
    count: hold.count,
    formatted,
    server,
    defaultValue_one: "{{formatted}} movie wasn't in {{server}}'s answer and was kept",
    defaultValue_other: "{{formatted}} movies weren't in {{server}}'s answer and were kept",
  });
}

/**
 * #2488: a deep scan that couldn't confirm it read the whole library keeps
 * the titles that look removed instead of deleting most of a library on a
 * partial answer. Here an admin sees them and says remove or keep. Only the
 * SoulSync library rows go; no file is touched.
 */
export function HeldRemovals({ refreshToken }: { refreshToken: number }) {
  const { t } = useTranslation();
  const [held, setHeld] = useState<HeldRemoval[]>([]);
  const [busy, setBusy] = useState('');
  const load = useCallback(() => {
    void fetchHeldRemovals()
      .then(setHeld)
      .catch(() => setHeld([]));
  }, []);
  useEffect(load, [load, refreshToken]);
  if (!held.length) return null;

  const remove = async (hold: HeldRemoval) => {
    const shown = hold.titles.map((title) =>
      title.year ? `${title.title} (${title.year})` : title.title,
    );
    const more = hold.count - shown.length;
    const formatted = hold.count.toLocaleString();
    const confirmed = await window.showConfirmDialog?.({
      title:
        hold.table === 'shows'
          ? t('tools.videoCards.removeTitleShows', {
              count: hold.count,
              formatted,
              defaultValue: 'Remove {{formatted}} shows?',
            })
          : t('tools.videoCards.removeTitleMovies', {
              count: hold.count,
              formatted,
              defaultValue: 'Remove {{formatted}} movies?',
            }),
      message:
        (hold.at
          ? t('tools.videoCards.heldBackLead', {
              when: timeAgo(hold.at),
              defaultValue: 'A deep scan held these back {{when}}. ',
            })
          : '') +
        t('tools.videoCards.noLongerOn', {
          server: hold.server_source,
          list: shown.join(', '),
          defaultValue: "They're no longer on {{server}}: {{list}}",
        }) +
        (more > 0
          ? t('tools.videoCards.andMore', {
              count: more,
              formatted: more.toLocaleString(),
              defaultValue: ' and {{formatted}} more',
            })
          : '') +
        t('tools.videoCards.onlyRowsGo', {
          defaultValue: '. Only the SoulSync library rows go; no file is deleted.',
        }),
      confirmText: t('tools.videoCards.removeConfirm', { defaultValue: 'Remove from SoulSync' }),
      destructive: true,
    });
    if (!confirmed) return;
    setBusy(hold.key);
    try {
      const got = await confirmHeldRemoval(hold);
      toast(
        t('tools.videoCards.removedToast', {
          formatted: (got.removed ?? 0).toLocaleString(),
          defaultValue: 'Removed {{formatted}} from the library',
        }),
        'success',
      );
    } catch (e) {
      toast(
        e instanceof Error
          ? e.message
          : t('tools.videoCards.couldNotRemove', { defaultValue: 'Could not remove them' }),
        'error',
      );
    } finally {
      setBusy('');
      load();
    }
  };
  const keep = async (hold: HeldRemoval) => {
    setBusy(hold.key);
    try {
      await keepHeldRemoval(hold);
    } finally {
      setBusy('');
      load();
    }
  };

  return (
    <div className={heldCss.list} role="status">
      {held.map((hold) => (
        <div key={hold.key} className={heldCss.hold}>
          <p>
            <strong>{heldRemovalText(hold)}</strong>
            {hold.at ? ` ${timeAgo(hold.at)}` : ''}. {hold.reason ? `${hold.reason}.` : ''}
          </p>
          <div className={heldCss.actions}>
            <button type="button" disabled={busy === hold.key} onClick={() => void remove(hold)}>
              {t('tools.videoCards.reviewAndRemove', { defaultValue: 'Review and remove' })}
            </button>
            <button type="button" disabled={busy === hold.key} onClick={() => void keep(hold)}>
              {t('tools.videoCards.keepThem', { defaultValue: 'Keep them' })}
            </button>
          </div>
        </div>
      ))}
    </div>
  );
}

export function VideoLibraryScanCard() {
  const { t } = useTranslation();
  const [statsToken, setStatsToken] = useState(0);
  const stats = useLibraryStats(statsToken);
  const [status, setStatus] = useState<VideoScanStatus | null>(null);
  const [mode, setMode] = useState<VideoScanMode>('incremental');
  const [target, setTarget] = useState<string>('all');
  const [libraries, setLibraries] = useState<VideoScanLibrary[]>([]);
  const [cancelling, setCancelling] = useState(false);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const wasScanning = useRef(false);

  useEffect(() => {
    void fetchVideoScanLibraries().then(setLibraries);
  }, []);
  // 'lib:movie:Stand-Up Comedy' is one server library (#2655)
  const picked = target.startsWith('lib:')
    ? libraries.find((l) => `lib:${l.kind}:${l.title}` === target)
    : undefined;

  const poll = useCallback(async () => {
    const next = await fetchVideoScanStatus();
    if (!next) return;
    setStatus(next);
    if (isScanning(next)) {
      wasScanning.current = true;
      timer.current = setTimeout(() => void poll(), SCAN_POLL_MS);
      return;
    }
    setCancelling(false);
    if (wasScanning.current) {
      // a scan just landed: the counts on the card are stale now
      wasScanning.current = false;
      setStatsToken((token) => token + 1);
    }
  }, []);

  useEffect(() => {
    void poll();
    // video-scan.js announces scans started anywhere (library page, dashboard)
    const onProgress = () => {
      if (timer.current) return;
      timer.current = setTimeout(() => {
        timer.current = null;
        void poll();
      }, 200);
    };
    document.addEventListener('soulsync:video-scan-progress', onProgress);
    document.addEventListener('soulsync:video-scan-done', onProgress);
    return () => {
      document.removeEventListener('soulsync:video-scan-progress', onProgress);
      document.removeEventListener('soulsync:video-scan-done', onProgress);
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    };
  }, [poll]);

  const scanning = isScanning(status);

  const onRun = useCallback(() => {
    if (scanning) {
      setCancelling(true);
      void stopVideoScan();
      return;
    }
    // optimistic, so the button flips at once; the poll confirms
    if (picked) {
      setStatus({
        state: 'scanning',
        phase: 'starting',
        media_type: picked.kind,
        library: picked.title,
        mode,
        percent: 0,
      });
      void requestLibraryScan(picked, mode).catch((e: Error) =>
        toast(
          e.message ||
            t('tools.videoCards.scanDidNotStart', { defaultValue: 'The scan did not start' }),
          'error',
        ),
      );
    } else {
      setStatus({ state: 'scanning', phase: 'starting', media_type: target, percent: 0 });
      document.dispatchEvent(
        new CustomEvent('soulsync:video-scan-start', { detail: { mode, media_type: target } }),
      );
    }
    if (timer.current) clearTimeout(timer.current);
    timer.current = setTimeout(() => {
      timer.current = null;
      void poll();
    }, 800);
  }, [mode, picked, poll, scanning, target, t]);

  const progress = videoScanProgressText(status);
  const server = serverLabel(stats?.server);
  const lastScan = status?.last_scan_at
    ? timeAgo(status.last_scan_at)
    : t('tools.core.never', { defaultValue: 'Never' });

  return (
    <ToolCard
      id="video-library-scan-card"
      icon="film"
      feature
      title={
        server
          ? t('tools.videoCards.scanCardServerTitle', {
              server,
              defaultValue: '{{server}} Library Scan',
            })
          : t('tools.videoCards.scanCardTitle', { defaultValue: 'Library Scan' })
      }
      helpTool="video-scan"
      info={t('tools.videoCards.lastFullScan', {
        when: lastScan,
        defaultValue: 'Last full scan: {{when}}',
      })}
      stats={[
        {
          label: t('tools.videoCards.statMovies', { defaultValue: 'Movies:' }),
          value: (stats?.movies ?? 0).toLocaleString(),
        },
        {
          label: t('tools.videoCards.statShows', { defaultValue: 'Shows:' }),
          value: (stats?.shows ?? 0).toLocaleString(),
        },
        {
          label: t('tools.videoCards.statEpisodes', { defaultValue: 'Episodes:' }),
          value: (stats?.episodes ?? 0).toLocaleString(),
        },
        // while an anime library is usable shows / episodes leave anime out
        ...(stats?.anime != null
          ? [
              {
                label: t('tools.videoCards.statAnime', { defaultValue: 'Anime:' }),
                value: stats.anime.toLocaleString(),
              },
              {
                label: t('tools.videoCards.statAnimeEpisodes', { defaultValue: 'Anime episodes:' }),
                value: (stats.animeEpisodes ?? 0).toLocaleString(),
              },
            ]
          : []),
        {
          label: t('tools.videoCards.statSize', { defaultValue: 'Size:' }),
          value: formatLibrarySize(stats?.sizeBytes ?? 0),
        },
      ]}
      controls={
        <>
          <select
            aria-label={t('tools.videoCards.whichLibrary', {
              defaultValue: 'Which library to scan',
            })}
            title={t('tools.videoCards.whichLibraryHint', {
              defaultValue: 'Movies and TV are separate libraries, scan one or both',
            })}
            value={target}
            disabled={scanning}
            onChange={(event) => setTarget(event.target.value)}
          >
            <option value="all">
              {t('tools.videoCards.allLibraries', { defaultValue: 'All Libraries' })}
            </option>
            <option value="movie">
              {t('tools.videoCards.moviesOnly', { defaultValue: 'Movies Only' })}
            </option>
            <option value="show">
              {t('tools.videoCards.showsOnly', { defaultValue: 'TV Shows Only' })}
            </option>
            {libraries.length > 1 ? (
              <optgroup label={t('tools.videoCards.oneLibrary', { defaultValue: 'One library' })}>
                {libraries.map((l) => (
                  <option key={`${l.kind}:${l.title}`} value={`lib:${l.kind}:${l.title}`}>
                    {l.title}
                  </option>
                ))}
              </optgroup>
            ) : null}
          </select>
          <select
            aria-label={t('tools.videoCards.scanType', { defaultValue: 'Scan type' })}
            value={mode}
            disabled={scanning}
            onChange={(event) => setMode(event.target.value as VideoScanMode)}
          >
            <option value="incremental">
              {t('tools.videoCards.scanModeIncremental', { defaultValue: 'Incremental Update' })}
            </option>
            <option value="full">
              {t('tools.videoCards.scanModeFull', { defaultValue: 'Full Refresh' })}
            </option>
            <option value="deep">
              {t('tools.videoCards.scanModeDeep', { defaultValue: 'Deep Scan' })}
            </option>
          </select>
          <button type="button" disabled={cancelling} onClick={onRun}>
            {scanning
              ? cancelling
                ? t('tools.videoCards.cancelling', { defaultValue: 'Cancelling…' })
                : t('common.action.cancel', { defaultValue: 'Cancel' })
              : t('tools.videoCards.scanLibrary', { defaultValue: 'Scan Library' })}
          </button>
        </>
      }
      progress={
        <>
          <ToolProgress
            phase={
              cancelling
                ? t('tools.videoCards.cancelling', { defaultValue: 'Cancelling…' })
                : progress.phase
            }
            details={progress.details}
            percent={progress.percent}
            phaseId="video-scan-phase"
            barId="video-scan-bar"
            detailsId="video-scan-detail"
          />
          <HeldRemovals refreshToken={statsToken} />
        </>
      }
    />
  );
}

// ── Server scan ──────────────────────────────────────────────────────────────

type ServerScanPhase = 'idle' | 'starting' | 'scanning' | 'started' | 'failed' | 'complete';

/** the phase caption for a token — a literal t() call per arm, so the key
 *  collector sees each one, and the code branch above stays on the token. */
function serverScanPhaseLabel(phase: ServerScanPhase): string {
  switch (phase) {
    case 'starting':
      return i18nT('tools.videoCards.starting', { defaultValue: 'Starting…' });
    case 'scanning':
      return i18nT('tools.videoCards.scanning', { defaultValue: 'Scanning…' });
    case 'started':
      return i18nT('tools.videoCards.scanStarted', { defaultValue: 'Scan started' });
    case 'failed':
      return i18nT('tools.videoCards.failed', { defaultValue: 'Failed' });
    case 'complete':
      return i18nT('tools.videoCards.complete', { defaultValue: 'Complete' });
    default:
      return i18nT('tools.videoCards.idle', { defaultValue: 'Idle' });
  }
}

export function VideoServerScanCard() {
  const { t } = useTranslation();
  const [statsToken] = useState(0);
  const stats = useLibraryStats(statsToken);
  const [target, setTarget] = useState<VideoMediaTarget>('all');
  const [scanning, setScanning] = useState(false);
  const [phase, setPhase] = useState<ServerScanPhase>('idle');
  const [details, setDetails] = useState('');
  const [percent, setPercent] = useState(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const done = useCallback((nextPhase: ServerScanPhase, nextDetails: string) => {
    if (timer.current) clearTimeout(timer.current);
    timer.current = null;
    setScanning(false);
    setPhase(nextPhase);
    setDetails(nextDetails);
    setPercent(nextPhase === 'complete' ? 100 : 0);
  }, []);

  // the server reports no percentage, so the bar is a full "working" bar
  // while it scans and settles when it says it's done
  const poll = useCallback(
    async (mediaType: VideoMediaTarget) => {
      const status = await fetchServerScanStatus(mediaType);
      if (!status || status.scanning === false) {
        done(
          'complete',
          t('tools.videoCards.indexed', {
            target: mediaTargetLabel(mediaType),
            defaultValue: '{{target}} indexed',
          }),
        );
        return;
      }
      if (status.scanning === null) {
        done(
          'started',
          t('tools.videoCards.scanStartedDetails', {
            defaultValue: "Server can't report progress",
          }),
        );
        return;
      }
      setPhase('scanning');
      setDetails(
        t('tools.videoCards.serverIsIndexing', {
          target: mediaTargetLabel(mediaType),
          defaultValue: 'Server is indexing {{target}}…',
        }),
      );
      setPercent(100);
      timer.current = setTimeout(() => void poll(mediaType), SERVER_POLL_MS);
    },
    [done, t],
  );

  // already mid-scan when the page opened: pick it back up
  useEffect(() => {
    let cancelled = false;
    void fetchServerScanStatus('all').then((status) => {
      if (cancelled || !status || status.scanning !== true) return;
      setScanning(true);
      setPhase('scanning');
      setPercent(100);
      timer.current = setTimeout(() => void poll('all'), 1200);
    });
    return () => {
      cancelled = true;
      if (timer.current) clearTimeout(timer.current);
      timer.current = null;
    };
  }, [poll]);

  const start = useCallback(async () => {
    if (scanning) return;
    const mediaType = target;
    setScanning(true);
    setPhase('starting');
    setDetails(
      t('tools.videoCards.askingServerToScan', {
        target: mediaTargetLabel(mediaType),
        defaultValue: 'Asking the server to scan {{target}}…',
      }),
    );
    setPercent(100);
    const result = await requestServerScan(mediaType);
    if (result && result.ok === false) {
      done(
        'failed',
        result.error ||
          t('tools.videoCards.serverScanFailed', { defaultValue: 'Server scan failed' }),
      );
      return;
    }
    timer.current = setTimeout(() => void poll(mediaType), 800);
  }, [done, poll, scanning, target, t]);

  const server = serverLabel(stats?.server);

  return (
    <ToolCard
      id="video-server-scan-card"
      icon="server"
      title={
        server
          ? t('tools.videoCards.serverScanServerTitle', {
              server,
              defaultValue: '{{server}} Server Scan',
            })
          : t('tools.videoCards.serverScanTitle', { defaultValue: 'Server Scan' })
      }
      helpTool="video-server-scan"
      info={t('tools.videoCards.serverScanInfo', {
        defaultValue:
          'Tell the media server to scan its folders for newly-downloaded movies and episodes, then a Library Scan pulls them into SoulSync.',
      })}
      controls={
        <>
          <select
            aria-label={t('tools.videoCards.serverWhichLibrary', {
              defaultValue: 'Which library the server should scan',
            })}
            title={t('tools.videoCards.serverWhichLibraryHint', {
              defaultValue: 'Movies and TV are separate server libraries, scan one or both',
            })}
            value={target}
            disabled={scanning}
            onChange={(event) => setTarget(event.target.value as VideoMediaTarget)}
          >
            <option value="all">
              {t('tools.videoCards.allLibraries', { defaultValue: 'All Libraries' })}
            </option>
            <option value="movie">
              {t('tools.videoCards.moviesOnly', { defaultValue: 'Movies Only' })}
            </option>
            <option value="show">
              {t('tools.videoCards.showsOnly', { defaultValue: 'TV Shows Only' })}
            </option>
          </select>
          <button type="button" disabled={scanning} onClick={() => void start()}>
            {scanning
              ? t('tools.videoCards.scanning', { defaultValue: 'Scanning…' })
              : t('tools.videoCards.scanServer', { defaultValue: 'Scan Server' })}
          </button>
        </>
      }
      progress={
        <ToolProgress
          phase={serverScanPhaseLabel(phase)}
          details={details}
          percent={percent}
          phaseId="video-srvscan-phase"
          barId="video-srvscan-bar"
          detailsId="video-srvscan-detail"
        />
      }
    />
  );
}

// ── Mass rename ──────────────────────────────────────────────────────────────

export function VideoMassRenameCard() {
  const { t } = useTranslation();
  const [preview, setPreview] = useState<RenamePreview | null>(null);
  const [scanning, setScanning] = useState(false);
  const [applying, setApplying] = useState(false);
  const [doneNote, setDoneNote] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);

  useEffect(
    () => () => {
      if (timer.current) clearTimeout(timer.current);
    },
    [],
  );

  const settle = useCallback(
    (result: RenamePreview) => {
      setScanning(false);
      setPreview(result);
      if (!result.success) {
        toast(
          t('tools.videoCards.renamePreviewFailed', { defaultValue: 'Rename preview failed' }),
          'error',
        );
      }
    },
    [t],
  );

  // the preview runs on a server worker (resolving every path is minutes on a
  // big library), so it's started and then polled for a live count
  const poll = useCallback(async () => {
    const result = await fetchRenamePreviewStatus();
    if (result.success && !result.ready) {
      setPreview(result);
      timer.current = setTimeout(() => void poll(), RENAME_POLL_MS);
      return;
    }
    settle(result);
  }, [settle]);

  const runPreview = useCallback(async () => {
    setDoneNote(null);
    setScanning(true);
    setPreview(null);
    const result = await startRenamePreview();
    if (result.success && !result.ready) {
      setPreview(result);
      timer.current = setTimeout(() => void poll(), RENAME_POLL_MS);
      return;
    }
    settle(result);
  }, [poll, settle]);

  const apply = useCallback(async () => {
    const confirmed = await window.showConfirmDialog?.({
      title: t('tools.videoCards.renameConfirmTitle', {
        defaultValue: 'Rename these files on disk?',
      }),
      message: t('tools.videoCards.renameConfirmMessage', {
        defaultValue:
          'Every previewed file is moved to its template name. Sidecars travel along; occupied destinations are skipped, never overwritten.',
      }),
      confirmText: t('tools.videoCards.renameConfirm', { defaultValue: 'Rename' }),
      destructive: true,
    });
    if (!confirmed) return;
    setApplying(true);
    try {
      const result = await applyRenames();
      if (result?.success) {
        toast(
          t('tools.videoCards.renamedToast', {
            count: result.renamed ?? 0,
            formatted: String(result.renamed ?? 0),
            skipped: result.skipped
              ? t('tools.videoCards.renamedSkipped', {
                  count: result.skipped,
                  formatted: String(result.skipped),
                  defaultValue: ', {{formatted}} skipped',
                })
              : '',
            defaultValue: '{{formatted}} file(s) renamed{{skipped}}',
          }),
          'success',
        );
        setPreview(null);
        setDoneNote(
          t('tools.videoCards.renameDoneNote', {
            defaultValue: 'Done. Run a library scan so the server re-adopts the names.',
          }),
        );
      } else {
        toast(
          result?.error || t('tools.videoCards.renameFailed', { defaultValue: 'Rename failed' }),
          'error',
        );
      }
    } catch {
      toast(t('tools.videoCards.renameFailed', { defaultValue: 'Rename failed' }), 'error');
    } finally {
      setApplying(false);
    }
  }, [t]);

  const entries = preview?.success && preview.ready !== false ? preview.entries || [] : [];
  const ready = Boolean(preview?.success && preview.ready !== false);

  return (
    <ToolCard
      id="video-rename-card"
      icon="rename"
      title={t('tools.videoCards.renameCardTitle', { defaultValue: 'Mass Rename' })}
      helpTool="video-rename"
      info={t('tools.videoCards.renameInfo', {
        defaultValue:
          'Re-render every file name to your current naming templates (Settings → Organization). Preview first: nothing moves until you apply. Subtitles and sidecars travel with their file, and the server re-adopts the names on its next scan.',
      })}
      controls={
        <>
          <button type="button" disabled={scanning} onClick={() => void runPreview()}>
            {scanning
              ? t('tools.videoCards.scanning', { defaultValue: 'Scanning…' })
              : t('tools.videoCards.preview', { defaultValue: 'Preview' })}
          </button>
          {ready && entries.length ? (
            <button type="button" disabled={applying} onClick={() => void apply()}>
              {applying
                ? t('tools.videoCards.renaming', { defaultValue: 'Renaming…' })
                : t('tools.videoCards.applyRenames', { defaultValue: 'Apply renames' })}
            </button>
          ) : null}
        </>
      }
    >
      <div className="vbk-list">
        {doneNote ? <div className="vbk-empty">{doneNote}</div> : null}
        {scanning && preview?.success && !preview.ready ? (
          <div className="vbk-empty">
            {t('tools.videoCards.scanningLibrary', { defaultValue: 'Scanning your library…' })}
            {preview.total ? ` (${preview.done || 0} / ${preview.total})` : ''}
          </div>
        ) : scanning ? (
          <div className="vbk-empty">
            {t('tools.videoCards.scanningLibrary', { defaultValue: 'Scanning your library…' })}
          </div>
        ) : null}
        {preview && !preview.success && !scanning ? (
          <div className="vbk-empty">
            {t('tools.videoCards.previewFailedDetail', {
              error: preview.error ? `: ${preview.error}` : '',
              defaultValue: 'Preview failed{{error}}. Check the app log for details.',
            })}
          </div>
        ) : null}
        {ready && !scanning ? (
          entries.length ? (
            <>
              <div className="vbk-row">
                <span className="vbk-name">
                  <strong>
                    {t('tools.videoCards.filesDiffer', {
                      count: entries.length,
                      formatted: String(entries.length),
                      defaultValue: '{{formatted}} file(s)',
                    })}
                  </strong>{' '}
                  {t('tools.videoCards.filesDifferTail', {
                    count: entries.length,
                    defaultValue: 'differ from your templates',
                  })}
                  {preview?.unresolved
                    ? t('tools.videoCards.unresolvedSkipped', {
                        count: preview.unresolved,
                        formatted: String(preview.unresolved),
                        defaultValue: ' · {{formatted}} unresolved path(s) skipped',
                      })
                    : ''}
                  {preview?.held
                    ? t('tools.videoCards.heldBackSuffix', {
                        count: preview.held,
                        formatted: String(preview.held),
                        defaultValue:
                          " · {{formatted}} held back (an id their name uses isn't stored; see Naming Conformance)",
                      })
                    : ''}
                </span>
              </div>
              {entries.slice(0, 8).map((entry) => (
                <div className="vbk-row" key={`${entry.current}->${entry.proposed}`}>
                  <span className="vbk-name" title={`${entry.current} → ${entry.proposed}`}>
                    {entry.title}
                  </span>
                </div>
              ))}
              {entries.length > 8 ? (
                <div className="vbk-empty">
                  {t('tools.videoCards.andMoreRenames', {
                    count: entries.length - 8,
                    formatted: String(entries.length - 8),
                    defaultValue: '…and {{formatted}} more',
                  })}
                </div>
              ) : null}
            </>
          ) : preview?.unresolved ? (
            // empty can mean "already tidy" OR "couldn't resolve a single
            // path": say which, or the second reads as a no-op
            <div className="vbk-empty">
              {t('tools.videoCards.noRenamesUnresolved', {
                count: preview.unresolved,
                formatted: String(preview.unresolved),
                defaultValue:
                  'No renames: none of your {{formatted}} file path(s) could be resolved to a file on disk (check Settings → Organization library paths).',
              })}
            </div>
          ) : preview?.held ? (
            <div className="vbk-empty">
              {t('tools.videoCards.noRenamesHeld', {
                count: preview.held,
                formatted: String(preview.held),
                defaultValue:
                  "No renames: {{formatted}} file(s) are held back because an id or an anime episode's absolute number their name uses isn't stored yet. Naming Conformance lists the titles missing an id.",
              })}
            </div>
          ) : (
            <div className="vbk-empty">
              {t('tools.videoCards.allMatches', {
                defaultValue: 'Everything already matches your naming templates.',
              })}
            </div>
          )
        ) : null}
      </div>
    </ToolCard>
  );
}

// ── Studios ──────────────────────────────────────────────────────────────────

/**
 * the two visual editors, launchable from here as well as the dashboard. the
 * buttons carry the same data attributes the dashboard's launchers do, and
 * video-side.js opens the editor from a document-level click handler, so
 * there is exactly one way each studio opens.
 */
export function VideoStudioCards() {
  const { t } = useTranslation();
  return (
    <>
      <ToolCard
        id="video-overlay-studio-card"
        icon="image"
        title={t('tools.videoCards.overlayStudioTitle', { defaultValue: 'Overlay Studio' })}
        helpTool="video-overlay-studio"
        variant="launcher"
        info={t('tools.videoCards.overlayStudioInfo', {
          defaultValue:
            'Design poster overlays (ratings, resolution, awards…) in a visual editor and apply them to your whole library: filtered targeting, nightly re-apply, clean-art restore.',
        })}
        controls={
          <button type="button" data-video-overlay-studio>
            {t('tools.videoCards.overlayStudioOpen', { defaultValue: 'Open Overlay Studio' })}
          </button>
        }
      />
      <ToolCard
        id="video-collection-studio-card"
        icon="grid"
        title={t('tools.videoCards.collectionStudioTitle', { defaultValue: 'Collection Studio' })}
        helpTool="video-collection-studio"
        variant="launcher"
        info={t('tools.videoCards.collectionStudioInfo', {
          defaultValue:
            'Build living collections: charts, franchises, universes, seasonal windows, smart rules, with generated posters, server sync and wishlist tie-ins.',
        })}
        controls={
          <button type="button" data-video-collection-studio>
            {t('tools.videoCards.collectionStudioOpen', {
              defaultValue: 'Open Collection Studio',
            })}
          </button>
        }
      />
    </>
  );
}
