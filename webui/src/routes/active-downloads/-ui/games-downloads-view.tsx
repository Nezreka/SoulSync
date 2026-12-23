/**
 * The unified downloads page's GAMES view (P2).
 *
 * Uses the exact shared DlHeader + dl-parts grammar (dlc-list, dlc-row,
 * DlLead, DlShield, DlButton, DlMore, DlSheet, adl-empty / vdpg-empty) so
 * game downloads, set extractions, and DAT hash verifications read and feel
 * identical to Music and Video downloads.
 */

import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Link, useNavigate } from '@tanstack/react-router';
import { useMemo, useState } from 'react';

import type {
  GamesBlockedRelease,
  GamesDownloadItem,
  GamesDownloadJob,
  GamesDownloadsGuard,
  GamesLoopCleanupReport,
  GamesWishAttempts,
} from '@/routes/games/-games.types';

import { appURL } from '@/platform/url-base';
import {
  cancelGamesDownload,
  clearFailedGamesDownloads,
  deleteGamesDownload,
  allowGamesReleaseAgain,
  cleanupGamesWishLoop,
  clearGamesBlocklist,
  fetchGamesBlockedReleases,
  fetchGamesDownloads,
  fetchGamesWishBlocklist,
  keepWaitingGamesDownload,
  pollGamesDownloads,
  resetGamesWish,
  resumeGamesDownloads,
  retryGamesDownload,
  sweepGamesSeeding,
} from '@/routes/games/-games.api';
import { formatBytes } from '@/routes/games/-games.format';
import { ConsoleLogo } from '@/routes/games/-ui/console-logos';

import type { JourneyStep } from '../-dl.format';
import type { ActionMenuItem } from '../../artist-detail/-ui/action-menu';
import type { DlFact } from './dl-parts';

import { formatSpeed } from '../-adl.helpers';
import { clockTime, parseStamp } from '../-dl.format';
import { AdlClientsTab } from './adl-clients';
import {
  DlHeader,
  type DlHeaderChip,
  type DlHeaderTab,
  type DlLive,
  quietLine,
  useReportActive,
} from './dl-header';
import {
  DlButton,
  DlFileBadge,
  DlGlyph,
  DlIcon,
  DlLead,
  DlMore,
  DlSheet,
  DlShield,
  copyText,
} from './dl-parts';

type GdlView =
  | 'downloads'
  | 'set_extractions'
  | 'hash_verification'
  | 'blocked'
  | 'wishes'
  | 'clients';

/** the breaker tripped: every games download is paused until you resume */
function PausedCallout({
  guard,
  onResume,
  busy,
}: {
  guard: GamesDownloadsGuard;
  onResume: () => void;
  busy: boolean;
}) {
  return (
    <div className="dlc-callout dlc-callout-warn" data-gdl-paused>
      {DlIcon.bang}
      <div>
        <b>Game downloads are paused.</b>
        <p>{guard.reason || 'Too many downloads started too fast.'}</p>
      </div>
      <DlButton primary onClick={onResume} disabled={busy}>
        Resume downloads
      </DlButton>
    </div>
  );
}

/** what the loop cleanup found: it stops downloads and touches no file */
function cleanupLine(report: GamesLoopCleanupReport): string {
  const parts = [`Stopped ${report.cancelled} download${report.cancelled === 1 ? '' : 's'}.`];
  if (report.rewritten.length) {
    const worst = report.rewritten[0];
    parts.push(
      `${report.rewritten.length} library file${report.rewritten.length === 1 ? ' was' : 's were'} written more than once (${worst.file}: ${worst.times} times).`,
    );
  }
  if (report.duplicates.length) {
    parts.push(
      `${report.duplicates.length} file${report.duplicates.length === 1 ? ' is' : 's are'} in the library twice under different names.`,
    );
  }
  if (report.slskd_leftovers.length) {
    parts.push(
      `${report.slskd_leftovers.length} of its file${report.slskd_leftovers.length === 1 ? ' is' : 's are'} still in the Soulseek downloads folder (${formatBytes(report.slskd_leftover_bytes)}).`,
    );
  }
  if (parts.length === 1) parts.push('Nothing else to tidy.');
  return parts.join(' ');
}

/** one wish's blocklist: what failed for it, never tried for it again */
function WishBlocklist({ wishlistId }: { wishlistId: number }) {
  const q = useQuery({
    queryKey: ['games', 'downloads', 'wish-blocklist', wishlistId],
    queryFn: () => fetchGamesWishBlocklist(wishlistId),
  });
  if (q.isPending) return <div className="dlc-loading">Loading its blocklist…</div>;
  const entries = q.data?.entries ?? [];
  if (!entries.length) return <div className="dlc-empty-line">Nothing blocked for this wish.</div>;
  const kindLabel = (kind: string) =>
    kind === 'peer' ? 'Peer' : kind === 'sha1' ? 'Checksum' : 'File';
  return (
    <div className="dlc-list" data-gdl-wish-blocklist={wishlistId}>
      {entries.map((e) => (
        <div className="dlc-row dlc-row-failed" key={e.id}>
          <div className="dlc-main">
            <div className="dlc-title">{e.label}</div>
            <div className="dlc-sub">{e.reason || 'Failed for this wish'}</div>
          </div>
          <div className="dlc-meta">
            <span className="dlc-tags">
              <span className="dlc-tag dlc-tag-lang">{kindLabel(e.kind)}</span>
            </span>
          </div>
        </div>
      ))}
    </div>
  );
}

/** every wish's attempts against its budget, why it stopped, and its blocklist */
function WishAttemptsList({
  wishes,
  onReset,
  onClearBlocklist,
  onCleanup,
  reports,
}: {
  wishes: GamesWishAttempts[];
  onReset: (id: number) => void;
  onClearBlocklist: (id: number) => void;
  onCleanup: (w: GamesWishAttempts) => void;
  reports: Record<number, GamesLoopCleanupReport>;
}) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="dlc-list" data-gdl-wishes>
      {wishes.map((w) => {
        const isOpen = open === w.wishlist_id;
        const report = reports[w.wishlist_id];
        return (
          <div key={w.wishlist_id}>
            <div
              className={`dlc-row${w.stopped_reason ? ' dlc-row-failed' : ''}`}
              data-gdl-wish={w.wishlist_id}
            >
              <div className="dlc-main">
                <div className="dlc-title">{w.game_name}</div>
                <div className="dlc-sub">
                  {w.attempts} of {w.budget} downloads used · {(w.system || '').toUpperCase()}
                  {w.stopped_reason
                    ? ` · ${w.stopped_reason}`
                    : w.last_result
                      ? ` · ${w.last_result}`
                      : ''}
                </div>
              </div>
              <div className="dlc-meta">
                <span className="dlc-tags">
                  {w.blocked_count ? (
                    <span className="dlc-tag dlc-tag-lang">{w.blocked_count} blocked</span>
                  ) : null}
                  {w.active_count ? (
                    <span className="dlc-tag dlc-tag-lang">{w.active_count} active</span>
                  ) : null}
                </span>
              </div>
              <div className="dlc-acts">
                {w.blocked_count ? (
                  <DlButton onClick={() => setOpen(isOpen ? null : w.wishlist_id)}>
                    {isOpen ? 'Hide blocklist' : 'Blocklist'}
                  </DlButton>
                ) : null}
                <DlButton
                  primary={Boolean(w.stopped_reason)}
                  onClick={() => onReset(w.wishlist_id)}
                >
                  Reset attempts
                </DlButton>
                {w.blocked_count ? (
                  <DlButton onClick={() => onClearBlocklist(w.wishlist_id)}>
                    Clear blocklist
                  </DlButton>
                ) : null}
                {w.active_count ? (
                  <DlButton danger onClick={() => onCleanup(w)}>
                    Stop its downloads
                  </DlButton>
                ) : null}
              </div>
            </div>
            {report ? <div className="dlc-empty-line">{cleanupLine(report)}</div> : null}
            {isOpen ? <WishBlocklist wishlistId={w.wishlist_id} /> : null}
          </div>
        );
      })}
    </div>
  );
}

/** releases blocklisted for a game, grouped by game: each can be let back in,
 * or all of a game's at once. still here after Clear failed */
function BlockedReleases({
  releases,
  onAllow,
  onAllowAll,
}: {
  releases: GamesBlockedRelease[];
  onAllow: (id: number) => void;
  onAllowAll: (gameId: number, name: string) => void;
}) {
  const groups = useMemo(() => {
    const byGame = new Map<number, GamesBlockedRelease[]>();
    for (const r of releases) {
      const list = byGame.get(r.game_id) ?? [];
      list.push(r);
      byGame.set(r.game_id, list);
    }
    return [...byGame.values()];
  }, [releases]);
  return (
    <div className="dlc-list" data-gdl-blocked>
      {groups.map((group) => {
        const name = group[0].game_name || 'Unknown game';
        return group.map((r, i) => (
          <div className="dlc-row dlc-row-failed" key={r.id} data-blocked-id={r.id}>
            <div className="dlc-main">
              <div className="dlc-title">{r.release_title || 'Unnamed release'}</div>
              <div className="dlc-sub">
                {name} · {r.skipped_by_user ? 'You skipped it' : r.reason || 'Stalled'}
              </div>
            </div>
            <div className="dlc-meta">
              <span className="dlc-tags">
                <span className="dlc-tag dlc-tag-lang">{sourceLabel(r.source)}</span>
              </span>
            </div>
            <div className="dlc-acts">
              <DlButton onClick={() => onAllow(r.id)}>Allow again</DlButton>
              {i === 0 && group.length > 1 ? (
                <DlButton onClick={() => onAllowAll(r.game_id, name)}>
                  Allow all {group.length}
                </DlButton>
              ) : null}
            </div>
          </div>
        ));
      })}
    </div>
  );
}

const ACTIVE_STATUSES = new Set(['queued', 'downloading', 'extracting', 'verifying']);

/** rows per page of history (every list but the Active chip) */
export const GDL_PAGE_SIZE = 50;
/** the Active chip shows this many before "Show all" */
export const GDL_ACTIVE_FOLD = 25;

/** a downloads-tab chip as the server's status filter (groups expand there) */
function chipStatus(filter: string): string | undefined {
  return filter === 'all' ? undefined : filter;
}

/**
 * "51–100 of 312" with older/newer: the history lists page on the server, so
 * hundreds of rows never render at once and the count is the real total.
 */
export function GdlPager({
  page,
  total,
  pageSize = GDL_PAGE_SIZE,
  onPage,
  noun,
}: {
  page: number;
  total: number;
  pageSize?: number;
  onPage: (next: number) => void;
  noun: string;
}) {
  if (total <= pageSize) return null;
  const pages = Math.ceil(total / pageSize);
  const first = page * pageSize + 1;
  const last = Math.min(total, (page + 1) * pageSize);
  return (
    <nav className="dlc-pager" aria-label={`${noun} pages`} data-gdl-pager>
      <span className="dlc-pager-range">
        {first.toLocaleString()}–{last.toLocaleString()} of {total.toLocaleString()} {noun}
      </span>
      <button
        type="button"
        className="dlc-more-link"
        disabled={page <= 0}
        onClick={() => onPage(page - 1)}
      >
        Newer
      </button>
      <button
        type="button"
        className="dlc-more-link"
        disabled={page >= pages - 1}
        onClick={() => onPage(page + 1)}
      >
        Older
      </button>
    </nav>
  );
}
const FAILED_STATUSES = new Set(['failed', 'cancelled']);

function clampPct(v: number | null | undefined): number {
  return Math.max(0, Math.min(100, Number(v) || 0));
}

function sourceLabel(source: string | null | undefined): string {
  if (!source) return 'Unknown';
  if (source === 'soulseek') return 'Soulseek';
  if (source === 'torrent') return 'Torrent';
  if (source === 'usenet') return 'Usenet';
  return source;
}

function formatEta(seconds: number | null | undefined): string {
  if (!seconds || seconds <= 0) return '';
  if (seconds < 60) return `${Math.round(seconds)}s`;
  const m = Math.floor(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return `${h}h ${m % 60}m`;
}

function downloadStatusMeta(status: string): { cls: string; label: string } {
  switch (status) {
    case 'queued':
      return { cls: 'queued', label: 'Queued' };
    case 'downloading':
      return { cls: 'downloading', label: 'Downloading' };
    case 'extracting':
      return { cls: 'importing', label: 'Extracting set' };
    case 'verifying':
      return { cls: 'importing', label: 'Verifying DAT' };
    case 'completed':
      return { cls: 'completed', label: 'Verified & filed' };
    case 'hash_failed':
      return { cls: 'failed', label: 'Hash failed' };
    case 'failed':
      return { cls: 'failed', label: 'Failed' };
    case 'cancelled':
      return { cls: 'cancelled', label: 'Cancelled' };
    default:
      return { cls: 'queued', label: status };
  }
}

function resolveArtUrl(raw: string | null | undefined): string | null {
  if (!raw) return null;
  if (raw.startsWith('http://') || raw.startsWith('https://')) return raw;
  return appURL(raw);
}

function isChdmanMissing(row: GamesDownloadItem): boolean {
  if (row.status !== 'hash_failed') return false;
  const text = `${row.error ?? ''} ${row.verification_detail ?? ''}`.toLowerCase();
  return text.includes('chdman') && (text.includes('required') || text.includes('not installed'));
}

/** stuck, not just held back by the client (its queue, paused by hand) */
function isStuck(row: GamesDownloadItem): boolean {
  return Boolean(row.stall?.can_snooze) && ACTIVE_STATUSES.has(row.status);
}

/** the SoulSync confirm before a release is dropped: what happens, plainly */
async function confirmSkip(row: GamesDownloadItem, deleteFiles: boolean): Promise<boolean> {
  const what = row.release_title || 'This release';
  const options = {
    title: deleteFiles ? 'Try another release and delete this one?' : 'Try another release?',
    message: deleteFiles
      ? `${what} is removed from the download client with everything it has downloaded, and never grabbed again for ${row.game_name}. SoulSync then grabs the next release.`
      : `${what} is removed from the download client and never grabbed again for ${row.game_name}. What it has downloaded stays on disk. SoulSync then grabs the next release.`,
    confirmText: deleteFiles ? 'Try another and delete' : 'Try another',
    cancelText: 'Keep this one',
    destructive: deleteFiles,
  };
  if (typeof window.showConfirmDialog === 'function') return window.showConfirmDialog(options);
  return window.confirm(options.message);
}

function downloadRowSub(row: GamesDownloadItem): { text: string; tone?: 'bad' | 'live' } {
  const pct = clampPct(row.progress);
  const peer = row.source === 'soulseek' && row.username ? `@${row.username}` : null;
  if (row.status === 'hash_failed' || FAILED_STATUSES.has(row.status)) {
    const why = row.error || row.verification_detail || downloadStatusMeta(row.status).label;
    return {
      text: row.stall?.kind === 'gave_up' ? `${row.stall.text} · ${why}` : why,
      tone: 'bad',
    };
  }
  if (row.stall && ACTIVE_STATUSES.has(row.status)) {
    // "No peers for 32 min, trying another release in 13 min"
    return { text: row.stall.text, tone: isStuck(row) ? 'bad' : 'live' };
  }
  if (row.status === 'queued') {
    return {
      text: ['Waiting for a free slot', peer, sourceLabel(row.source), row.indexer_name]
        .filter(Boolean)
        .join(' · '),
      tone: 'live',
    };
  }
  if (row.status === 'extracting') {
    return { text: 'Extracting wanted titles from cartridge set', tone: 'live' };
  }
  if (row.status === 'verifying') {
    return { text: 'Verifying ROM hash against No-Intro / Redump DAT', tone: 'live' };
  }
  if (row.status === 'downloading') {
    if (pct === 0 && !row.speed_bps) {
      return {
        text: ['Connecting', peer, sourceLabel(row.source), row.indexer_name]
          .filter(Boolean)
          .join(' · '),
        tone: 'live',
      };
    }
    const got = row.size_bytes
      ? `${formatBytes((row.size_bytes * pct) / 100)} of ${formatBytes(row.size_bytes)}`
      : '';
    return {
      text: [peer, sourceLabel(row.source), row.indexer_name, got].filter(Boolean).join(' · '),
      tone: 'live',
    };
  }
  if (row.status === 'completed') {
    return {
      text:
        [row.developer, row.filed_filename || row.release_title, 'In your library']
          .filter(Boolean)
          .join(' · ') || 'In your library',
    };
  }
  return { text: [row.developer, row.release_title].filter(Boolean).join(' · ') };
}

function GameDownloadHero({ row }: { row: GamesDownloadItem }) {
  const poster = resolveArtUrl(row.boxart_url);
  const backdrop = resolveArtUrl(row.backdrop_url) || poster;
  const bits = [
    row.release_year,
    row.rating != null ? `★ ${Math.round(row.rating)}/100` : '',
    row.developer || row.publisher,
    row.system_name || row.system.toUpperCase(),
    row.age_rating,
  ].filter(Boolean);
  const genres = (row.genres ?? []).slice(0, 4).join(' · ');

  if (!poster && !bits.length && !genres && !row.summary) {
    return null;
  }

  return (
    <div className="dlc-hero">
      {backdrop ? (
        <div className="dlc-hero-wash" style={{ backgroundImage: `url('${backdrop}')` }} />
      ) : null}
      {poster ? (
        <div
          className="dlc-still dlc-still-poster"
          style={{ backgroundImage: `url('${poster}')` }}
        />
      ) : null}
      <div className="dlc-hero-body">
        <div className="dlc-hero-title">
          {row.game_name}
          {row.disc_label ? ` · ${row.disc_label}` : ''}
        </div>
        {bits.length ? <div className="dlc-hero-line">{bits.join(' · ')}</div> : null}
        {genres ? <div className="dlc-hero-line">{genres}</div> : null}
        {row.summary ? <p className="dlc-hero-text">{row.summary}</p> : null}
      </div>
    </div>
  );
}

function gameJourney(row: GamesDownloadItem): JourneyStep[] {
  const created = clockTime(parseStamp(row.created_at));
  const completed = clockTime(parseStamp(row.completed_at));
  const updated = clockTime(parseStamp(row.updated_at));
  const steps: JourneyStep[] = [];

  steps.push({
    key: 'found',
    state: 'done',
    title: `Matched via ${sourceLabel(row.source)}`,
    detail: row.indexer_name ? `${row.indexer_name} · ${row.release_title}` : row.release_title,
    time: created,
  });

  const dlState: JourneyStep['state'] =
    row.status === 'queued'
      ? 'todo'
      : row.status === 'downloading'
        ? 'now'
        : row.status === 'failed' || row.status === 'cancelled'
          ? 'fail'
          : 'done';
  steps.push({
    key: 'download',
    state: dlState,
    title:
      dlState === 'done'
        ? 'Downloaded'
        : dlState === 'now'
          ? `Downloading (${Math.round(clampPct(row.progress))}%)`
          : dlState === 'fail'
            ? row.status === 'cancelled'
              ? 'Cancelled'
              : 'Download failed'
            : 'Queued for download',
    detail:
      dlState === 'fail'
        ? row.error || undefined
        : row.size_bytes
          ? formatBytes(row.size_bytes)
          : undefined,
    time: dlState === 'fail' ? updated : undefined,
  });

  if (row.is_set_pack) {
    const extState: JourneyStep['state'] =
      row.status === 'extracting'
        ? 'now'
        : row.status === 'verifying' || row.status === 'completed' || row.status === 'hash_failed'
          ? 'done'
          : 'todo';
    steps.push({
      key: 'extract',
      state: extState,
      title: 'Cartridge set extraction',
      detail:
        extState === 'done'
          ? 'Extracted only the wishlisted ROM(s)'
          : extState === 'now'
            ? 'Scanning archive for wanted ROMs'
            : 'Will extract wanted titles once downloaded',
    });
  }

  const verifyState: JourneyStep['state'] =
    row.status === 'verifying'
      ? 'now'
      : row.status === 'hash_failed' || row.verification_status === 'failed'
        ? 'fail'
        : row.status === 'completed' || row.verification_status === 'passed'
          ? 'done'
          : 'todo';
  steps.push({
    key: 'verify',
    state: verifyState,
    title: 'DAT hash verification',
    detail:
      row.verification_detail ||
      (verifyState === 'done'
        ? 'Matched official No-Intro / Redump checksum'
        : verifyState === 'fail'
          ? 'Hash mismatch — never filed as verified'
          : 'Pending checksum verification'),
    time: verifyState === 'fail' ? updated : undefined,
  });

  steps.push({
    key: 'filed',
    state: row.status === 'completed' ? 'done' : 'todo',
    title: row.status === 'completed' ? 'Filed into library' : 'Library filing',
    detail: row.filed_filename || undefined,
    time: row.status === 'completed' ? completed : undefined,
  });

  return steps;
}

const GamepadFallback = (
  <svg
    width="18"
    height="18"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.8"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <rect x="2" y="6" width="20" height="12" rx="4" />
    <path d="M6 12h4M8 10v4" />
    <circle cx="15" cy="11" r="1" />
    <circle cx="17" cy="13" r="1" />
  </svg>
);

const ArchiveGlyph = (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <rect x="3" y="4" width="18" height="4" rx="1" />
    <path d="M5 8v11a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8" />
    <path d="M10 12h4" />
  </svg>
);

const ShieldGlyph = (
  <svg
    width="16"
    height="16"
    viewBox="0 0 24 24"
    fill="none"
    stroke="currentColor"
    strokeWidth="1.9"
    strokeLinecap="round"
    strokeLinejoin="round"
    aria-hidden="true"
  >
    <path d="M12 3l8 3v6c0 5-3.5 8-8 9-4.5-1-8-4-8-9V6z" />
    <path d="m9 12 2 2 4-4" />
  </svg>
);

function GamesSkeleton() {
  return (
    <div className="dlc-list" aria-hidden="true">
      {[0, 1, 2, 3].map((i) => (
        <div className="dlc-row dlc-skel" key={i}>
          <div className="dlc-lead">
            <span className="dlc-art dlc-art-empty" />
          </div>
          <div className="dlc-main">
            <div className="dlc-skel-line" style={{ width: `${38 + ((i * 17) % 28)}%` }} />
            <div
              className="dlc-skel-line dlc-skel-sm"
              style={{ width: `${24 + ((i * 13) % 22)}%` }}
            />
          </div>
        </div>
      ))}
    </div>
  );
}

function DownloadRow({
  row,
  open,
  onToggle,
  onRetry,
  onSkip,
  onKeepWaiting,
  onAllowAgain,
  onClearBlocklist,
  onCancel,
  onDismiss,
}: {
  row: GamesDownloadItem;
  open: boolean;
  onToggle: (id: number) => void;
  onRetry: (id: number) => void;
  /** drop an active download's release and grab the next (after the confirm) */
  onSkip: (id: number, deleteFiles: boolean) => void;
  onKeepWaiting: (id: number) => void;
  onAllowAgain: (id: number) => void;
  onClearBlocklist: (gameId: number) => void;
  onCancel: (id: number) => void;
  onDismiss: (id: number) => void;
}) {
  const navigate = useNavigate();
  const info = downloadStatusMeta(row.status);
  const isActive = ACTIVE_STATUSES.has(row.status);
  const isFailed = row.status === 'hash_failed' || FAILED_STATUSES.has(row.status);
  const needsChdman = isChdmanMissing(row);
  const canRetry = row.status === 'failed' || row.status === 'hash_failed';
  // any active download can be swapped for another release from the menu,
  // behind the confirm; a stuck one gets it as a button
  const canSkip = row.status === 'queued' || row.status === 'downloading';
  const stuck = isStuck(row);
  const askSkip = (deleteFiles: boolean) => {
    void confirmSkip(row, deleteFiles).then((ok) => {
      if (ok) onSkip(row.id, deleteFiles);
    });
  };
  const canKeepWaiting = stuck && !row.stall?.snoozed;
  const downloading = row.status === 'downloading';
  const pct = clampPct(row.progress);
  const sub = downloadRowSub(row);
  const when = row.status === 'completed' ? clockTime(parseStamp(row.completed_at)) : '';

  const openChdmanSettings = () => {
    void navigate({
      to: '/settings',
      search: { media: 'games', tab: 'library', view: 'emulation' },
    });
  };

  const menu: ActionMenuItem[] = [
    ...(needsChdman
      ? [
          {
            key: 'setup-chdman',
            label: 'Set up chdman in Settings',
            onSelect: openChdmanSettings,
          },
        ]
      : []),
    ...(canSkip
      ? [
          {
            key: 'skip',
            label: 'Try another release now',
            onSelect: () => askSkip(false),
          },
          {
            key: 'skip-delete',
            label: 'Try another release and delete this one',
            onSelect: () => askSkip(true),
          },
        ]
      : []),
    ...(row.blocklisted
      ? [
          {
            key: 'allow-again',
            label: 'Allow this release again',
            onSelect: () => onAllowAgain(row.id),
          },
          {
            key: 'clear-blocklist',
            label: 'Allow every blocked release of this game',
            onSelect: () => onClearBlocklist(row.game_id),
          },
        ]
      : []),
    ...(canKeepWaiting
      ? [
          {
            key: 'keep-waiting',
            label: 'Keep waiting',
            onSelect: () => onKeepWaiting(row.id),
          },
        ]
      : []),
    {
      key: 'open',
      label: 'Open game',
      onSelect: () => {
        void navigate({
          to: '/games/$system/$titleId',
          params: { system: row.system, titleId: String(row.game_id) },
        });
      },
    },
    ...(row.filed_filename
      ? [
          {
            key: 'copy',
            label: 'Copy filename',
            onSelect: () => copyText(row.filed_filename as string, 'Filename copied'),
          },
        ]
      : []),
    ...(!isActive
      ? [
          {
            key: 'remove',
            label: 'Remove from list',
            onSelect: () => onDismiss(row.id),
          },
        ]
      : []),
  ];

  const posterUrl = resolveArtUrl(row.boxart_url);
  const titleShowsYear = Boolean(row.release_year && row.game_name.includes(row.release_year));
  const peerLabel = row.source === 'soulseek' && row.username ? `@${row.username}` : '';

  const facts: DlFact[] = [
    ['System', row.system_name || row.system.toUpperCase()],
    ['Year', row.release_year || ''],
    ['Developer', row.developer || ''],
    ['Publisher', row.publisher && row.publisher !== row.developer ? row.publisher : ''],
    ['Rating', row.rating != null ? `★ ${Math.round(row.rating)}/100` : ''],
    ['Source', [sourceLabel(row.source), row.indexer_name, peerLabel].filter(Boolean).join(' · ')],
    ['Release', row.release_title, { mono: true }],
    ['Size', row.size_bytes ? formatBytes(row.size_bytes) : ''],
    [
      'Filed as',
      row.filed_filename || '',
      row.filed_filename ? { mono: true, copy: row.filed_filename } : undefined,
    ],
    [
      'Seeding',
      row.seeding_status === 'seeding'
        ? 'Seeding per client rules'
        : row.seeding_status === 'released'
          ? 'Seed target met & released'
          : '',
    ],
    [
      'Upgrade',
      row.is_upgrade
        ? row.upgrade_reason === 'iso_to_chd'
          ? 'ISO → CHD lossless upgrade'
          : 'Verified DAT upgrade over loose copy'
        : '',
    ],
  ];

  const onRowClick = (e: React.MouseEvent) => {
    const t = e.target as HTMLElement;
    if (t.closest('[data-gdl-drawer]') || t.closest('button, a, input, label')) return;
    onToggle(row.id);
  };

  return (
    <>
      <div
        className={`dlc-row dlc-row-${info.cls}${downloading ? ' dlc-row-live' : ''}${open ? ' dlc-row-open' : ''}`}
        data-gdl-row={row.id}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={onRowClick}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggle(row.id);
          }
        }}
      >
        <DlLead
          art={posterUrl}
          poster
          progress={downloading ? pct : null}
          busy={
            row.status === 'queued' || row.status === 'extracting' || row.status === 'verifying'
          }
          failed={isFailed}
          fallback={GamepadFallback}
        />

        <div className="dlc-main">
          <div className="dlc-title">
            <Link
              to="/games/$system/$titleId"
              params={{ system: row.system, titleId: String(row.game_id) }}
              onClick={(e) => e.stopPropagation()}
              style={{ color: 'inherit', textDecoration: 'none' }}
            >
              {row.game_name}
            </Link>
            {row.disc_label ? (
              <span className="dlc-tag" title="Which disc of the game">
                {row.disc_label}
              </span>
            ) : null}
            {row.release_year && !titleShowsYear ? (
              <span className="dlc-tag" title="Release year">
                {row.release_year}
              </span>
            ) : null}
            {row.is_set_pack ? (
              <span className="dlc-tag dlc-tag-watch" title="Cartridge full-set selective extract">
                cartridge set
              </span>
            ) : null}
            {row.is_upgrade ? (
              <span className="dlc-tag dlc-tag-hq">
                {row.upgrade_reason === 'iso_to_chd' ? 'ISO → CHD' : 'upgrade'}
              </span>
            ) : null}
            {row.seeding_status === 'seeding' ? <span className="dlc-tag">seeding</span> : null}
          </div>
          {sub.text ? (
            <div className={`dlc-sub${sub.tone ? ` dlc-sub-${sub.tone}` : ''}`}>{sub.text}</div>
          ) : null}
        </div>

        <div className="dlc-meta">
          <span className="dlc-tags">
            <span
              className="dlc-tag"
              style={{ display: 'inline-flex', alignItems: 'center', gap: '4px' }}
              title={row.system_name || row.system.toUpperCase()}
            >
              <ConsoleLogo code={row.system} size={13} />
              {row.system.toUpperCase()}
            </span>
            <span className="dlc-tag dlc-tag-lang">{sourceLabel(row.source)}</span>
          </span>
          {downloading ? (
            <>
              <span className="dlc-live-pill">
                <span className="dlc-live-dot" aria-hidden="true" />
                {pct === 0 && !row.speed_bps ? 'Starting' : `Downloading · ${Math.round(pct)}%`}
              </span>
              {row.speed_bps ? (
                <span className="dlc-speed">{formatSpeed(row.speed_bps)}</span>
              ) : null}
              {formatEta(row.eta_seconds) ? <span>{formatEta(row.eta_seconds)}</span> : null}
            </>
          ) : row.status === 'completed' ? (
            <>
              <DlShield kind="ok" title={row.verification_detail || 'DAT hash verified'} />
              {when ? <span className="dlc-when">{when}</span> : null}
            </>
          ) : row.status === 'hash_failed' ? (
            <>
              <DlShield kind="warn" title={row.verification_detail || 'DAT hash check failed'} />
              <span className="dlc-state dlc-state-failed">Hash failed</span>
            </>
          ) : (
            <span className={`dlc-state dlc-state-${isActive ? 'active' : info.cls}`}>
              {info.label}
            </span>
          )}
        </div>

        <div className="dlc-acts">
          {isActive ? (
            <button
              type="button"
              className="dlc-icon-btn dlc-hover dlc-cancel"
              title="Cancel"
              aria-label="Cancel download"
              onClick={(e) => {
                e.stopPropagation();
                onCancel(row.id);
              }}
            >
              {DlIcon.x}
            </button>
          ) : null}
          {needsChdman ? (
            <DlButton
              primary
              icon={DlIcon.open}
              title="Open Settings → Library → Emulation & BIOS to install chdman"
              onClick={openChdmanSettings}
            >
              Set up chdman
            </DlButton>
          ) : canRetry ? (
            <DlButton
              primary
              icon={DlIcon.retry}
              title="Retry from next source"
              onClick={() => onRetry(row.id)}
            >
              Retry
            </DlButton>
          ) : stuck ? (
            <DlButton
              primary
              icon={DlIcon.retry}
              title="Drop this release (it won't be grabbed again) and try the next one"
              onClick={() => askSkip(false)}
            >
              Try another
            </DlButton>
          ) : null}
          <DlMore items={menu} />
        </div>

        {downloading && pct > 0 ? (
          <div className="dlc-rowbar" aria-hidden="true">
            <i style={{ width: `${pct}%` }} />
          </div>
        ) : isActive ? (
          <div className="dlc-rowbar dlc-rowbar-indet" aria-hidden="true">
            <i />
          </div>
        ) : null}
      </div>

      {open ? (
        <div data-gdl-drawer>
          <DlSheet
            hero={<GameDownloadHero row={row} />}
            stepsTitle="Acquisition"
            steps={gameJourney(row)}
            factsTitle="Details"
            facts={facts}
            actions={
              <>
                <DlButton
                  icon={DlIcon.open}
                  onClick={() => {
                    void navigate({
                      to: '/games/$system/$titleId',
                      params: { system: row.system, titleId: String(row.game_id) },
                    });
                  }}
                >
                  Open game
                </DlButton>
                {needsChdman ? (
                  <DlButton primary icon={DlIcon.open} onClick={openChdmanSettings}>
                    Set up chdman in Settings
                  </DlButton>
                ) : null}
                {canRetry ? (
                  <DlButton
                    primary={!needsChdman}
                    icon={DlIcon.retry}
                    onClick={() => onRetry(row.id)}
                  >
                    Retry next source
                  </DlButton>
                ) : null}
                {stuck ? (
                  <DlButton primary icon={DlIcon.retry} onClick={() => askSkip(false)}>
                    Try another release now
                  </DlButton>
                ) : null}
                {canKeepWaiting ? (
                  <DlButton onClick={() => onKeepWaiting(row.id)}>Keep waiting</DlButton>
                ) : null}
                {isActive ? (
                  <DlButton danger icon={DlIcon.x} onClick={() => onCancel(row.id)}>
                    Cancel
                  </DlButton>
                ) : (
                  <DlButton onClick={() => onDismiss(row.id)}>Remove from list</DlButton>
                )}
              </>
            }
          />
        </div>
      ) : null}
    </>
  );
}

function JobRow({
  job,
  open,
  onToggle,
}: {
  job: GamesDownloadJob;
  open: boolean;
  onToggle: (id: number) => void;
}) {
  const stats = job.stats ?? {};
  const isSet = job.job_type === 'set_extraction';
  const passed = job.status === 'passed' || job.status === 'completed';
  const failed = job.status === 'failed';
  const running = job.status === 'running';
  const rowCls = passed ? 'completed' : failed ? 'failed' : 'importing';
  const statusLabel =
    job.status === 'passed'
      ? 'Passed'
      : job.status === 'failed'
        ? 'Failed'
        : job.status === 'completed'
          ? 'Completed'
          : 'Running';
  const when = clockTime(parseStamp(job.updated_at || job.created_at));

  const subParts: string[] = [];
  if (job.game_name) subParts.push(job.game_name);
  if (job.detail) subParts.push(job.detail);
  if (isSet && typeof stats.inspected === 'number') {
    const wanted = typeof stats.wanted_extracted === 'number' ? stats.wanted_extracted : 0;
    const skipped = typeof stats.unwanted_skipped === 'number' ? stats.unwanted_skipped : 0;
    subParts.push(`Inspected ${stats.inspected} · Extracted ${wanted} · Skipped ${skipped}`);
  }

  const facts: DlFact[] = [
    ['System', job.system.toUpperCase()],
    ['Type', isSet ? 'Cartridge set extraction' : 'DAT hash verification'],
    ['Source', job.source ? sourceLabel(job.source) : ''],
    ['Game', job.game_name || ''],
    [
      'SHA-1',
      typeof stats.sha1 === 'string' ? stats.sha1 : '',
      typeof stats.sha1 === 'string' ? { mono: true, copy: stats.sha1 } : undefined,
    ],
    [
      'Classification',
      typeof stats.classification === 'string' ? stats.classification.replace(/_/g, ' ') : '',
    ],
    ['Seeding', typeof stats.seeding_action === 'string' ? stats.seeding_action : ''],
  ];

  const steps: JourneyStep[] = [
    {
      key: 'job',
      state: passed ? 'done' : failed ? 'fail' : 'now',
      title: isSet ? 'Archive extraction' : 'Checksum verification',
      detail: job.detail || statusLabel,
      time: when,
    },
  ];

  const onRowClick = (e: React.MouseEvent) => {
    const t = e.target as HTMLElement;
    if (t.closest('[data-gdl-drawer]') || t.closest('button, a')) return;
    onToggle(job.id);
  };

  return (
    <>
      <div
        className={`dlc-row dlc-row-${rowCls}${open ? ' dlc-row-open' : ''}`}
        data-gdl-job={job.id}
        role="button"
        tabIndex={0}
        aria-expanded={open}
        onClick={onRowClick}
        onKeyDown={(e) => {
          if (e.target !== e.currentTarget) return;
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            onToggle(job.id);
          }
        }}
      >
        <div className="dlc-lead">
          {isSet ? (
            <DlGlyph tone={failed ? 'bad' : passed ? 'ok' : undefined}>{ArchiveGlyph}</DlGlyph>
          ) : failed ? (
            <DlGlyph tone="bad">{ShieldGlyph}</DlGlyph>
          ) : (
            <DlFileBadge ext={job.system.toUpperCase().slice(0, 4)} />
          )}
        </div>

        <div className="dlc-main">
          <div className="dlc-title">
            {job.title}
            {!isSet && typeof stats.sha1 === 'string' ? (
              <span className="dlc-tag" title={`SHA-1: ${stats.sha1}`}>
                {stats.sha1.slice(0, 8)}
              </span>
            ) : null}
          </div>
          {subParts.length ? (
            <div className={`dlc-sub${failed ? ' dlc-sub-bad' : running ? ' dlc-sub-live' : ''}`}>
              {subParts.join(' · ')}
            </div>
          ) : null}
        </div>

        <div className="dlc-meta">
          <span className="dlc-tags">
            <span className="dlc-tag">{job.system.toUpperCase()}</span>
            {job.source ? (
              <span className="dlc-tag dlc-tag-lang">{sourceLabel(job.source)}</span>
            ) : null}
          </span>
          <span
            data-slot="badge"
            className={`dlc-state dlc-state-${passed ? 'completed' : failed ? 'failed' : 'active'}`}
          >
            {statusLabel}
          </span>
          {when ? <span className="dlc-when">{when}</span> : null}
        </div>

        <div className="dlc-acts">
          {job.game_id ? (
            <Link
              to="/games/$system/$titleId"
              params={{ system: job.system, titleId: String(job.game_id) }}
              className="dlc-icon-btn dlc-hover"
              title="Open game"
              aria-label={`Open ${job.game_name || 'game'}`}
              onClick={(e) => e.stopPropagation()}
            >
              {DlIcon.open}
            </Link>
          ) : null}
        </div>

        {running ? (
          <div className="dlc-rowbar dlc-rowbar-indet" aria-hidden="true">
            <i />
          </div>
        ) : null}
      </div>

      {open ? (
        <div data-gdl-drawer>
          <DlSheet stepsTitle="Job log" steps={steps} factsTitle="Details" facts={facts} />
        </div>
      ) : null}
    </>
  );
}

export function GamesDownloadsView() {
  const queryClient = useQueryClient();
  const [view, setView] = useState<GdlView>('downloads');
  const [filter, setFilter] = useState('all');
  const [page, setPage] = useState(0);
  const [activeShowAll, setActiveShowAll] = useState(false);
  const [expandedDownload, setExpandedDownload] = useState<number | null>(null);
  const [expandedJob, setExpandedJob] = useState<number | null>(null);

  // the server pages every list: the Downloads tab its rows (Active folds at
  // GDL_ACTIVE_FOLD, the rest page by GDL_PAGE_SIZE), the job tabs their jobs.
  // other tabs only need what's moving, for the live header
  const isJobView = view === 'set_extractions' || view === 'hash_verification';
  const pageParams =
    view === 'downloads'
      ? filter === 'active'
        ? { status: 'active', limit: activeShowAll ? 500 : GDL_ACTIVE_FOLD, jobLimit: 1 }
        : {
            status: chipStatus(filter),
            limit: GDL_PAGE_SIZE,
            offset: page * GDL_PAGE_SIZE,
            jobLimit: 1,
          }
      : isJobView
        ? {
            status: 'active',
            limit: GDL_ACTIVE_FOLD,
            jobType: view === 'set_extractions' ? 'set_extraction' : 'hash_verification',
            jobStatus: filter === 'all' ? undefined : filter,
            jobLimit: GDL_PAGE_SIZE,
            jobOffset: page * GDL_PAGE_SIZE,
          }
        : { status: 'active', limit: GDL_ACTIVE_FOLD, jobLimit: 1 };

  const query = useQuery({
    queryKey: ['games', 'downloads', 'page', pageParams],
    queryFn: () => fetchGamesDownloads(pageParams),
    // a page or chip change keeps the rows up while the next slice loads
    placeholderData: keepPreviousData,
    refetchInterval: (q) => ((q.state.data?.counts.active ?? 0) > 0 ? 3000 : 10_000),
    retry: (failureCount, err) => {
      const status = (err as { response?: { status?: number } })?.response?.status;
      if (status === 409 || status === 403 || status === 401) return false;
      return failureCount < 1;
    },
  });

  const data = query.data;
  const counts = data?.counts;
  useReportActive('games', counts?.active ?? 0);

  const retryMut = useMutation({
    mutationFn: (id: number) => retryGamesDownload(id),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const moved = res.outcome === 'grabbed' || res.outcome === 'retrying';
      window.showToast?.(
        moved
          ? 'Trying another release.'
          : res.outcome === 'checking_again'
            ? 'The file is still there: checking it again.'
            : res.outcome === 'failed'
              ? 'No other release left. The game is back on the wishlist, waiting for a new one.'
              : res.reason || 'No remaining sources to retry.',
        moved ? 'success' : 'info',
      );
    },
  });

  const skipMut = useMutation({
    mutationFn: (v: { id: number; deleteFiles: boolean }) =>
      retryGamesDownload(v.id, { deleteFiles: v.deleteFiles }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      const moved = res.outcome === 'grabbed' || res.outcome === 'retrying';
      window.showToast?.(
        moved
          ? 'Trying another release.'
          : 'No other release left. The game is back on the wishlist, waiting for a new one.',
        moved ? 'success' : 'info',
      );
    },
  });

  const allowAgainMut = useMutation({
    mutationFn: (id: number) => allowGamesReleaseAgain(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('That release can be grabbed again.', 'success');
    },
  });

  const clearBlocklistMut = useMutation({
    mutationFn: (gameId: number) => clearGamesBlocklist(gameId),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `${res.cleared} blocked release${res.cleared === 1 ? '' : 's'} can be grabbed again.`,
        'success',
      );
    },
  });

  const resumeMut = useMutation({
    mutationFn: () => resumeGamesDownloads(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Game downloads resumed.', 'success');
    },
  });

  const resetWishMut = useMutation({
    mutationFn: (v: { id: number; clearBlocklist: boolean }) =>
      resetGamesWish(v.id, { clearBlocklist: v.clearBlocklist }),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        res.blocklist_cleared
          ? 'Blocklist cleared. Everything it had blocked can be tried again.'
          : 'Attempts reset. It is searched again on the next wishlist run.',
        'success',
      );
    },
  });

  const [cleanupReports, setCleanupReports] = useState<Record<number, GamesLoopCleanupReport>>({});
  const cleanupMut = useMutation({
    mutationFn: (id: number) => cleanupGamesWishLoop(id),
    onSuccess: (report) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      setCleanupReports((prev) => ({ ...prev, [report.wishlist_id]: report }));
    },
  });

  const confirmCleanup = (w: GamesWishAttempts) => {
    const options = {
      title: `Stop every download of ${w.game_name}?`,
      message:
        'Its queued and active downloads are cancelled. SoulSync then lists what they left behind: library files written more than once, copies under two names, and its files still in the Soulseek downloads folder. No file is deleted.',
      confirmText: 'Stop its downloads',
      cancelText: 'Keep them',
      destructive: true,
    };
    const ask =
      typeof window.showConfirmDialog === 'function'
        ? window.showConfirmDialog(options)
        : Promise.resolve(window.confirm(options.message));
    void ask.then((ok) => {
      if (ok) cleanupMut.mutate(w.wishlist_id);
    });
  };

  const blockedQuery = useQuery({
    queryKey: ['games', 'downloads', 'blocklist'],
    queryFn: () => fetchGamesBlockedReleases(),
    enabled: !query.isError,
  });
  const blocked = blockedQuery.data?.releases ?? [];

  const keepWaitingMut = useMutation({
    mutationFn: (id: number) => keepWaitingGamesDownload(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Keeping it. It gets another 6 hours before SoulSync moves on.', 'info');
    },
  });

  const cancelMut = useMutation({
    mutationFn: (id: number) => cancelGamesDownload(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.('Download cancelled.', 'info');
    },
  });

  const dismissMut = useMutation({
    mutationFn: (id: number) => deleteGamesDownload(id),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
    },
  });

  const clearFailedMut = useMutation({
    mutationFn: () => clearFailedGamesDownloads(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(`Cleared ${res.cleared} failed game download(s).`, 'success');
    },
  });

  const pollMut = useMutation({
    mutationFn: () => pollGamesDownloads(),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
    },
  });

  const sweepMut = useMutation({
    mutationFn: () => sweepGamesSeeding(),
    onSuccess: (res) => {
      void queryClient.invalidateQueries({ queryKey: ['games'] });
      window.showToast?.(
        `Seeding sweep: ${res.released} released, ${res.seeding} still seeding.`,
        'info',
      );
    },
  });

  const downloads = data?.downloads ?? [];
  const wishes = data?.wishes ?? [];
  const guard = data?.guard;
  const stoppedWishes = wishes.filter((w) => w.stopped_reason).length;
  const allJobs = data?.jobs ?? [];
  const setJobs = useMemo(() => allJobs.filter((j) => j.job_type === 'set_extraction'), [allJobs]);
  const hashJobs = useMemo(
    () => allJobs.filter((j) => j.job_type === 'hash_verification'),
    [allJobs],
  );

  const jobTotals = data?.totals?.jobs ?? {};
  const jobCount = (type: string, status?: string): number => {
    const byStatus = jobTotals[type] ?? {};
    if (status) return byStatus[status] ?? 0;
    return Object.values(byStatus).reduce((acc, n) => acc + n, 0);
  };
  // what the shown list was paged from (the server's count, not rows rendered)
  const listTotal = isJobView
    ? jobCount(
        view === 'set_extractions' ? 'set_extraction' : 'hash_verification',
        filter === 'all' ? undefined : filter,
      )
    : (data?.totals?.downloads ?? downloads.length);

  const tabs: DlHeaderTab[] = [
    { value: 'downloads', label: 'Downloads', badge: counts?.active || null },
    {
      value: 'set_extractions',
      label: 'Set Extractions',
      badge: counts?.set_extractions || null,
    },
    {
      value: 'hash_verification',
      label: 'Hash Verification',
      badge: counts?.verifications_failed || null,
    },
    { value: 'blocked', label: 'Blocked releases', badge: blocked.length || null },
    { value: 'wishes', label: 'Wish attempts', badge: stoppedWishes || null },
    { value: 'clients', label: 'Clients' },
  ];

  // cheap: built from server counts every render
  const chips: DlHeaderChip[] | null = (() => {
    if (view === 'clients' || view === 'blocked' || view === 'wishes') return null;
    if (view === 'downloads') {
      return [
        { value: 'all', label: 'All', count: counts?.total ?? 0 },
        { value: 'active', label: 'Active', count: counts?.active ?? 0 },
        { value: 'completed', label: 'Verified', count: counts?.completed ?? 0 },
        {
          value: 'hash_failed',
          label: 'Hash Failed',
          count: counts?.hash_failed ?? 0,
          bad: true,
        },
        { value: 'failed', label: 'Failed', count: counts?.failed ?? 0, bad: true },
      ];
    }
    if (view === 'set_extractions') {
      return [
        { value: 'all', label: 'All', count: jobCount('set_extraction') },
        { value: 'running', label: 'Running', count: jobCount('set_extraction', 'running') },
        {
          value: 'completed',
          label: 'Completed',
          count: jobCount('set_extraction', 'completed'),
        },
        {
          value: 'failed',
          label: 'Failed',
          count: jobCount('set_extraction', 'failed'),
          bad: true,
        },
      ];
    }
    return [
      { value: 'all', label: 'All', count: jobCount('hash_verification') },
      { value: 'passed', label: 'Passed', count: jobCount('hash_verification', 'passed') },
      {
        value: 'failed',
        label: 'Failed',
        count: jobCount('hash_verification', 'failed'),
        bad: true,
      },
    ];
  })();

  // the server filtered and paged these already; the client check only keeps
  // a stale placeholder page (the chip just changed) from showing wrong rows
  const filteredDownloads = useMemo(() => {
    if (filter === 'all') return downloads;
    if (filter === 'active') return downloads.filter((d) => ACTIVE_STATUSES.has(d.status));
    if (filter === 'failed') return downloads.filter((d) => FAILED_STATUSES.has(d.status));
    return downloads.filter((d) => d.status === filter);
  }, [downloads, filter]);

  const filteredSetJobs = useMemo(() => {
    if (filter === 'all') return setJobs;
    return setJobs.filter((j) => j.status === filter);
  }, [setJobs, filter]);

  const filteredHashJobs = useMemo(() => {
    if (filter === 'all') return hashJobs;
    return hashJobs.filter((j) => j.status === filter);
  }, [hashJobs, filter]);

  const pager = (noun: string) => (
    <GdlPager
      page={page}
      total={listTotal}
      noun={noun}
      onPage={(next) => {
        setPage(next);
        document.getElementById('adl-list')?.scrollIntoView?.({ block: 'start' });
      }}
    />
  );

  const live: DlLive | null = useMemo(() => {
    if (!counts || counts.active === 0) return null;
    const activeRows = downloads.filter((d) => ACTIVE_STATUSES.has(d.status));
    const totalSpeed = activeRows.reduce((acc, r) => acc + (r.speed_bps || 0), 0);
    const first = activeRows[0];
    return {
      speedText: totalSpeed > 0 ? formatSpeed(totalSpeed) : '',
      speedBps: totalSpeed,
      downloading: counts.downloading + counts.extracting + counts.verifying,
      done: counts.completed,
      active: counts.active,
      queued: counts.queued,
      failed: counts.failed + counts.hash_failed,
      nowTitle: first?.game_name,
      nowSub: first ? `${first.system.toUpperCase()} · ${sourceLabel(first.source)}` : undefined,
      nowMore: activeRows.length > 1 ? activeRows.length - 1 : 0,
    };
  }, [counts, downloads]);

  const finishedToday = useMemo(() => {
    const startOfDay = new Date();
    startOfDay.setHours(0, 0, 0, 0);
    const cutoff = startOfDay.getTime();
    let n = 0;
    let latestMs = 0;
    for (const d of downloads) {
      if (d.status !== 'completed' || !d.completed_at) continue;
      const ms = parseStamp(d.completed_at);
      if (ms && ms >= cutoff) {
        n++;
        if (ms > latestMs) latestMs = ms;
      }
    }
    return { count: n, lastAt: latestMs ? clockTime(latestMs) : '' };
  }, [downloads]);

  const menu: ActionMenuItem[] = [
    { key: 'poll', label: 'Poll active downloads', onSelect: () => pollMut.mutate() },
    { key: 'sweep', label: 'Run seeding sweep', onSelect: () => sweepMut.mutate() },
    {
      key: 'clear-failed',
      label: 'Clear failed downloads',
      onSelect: () => clearFailedMut.mutate(),
      danger: true,
    },
  ];

  const quiet = quietLine(finishedToday.count, finishedToday.lastAt);
  const errorStatus = (query.error as { response?: { status?: number } } | null)?.response?.status;
  const isSetupIncomplete = errorStatus === 409;

  return (
    <div className="pgf-page adl-layout" data-gdl-root>
      <div className="adl-main">
        <div className="adl-container">
          <DlHeader
            tabs={tabs}
            view={view}
            onView={(next) => {
              setView(next as GdlView);
              setFilter('all');
              setPage(0);
              setActiveShowAll(false);
            }}
            chips={chips}
            filter={filter}
            onFilter={(next) => {
              setFilter(next);
              setPage(0);
              setActiveShowAll(false);
            }}
            historyCount={null}
            onOpenHistory={null}
            menu={menu}
            live={live}
            quiet={quiet}
          />

          {guard?.paused && view !== 'clients' ? (
            <PausedCallout
              guard={guard}
              onResume={() => resumeMut.mutate()}
              busy={resumeMut.isPending}
            />
          ) : null}

          {view === 'clients' ? (
            <AdlClientsTab games />
          ) : (
            <div className="adl-list dlc-stack" id="adl-list">
              {query.isPending ? (
                <GamesSkeleton />
              ) : query.isError ? (
                isSetupIncomplete ? (
                  <div className="adl-empty vdpg-empty">
                    <div className="vdpg-empty-ic">⚙️</div>
                    <div className="vdpg-empty-t">Finish Games setup first</div>
                    <div className="vdpg-empty-s">
                      Configure IGDB and ScreenScraper in{' '}
                      <Link
                        to="/settings"
                        search={{ media: 'games', tab: 'connections', view: 'games' }}
                      >
                        Settings → Connections → Games
                      </Link>{' '}
                      to enable verified game downloads.
                    </div>
                  </div>
                ) : (
                  <div className="adl-empty vdpg-empty">
                    <div className="vdpg-empty-ic">⚠️</div>
                    <div className="vdpg-empty-t">Could not load game downloads</div>
                    <div className="vdpg-empty-s">
                      {query.error instanceof Error
                        ? query.error.message
                        : 'The server returned an unexpected response.'}
                    </div>
                    <div style={{ marginTop: 12 }}>
                      <DlButton primary icon={DlIcon.retry} onClick={() => void query.refetch()}>
                        Retry
                      </DlButton>
                    </div>
                  </div>
                )
              ) : view === 'downloads' ? (
                filteredDownloads.length === 0 ? (
                  <div className="adl-empty vdpg-empty">
                    {(counts?.total ?? downloads.length) === 0 ? (
                      <>
                        <div className="vdpg-empty-ic">🎮</div>
                        <div className="vdpg-empty-t">No game downloads yet</div>
                        <div className="vdpg-empty-s">
                          Search for a title on <Link to="/games/search">Games Search</Link> or add
                          one to your <Link to="/games/wishlist">Wishlist</Link> — every grab is DAT
                          hash-verified before filing.
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="vdpg-empty-ic">
                          {filter === 'failed' || filter === 'hash_failed' ? '🎉' : '📂'}
                        </div>
                        <div className="vdpg-empty-t">
                          Nothing {filter.replace('_', ' ')} right now
                        </div>
                        <div className="vdpg-empty-s">
                          {filter === 'failed' || filter === 'hash_failed'
                            ? 'No failures — every verified grab went through clean.'
                            : 'Switch filters to see the rest of the queue.'}
                        </div>
                      </>
                    )}
                  </div>
                ) : (
                  <>
                    <div className="dlc-list">
                      {filteredDownloads.map((row) => (
                        <DownloadRow
                          key={row.id}
                          row={row}
                          open={expandedDownload === row.id}
                          onToggle={(id) =>
                            setExpandedDownload((prev) => (prev === id ? null : id))
                          }
                          onRetry={(id) => retryMut.mutate(id)}
                          onSkip={(id, deleteFiles) => skipMut.mutate({ id, deleteFiles })}
                          onKeepWaiting={(id) => keepWaitingMut.mutate(id)}
                          onAllowAgain={(id) => allowAgainMut.mutate(id)}
                          onClearBlocklist={(gameId) => clearBlocklistMut.mutate(gameId)}
                          onCancel={(id) => cancelMut.mutate(id)}
                          onDismiss={(id) => dismissMut.mutate(id)}
                        />
                      ))}
                    </div>
                    {filter === 'active' ? (
                      listTotal > GDL_ACTIVE_FOLD ? (
                        <button
                          type="button"
                          className="dlc-more-link"
                          data-gdl-active-more
                          onClick={() => setActiveShowAll((v) => !v)}
                        >
                          {activeShowAll
                            ? 'Show fewer'
                            : `Show all ${listTotal.toLocaleString()} active`}
                        </button>
                      ) : null
                    ) : (
                      pager('downloads')
                    )}
                  </>
                )
              ) : view === 'wishes' ? (
                wishes.length === 0 ? (
                  <div className="adl-empty vdpg-empty">
                    <div className="vdpg-empty-ic">✅</div>
                    <div className="vdpg-empty-t">No wish has tried anything yet</div>
                    <div className="vdpg-empty-s">
                      Each wish gets a few downloads to find a copy that verifies. One that uses
                      them all stops here until you reset it, and anything that failed for it is
                      never tried for it again.
                    </div>
                  </div>
                ) : (
                  <WishAttemptsList
                    wishes={wishes}
                    reports={cleanupReports}
                    onReset={(id) => resetWishMut.mutate({ id, clearBlocklist: false })}
                    onClearBlocklist={(id) => resetWishMut.mutate({ id, clearBlocklist: true })}
                    onCleanup={confirmCleanup}
                  />
                )
              ) : view === 'blocked' ? (
                blocked.length === 0 ? (
                  <div className="adl-empty vdpg-empty">
                    <div className="vdpg-empty-ic">✅</div>
                    <div className="vdpg-empty-t">No blocked releases</div>
                    <div className="vdpg-empty-s">
                      A release SoulSync gives up on as stuck, or one you skip, is listed here and
                      never grabbed again until you allow it.
                    </div>
                  </div>
                ) : (
                  <BlockedReleases
                    releases={blocked}
                    onAllow={(id) => allowAgainMut.mutate(id)}
                    onAllowAll={(gameId) => clearBlocklistMut.mutate(gameId)}
                  />
                )
              ) : view === 'set_extractions' ? (
                filteredSetJobs.length === 0 ? (
                  <div className="adl-empty vdpg-empty">
                    <div className="vdpg-empty-ic">📦</div>
                    <div className="vdpg-empty-t">No set extractions yet</div>
                    <div className="vdpg-empty-s">
                      When SoulSync grabs a cartridge full-set for a wishlisted title, selective
                      extraction results appear here.
                    </div>
                  </div>
                ) : (
                  <>
                    <div className="dlc-list">
                      {filteredSetJobs.map((job) => (
                        <JobRow
                          key={job.id}
                          job={job}
                          open={expandedJob === job.id}
                          onToggle={(id) => setExpandedJob((prev) => (prev === id ? null : id))}
                        />
                      ))}
                    </div>
                    {pager('extractions')}
                  </>
                )
              ) : filteredHashJobs.length === 0 ? (
                <div className="adl-empty vdpg-empty">
                  <div className="vdpg-empty-ic">🛡️</div>
                  <div className="vdpg-empty-t">No DAT verifications yet</div>
                  <div className="vdpg-empty-s">
                    Every downloaded ROM is hashed against No-Intro and Redump DATs before filing.
                    Passed and failed checksum checks are logged here.
                  </div>
                </div>
              ) : (
                <>
                  <div className="dlc-list">
                    {filteredHashJobs.map((job) => (
                      <JobRow
                        key={job.id}
                        job={job}
                        open={expandedJob === job.id}
                        onToggle={(id) => setExpandedJob((prev) => (prev === id ? null : id))}
                      />
                    ))}
                  </div>
                  {pager('verifications')}
                </>
              )}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
