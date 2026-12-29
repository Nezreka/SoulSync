import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';

import type { InspectorCandidate } from '@/features/downloads/inspector';

import { DialogFrame, DialogHeader } from '@/components/dialog';
import { decisionLabel, decisionPill } from '@/features/downloads/decisions';
import { msClock, overrideBlockedReason } from '@/features/downloads/inspector';
import { canListen, listenToCandidate } from '@/features/downloads/inspector-listen';
import { t as i18nT, useTranslation } from '@/i18n';

import type {
  LibraryV2QualityProfile,
  LibraryV2QueueStatusEntry,
  LibraryV2RankedTarget,
} from '../-library-v2.types';

import { bitrateKbps } from '../-bitrate';
import {
  fetchLibraryV2AlbumHistory,
  fetchLibraryV2QueueStatus,
  fetchLibraryV2TrackHistory,
  fetchTaskCandidates,
  grabRequestPickCandidate,
  grabWishlistCandidate,
  isPastedLink,
  LIBRARY_V2_QUERY_KEY,
  libraryScopesQueryOptions,
  libraryV2QualityProfilesQueryOptions,
  listSearchSources,
  rankSearchResultQuality,
  retryDownloadTaskCandidate,
  searchSources,
  startSourceDownload,
  type Lib2EntityRef,
  type LibraryV2HistoryEntry,
  type RequestPickRef,
  type SourceSearchResult,
  type SourceSearchTarget,
  type TypedSearch,
} from '../-library-v2.api';
import styles from './library-v2-page.module.css';
import { mayUseFile, openUseFile } from './use-file-host';

/** Extract the numeric quality facts a result exposes (source-aware: many
 *  sources only know some of these — missing facts must not fail a target). */
function resultFacts(r: SourceSearchResult): {
  fmt: string;
  kbps: number | null;
  sampleRate: number | null;
  bitDepth: number | null;
} {
  const fmt = ((r.result_type === 'album' ? r.dominant_quality : r.quality) ?? '').toLowerCase();
  const bitrate = r.bitrate ?? firstTrackNumber(r, 'bitrate');
  const kbps = bitrateKbps(bitrate, fmt);
  return {
    fmt,
    kbps,
    sampleRate: r.sample_rate ?? firstTrackNumber(r, 'sample_rate'),
    bitDepth: r.bit_depth ?? firstTrackNumber(r, 'bit_depth'),
  };
}

function cutoffIndex(profile: LibraryV2QualityProfile): number {
  if (profile.upgrade_policy === 'until_cutoff') return profile.upgrade_cutoff_index;
  if (profile.upgrade_policy === 'until_top') return 0;
  return Math.max(0, profile.ranked_targets.length - 1);
}

/** Deep-dive D3: results below the profile's cutoff never get grabbed
 *  automatically (Lidarr hides them by default too) — but a result with no
 *  judgeable quality facts stays visible either way, matching
 *  `profileTargetRank`'s "never falsely reject" rule. */
function meetsCutoffOnly(r: SourceSearchResult, profile: LibraryV2QualityProfile): boolean {
  if (profile.ranked_targets.length === 0) return true;
  const rank = profileTargetRank(r, profile.ranked_targets);
  return rank === null || rank <= cutoffIndex(profile);
}

/** Client-side PREVIEW of how the pipeline's quality check will see a result:
 *  the index of the best ranked target it plausibly satisfies, or null when
 *  the source doesn't expose enough facts to judge (never falsely reject).
 *  The authoritative check still runs in the import pipeline. */
export function profileTargetRank(
  r: SourceSearchResult,
  targets: LibraryV2RankedTarget[],
): number | null {
  if (targets.length === 0) return null;
  const { fmt, kbps, sampleRate, bitDepth } = resultFacts(r);
  if (!fmt) return null; // source exposes no quality info — don't judge
  for (let i = 0; i < targets.length; i += 1) {
    const t = targets[i];
    if (t.format && !fmt.includes(t.format.toLowerCase())) continue;
    // Only enforce numeric facts the result actually exposes.
    if (t.bit_depth && bitDepth !== null && bitDepth < t.bit_depth) continue;
    if (t.min_sample_rate && sampleRate !== null && sampleRate < t.min_sample_rate) continue;
    // #2481: a stated rate above the target's cap doesn't match it
    if (t.max_sample_rate && sampleRate !== null && sampleRate > t.max_sample_rate) continue;
    if (t.min_bitrate && kbps !== null && kbps < t.min_bitrate) continue;
    // Hi-res targets need positive evidence, not just absence of counter-evidence.
    if (t.bit_depth && t.bit_depth > 16 && bitDepth === null) continue;
    return i;
  }
  return targets.length; // judged, and no target matched
}

/** Lidarr-style release age: "3d", "8mo", "2.1y" — usenet retention at a glance. */
function ageText(publishDate?: string | null): string {
  if (!publishDate) return '—';
  const then = Date.parse(publishDate);
  if (Number.isNaN(then)) return '—';
  const days = Math.max(0, (Date.now() - then) / 86_400_000);
  if (days < 1) return '<1d';
  if (days < 60) return `${Math.round(days)}d`;
  if (days < 365) return `${Math.round(days / 30.4)}mo`;
  return `${(days / 365.25).toFixed(1)}y`;
}

function ageDays(publishDate?: string | null): number {
  if (!publishDate) return Number.POSITIVE_INFINITY;
  const then = Date.parse(publishDate);
  if (Number.isNaN(then)) return Number.POSITIVE_INFINITY;
  return (Date.now() - then) / 86_400_000;
}

type SortKey =
  | 'source'
  | 'title'
  | 'quality'
  | 'size'
  | 'length'
  | 'age'
  | 'availability'
  | 'grabs';

function sortValue(r: SourceSearchResult, key: SortKey): number | string {
  switch (key) {
    case 'source':
      return sourceLabel(r);
    case 'title':
      return resultTitle(r).toLowerCase();
    case 'quality':
      return rankSearchResultQuality(r);
    case 'size':
      return resultSize(r) ?? 0;
    case 'length':
      return r.result_type === 'album' ? 0 : (r.duration ?? 0);
    case 'age':
      return ageDays(effMeta(r).publish_date);
    case 'availability': {
      const meta = effMeta(r);
      if (meta.seeders != null) return meta.seeders;
      return (r.free_upload_slots ?? 0) * 100 - (r.queue_length ?? 0);
    }
    case 'grabs':
      return effMeta(r).grabs ?? 0;
  }
}

function fmtBytes(n?: number | null): string {
  if (!n || n <= 0) return '—';
  const units = ['B', 'KB', 'MB', 'GB'];
  let v = n;
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  return `${v.toFixed(v >= 10 || i === 0 ? 0 : 1)} ${units[i]}`;
}

function baseName(path: string): string {
  return path.split(/[\\/]/).pop() ?? path;
}

/** A track hit as upstream's listen helper reads it (#1911); a release-level
 *  hit (album, torrent, usenet, lidarr) has no one song to play. */
function listenRow(r: SourceSearchResult): InspectorCandidate | null {
  if (r.result_type === 'album') return null;
  const row: InspectorCandidate = {
    username: r.username,
    filename: r.filename,
    size: r.size,
    bitrate: r.bitrate ?? undefined,
    duration: r.duration ?? undefined,
    quality: r.quality ?? undefined,
    title: r.title ?? undefined,
    artist: r.artist ?? undefined,
    _globalIdx: 0,
  };
  return canListen(row) ? row : null;
}

function resultTitle(r: SourceSearchResult): string {
  const rawRelease = r.release_title ?? effMeta(r).release_title;
  if (rawRelease) return rawRelease;
  if (r.result_type === 'album') return r.album_title || baseName(r.album_path ?? '') || '—';
  return r.title ?? baseName(r.filename);
}

/** The reason a filtered hit is grouped under (one chip per code). */
function rejectedCode(r: SourceSearchResult): string {
  return r.decision?.code ?? 'unexplained';
}

/** How near a miss a filtered hit is, nearest first (#1980). The right artist
 *  at another length or quality is far more likely the song than another
 *  artist's song of the same name, which sorting by quality buried it under. */
const NEAR_MISS_RANK: Record<string, number> = {
  duration_mismatch: 0,
  below_profile: 0,
  below_cutoff: 0,
  too_large: 0,
  peer_queue: 0,
  version_conflict: 1,
  artist_unverified: 2,
  match_weak: 2,
  outranked: 2,
  artist_mismatch: 3,
};

export function nearMissFirst(rows: SourceSearchResult[]): SourceSearchResult[] {
  const rank = (r: SourceSearchResult) => NEAR_MISS_RANK[rejectedCode(r)] ?? 1;
  return rows
    .map((r, i) => [r, i] as const)
    .sort(([a, i], [b, j]) => rank(a) - rank(b) || i - j)
    .map(([r]) => r);
}

/** Why the download pipeline passed this hit over: "wrong artist", "version: remix". */
function filteredReason(r: SourceSearchResult): string {
  return decisionPill({ decision: r.decision, duration: r.duration ?? undefined });
}

function resultSize(r: SourceSearchResult): number | null | undefined {
  return r.result_type === 'album' ? r.total_size : r.size;
}

function firstTrackNumber(
  r: SourceSearchResult,
  key: 'bit_depth' | 'sample_rate' | 'bitrate',
): number | null {
  for (const track of r.tracks ?? []) {
    const value = track[key];
    if (typeof value === 'number' && value > 0) return value;
  }
  return null;
}

function resultQuality(r: SourceSearchResult) {
  const fmt = ((r.result_type === 'album' ? r.dominant_quality : r.quality) ?? '').toUpperCase();
  const bitrate = r.bitrate ?? firstTrackNumber(r, 'bitrate');
  const rawSampleRate = r.sample_rate ?? firstTrackNumber(r, 'sample_rate');
  const rawBitDepth = r.bit_depth ?? firstTrackNumber(r, 'bit_depth');
  const kbps = bitrateKbps(bitrate, fmt);
  const bitDepth = rawBitDepth ? `${rawBitDepth} Bit` : null;
  const sampleRate = rawSampleRate
    ? `${Number((rawSampleRate / 1000).toFixed(rawSampleRate % 1000 === 0 ? 0 : 1))} kHz`
    : null;
  const resolution = [bitDepth, sampleRate].filter(Boolean).join(' ');

  if (!fmt && !resolution && !kbps) {
    return <span className={styles.qualityMissing}>—</span>;
  }

  return (
    <span className={styles.qualityDisplay}>
      {fmt && <span className={styles.qualityTag}>{fmt}</span>}
      {resolution && <span className={styles.qualityTag}>{resolution}</span>}
      {kbps && <span className={styles.qualityTag}>{kbps} kbps</span>}
    </span>
  );
}

function resultKey(r: SourceSearchResult): string {
  return `${r.username}::${r.result_type === 'album' ? (r.album_path ?? r.album_title) : r.filename}`;
}

const SOURCE_LABELS: Record<string, string> = {
  usenet: 'Usenet',
  torrent: 'Torrent',
  soulseek: 'Soulseek',
  hifi: 'HiFi',
  tidal: 'Tidal',
  qobuz: 'Qobuz',
  youtube: 'YouTube',
  deezer: 'Deezer',
  deezer_dl: 'Deezer',
  soundcloud: 'SoundCloud',
  amazon: 'Amazon',
  lidarr: 'Lidarr',
  friend: "Friend's server",
  plugin: 'Plugin',
};

/** The download source (Soulseek / Usenet / HiFi / …) for the Source column. */
function sourceLabel(r: SourceSearchResult): string {
  const source = (r.source ?? r.username ?? '').toLowerCase();
  if (source === 'friend') {
    return i18nT('library.search.sourceFriend', { defaultValue: "Friend's server" });
  }
  if (source === 'plugin') {
    return i18nT('library.search.sourcePlugin', { defaultValue: 'Plugin' });
  }
  return SOURCE_LABELS[source] ?? 'Soulseek';
}

/** Coarse source family for badge coloring (usenet/torrent/streaming/p2p). */
function sourceTone(r: SourceSearchResult): 'usenet' | 'torrent' | 'stream' | 'p2p' {
  const source = (r.source ?? r.username ?? '').toLowerCase();
  if (source === 'usenet') return 'usenet';
  if (source === 'torrent') return 'torrent';
  if (source !== 'soulseek' && SOURCE_LABELS[source]) return 'stream';
  return 'p2p';
}

/** Source metadata (indexer/grabs) — album results carry it on their first track. */
function effMeta(r: SourceSearchResult): NonNullable<SourceSearchResult['_source_metadata']> {
  if (r._source_metadata) return r._source_metadata;
  const t0 = r.tracks?.[0] as
    | { _source_metadata?: SourceSearchResult['_source_metadata'] }
    | undefined;
  return t0?._source_metadata ?? {};
}

/** A Soulseek peer can be messaged (chat.js opens a message for any
 *  `data-chat-msg-user`); other sources' "usernames" are not people. */
function soulseekPeer(r: SourceSearchResult): string {
  if (effMeta(r).indexer) return '';
  const source = (r.source ?? '').toLowerCase();
  return source === 'soulseek' || (!source && !SOURCE_LABELS[(r.username ?? '').toLowerCase()])
    ? (r.username ?? '')
    : '';
}

/** The peer (Soulseek) or indexer (Usenet) detail. */
function sourceDetail(r: SourceSearchResult): string {
  const meta = effMeta(r);
  if (meta.indexer) return meta.indexer;
  const source = (r.source ?? '').toLowerCase();
  return source === 'soulseek' || !source ? (r.username ?? '') : '';
}

function peerCell(r: SourceSearchResult): string {
  const source = (r.source ?? r.username ?? '').toLowerCase();
  const meta = effMeta(r);
  if (source === 'torrent') {
    if (meta.seeders == null) return '—';
    const seeders = i18nT('library.search.seeders', {
      count: meta.seeders,
      defaultValue_one: '{{count}} seeder',
      defaultValue_other: '{{count}} seeders',
    });
    return meta.leechers != null
      ? `${seeders} · ${i18nT('library.search.leechers', {
          count: meta.leechers,
          defaultValue_one: '{{count}} leecher',
          defaultValue_other: '{{count}} leechers',
        })}`
      : seeders;
  }
  if (source === 'usenet') return '—';
  if (source !== 'soulseek' && SOURCE_LABELS[source])
    return i18nT('library.search.instant', { defaultValue: 'instant' });
  // Soulseek peer: free slots + queue length.
  const slots = i18nT('library.search.slots', {
    count: r.free_upload_slots ?? 0,
    defaultValue_one: '{{count}} slot',
    defaultValue_other: '{{count}} slots',
  });
  const queue = r.queue_length ?? 0;
  return queue
    ? `${slots} · ${i18nT('library.search.queued', {
        defaultValue: '{{count}} queued',
        count: queue,
      })}`
    : slots;
}

function grabsCell(r: SourceSearchResult): string {
  const grabs = effMeta(r).grabs;
  return grabs == null ? '—' : grabs.toLocaleString();
}

type GrabState =
  | 'pending'
  | 'searching'
  | 'queued'
  | 'downloading'
  | 'processing'
  | 'verifying'
  | 'done'
  | 'started'
  | 'error';

interface SourceSearchProgress {
  displayName: string;
  phase: 'searching' | 'complete' | 'error';
  resultCount: number;
  elapsedMs?: number;
  message?: string;
}

type GrabLiveStatus = { state: GrabState; progress?: number };
type SearchColumn = 'artist' | 'size' | 'length' | 'age' | 'peers' | 'grabs';
type SearchColumnVisibility = Record<SearchColumn, boolean>;

const SEARCH_COLUMNS_KEY = 'soulsync.libraryV2.interactiveSearch.columns.v1';
const DEFAULT_SEARCH_COLUMNS: SearchColumnVisibility = {
  artist: true,
  size: true,
  length: true,
  age: true,
  peers: true,
  grabs: true,
};

function loadSearchColumns(): SearchColumnVisibility {
  try {
    const stored = JSON.parse(
      localStorage.getItem(SEARCH_COLUMNS_KEY) ?? '{}',
    ) as Partial<SearchColumnVisibility>;
    return { ...DEFAULT_SEARCH_COLUMNS, ...stored };
  } catch {
    return DEFAULT_SEARCH_COLUMNS;
  }
}

function firstQueueEntry(entries: Record<number, LibraryV2QueueStatusEntry>) {
  return Object.values(entries)[0];
}

function queueGrabStatus(entry: LibraryV2QueueStatusEntry): GrabLiveStatus {
  return { state: entry.status, progress: entry.progress_pct };
}

function grabLabel(status?: GrabLiveStatus): string {
  if (!status) return i18nT('common.action.download', { defaultValue: 'Download' });
  if (status.state === 'downloading')
    return i18nT('library.search.grabDownloading', {
      defaultValue: 'Downloading {{percent}}%',
      percent: status.progress ?? 0,
    });
  return {
    pending: i18nT('library.search.grabPending', { defaultValue: 'Starting…' }),
    searching: i18nT('library.search.searching', { defaultValue: 'Searching…' }),
    queued: i18nT('library.search.grabQueued', { defaultValue: 'Queued' }),
    processing: i18nT('library.search.grabProcessing', { defaultValue: 'Processing…' }),
    verifying: i18nT('library.search.grabVerifying', { defaultValue: 'Verifying…' }),
    done: i18nT('library.search.grabImported', { defaultValue: 'Imported ✓' }),
    started: i18nT('library.search.grabStarted', { defaultValue: 'Started ✓' }),
    error: i18nT('common.action.retry', { defaultValue: 'Retry' }),
  }[status.state];
}

/** dd28-06: one source that failed while others succeeded. Kept separately
 *  from `error` because it must not replace the results that DID arrive. */
interface SourceFailure {
  displayName: string;
  message: string;
}

/** A grab only dispatches a download — the real outcome (quarantined,
 *  imported, still running) lands later via the async import pipeline. The
 *  user's ask: if it still gets quarantined despite Quality/AcoustID check
 *  being off, say so right in this window instead of silently leaving
 *  "Grabbed ✓" up when the file never actually made it into the library. */
export type GrabOutcome =
  | { status: 'failed'; message: string }
  | { status: 'imported' }
  | { status: 'pending' };

/** Pure classifier over the entity's merged pipeline history (already used
 *  by the History tab) — no polling/timing concerns, so it's cheap to unit
 *  test exhaustively. `sinceMs` filters to events from THIS grab, not an
 *  earlier one for the same track/album (a 10s slack absorbs client/server
 *  clock skew and request latency). */

/** The SoulSync yes/no modal; the browser's own prompt only when the shell
 *  that provides it isn't loaded (a bare test page). */
function askToConfirm(options: {
  title: string;
  message: string;
  confirmText: string;
  destructive?: boolean;
}): Promise<boolean> {
  if (typeof window.showConfirmDialog === 'function') {
    return window.showConfirmDialog({
      cancelText: i18nT('common.action.cancel', { defaultValue: 'Cancel' }),
      ...options,
    });
  }
  return Promise.resolve(window.confirm(options.message));
}

export function classifyGrabOutcome(
  history: LibraryV2HistoryEntry[],
  sinceMs: number,
): GrabOutcome {
  const fresh = history.filter((e) => {
    const t = e.date ? Date.parse(e.date) : NaN;
    return Number.isFinite(t) && t >= sinceMs - 10_000;
  });
  const failure = fresh.find((e) => e.category === 'quarantined' || e.category === 'failed');
  if (failure) {
    const message = failure.detail
      ? `${failure.title ?? i18nT('library.search.failed', { defaultValue: 'Failed' })}: ${failure.detail}`
      : (failure.title ??
        i18nT('library.search.downloadFailed', { defaultValue: 'Download failed' }));
    return { status: 'failed', message };
  }
  if (fresh.some((e) => e.category === 'imported')) return { status: 'imported' };
  return { status: 'pending' };
}

const GRAB_OUTCOME_POLL_INTERVAL_MS = 2_000;

export function sortSourceSearchResults(
  results: SourceSearchResult[],
  key: SortKey,
  direction: 1 | -1,
): SourceSearchResult[] {
  const copy = [...results];
  copy.sort((a, b) => {
    const va = sortValue(a, key);
    const vb = sortValue(b, key);
    let cmp: number;
    if (key === 'age') {
      const aUnknown = !Number.isFinite(va);
      const bUnknown = !Number.isFinite(vb);
      if (aUnknown !== bUnknown) return aUnknown ? 1 : -1;
      cmp = aUnknown ? 0 : Number(va) - Number(vb);
    } else {
      cmp =
        typeof va === 'string' || typeof vb === 'string'
          ? String(va).localeCompare(String(vb))
          : va - vb;
    }
    if (cmp !== 0) return cmp * direction;
    // Stable tiebreak: better quality first, then larger size.
    return (
      rankSearchResultQuality(b) - rankSearchResultQuality(a) ||
      (resultSize(b) ?? 0) - (resultSize(a) ?? 0)
    );
  });
  return copy;
}

/** Preview badge: how this result measures against the entity's quality
 *  profile. Informative only — the pipeline runs the authoritative check. */
function ProfileBadge({
  result,
  profile,
}: {
  result: SourceSearchResult;
  profile?: LibraryV2QualityProfile | null;
}) {
  const { t } = useTranslation();
  if (!profile || profile.ranked_targets.length === 0) return null;
  const rank = profileTargetRank(result, profile.ranked_targets);
  if (rank === null) return null; // source exposes no judgeable quality info
  const targets = profile.ranked_targets;
  if (rank >= targets.length) {
    return (
      <span
        className={styles.qBelow}
        title={t('library.search.belowProfileTitle', {
          defaultValue:
            'Matches none of "{{profile}}"\'s targets — the pipeline will likely reject or quarantine it',
          profile: profile.name,
        })}
      >
        {t('library.search.belowProfile', { defaultValue: 'below profile' })}
      </span>
    );
  }
  const cutoff = cutoffIndex(profile);
  const label =
    targets[rank]?.label ??
    t('library.search.targetNumber', { defaultValue: 'target #{{number}}', number: rank + 1 });
  if (rank <= cutoff) {
    return (
      <span
        className={styles.qMeets}
        title={t('library.search.meetsCutoffTitle', {
          defaultValue: 'Matches "{{label}}" — satisfies the profile\'s cutoff',
          label,
        })}
      >
        {t('library.search.meetsCutoff', { defaultValue: 'meets cutoff' })}
      </span>
    );
  }
  return (
    <span
      className={styles.qAcceptable}
      title={t('library.search.acceptableTitle', {
        defaultValue: 'Matches "{{label}}" — acceptable, but below the upgrade cutoff',
        label,
      })}
    >
      {t('library.search.acceptable', { defaultValue: 'acceptable' })}
    </span>
  );
}

/** Sources whose results are whole releases and cannot be pinned to one
 *  wishlist track (matches core/downloads/pinned_batch.py). */
const RELEASE_LEVEL_SOURCES = new Set(['torrent', 'usenet', 'lidarr']);

/** Lidarr-style interactive search: search every configured SoulSync source for a
 *  release, pick one, and send it through the download pipeline. When the
 *  target entity's quality profile is provided, each result gets a preview
 *  badge of how it measures against the profile's ranked targets.
 *
 *  #2751: the one manual search for a song, wherever it opens (library,
 *  wishlist, a failed or quarantined download, a held request); each opener
 *  passes its own context so a grab still does what that page means. */
export function InteractiveSearchModal({
  initialQuery,
  qualityProfile,
  entity,
  downloadTaskId,
  wishlistTrackId,
  requestPick,
  onPicked,
  canWrite,
  onClose,
}: {
  initialQuery: string;
  /** The artist's profile — fallback when the action has no album context. */
  qualityProfile?: LibraryV2QualityProfile | null;
  /** Which lib2 entity grabs from this window act for. Sent with every grab
   *  so the pipeline keeps entity + profile context (audit P1-16). */
  entity?: Lib2EntityRef;
  /** Failed or not-found download task being retried inside its own batch. */
  downloadTaskId?: string;
  /** Wishlist row: a grab is a pinned one-file download that clears the row. */
  wishlistTrackId?: string;
  /** Held request (#2199): searched as the requester, the pick lands in their library. */
  requestPick?: RequestPickRef;
  /** After a held request's pick started (the queue refreshes). */
  onPicked?: () => void;
  canWrite: boolean;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  // where a grab from this window lands, when libraries are separated (#1199)
  const { data: scopes } = useQuery(libraryScopesQueryOptions());
  // An empty set means the explicit "All sources" choice. Once a user clicks
  // a source chip, the set becomes the exact subset to search. This makes a
  // click on "Usenet" select Usenet instead of silently excluding it
  // (iss27-12).
  const [selectedSources, setSelectedSources] = useState<Set<string>>(new Set());
  // Sources outside the download setup (YouTube, SoundCloud) join on request.
  const [includeExtra, setIncludeExtra] = useState(false);
  // A library track/release, download task, or wishlist item is searched for
  // by the server itself; only an artist-wide search still sends text.
  const entityScoped = Boolean(
    entity?.trackId || entity?.albumId || downloadTaskId || wishlistTrackId || requestPick,
  );
  const trackScoped = Boolean(entity?.trackId || downloadTaskId || wishlistTrackId || requestPick);
  // A wishlist row or held request downloads one pinned file: a whole
  // torrent/usenet release can't be pinned to one track.
  const pinnedPick = Boolean(wishlistTrackId || requestPick);
  // The song's title/artist typed over its own (or a pasted link), #2751.
  const [typed, setTyped] = useState<TypedSearch | null>(null);
  const [editing, setEditing] = useState(false);
  const [draftName, setDraftName] = useState('');
  const [draftArtist, setDraftArtist] = useState('');
  // why this song needs a hand: a failed or quarantined download's error
  const [note, setNote] = useState('');
  // the row's own title/artist, from the server: Edit search starts there
  const [editBase, setEditBase] = useState<TypedSearch | null>(null);
  // the server searched a pasted link: the pick keeps the row's own names
  const [linkedQuery, setLinkedQuery] = useState(false);
  // A retype carries into what a wishlist/request/task pick does; a library
  // track's grab imports into that track, so there only a pasted link (the
  // same song, found on its source) is offered.
  const retypeOk = Boolean(downloadTaskId || wishlistTrackId || requestPick);
  // what the failed download's own automatic search found, shown at once
  const [cachedRows, setCachedRows] = useState<SourceSearchResult[]>([]);
  useEffect(() => {
    if (!downloadTaskId) return;
    let live = true;
    void fetchTaskCandidates(downloadTaskId).then((rows) => {
      if (live) setCachedRows(rows);
    });
    return () => {
      live = false;
    };
  }, [downloadTaskId]);
  const [searchedQueries, setSearchedQueries] = useState<string[]>([]);
  const [searchTarget, setSearchTarget] = useState<SourceSearchTarget | null>(null);
  const [serverQualityProfileId, setServerQualityProfileId] = useState<number | null>(null);
  // The filtered reasons whose hits are shown anyway (chips on the right).
  const [shownCodes, setShownCodes] = useState<Set<string>>(new Set());
  // when nothing passes, the filtered hits show by themselves (#1980) until
  // the chips are touched; a new search starts over
  const chipsTouchedRef = useRef(false);
  const resolvedProfileId = entity?.qualityProfileId ?? serverQualityProfileId;
  // Album/track actions use the ALBUM's own profile for the preview badge,
  // not the artist's (audit P1-17). The authoritative profile is resolved
  // server-side from the entity ids on grab either way.
  const profilesQuery = useQuery({
    ...libraryV2QualityProfilesQueryOptions(),
    enabled: resolvedProfileId != null,
  });
  const searchSourcesQuery = useQuery({
    queryKey: ['library-v2', 'download-search-sources'],
    queryFn: listSearchSources,
    staleTime: 60_000,
  });
  const effectiveProfile =
    resolvedProfileId != null
      ? (profilesQuery.data?.find((p) => p.id === resolvedProfileId) ?? qualityProfile)
      : qualityProfile;
  const [results, setResults] = useState<SourceSearchResult[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // dd28-06: per-source failures that did NOT blank the whole result set.
  const [sourceFailures, setSourceFailures] = useState<SourceFailure[]>([]);
  const [sourceProgress, setSourceProgress] = useState<Record<string, SourceSearchProgress>>({});
  const [grabbed, setGrabbed] = useState<Record<string, GrabLiveStatus>>({});
  const [grabErrors, setGrabErrors] = useState<Record<string, string>>({});
  const [qualityCheck, setQualityCheck] = useState(true);
  // A file someone picks for a wishlist row, a held request or a failed
  // download skips AcoustID, as those picks always have (the old inspector
  // and candidates window): it is the file they chose, and a pick failing
  // AcoustID would only land in quarantine. The switch turns it back on.
  const pickSkipsAcoustid = Boolean(downloadTaskId || wishlistTrackId || requestPick);
  const [acoustidCheck, setAcoustidCheck] = useState(!pickSkipsAcoustid);
  const [cutoffOnly, setCutoffOnly] = useState(false);
  const [columns, setColumns] = useState<SearchColumnVisibility>(loadSearchColumns);
  const [sort, setSort] = useState<{ key: SortKey; dir: 1 | -1 }>({ key: 'quality', dir: -1 });
  // Stops in-flight outcome polls from touching state after the modal closes
  // (the user is done watching, and the component is about to unmount).
  const cancelledRef = useRef(false);
  const runSequenceRef = useRef(0);
  useEffect(
    () => () => {
      cancelledRef.current = true;
    },
    [],
  );

  // the exact track a pasted link names stays on top, whatever the sort
  const sorted = useMemo(() => {
    const all = sortSourceSearchResults(results, sort.key, sort.dir);
    return [...all.filter((r) => r.linked), ...all.filter((r) => !r.linked)];
  }, [results, sort]);
  const canFilterByCutoff = !!effectiveProfile && effectiveProfile.ranked_targets.length > 0;
  // What the download pipeline would take; the rest waits behind one row.
  const filtered = useMemo(
    () =>
      sorted.filter(
        (r) =>
          // the linked track is what was asked for: it shows, with its verdict
          r.linked ||
          (r.decision?.accepted !== false &&
            (!cutoffOnly || !effectiveProfile || meetsCutoffOnly(r, effectiveProfile))),
      ),
    [sorted, cutoffOnly, effectiveProfile],
  );
  const rejected = useMemo(
    () => sorted.filter((r) => !r.linked && r.decision?.accepted === false),
    [sorted],
  );
  // Why hits were filtered, most common first: one chip per reason.
  const rejectionCounts = useMemo(() => {
    const counts: Record<string, number> = {};
    for (const r of rejected) {
      const code = rejectedCode(r);
      counts[code] = (counts[code] ?? 0) + 1;
    }
    return Object.entries(counts).sort(([, a], [, b]) => b - a);
  }, [rejected]);
  useEffect(() => {
    if (loading || chipsTouchedRef.current) return;
    if (filtered.length === 0 && rejectionCounts.length > 0) {
      setShownCodes(new Set(rejectionCounts.map(([code]) => code)));
    }
  }, [loading, filtered.length, rejectionCounts]);
  const shownRejected = nearMissFirst(rejected.filter((r) => shownCodes.has(rejectedCode(r))));
  // the failed run's own finds that the fresh search didn't turn up again
  // (marked blacklisted by the server like any hit, so the same refusals
  // apply; the cutoff filter applies to them too)
  const cachedOnly = useMemo(() => {
    const fresh = new Set(results.map(resultKey));
    return cachedRows.filter(
      (r) =>
        !fresh.has(resultKey(r)) &&
        (!cutoffOnly || !effectiveProfile || meetsCutoffOnly(r, effectiveProfile)),
    );
  }, [cachedRows, results, cutoffOnly, effectiveProfile]);
  const visible = [...filtered, ...shownRejected, ...cachedOnly];
  // a retype goes with a pick; a searched link doesn't rename the song
  const pickTyped = typed && !linkedQuery ? typed : undefined;
  // A chip appends its hits below every passing result, which with a page of
  // them happened out of sight: a click that showed nothing. Turning one on
  // scrolls to where they start.
  const filteredStartRef = useRef<HTMLTableRowElement>(null);
  const shownCountRef = useRef(0);
  useEffect(() => {
    if (shownCodes.size > shownCountRef.current) {
      filteredStartRef.current?.scrollIntoView?.({ block: 'start', behavior: 'smooth' });
    }
    shownCountRef.current = shownCodes.size;
  }, [shownCodes]);
  const progressItems = useMemo(() => Object.entries(sourceProgress), [sourceProgress]);
  const showPeers =
    columns.peers &&
    visible.some((r) => {
      const source = (r.source ?? r.username ?? '').toLowerCase();
      return source === 'torrent' || source === 'soulseek' || !SOURCE_LABELS[source];
    });
  const showGrabs = columns.grabs && visible.some((r) => effMeta(r).grabs != null);
  const columnCount =
    4 +
    [columns.artist, columns.size, columns.length, columns.age, showPeers, showGrabs].filter(
      Boolean,
    ).length;

  useEffect(() => {
    try {
      localStorage.setItem(SEARCH_COLUMNS_KEY, JSON.stringify(columns));
    } catch {
      // Ignore unavailable preference storage.
    }
  }, [columns]);

  function toggleSort(key: SortKey) {
    setSort((s) => (s.key === key ? { key, dir: s.dir === 1 ? -1 : 1 } : { key, dir: -1 }));
  }

  function SortTh({ label, k, className }: { label: string; k: SortKey; className?: string }) {
    const active = sort.key === k;
    return (
      <th
        className={`${className ?? ''} ${styles.sortableTh}`}
        aria-sort={active ? (sort.dir === 1 ? 'ascending' : 'descending') : undefined}
        onClick={() => toggleSort(k)}
      >
        {label}
        {active ? <span className={styles.sortArrow}>{sort.dir === 1 ? '▲' : '▼'}</span> : null}
      </th>
    );
  }

  const allSources = searchSourcesQuery.data?.sources ?? [];
  const extraSources = searchSourcesQuery.data?.extra ?? [];
  const activeSources = [
    ...(selectedSources.size === 0
      ? allSources
      : allSources.filter((s) => selectedSources.has(s.name))),
    ...(includeExtra ? extraSources : []),
  ];

  /** Select an exact source subset. Selecting every source normalizes back to
   *  "All sources"; removing the last explicit source does the same. */
  function toggleSource(name: string) {
    setSelectedSources((previous) => {
      if (previous.size === 0) return new Set([name]);
      const next = new Set(previous);
      if (next.has(name)) {
        next.delete(name);
      } else {
        next.add(name);
      }
      return next.size === 0 || next.size === allSources.length ? new Set() : next;
    });
  }

  /** iss27-01: with every source active (the default) and more than one
   *  source configured, search every enabled source in parallel and merge
   *  the results — a single source (or the orchestrator's single-source
   *  mode) no longer silently stands in for "all sources". One source
   *  failing (timeout, disconnected) doesn't blank the whole result set.
   *  Narrowing the chip row to a subset searches exactly that subset. */
  async function run() {
    const runSequence = ++runSequenceRef.current;
    const q = entityScoped ? undefined : initialQuery.trim();
    // dd28-36: bailing out silently made an empty query look like a completed
    // search with no hits. Say what actually happened.
    if (q === '') {
      setResults([]);
      setSourceFailures([]);
      setSourceProgress({});
      setLoading(false);
      setError(
        t('library.search.nothingToSearch', {
          defaultValue: 'Nothing to search for — this entity has no usable title.',
        }),
      );
      return;
    }
    setShownCodes(new Set());
    chipsTouchedRef.current = false;
    const sources = [...activeSources];
    // a pasted link is searched once, on the link's own source (the server picks it)
    const linkSearch = Boolean(typed && isPastedLink(typed.name));
    const targets = linkSearch
      ? [
          {
            name: '__current__',
            display_name: t('library.search.targetLink', { defaultValue: 'Link' }),
          },
        ]
      : sources.length > 0
        ? sources
        : [
            {
              name: '__current__',
              display_name: t('library.search.targetCurrentSource', {
                defaultValue: 'Current source',
              }),
            },
          ];
    setLoading(true);
    setError(null);
    setResults([]);
    setSourceFailures([]);
    setSourceProgress(
      Object.fromEntries(
        targets.map((source) => [
          source.name,
          {
            displayName: source.display_name,
            phase: 'searching' as const,
            resultCount: 0,
          },
        ]),
      ),
    );

    const merged: SourceSearchResult[] = [];
    const failed: SourceFailure[] = [];
    await Promise.all(
      targets.map(async (source) => {
        const sourceStartedAt = Date.now();
        try {
          const {
            results: sourceResults,
            queries,
            target,
            quality_profile_id: qualityProfileId,
            note: why,
            edit: rowOwn,
            linked_query: searchedLink,
          } = await searchSources(
            q,
            source.name === '__current__' ? undefined : source.name,
            entity,
            downloadTaskId || wishlistTrackId || requestPick || typed
              ? {
                  downloadTaskId,
                  wishlistTrackId,
                  requestPick,
                  ...(typed ? { typed } : {}),
                }
              : undefined,
          );
          merged.push(...sourceResults);
          if (runSequence !== runSequenceRef.current) return;
          if (queries.length > 0) setSearchedQueries(queries);
          if (why) setNote(why);
          if (rowOwn) setEditBase(rowOwn);
          setLinkedQuery(Boolean(searchedLink));
          if (target) setSearchTarget(target);
          if (qualityProfileId != null) setServerQualityProfileId(qualityProfileId);
          if (sourceResults.length > 0) {
            setResults((current) => [...current, ...sourceResults]);
          }
          setSourceProgress((current) => ({
            ...current,
            [source.name]: {
              displayName: source.display_name,
              phase: 'complete',
              resultCount: sourceResults.length,
              elapsedMs: Date.now() - sourceStartedAt,
            },
          }));
        } catch (caught) {
          const message =
            caught instanceof Error && caught.name === 'TimeoutError'
              ? t('library.search.sourceTimedOut', { defaultValue: 'timed out' })
              : caught instanceof Error
                ? caught.message
                : t('library.search.sourceFailed', { defaultValue: 'failed' });
          failed.push({
            displayName: source.display_name,
            message,
          });
          if (runSequence !== runSequenceRef.current) return;
          setSourceProgress((current) => ({
            ...current,
            [source.name]: {
              displayName: source.display_name,
              phase: 'error',
              resultCount: 0,
              elapsedMs: Date.now() - sourceStartedAt,
              message,
            },
          }));
        }
      }),
    );

    if (runSequence !== runSequenceRef.current) return;
    setSourceFailures(failed);
    if (merged.length === 0 && failed.length > 0) {
      setError(
        t('library.search.searchFailedFor', {
          defaultValue: 'Search failed for {{sources}}',
          sources: failed.map((failure) => failure.displayName).join(', '),
        }),
      );
    }
    setLoading(false);
  }

  // There is nothing to type: the window searches as soon as the source list
  // has settled (so the first run already fans out over every source), and
  // again whenever the source choice changes.
  const selectionKey = `${[...selectedSources].sort().join(',')}|${includeExtra}|${
    typed ? `${typed.name}\u0000${typed.artist}` : ''
  }`;
  const lastRunKeyRef = useRef<string | null>(null);
  useEffect(() => {
    if (searchSourcesQuery.isLoading || lastRunKeyRef.current === selectionKey) return;
    lastRunKeyRef.current = selectionKey;
    void run();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchSourcesQuery.isLoading, selectionKey]);

  async function grab(r: SourceSearchResult) {
    const releaseLevelBlocked = Boolean(
      pinnedPick && RELEASE_LEVEL_SOURCES.has((r.source ?? r.username ?? '').toLowerCase()),
    );
    if (!canWrite || (trackScoped && r.result_type === 'album') || releaseLevelBlocked) return;
    // the import refuses these whatever is picked (the inspector's rule)
    const blocked = r.decision?.accepted === false ? overrideBlockedReason(r) : null;
    if (blocked) {
      window.showToast?.(blocked, 'error');
      return;
    }
    if (r.decision?.accepted === false) {
      const why = `${filteredReason(r)}${r.decision.detail ? `: ${r.decision.detail}` : ''}`;
      const checks = acoustidCheck
        ? t('library.search.acoustidOnNote', {
            defaultValue: 'AcoustID still checks the file after the download.',
          })
        : t('library.search.acoustidOffNote', {
            defaultValue: 'AcoustID is off for this window, so nothing will catch a wrong song.',
          });
      const confirmed = await askToConfirm({
        title: t('library.search.confirmFilteredTitle', {
          defaultValue: 'Download a filtered result?',
        }),
        message: t('library.search.confirmFilteredMessage', {
          defaultValue: '"{{title}}" was filtered out ({{why}}). {{checks}} Download it anyway?',
          title: resultTitle(r),
          why,
          checks,
        }),
        confirmText: t('library.search.confirmFilteredOk', { defaultValue: 'Download anyway' }),
        destructive: true,
      });
      if (!confirmed) return;
    }
    // §52.12.4: candidates outside the quality profile are shown (ProfileBadge)
    // but only downloadable via a separate, explicitly confirmed Force action
    // when the user has turned the Quality check off — the pipeline audits the
    // override (core/library2/manual_skips.py) once dispatched.
    if (!qualityCheck && effectiveProfile && effectiveProfile.ranked_targets.length > 0) {
      const rank = profileTargetRank(r, effectiveProfile.ranked_targets);
      const belowProfile = rank === effectiveProfile.ranked_targets.length;
      if (belowProfile) {
        const confirmed = await askToConfirm({
          title: t('library.search.confirmBelowProfileTitle', {
            defaultValue: 'Below the quality profile',
          }),
          message: t('library.search.confirmBelowProfileMessage', {
            defaultValue:
              '"{{title}}" is below "{{profile}}"\'s quality profile. Quality check is off, so this will force-download it anyway. This override is recorded. Continue?',
            title: resultTitle(r),
            profile: effectiveProfile.name,
          }),
          confirmText: t('library.search.confirmBelowProfileOk', {
            defaultValue: 'Force download',
          }),
          destructive: true,
        });
        if (!confirmed) return;
      }
    }
    // Must match the key the row renders with (resultKey) — album results
    // have no filename, so a filename-based key would never update the button.
    const key = resultKey(r);
    setGrabbed((g) => ({ ...g, [key]: { state: 'pending' } }));
    setGrabErrors((errors) => {
      const next = { ...errors };
      delete next[key];
      return next;
    });
    const sinceMs = Date.now();
    try {
      if (downloadTaskId) {
        await retryDownloadTaskCandidate(downloadTaskId, r, {
          qualityCheck,
          skipAcoustid: !acoustidCheck,
        });
        window.showToast?.(
          t('library.search.toastDownloading', {
            defaultValue: 'Downloading {{title}}',
            title: resultTitle(r),
          }),
          'success',
        );
        onClose();
        return;
      }
      if (requestPick) {
        await grabRequestPickCandidate(
          requestPick,
          r,
          { qualityCheck, skipAcoustid: !acoustidCheck },
          pickTyped,
        );
        onPicked?.();
        window.showToast?.(
          t('library.search.toastDownloading', {
            defaultValue: 'Downloading {{title}}',
            title: resultTitle(r),
          }),
          'success',
        );
        onClose();
        return;
      }
      if (wishlistTrackId) {
        await grabWishlistCandidate(
          wishlistTrackId,
          r,
          { qualityCheck, skipAcoustid: !acoustidCheck },
          pickTyped,
        );
        window.updateWishlistCount?.();
        window.showToast?.(
          t('library.search.toastDownloading', {
            defaultValue: 'Downloading {{title}}',
            title: resultTitle(r),
          }),
          'success',
        );
        onClose();
        return;
      }
      await startSourceDownload(r, { qualityCheck, skipAcoustid: !acoustidCheck }, entity);
      // Dispatch succeeded — that only means the download STARTED. Only a
      // grab naming a library entity can be watched through to its real
      // outcome (quarantine, import) via that entity's pipeline history.
      if (entity?.trackId || entity?.albumId) {
        setGrabbed((g) => ({ ...g, [key]: { state: 'verifying' } }));
        void watchGrabOutcome(entity, sinceMs, key);
      } else {
        setGrabbed((g) => ({ ...g, [key]: { state: 'started' } }));
      }
    } catch (caught) {
      setGrabbed((g) => ({ ...g, [key]: { state: 'error' } }));
      setGrabErrors((errors) => ({
        ...errors,
        [key]:
          caught instanceof Error && caught.message.trim()
            ? caught.message
            : t('library.search.downloadFailed', { defaultValue: 'Download failed' }),
      }));
    }
  }

  /** Polls the grabbed entity's merged pipeline history until a terminal
   *  outcome shows up or the modal closes — surfaces a quarantine/
   *  failure right in this modal instead of leaving a stale "Grabbed ✓" up
   *  when the file never actually made it into the library. */
  async function watchGrabOutcome(entity: Lib2EntityRef, sinceMs: number, key: string) {
    const fetchHistory = entity.trackId
      ? () => fetchLibraryV2TrackHistory(entity.trackId!)
      : entity.albumId
        ? () => fetchLibraryV2AlbumHistory(entity.albumId!)
        : null;
    if (!fetchHistory) return;
    while (!cancelledRef.current) {
      await new Promise((resolve) => setTimeout(resolve, GRAB_OUTCOME_POLL_INTERVAL_MS));
      if (cancelledRef.current) return;
      let history: LibraryV2HistoryEntry[] = [];
      try {
        const queueScope = entity.trackId
          ? { kind: 'tracks' as const, id: entity.trackId }
          : { kind: 'albums' as const, id: entity.albumId! };
        const [historyResult, queueResult] = await Promise.allSettled([
          fetchHistory(),
          fetchLibraryV2QueueStatus(queueScope.kind, queueScope.id),
        ]);
        if (historyResult.status === 'fulfilled') history = historyResult.value;
        if (queueResult.status === 'fulfilled') {
          const queueEntry = entity.trackId
            ? queueResult.value.tracks[entity.trackId]
            : firstQueueEntry(queueResult.value.tracks);
          setGrabbed((current) => ({
            ...current,
            [key]: queueEntry ? queueGrabStatus(queueEntry) : { state: 'verifying' },
          }));
        }
      } catch {
        continue; // transient — history is a best-effort signal, keep trying
      }
      if (cancelledRef.current) return;
      const outcome = classifyGrabOutcome(history, sinceMs);
      if (outcome.status === 'failed') {
        setGrabbed((g) => ({ ...g, [key]: { state: 'error' } }));
        setGrabErrors((errors) => ({ ...errors, [key]: outcome.message }));
        return;
      }
      if (outcome.status === 'imported') {
        setGrabbed((g) => ({ ...g, [key]: { state: 'done', progress: 100 } }));
        // Autolink has committed the new file before the imported history
        // event is written. Refresh active album/artist queries immediately;
        // otherwise the table can keep showing "Missing" until a manual
        // Refresh & Scan even though the DB row already exists (§35).
        void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
        return;
      }
    }
  }

  return (
    <DialogFrame
      open
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      className={`${styles.modal} ${styles.modalWide} ${styles.modalFramed}`}
    >
      <DialogHeader
        title={t('library.search.title', { defaultValue: 'Interactive Search' })}
        closeLabel={t('library.search.closeLabel', { defaultValue: 'Close interactive search' })}
        compact
        className={styles.dialogHead}
      >
        <span
          className={styles.searchHeaderMeta}
          title={searchedQueries.length > 1 ? searchedQueries.join('\n') : undefined}
        >
          {searchTarget
            ? t('library.search.headerTarget', {
                defaultValue: 'Searching for “{{title}}” by {{artists}}{{duration}}{{searches}}',
                title: searchTarget.title ?? searchTarget.album ?? '',
                artists: searchTarget.artists.join(', '),
                duration: searchTarget.duration_ms
                  ? t('library.search.headerDuration', {
                      defaultValue: ' · {{duration}} long',
                      duration: msClock(searchTarget.duration_ms),
                    })
                  : '',
                searches:
                  searchedQueries.length > 1
                    ? t('library.search.headerSearches', {
                        defaultValue: ' · {{count}} searches',
                        count: searchedQueries.length,
                      })
                    : '',
              })
            : searchedQueries.length > 0
              ? t('library.search.headerQueries', {
                  defaultValue: 'Searching for {{queries}}',
                  queries: searchedQueries
                    .map((q) => `“${q}”`)
                    .join(t('library.search.queryJoin', { defaultValue: ' and ' })),
                })
              : t('library.search.headerHint', {
                  defaultValue: 'Search sources and compare results before downloading.',
                })}
        </span>
      </DialogHeader>
      <div className={styles.searchModalBody}>
        {note ? (
          <div className={styles.searchNote} role="note">
            {note}
          </div>
        ) : null}
        {trackScoped ? (
          editing ? (
            <form
              className={styles.searchEdit}
              aria-label={t('library.search.editSearch', { defaultValue: 'Edit search' })}
              onSubmit={(e) => {
                e.preventDefault();
                const name = draftName.trim();
                if (!name || (!retypeOk && !isPastedLink(name))) return;
                const artist = draftArtist.trim();
                // nothing changed: search for the row as it is, send no retype
                const unchanged =
                  !isPastedLink(name) &&
                  editBase !== null &&
                  name === editBase.name &&
                  artist === editBase.artist;
                setTyped(unchanged ? null : { name, artist: retypeOk ? artist : '' });
                setEditing(false);
              }}
            >
              <input
                className={styles.searchInput}
                aria-label={
                  retypeOk
                    ? t('library.search.nameAriaRetype', {
                        defaultValue: 'Title, or a pasted link',
                      })
                    : t('library.search.nameAriaLink', { defaultValue: 'A pasted link' })
                }
                placeholder={
                  retypeOk
                    ? t('library.search.namePlaceholderRetype', {
                        defaultValue: 'Title, or paste a Tidal / Qobuz / Deezer / SoundCloud link',
                      })
                    : t('library.search.namePlaceholderLink', {
                        defaultValue:
                          'Paste a Tidal / Qobuz / Deezer / SoundCloud link to this song',
                      })
                }
                value={draftName}
                maxLength={300}
                onChange={(e) => setDraftName(e.target.value)}
              />
              {retypeOk ? (
                <input
                  className={styles.searchInput}
                  aria-label={t('library.search.artistAria', {
                    defaultValue: 'Artist to search for',
                  })}
                  placeholder={t('library.search.artistPlaceholder', {
                    defaultValue: 'Artist (blank searches the title alone)',
                  })}
                  value={draftArtist}
                  maxLength={300}
                  disabled={isPastedLink(draftName)}
                  onChange={(e) => setDraftArtist(e.target.value)}
                />
              ) : null}
              <button
                type="submit"
                className={styles.btnPrimary}
                disabled={!draftName.trim() || (!retypeOk && !isPastedLink(draftName))}
              >
                {t('common.action.search', { defaultValue: 'Search' })}
              </button>
              <button type="button" className={styles.btnGhost} onClick={() => setEditing(false)}>
                {t('common.action.cancel', { defaultValue: 'Cancel' })}
              </button>
            </form>
          ) : (
            <div className={styles.searchEdit}>
              <button
                type="button"
                className={styles.toolButton}
                title={
                  retypeOk
                    ? t('library.search.editSearchTitleRetype', {
                        defaultValue:
                          'Search under another title or artist, or paste a link to the song',
                      })
                    : t('library.search.editSearchTitleLink', {
                        defaultValue:
                          'Paste a link to this song on Tidal, Qobuz, Deezer or SoundCloud',
                      })
                }
                onClick={() => {
                  if (retypeOk) {
                    setDraftName(typed?.name ?? editBase?.name ?? searchTarget?.title ?? '');
                    setDraftArtist(
                      typed?.artist ?? editBase?.artist ?? searchTarget?.artists.join(', ') ?? '',
                    );
                  } else {
                    setDraftName(typed?.name ?? '');
                    setDraftArtist('');
                  }
                  setEditing(true);
                }}
              >
                {retypeOk
                  ? t('library.search.editSearch', { defaultValue: 'Edit search' })
                  : t('library.search.pasteLink', { defaultValue: 'Paste a link' })}
              </button>
              {typed ? (
                <button type="button" className={styles.toolButton} onClick={() => setTyped(null)}>
                  {t('library.search.searchOriginalAgain', {
                    defaultValue: 'Search for the original again',
                  })}
                </button>
              ) : null}
              {entity?.trackId && canWrite && mayUseFile() ? (
                <button
                  type="button"
                  className={styles.toolButton}
                  title={t('library.search.useFileTitle', {
                    defaultValue:
                      'Take this song from your library, your folders or this computer instead of downloading it',
                  })}
                  onClick={() => {
                    openUseFile({
                      trackId: entity.trackId!,
                      title: searchTarget?.title ?? initialQuery,
                      artistName: searchTarget?.artists.join(', ') ?? '',
                      albumTitle: searchTarget?.album ?? '',
                      eyebrow: t('library.search.useFileEyebrow', {
                        defaultValue: 'Instead of a download',
                      }),
                    });
                    onClose();
                  }}
                >
                  {t('library.search.useFile', { defaultValue: 'Use a file I have' })}
                </button>
              ) : null}
            </div>
          )
        ) : null}
        {allSources.length > 1 || extraSources.length > 0 ? (
          <div
            className={styles.sourceChips}
            role="group"
            aria-label={t('library.search.downloadSourcesLabel', {
              defaultValue: 'Download sources',
            })}
          >
            <button
              type="button"
              className={styles.sourceChip}
              aria-pressed={selectedSources.size === 0}
              disabled={searchSourcesQuery.isLoading}
              onClick={() => setSelectedSources(new Set())}
            >
              {t('library.search.allSources', { defaultValue: 'All sources' })}
            </button>
            {allSources.map((source) => (
              <button
                key={source.name}
                type="button"
                className={styles.sourceChip}
                aria-pressed={selectedSources.has(source.name)}
                disabled={searchSourcesQuery.isLoading}
                onClick={() => toggleSource(source.name)}
              >
                {source.display_name}
              </button>
            ))}
            {extraSources.length > 0 ? (
              <button
                type="button"
                className={styles.sourceChip}
                aria-pressed={includeExtra}
                title={t('library.search.sourcesExtraHint', {
                  defaultValue: 'Sources that work without being part of your download setup',
                })}
                onClick={() => setIncludeExtra((on) => !on)}
              >
                + {extraSources.map((source) => source.display_name).join(', ')}
              </button>
            ) : null}
          </div>
        ) : null}

        {progressItems.length > 0 ? (
          <div
            className={styles.sourceProgressGrid}
            aria-label={t('library.search.searchClientStatusLabel', {
              defaultValue: 'Search client status',
            })}
            aria-live="polite"
          >
            {progressItems.map(([name, item]) => (
              <div key={name} className={styles.sourceProgressItem} data-phase={item.phase}>
                <span className={styles.sourceProgressDot} aria-hidden="true" />
                <span className={styles.sourceProgressName}>{item.displayName}</span>
                <span className={styles.sourceProgressState}>
                  {item.phase === 'searching'
                    ? t('library.search.searching', { defaultValue: 'Searching…' })
                    : item.phase === 'error'
                      ? t('library.search.progressFailed', {
                          defaultValue: 'Failed · {{message}}',
                          message: item.message ?? '',
                        })
                      : t('library.search.progressFinished', {
                          count: item.resultCount,
                          defaultValue_one: 'Finished · {{count}} result · {{seconds}}s',
                          defaultValue_other: 'Finished · {{count}} results · {{seconds}}s',
                          seconds: ((item.elapsedMs ?? 0) / 1000).toFixed(1),
                        })}
                </span>
              </div>
            ))}
          </div>
        ) : null}

        <div className={styles.searchOptions}>
          <label className={styles.toggleOption}>
            <input
              type="checkbox"
              className={styles.toggleInput}
              checked={qualityCheck}
              onChange={(e) => setQualityCheck(e.target.checked)}
            />
            <span className={styles.toggleSwitch} aria-hidden="true" />
            {t('library.search.qualityCheck', { defaultValue: 'Quality check' })}
          </label>
          <label className={styles.toggleOption}>
            <input
              type="checkbox"
              className={styles.toggleInput}
              checked={acoustidCheck}
              onChange={(e) => setAcoustidCheck(e.target.checked)}
            />
            <span className={styles.toggleSwitch} aria-hidden="true" />
            {t('library.search.acoustidCheck', { defaultValue: 'AcoustID check' })}
          </label>
          <span className={styles.optionHint}>
            {pickSkipsAcoustid
              ? t('library.search.optionHintPick', {
                  defaultValue:
                    'applied to grabs from this window; a file you pick here skips AcoustID unless you turn it on',
                })
              : t('library.search.optionHint', {
                  defaultValue: 'applied to grabs from this window',
                })}
          </span>
          {canFilterByCutoff ? (
            <label className={styles.toggleOption}>
              <input
                type="checkbox"
                className={styles.toggleInput}
                checked={cutoffOnly}
                onChange={(e) => setCutoffOnly(e.target.checked)}
              />
              <span className={styles.toggleSwitch} aria-hidden="true" />
              {t('library.search.onlyMeetingCutoff', {
                defaultValue: 'Only show results meeting cutoff',
              })}
            </label>
          ) : null}
          {rejectionCounts.length > 0 ? (
            <div
              className={styles.filteredChips}
              role="group"
              aria-label={t('library.search.filteredResultsLabel', {
                defaultValue: 'Filtered results',
              })}
            >
              <button
                type="button"
                className={styles.sourceChip}
                aria-pressed={shownCodes.size === rejectionCounts.length}
                onClick={() => {
                  chipsTouchedRef.current = true;
                  setShownCodes(
                    shownCodes.size === rejectionCounts.length
                      ? new Set()
                      : new Set(rejectionCounts.map(([code]) => code)),
                  );
                }}
              >
                {t('library.search.allFiltered', {
                  defaultValue: 'All filtered · {{count}}',
                  count: rejected.length,
                })}
              </button>
              {rejectionCounts.map(([code, count]) => (
                <button
                  key={code}
                  type="button"
                  className={styles.sourceChip}
                  aria-pressed={shownCodes.has(code)}
                  onClick={() => {
                    chipsTouchedRef.current = true;
                    setShownCodes((current) => {
                      const next = new Set(current);
                      if (!next.delete(code)) next.add(code);
                      return next;
                    });
                  }}
                >
                  {decisionLabel(code)} · {count}
                </button>
              ))}
            </div>
          ) : null}
        </div>

        {error ? <div className={styles.searchError}>{error}</div> : null}
        {!error && sourceFailures.length > 0 ? (
          <div className={styles.searchWarning} role="status">
            {sourceFailures.length === 1
              ? t('library.search.sourceFailedOne', {
                  defaultValue:
                    '{{source}} could not be searched ({{message}}) — these results are from the other sources only.',
                  source: sourceFailures[0].displayName,
                  message: sourceFailures[0].message,
                })
              : t('library.search.sourceFailedMany', {
                  defaultValue:
                    '{{sources}} could not be searched — these results are from the other sources only.',
                  sources: sourceFailures.map((f) => `${f.displayName} (${f.message})`).join(', '),
                })}
          </div>
        ) : null}

        <div className={styles.searchResultsToolbar}>
          <span>
            {t('library.search.resultsCount', {
              count: results.length,
              defaultValue_one: '{{shown}} of {{total}} result',
              defaultValue_other: '{{shown}} of {{total}} results',
              shown: filtered.length,
              total: results.length,
            })}
            {shownRejected.length
              ? t('library.search.filteredShown', {
                  defaultValue: ' · {{count}} filtered shown',
                  count: shownRejected.length,
                })
              : ''}
          </span>
          <label className={styles.searchCompactSort}>
            {t('library.search.sort', { defaultValue: 'Sort' })}
            <select
              className={styles.select}
              aria-label={t('library.search.sortResultsLabel', {
                defaultValue: 'Sort search results',
              })}
              value={sort.key}
              onChange={(e) => setSort({ key: e.target.value as SortKey, dir: -1 })}
            >
              <option value="quality">
                {t('library.search.quality', { defaultValue: 'Quality' })}
              </option>
              <option value="title">
                {t('library.search.release', { defaultValue: 'Release' })}
              </option>
              <option value="source">
                {t('library.search.source', { defaultValue: 'Source' })}
              </option>
              <option value="size">{t('library.search.size', { defaultValue: 'Size' })}</option>
              <option value="length">
                {t('library.search.length', { defaultValue: 'Length' })}
              </option>
              <option value="age">{t('library.search.age', { defaultValue: 'Age' })}</option>
              <option value="availability">
                {t('library.search.peers', { defaultValue: 'Peers' })}
              </option>
              <option value="grabs">{t('library.search.grabs', { defaultValue: 'Grabs' })}</option>
            </select>
            <button
              type="button"
              className={styles.toolButton}
              aria-label={t('library.search.reverseSortLabel', {
                defaultValue: 'Reverse search sort',
              })}
              onClick={() => setSort((s) => ({ ...s, dir: s.dir === 1 ? -1 : 1 }))}
            >
              {sort.dir === 1 ? '↑' : '↓'}
            </button>
          </label>
          <details className={styles.columnPicker}>
            <summary>{t('library.search.columns', { defaultValue: 'Columns' })}</summary>
            <div className={styles.columnMenu}>
              {(
                [
                  ['artist', t('library.search.artist', { defaultValue: 'Artist' })],
                  ['size', t('library.search.size', { defaultValue: 'Size' })],
                  ['length', t('library.search.length', { defaultValue: 'Length' })],
                  ['age', t('library.search.age', { defaultValue: 'Age' })],
                  ['peers', t('library.search.peersSeeders', { defaultValue: 'Peers / seeders' })],
                  ['grabs', t('library.search.grabs', { defaultValue: 'Grabs' })],
                ] as const
              ).map(([key, label]) => (
                <label key={key}>
                  <input
                    type="checkbox"
                    checked={columns[key]}
                    onChange={(e) =>
                      setColumns((current) => ({ ...current, [key]: e.target.checked }))
                    }
                  />
                  {label}
                </label>
              ))}
            </div>
          </details>
        </div>

        <div className={styles.resultsWrap}>
          {loading && results.length === 0 && cachedOnly.length === 0 ? (
            <div className={styles.inlineLoading}>
              {activeSources.length === 1
                ? t('library.search.searchingSource', {
                    defaultValue: 'Searching {{source}}…',
                    source: activeSources[0].display_name,
                  })
                : activeSources.length > 1
                  ? t('library.search.searchingSources', {
                      defaultValue: 'Searching {{sources}}…',
                      sources: activeSources.map((s) => s.display_name).join(', '),
                    })
                  : t('library.search.searching', { defaultValue: 'Searching…' })}
            </div>
          ) : results.length === 0 && cachedOnly.length === 0 ? (
            <div className={styles.inlineLoading}>
              {error
                ? t('library.search.searchFailed', { defaultValue: 'Search failed.' })
                : t('library.search.noResults', {
                    defaultValue: 'No results from the searched sources.',
                  })}
            </div>
          ) : filtered.length === 0 && rejected.length === 0 && cachedOnly.length === 0 ? (
            <div className={styles.inlineLoading}>
              {effectiveProfile?.name
                ? t('library.search.noneMeetCutoffNamed', {
                    defaultValue:
                      'No results meet "{{name}}"s cutoff — turn off the filter to see them all.',
                    name: effectiveProfile.name,
                  })
                : t('library.search.noneMeetCutoffProfile', {
                    defaultValue:
                      "No results meet the profile's cutoff — turn off the filter to see them all.",
                  })}
            </div>
          ) : (
            <>
              {loading ? (
                <div className={styles.inlineLoading} role="status">
                  {t('library.search.showingAvailable', {
                    defaultValue:
                      'Showing available results while the remaining sources are still searching…',
                  })}
                </div>
              ) : null}
              <table className={`${styles.trackTable} ${styles.searchResultsTable}`}>
                <thead>
                  <tr>
                    <SortTh
                      label={t('library.search.source', { defaultValue: 'Source' })}
                      k="source"
                      className={styles.isSource}
                    />
                    <SortTh
                      label={t('library.search.release', { defaultValue: 'Release' })}
                      k="title"
                    />
                    {columns.artist ? (
                      <th className={styles.isArtist}>
                        {t('library.search.artist', { defaultValue: 'Artist' })}
                      </th>
                    ) : null}
                    <SortTh
                      label={t('library.search.quality', { defaultValue: 'Quality' })}
                      k="quality"
                      className={styles.isQuality}
                    />
                    {columns.size ? (
                      <SortTh
                        label={t('library.search.size', { defaultValue: 'Size' })}
                        k="size"
                        className={styles.colNum}
                      />
                    ) : null}
                    {columns.length ? (
                      <SortTh
                        label={t('library.search.length', { defaultValue: 'Length' })}
                        k="length"
                        className={styles.colNum}
                      />
                    ) : null}
                    {columns.age ? (
                      <SortTh
                        label={t('library.search.age', { defaultValue: 'Age' })}
                        k="age"
                        className={styles.colNum}
                      />
                    ) : null}
                    {showPeers ? (
                      <SortTh
                        label={t('library.search.peers', { defaultValue: 'Peers' })}
                        k="availability"
                        className={styles.isAvail}
                      />
                    ) : null}
                    {showGrabs ? (
                      <SortTh
                        label={t('library.search.grabs', { defaultValue: 'Grabs' })}
                        k="grabs"
                        className={styles.isGrabs}
                      />
                    ) : null}
                    <th className={styles.isGrab}>
                      {t('common.action.download', { defaultValue: 'Download' })}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.map((r, i) => renderRow(r, i))}
                  {filtered.length === 0 && shownRejected.length === 0 && results.length > 0 ? (
                    <tr>
                      <td colSpan={columnCount} className={styles.filteredEmpty}>
                        {t('library.search.nothingPassed', {
                          defaultValue:
                            'Nothing here passed the download checks — the filters on the right show why.',
                        })}
                      </td>
                    </tr>
                  ) : null}
                  {shownRejected.length ? (
                    <tr ref={filteredStartRef}>
                      <td colSpan={columnCount} className={styles.filteredDivider}>
                        {t('library.search.filteredShownAnyway', {
                          defaultValue: 'Filtered — shown anyway · {{count}}',
                          count: shownRejected.length,
                        })}
                      </td>
                    </tr>
                  ) : null}
                  {shownRejected.map((r, i) => renderRow(r, i))}
                  {cachedOnly.length ? (
                    <tr>
                      <td colSpan={columnCount} className={styles.filteredDivider}>
                        {t('library.search.foundByFailedSearch', {
                          defaultValue: 'Found by the automatic search that failed · {{count}}',
                          count: cachedOnly.length,
                        })}
                      </td>
                    </tr>
                  ) : null}
                  {cachedOnly.map((r, i) => renderRow(r, i))}
                </tbody>
              </table>
            </>
          )}
        </div>

        <div className={styles.modalFootNote}>
          {t('library.search.downloadsAppear', {
            defaultValue: 'Downloads appear in your library automatically after processing.',
          })}
          {scopes?.separated ? (
            <>
              {' '}
              {t('library.search.theyLandIn', { defaultValue: 'They land in' })}{' '}
              <strong>{scopes.targetName}</strong>.
            </>
          ) : null}
        </div>
      </div>
    </DialogFrame>
  );

  function renderRow(r: SourceSearchResult, i: number) {
    const key = resultKey(r);
    const live = grabbed[key];
    const isAlbum = r.result_type === 'album';
    const albumTracks = r.track_count ?? r.tracks?.length;
    const wrongScope = Boolean(trackScoped && isAlbum);
    const releaseLevelBlocked = Boolean(
      pinnedPick && RELEASE_LEVEL_SOURCES.has((r.source ?? r.username ?? '').toLowerCase()),
    );
    const blockedReason = r.decision?.accepted === false ? overrideBlockedReason(r) : null;
    const ungrabbable = wrongScope || releaseLevelBlocked || Boolean(blockedReason);
    const passedOver = r.decision?.accepted === false;
    const listen = listenRow(r);
    return (
      <tr key={`${key}-${i}`} className={passedOver ? styles.filteredRow : undefined}>
        <td>
          <span className={styles.sourceBadge} data-tone={sourceTone(r)}>
            {sourceLabel(r)}
          </span>
          {soulseekPeer(r) ? (
            <button
              type="button"
              className={`${styles.sourceDetail} ${styles.peerLink} chat-user-link`}
              data-chat-msg-user={soulseekPeer(r)}
              title={t('library.search.sharedByTitle', {
                defaultValue: 'Shared by {{peer}}. Message them on Soulseek',
                peer: soulseekPeer(r),
              })}
            >
              {soulseekPeer(r)}
            </button>
          ) : sourceDetail(r) ? (
            <span className={styles.sourceDetail}>{sourceDetail(r)}</span>
          ) : null}
        </td>
        <td title={resultTitle(r)}>
          {r.linked ? (
            <span
              className={styles.linkedBadge}
              title={t('library.search.linkedTrackTitle', {
                defaultValue: 'The exact track the pasted link names',
              })}
            >
              {t('library.search.linkedTrack', { defaultValue: 'Linked track' })}
            </span>
          ) : null}
          <span className={styles.isTitle}>{resultTitle(r)}</span>
          {r.matched_track_title || r.matched_album_title ? (
            <span className={styles.releaseMatch}>
              {t('library.search.matchedTo', {
                defaultValue: 'Matched to {{title}}',
                title: r.matched_track_title ?? r.matched_album_title ?? '',
              })}
            </span>
          ) : null}
          {r.decision?.score != null ? (
            <span
              className={styles.releaseMatch}
              title={t('library.search.matchTitle', {
                defaultValue: 'How closely it matches the song',
              })}
            >
              {t('library.search.matchPercent', {
                defaultValue: 'Match {{percent}}%',
                percent: Math.round(r.decision.score * 100),
              })}
            </span>
          ) : null}
          {isAlbum ? (
            <span className={styles.albumResultBadge}>
              {albumTracks === undefined
                ? t('library.search.albumTracksUnknown', { defaultValue: 'album · ? tracks' })
                : t('library.search.albumTracks', {
                    count: albumTracks,
                    defaultValue_one: 'album · {{count}} track',
                    defaultValue_other: 'album · {{count}} tracks',
                  })}
            </span>
          ) : null}
          {passedOver ? (
            <span className={styles.filteredReason} title={r.decision?.detail}>
              {filteredReason(r)}
            </span>
          ) : null}
        </td>
        {columns.artist ? (
          <td data-label={t('library.search.artist', { defaultValue: 'Artist' })}>
            {r.artist ?? '—'}
          </td>
        ) : null}
        <td
          data-label={t('library.search.quality', { defaultValue: 'Quality' })}
          className={styles.qualityText}
        >
          <span className={styles.qualityCellRow}>
            {resultQuality(r)}
            <ProfileBadge result={r} profile={effectiveProfile} />
          </span>
        </td>
        {columns.size ? (
          <td
            data-label={t('library.search.size', { defaultValue: 'Size' })}
            className={styles.colNum}
          >
            {fmtBytes(resultSize(r))}
          </td>
        ) : null}
        {columns.length ? (
          <td
            data-label={t('library.search.length', { defaultValue: 'Length' })}
            className={styles.colNum}
            title={
              searchTarget?.duration_ms
                ? t('library.search.wantedDuration', {
                    defaultValue: 'Wanted {{duration}}',
                    duration: msClock(searchTarget.duration_ms),
                  })
                : undefined
            }
          >
            {(!isAlbum && msClock(r.duration)) || '—'}
          </td>
        ) : null}
        {columns.age ? (
          <td
            data-label={t('library.search.age', { defaultValue: 'Age' })}
            className={styles.colNum}
            title={effMeta(r).publish_date ?? undefined}
          >
            {ageText(effMeta(r).publish_date)}
          </td>
        ) : null}
        {showPeers ? (
          <td
            data-label={t('library.search.peers', { defaultValue: 'Peers' })}
            className={styles.isAvailCell}
          >
            {peerCell(r)}
          </td>
        ) : null}
        {showGrabs ? (
          <td
            data-label={t('library.search.grabs', { defaultValue: 'Grabs' })}
            className={styles.isAvailCell}
          >
            {grabsCell(r)}
          </td>
        ) : null}
        <td>
          <span className={styles.grabAction}>
            {listen ? (
              <button
                type="button"
                className={styles.toolButton}
                title={t('library.search.listenHint', { defaultValue: 'Listen before you pick' })}
                aria-label={t('library.search.listenTo', {
                  defaultValue: 'Listen to {{title}}',
                  title: resultTitle(r),
                })}
                onClick={() => void listenToCandidate(listen, { album: r.album ?? undefined })}
              >
                ▶
              </button>
            ) : null}
            <button
              type="button"
              className={styles.toolButton}
              data-requires-write=""
              title={
                wrongScope
                  ? entity?.trackId
                    ? t('library.search.albumCannotAttachLibraryTrack', {
                        defaultValue: 'An album result cannot be attached to one library track',
                      })
                    : t('library.search.albumCannotAttachTrack', {
                        defaultValue: 'An album result cannot be attached to one track',
                      })
                  : releaseLevelBlocked
                    ? t('library.search.releaseCannotPick', {
                        defaultValue:
                          "A torrent or Usenet hit is a whole release, so it can't be picked for one track",
                      })
                    : (blockedReason ?? undefined)
              }
              disabled={!canWrite || ungrabbable || Boolean(live && live.state !== 'error')}
              onClick={() => void grab(r)}
            >
              {wrongScope
                ? t('library.search.albumResult', { defaultValue: 'Album result' })
                : releaseLevelBlocked
                  ? t('library.search.wholeRelease', { defaultValue: 'Whole release' })
                  : blockedReason
                    ? t('library.search.cantUse', { defaultValue: "Can't use" })
                    : grabLabel(live)}
            </button>
            {live?.state === 'downloading' ? (
              <span className={styles.grabProgress} aria-hidden="true">
                <span style={{ width: `${live.progress ?? 0}%` }} />
              </span>
            ) : null}
            {live?.state === 'error' ? (
              <span className={styles.grabError} role="alert">
                {grabErrors[key] ??
                  t('library.search.downloadFailed', { defaultValue: 'Download failed' })}
              </span>
            ) : null}
          </span>
        </td>
      </tr>
    );
  }
}
