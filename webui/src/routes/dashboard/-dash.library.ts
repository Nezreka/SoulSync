/**
 * P7 pure core — the Library Status card's five-state machine
 * (wishlist-tools.js updateLibraryStatusCard), the two relative-time
 * formatters (_formatTimeAgo api-monitor.js:1342, _relativeTime
 * pages-extra.js:1117), and the Recent Syncs card view
 * (loadDashboardSyncHistory's per-entry math). Transcribed 1:1.
 */

import { t as i18nT } from '@/i18n';

import type { ServiceStatusPayload, SyncHistoryEntry } from './-dash.api';

// ── _formatTimeAgo (api-monitor.js:1342) ─────────────────────────────────────

export function formatTimeAgo(date: Date, now: Date): string {
  const diffMs = now.getTime() - date.getTime();
  const diffMins = Math.floor(diffMs / 60000);
  if (diffMins < 1) return i18nT('dashboard.library.timeJustNow', { defaultValue: 'just now' });
  if (diffMins < 60)
    return i18nT('dashboard.library.timeMinsAgo', {
      defaultValue: '{{mins}}m ago',
      mins: diffMins,
    });
  const diffHours = Math.floor(diffMins / 60);
  if (diffHours < 24)
    return i18nT('dashboard.library.timeHoursAgo', {
      defaultValue: '{{hours}}h ago',
      hours: diffHours,
    });
  const diffDays = Math.floor(diffHours / 24);
  if (diffDays === 1)
    return i18nT('dashboard.library.timeYesterday', { defaultValue: 'yesterday' });
  if (diffDays < 7)
    return i18nT('dashboard.library.timeDaysAgo', {
      defaultValue: '{{days}}d ago',
      days: diffDays,
    });
  return date.toLocaleDateString();
}

// ── _relativeTime (pages-extra.js:1117) — the sync cards' variant ────────────

export function relativeTime(dateStr: string, nowMs: number): string {
  try {
    const d = new Date(dateStr);
    const diffMs = nowMs - d.getTime();
    const mins = Math.floor(diffMs / 60000);
    if (isNaN(mins)) return d.toLocaleDateString(); // NaN falls through every < in the vanilla too
    if (mins < 1) return i18nT('dashboard.library.timeJustNow', { defaultValue: 'just now' });
    if (mins < 60)
      return i18nT('dashboard.library.timeMinsAgo', {
        defaultValue: '{{mins}}m ago',
        mins,
      });
    const hrs = Math.floor(mins / 60);
    if (hrs < 24)
      return i18nT('dashboard.library.timeHoursAgo', {
        defaultValue: '{{hours}}h ago',
        hours: hrs,
      });
    const days = Math.floor(hrs / 24);
    if (days < 7)
      return i18nT('dashboard.library.timeDaysAgo', {
        defaultValue: '{{days}}d ago',
        days,
      });
    return d.toLocaleDateString();
  } catch {
    return '';
  }
}

// ── The Library Status card (wishlist-tools.js:7170) ─────────────────────────

export interface DbStats {
  artists?: number;
  albums?: number;
  tracks?: number;
  database_size_mb?: number;
  last_update?: string | null;
  server_source?: string | null;
  /** admins only: when each scan kind last finished for this server (#2721) */
  scan_history?: ScanHistory | null;
  [key: string]: unknown;
}

// ── Scan history (#2721) ─────────────────────────────────────────────────────
// "Last refreshed just now" meant one row had changed. Each scan kind keeps
// its own last success; the newest run's outcome is shown apart from it, so
// a running, failed or stopped run never hides when the last good one was.

export type ScanKind = 'quick' | 'deep' | 'full';

export interface ScanRun {
  started_at?: string | null;
  finished_at?: string | null;
  outcome?: 'running' | 'success' | 'failed' | 'stopped' | 'interrupted';
  detail?: string;
  /** an old stamp from before the history: it never said which server */
  legacy?: boolean;
}

export type ScanHistory = Partial<
  Record<ScanKind, { last_success?: ScanRun | null; last_attempt?: ScanRun | null }>
>;

export interface ScanHistoryRow {
  kind: ScanKind;
  label: string;
  /** "Dec 4, 3:12 PM · 10d ago", or "No recorded run" */
  when: string;
  /** the exact local date and time, for the title */
  exact: string | null;
  /** how the newest run went, when it isn't the success shown */
  attempt: string | null;
  attemptTone: 'running' | 'bad' | null;
}

/** Literal calls on purpose: the parity gate only sees a key written at the
 *  call site, a map of key strings would hide scanDeep/scanFull from it. */
function scanKindLabel(kind: ScanKind): string {
  switch (kind) {
    case 'quick':
      return i18nT('dashboard.library.scanQuick', { defaultValue: 'Quick Scan' });
    case 'deep':
      return i18nT('dashboard.library.scanDeep', { defaultValue: 'Deep Scan' });
    default:
      return i18nT('dashboard.library.scanFull', { defaultValue: 'Full Refresh' });
  }
}

function shortStamp(d: Date): string {
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

export function scanHistoryRows(hist: ScanHistory | null | undefined, now: Date): ScanHistoryRow[] {
  return (['quick', 'deep', 'full'] as ScanKind[]).map((kind) => {
    const slot = hist?.[kind] ?? {};
    const ok = slot.last_success?.finished_at ? new Date(slot.last_success.finished_at) : null;
    const okValid = ok && !isNaN(ok.getTime()) ? ok : null;
    const att = slot.last_attempt ?? null;
    let attempt: string | null = null;
    let attemptTone: ScanHistoryRow['attemptTone'] = null;
    if (att?.outcome === 'running') {
      attempt = i18nT('dashboard.library.attemptRunningNow', { defaultValue: 'running now' });
      attemptTone = 'running';
    } else if (att && att.outcome && att.outcome !== 'success') {
      const at = att.finished_at || att.started_at;
      const atDate = at ? new Date(at) : null;
      const ago = atDate && !isNaN(atDate.getTime()) ? ` ${formatTimeAgo(atDate, now)}` : '';
      const what =
        att.outcome === 'stopped'
          ? i18nT('dashboard.library.attemptStopped', { defaultValue: 'stopped' })
          : att.outcome === 'interrupted'
            ? i18nT('dashboard.library.attemptInterrupted', { defaultValue: 'interrupted' })
            : i18nT('dashboard.library.attemptFailed', { defaultValue: 'failed' });
      attempt = i18nT('dashboard.library.attemptLastRun', {
        defaultValue: 'last run {{what}}{{ago}}{{detail}}',
        what,
        ago,
        detail: att.detail ? `: ${att.detail}` : '',
      });
      attemptTone = 'bad';
    }
    return {
      kind,
      label: scanKindLabel(kind),
      when: okValid
        ? `${shortStamp(okValid)} · ${formatTimeAgo(okValid, now)}`
        : i18nT('dashboard.library.noRecordedRun', { defaultValue: 'No recorded run' }),
      exact: okValid ? okValid.toLocaleString() : null,
      attempt,
      attemptTone,
    };
  });
}

// ── Last-known db stats, shared ──────────────────────────────────────────────
// The header's status strip shows the same numbers this card fetches, and
// /api/database/stats is not free on a big library — so the card PUBLISHES
// every stats payload it applies (initial fetch, socket push, post-scan
// refresh) and other components subscribe instead of fetching again. Shaped
// for useSyncExternalStore: subscribe returns the unsubscriber, lastDbStats
// is the snapshot.

type DbStatsListener = () => void;
let _lastDbStats: DbStats | null = null;
const _dbStatsListeners = new Set<DbStatsListener>();

export function publishDbStats(stats: DbStats | null): void {
  _lastDbStats = stats;
  for (const listener of _dbStatsListeners) listener();
}

export function subscribeDbStats(listener: DbStatsListener): () => void {
  _dbStatsListeners.add(listener);
  return () => {
    _dbStatsListeners.delete(listener);
  };
}

export function lastDbStats(): DbStats | null {
  return _lastDbStats;
}

function capitalize(s: string | null | undefined): string {
  return s ? s.charAt(0).toUpperCase() + s.slice(1) : '';
}

/** no media server was picked: SoulSync keeps the library, in a folder */
const OWN_LIBRARY = 'soulsync';

/** what the server is called. its key with a capital was "Music_assistant" */
function mediaServerName(server: string | null): string {
  return server === 'music_assistant' ? 'Music Assistant' : capitalize(server);
}

/** The vanilla's DB-size format: sub-MB flips to KB. */
export function formatDbSize(sizeMb: number): string {
  if (sizeMb < 1) return `${Math.round(sizeMb * 1024)} KB`;
  // past a gig "10664.0 MB" is a number nobody reads, say 10.4 GB
  if (sizeMb >= 1024) return `${(sizeMb / 1024).toFixed(1)} GB`;
  return `${sizeMb.toFixed(1)} MB`;
}

export type LibraryMessageKind = 'disconnected' | 'empty' | 'no-folder' | 'own-empty';

export interface LibraryCardView {
  /** The card's full class string after the reset-then-add. */
  cardClass: string;
  title: string;
  subtitle: string;
  scanVisible: boolean;
  scanScanning: boolean;
  scanLabel: string;
  deepVisible: boolean;
  statsVisible: boolean;
  stats: { artists: string; albums: string; tracks: string; size: string } | null;
  progressVisible: boolean;
  /** Which message block shows, or null; `serverName` fills the disconnected
   *  copy. The message MARKUP (links, strong) is the UI's. */
  message: { kind: LibraryMessageKind; serverName: string } | null;
}

export function libraryCardView(
  dbStats: DbStats | null,
  statusPayload: ServiceStatusPayload | null,
  isScanning: boolean,
  now: Date,
): LibraryCardView {
  const artists = dbStats ? dbStats.artists || 0 : 0;
  const albums = dbStats ? dbStats.albums || 0 : 0;
  const tracks = dbStats ? dbStats.tracks || 0 : 0;
  const sizeMb = dbStats ? dbStats.database_size_mb || 0 : 0;
  const lastUpdate = dbStats ? dbStats.last_update : null;

  const serverConnected = !!(
    statusPayload &&
    statusPayload.media_server &&
    statusPayload.media_server.connected
  );
  const serverType = (statusPayload && statusPayload.active_media_server) || null;
  const hasData = tracks > 0;
  const hasServer = !!serverType && serverType !== 'none';
  // "SoulSync — Disconnected, cannot reach your media server" to somebody who
  // had just picked no server: what is missing is the folder
  const ownLibrary = serverType === OWN_LIBRARY;

  if (isScanning) {
    return {
      cardClass: 'library-status-card scanning',
      title: i18nT('dashboard.library.titleScan', { defaultValue: 'Library Scan' }),
      subtitle: i18nT('dashboard.library.updatingDatabase', {
        defaultValue: 'Updating library database...',
      }),
      scanVisible: true,
      scanScanning: true,
      scanLabel: i18nT('dashboard.library.stop', { defaultValue: 'Stop' }),
      deepVisible: false,
      statsVisible: hasData,
      stats: hasData
        ? {
            artists: artists.toLocaleString(),
            albums: albums.toLocaleString(),
            tracks: tracks.toLocaleString(),
            size: formatDbSize(sizeMb),
          }
        : null,
      progressVisible: true,
      message: null,
    };
  }

  if (!hasServer) {
    return {
      cardClass: 'library-status-card needs-setup',
      title: i18nT('dashboard.library.titleNoMediaServer', { defaultValue: 'No Media Server' }),
      // the alerts under the hero already have the row with the way to Settings
      subtitle: i18nT('dashboard.library.connectServerToStart', {
        defaultValue: 'Connect Plex, Jellyfin or Navidrome',
      }),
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

  if (!serverConnected) {
    const serverName = mediaServerName(serverType);
    return {
      cardClass: 'library-status-card needs-setup',
      title: ownLibrary
        ? i18nT('dashboard.library.titleNoFolder', { defaultValue: 'Music folder not found' })
        : i18nT('dashboard.library.titleDisconnected', {
            defaultValue: '{{server}} — Disconnected',
            server: serverName,
          }),
      subtitle: ownLibrary
        ? i18nT('dashboard.library.subtitleOwnLibrary', {
            defaultValue: 'SoulSync keeps your library, without a media server',
          })
        : i18nT('dashboard.library.cannotReachServer', {
            defaultValue: 'Cannot reach your media server',
          }),
      scanVisible: false,
      scanScanning: false,
      scanLabel: i18nT('dashboard.library.scanQuick', { defaultValue: 'Quick Scan' }),
      deepVisible: false,
      statsVisible: false,
      stats: null,
      progressVisible: false,
      message: { kind: ownLibrary ? 'no-folder' : 'disconnected', serverName },
    };
  }

  if (!hasData) {
    const serverName = mediaServerName(serverType);
    return {
      cardClass: 'library-status-card empty-library',
      title: ownLibrary
        ? i18nT('dashboard.library.titleOwnEmpty', { defaultValue: 'Your library is empty' })
        : i18nT('dashboard.library.titleConnected', {
            defaultValue: '{{server}} Connected',
            server: serverName,
          }),
      subtitle: ownLibrary
        ? i18nT('dashboard.library.subtitleOwnLibrary', {
            defaultValue: 'SoulSync keeps your library, without a media server',
          })
        : i18nT('dashboard.library.libraryEmpty', {
            defaultValue: 'Library database is empty',
          }),
      scanVisible: true,
      scanScanning: false,
      scanLabel: i18nT('dashboard.library.scanNow', { defaultValue: 'Scan Now' }),
      deepVisible: false,
      statsVisible: false,
      stats: null,
      progressVisible: false,
      message: { kind: ownLibrary ? 'own-empty' : 'empty', serverName },
    };
  }

  // "SoulSync Library" reads as the name, not "Soulsync"
  const serverName = ownLibrary ? 'SoulSync' : mediaServerName(serverType);
  // the newest change to any row: not a scan (#2721), so it isn't called one
  let lastRefreshText = i18nT('dashboard.library.never', { defaultValue: 'never' });
  if (lastUpdate) {
    const d = new Date(lastUpdate);
    if (!isNaN(d.getTime())) lastRefreshText = formatTimeAgo(d, now);
  }
  return {
    cardClass: 'library-status-card has-data',
    title: i18nT('dashboard.library.titleLibrary', {
      defaultValue: '{{server}} Library',
      server: serverName,
    }),
    // The strip no longer renders its four-stat row — the header's hello
    // strip owns tracks/artists now — so the two numbers the header does NOT
    // show (albums, db size) fold into the subtitle instead of vanishing.
    subtitle: i18nT('dashboard.library.subtitleActivity', {
      defaultValue: 'Database activity {{ago}} · {{albums}} albums · {{size}} db',
      ago: lastRefreshText,
      albums: albums.toLocaleString(),
      size: formatDbSize(sizeMb),
    }),
    scanVisible: true,
    scanScanning: false,
    scanLabel: i18nT('dashboard.library.scanQuick', { defaultValue: 'Quick Scan' }),
    deepVisible: true,
    statsVisible: true,
    stats: {
      artists: artists.toLocaleString(),
      albums: albums.toLocaleString(),
      tracks: tracks.toLocaleString(),
      size: formatDbSize(sizeMb),
    },
    progressVisible: false,
    message: null,
  };
}

// ── The Recent Syncs card (pages-extra.js loadDashboardSyncHistory) ─────────

export const SYNC_SOURCE_LABELS: Record<string, string> = {
  spotify: 'Spotify',
  tidal: 'Tidal',
  deezer: 'Deezer',
  youtube: 'YouTube',
  beatport: 'Beatport',
  wishlist: 'Wishlist',
};

export interface SyncCardView {
  id: number | string | undefined;
  playlistId: string | null;
  healthClass: 'health-good' | 'health-warn' | 'health-bad';
  sourceLabel: string;
  timeStr: string;
  name: string;
  pct: number;
  counts: string;
  thumbUrl: string | null;
  /** Additive detail for the roomier dashboard card: the raw numbers split
   *  out of `counts` (chips render them colored) and what KIND of sync it
   *  was. (A wall-time chip lived here briefly — Boulder: irrelevant.) */
  found: number;
  total: number;
  downloaded: number;
  failed: number;
  typeLabel: string | null;
}

export function syncCardView(entry: SyncHistoryEntry, nowMs: number): SyncCardView {
  const found = (entry.tracks_found as number) || 0;
  const total = (entry.total_tracks as number) || 0;
  const downloaded = (entry.tracks_downloaded as number) || 0;
  const failed = (entry.tracks_failed as number) || 0;
  const pct = total > 0 ? Math.round((found / total) * 100) : 0;

  let healthClass: SyncCardView['healthClass'] = 'health-good';
  if (pct < 50) healthClass = 'health-bad';
  else if (pct < 80) healthClass = 'health-warn';

  const source = entry.source as string | undefined;
  const sourceLabel =
    (source && SYNC_SOURCE_LABELS[source]) ||
    source ||
    i18nT('dashboard.library.unknown', { defaultValue: 'Unknown' });

  const startedAt = entry.started_at as string | undefined;
  const timeStr = startedAt ? relativeTime(startedAt, nowMs) : '';

  const artistName = entry.artist_name as string | undefined;
  const name = artistName
    ? `${artistName} — ${(entry.album_name as string) || entry.playlist_name}`
    : entry.playlist_name || i18nT('dashboard.library.unknown', { defaultValue: 'Unknown' });

  const counts =
    i18nT('dashboard.library.syncCountsMatched', {
      defaultValue: '{{found}}/{{total}} matched',
      found,
      total,
    }) +
    (downloaded > 0 ? ` · ${downloaded} ⬇` : '') +
    (failed > 0 ? ` · ${failed} ✗` : '');

  // What kind of sync: an album download beats the raw sync_type for the
  // label (the type says 'manual' for those; 'album' is what the row IS).
  const typeLabel = entry.is_album_download
    ? i18nT('dashboard.library.typeAlbum', { defaultValue: 'album' })
    : entry.sync_type
      ? String(entry.sync_type).toLowerCase()
      : null;

  return {
    id: entry.id,
    playlistId: entry.playlist_id != null ? String(entry.playlist_id) : null,
    healthClass,
    sourceLabel,
    timeStr,
    name: String(name),
    pct,
    counts,
    thumbUrl: (entry.thumb_url as string) || null,
    found,
    total,
    downloaded,
    failed,
    typeLabel,
  };
}
