/**
 * the video tools tab's endpoints. the maintenance hero goes through
 * -tools.api.ts (repairUrl picks the side); these are the cards that only the
 * video side has: library scan, server scan, backups, mass rename.
 *
 * raw fetch like the rest of the tools page. a status poll that fails leaves
 * the card as it was instead of throwing it into an error state.
 */

import { runBackup } from '@/app/backup-job';
import { dateLocale, t as i18nT } from '@/i18n';

const JSON_HEADERS = { 'Content-Type': 'application/json', Accept: 'application/json' } as const;

async function getJson<T>(url: string): Promise<T | null> {
  try {
    const response = await fetch(url, { headers: { Accept: 'application/json' } });
    if (!response.ok) return null;
    return (await response.json()) as T;
  } catch {
    return null;
  }
}

async function sendJson<T>(url: string, method: string, body?: unknown): Promise<T> {
  const response = await fetch(url, {
    method,
    headers: JSON_HEADERS,
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  let data: unknown = null;
  try {
    data = await response.json();
  } catch {
    data = { success: false, error: `HTTP ${response.status}` };
  }
  return data as T;
}

// ── library ──────────────────────────────────────────────────────────────────

export interface VideoLibraryStats {
  movies: number;
  shows: number;
  episodes: number;
  /** counted apart from shows while an anime library is usable, else null */
  anime: number | null;
  animeEpisodes: number | null;
  sizeBytes: number;
  /** 'plex' | 'jellyfin' | null. names the scan cards like music's. */
  server: string | null;
}

export async function fetchVideoLibraryStats(): Promise<VideoLibraryStats | null> {
  const data = await getJson<{
    library?: {
      movies?: number;
      shows?: number;
      episodes?: number;
      anime?: number;
      anime_episodes?: number;
      size_bytes?: number;
    };
    server?: string | null;
    error?: string;
  }>('/api/video/dashboard');
  if (!data || data.error) return null;
  const lib = data.library || {};
  return {
    movies: lib.movies || 0,
    shows: lib.shows || 0,
    episodes: lib.episodes || 0,
    anime: lib.anime ?? null,
    animeEpisodes: lib.anime_episodes ?? null,
    sizeBytes: lib.size_bytes || 0,
    server: data.server || null,
  };
}

// ── library scan (soulsync reads the server) ─────────────────────────────────

export type VideoScanMode = 'incremental' | 'full' | 'deep';
export type VideoMediaTarget = 'all' | 'movie' | 'show';

export interface VideoScanStatus {
  state: string;
  phase?: string | null;
  mode?: string | null;
  media_type?: string | null;
  movies?: number;
  shows?: number;
  episodes?: number;
  /** counted apart from shows while an anime library is usable */
  anime?: number;
  anime_episodes?: number;
  percent?: number | null;
  removed?: number;
  /** #2488: titles that look removed but were kept, waiting for an admin */
  kept?: number;
  error?: string | null;
  last_scan_at?: string | null;
  /** one server library scanned on its own (#2655) */
  library?: string | null;
}

/** a server library SoulSync reads, scannable on its own (#2655) */
export interface VideoScanLibrary {
  kind: 'movie' | 'show';
  title: string;
}

export async function fetchVideoScanLibraries(): Promise<VideoScanLibrary[]> {
  const got = await getJson<{ libraries?: VideoScanLibrary[] }>('/api/video/scan/libraries');
  return got?.libraries ?? [];
}

/** scan one server library: incremental, full or deep, kept inside it */
export function requestLibraryScan(
  library: VideoScanLibrary,
  mode: VideoScanMode,
): Promise<{ status?: string; error?: string }> {
  return sendJson('/api/video/scan/request', 'POST', {
    mode,
    media_type: library.kind,
    library: library.title,
  });
}

/** a removal a scan held back (#2488) */
export interface HeldRemoval {
  key: string;
  table: 'movies' | 'shows';
  server_source: string;
  count: number;
  existing: number | null;
  reason: string | null;
  at: string | null;
  titles: Array<{ title: string; year: number | null }>;
}

export async function fetchHeldRemovals(): Promise<HeldRemoval[]> {
  const got = await getJson<{ held?: HeldRemoval[] }>('/api/video/scan/held');
  return got?.held ?? [];
}

export function confirmHeldRemoval(
  hold: HeldRemoval,
): Promise<{ removed?: number; error?: string }> {
  return sendJson('/api/video/scan/held/confirm', 'POST', {
    table: hold.table,
    server_source: hold.server_source,
  });
}

export function keepHeldRemoval(hold: HeldRemoval): Promise<{ success?: boolean }> {
  return sendJson('/api/video/scan/held/dismiss', 'POST', {
    table: hold.table,
    server_source: hold.server_source,
  });
}

export function fetchVideoScanStatus(): Promise<VideoScanStatus | null> {
  return getJson<VideoScanStatus>('/api/video/scan/status');
}

export async function stopVideoScan(): Promise<void> {
  try {
    await fetch('/api/video/scan/stop', {
      method: 'POST',
      headers: { Accept: 'application/json' },
    });
  } catch {
    // the status poll reconciles
  }
}

// ── server scan (the server rescans its own folders) ─────────────────────────

export async function requestServerScan(
  mediaType: VideoMediaTarget,
): Promise<{ ok?: boolean; error?: string }> {
  try {
    return await sendJson('/api/video/scan/server', 'POST', { media_type: mediaType });
  } catch {
    return {
      ok: false,
      error: i18nT('tools.videoApi.serverUnreachable', { defaultValue: 'Could not reach server' }),
    };
  }
}

/** {scanning: true|false|null}. null = the server can't say. */
export async function fetchServerScanStatus(
  mediaType: VideoMediaTarget,
): Promise<{ scanning: boolean | null } | null> {
  return getJson(`/api/video/scan/server/status?media_type=${encodeURIComponent(mediaType)}`);
}

// ── backups ──────────────────────────────────────────────────────────────────

export interface VideoBackup {
  name: string;
  created_at?: string | null;
  size_bytes: number;
  /** kept for good: rotation never removes it (#2783, before Free up space) */
  pinned?: boolean;
  /** "before Free up space, Dec 15 2026" for a pinned one */
  label?: string;
}

export interface VideoBackupList {
  success: boolean;
  backups: VideoBackup[];
  pending_restore: boolean;
}

export async function fetchVideoBackups(): Promise<VideoBackupList | null> {
  const data = await getJson<VideoBackupList>('/api/video/backups');
  if (!data || !data.success) return null;
  return { success: true, backups: data.backups || [], pending_restore: !!data.pending_restore };
}

export function createVideoBackup(
  report?: (message: string) => void,
): Promise<{ success?: boolean; error?: string }> {
  return runBackup('/api/video/backups', report);
}

export function stageVideoRestore(name: string): Promise<{ success?: boolean; error?: string }> {
  return sendJson('/api/video/backups/restore', 'POST', { name });
}

export async function cancelVideoRestore(): Promise<void> {
  try {
    await fetch('/api/video/backups/restore', { method: 'DELETE' });
  } catch {
    // the list reload shows whatever is true
  }
}

export function videoBackupDownloadUrl(name: string): string {
  return `/api/video/backups/${encodeURIComponent(name)}/download`;
}

// ── mass rename ──────────────────────────────────────────────────────────────

export interface RenameEntry {
  title: string;
  current: string;
  proposed: string;
}

export interface RenamePreview {
  success: boolean;
  /** false while the server worker is still resolving paths. */
  ready?: boolean;
  done?: number;
  total?: number;
  entries?: RenameEntry[];
  unresolved?: number;
  /** files left alone because an id their name uses isn't stored. */
  held?: number;
  error?: string;
}

export async function startRenamePreview(): Promise<RenamePreview> {
  try {
    return await sendJson<RenamePreview>('/api/video/organization/rename/preview', 'GET');
  } catch {
    return {
      success: false,
      error: i18nT('tools.videoApi.serverUnreachableLower', {
        defaultValue: 'could not reach the server',
      }),
    };
  }
}

export async function fetchRenamePreviewStatus(): Promise<RenamePreview> {
  try {
    return await sendJson<RenamePreview>('/api/video/organization/rename/preview/status', 'GET');
  } catch {
    return {
      success: false,
      error: i18nT('tools.videoApi.serverUnreachableLower', {
        defaultValue: 'could not reach the server',
      }),
    };
  }
}

export function applyRenames(): Promise<{
  success?: boolean;
  renamed?: number;
  skipped?: number;
  error?: string;
}> {
  return sendJson('/api/video/organization/rename/apply', 'POST', {});
}

// ── Shelf Life cleanup ───────────────────────────────────────────────────────

export interface ShelfLifePlanItem {
  id: number;
  kind: 'movie' | 'show';
  item_id: number;
  title: string;
  year?: number | null;
  score: number | null;
  size_bytes: number;
}

export interface ShelfLifePlan {
  items: ShelfLifePlanItem[];
  total_bytes: number;
  target_bytes: number | null;
  short_bytes: number;
  candidates: number;
  recycling: boolean;
  keep_days: number;
  phrase: string;
  /** open findings left out because they no longer hold now, and why */
  skipped?: { id: number; title: string; year?: number | null; reason: string }[];
  /** the line titles are judged against now */
  threshold?: number;
  enabled?: boolean;
  error?: string;
}

/** the titles a cleanup would delete: lowest Shelf Life first up to
 *  ``targetGb``, or exactly ``ids``, or every open finding. */
export function fetchShelfLifePlan(options: {
  targetGb?: number | null;
  ids?: number[];
}): Promise<ShelfLifePlan> {
  const body: Record<string, unknown> = {};
  if (options.targetGb != null) body.target_gb = options.targetGb;
  if (options.ids) body.ids = options.ids;
  return sendJson('/api/video/repair/shelf-life/plan', 'POST', body);
}

/** mark a flagged title Keep: its finding leaves the open list and the job never
 * flags it while it is kept */
export function keepShelfLifeTitle(
  kind: string,
  itemId: number,
): Promise<{ success?: boolean; error?: string }> {
  return sendJson(
    `/api/video/repair/shelf-life/${encodeURIComponent(kind)}/${encodeURIComponent(String(itemId))}/keep`,
    'POST',
    { keep: true },
  );
}

/** what has to be typed to delete ``count`` titles at once (the server's
 *  batch_phrase; it checks it again — in English, so the phrase is not
 *  translated: a typed Russian phrase would be refused). */
export function shelfLifePhrase(count: number): string {
  return `delete ${count} title${count === 1 ? '' : 's'}`;
}

/** delete a batch in the background, each title through Delete Title.
 *  progress is the ordinary bulk-fix run. */
export function startShelfLifeDelete(
  ids: number[],
  phrase: string,
): Promise<{ started?: boolean; already_running?: boolean; total?: number; error?: string }> {
  return sendJson('/api/video/repair/shelf-life/delete', 'POST', { ids, phrase });
}

// ── formatting ───────────────────────────────────────────────────────────────

/** bytes -> "1.2 TB" / "340.0 GB" / "12.5 MB", the vanilla card's units. */
export function formatLibrarySize(bytes: number): string {
  const mb = (Number(bytes) || 0) / 1048576;
  if (mb >= 1048576) {
    return i18nT('tools.core.size.tb', {
      size: (mb / 1048576).toFixed(2),
      defaultValue: '{{size}} TB',
    });
  }
  if (mb >= 1024) {
    return i18nT('tools.core.size.gb', {
      size: (mb / 1024).toFixed(2),
      defaultValue: '{{size}} GB',
    });
  }
  return i18nT('tools.core.size.mb', { size: mb.toFixed(1), defaultValue: '{{size}} MB' });
}

/** what a library scan read, for the progress line. a movies-only scan
 *  doesn't print "0 shows". */
export function scanCountsLabel(status: VideoScanStatus): string {
  const target = status.media_type || 'all';
  if (target === 'movie') {
    const count = status.movies || 0;
    return i18nT('tools.videoApi.scanCounts.movies', {
      count,
      defaultValue: '{{count}} movies',
    });
  }
  if (target === 'show') {
    const shows = status.shows || 0;
    const episodes = status.episodes || 0;
    if (status.anime != null) {
      return i18nT('tools.videoApi.scanCounts.showsWithAnime', {
        count: shows,
        shows,
        episodes,
        anime: status.anime,
        animeEpisodes: status.anime_episodes || 0,
        defaultValue:
          '{{shows}} shows, {{episodes}} episodes, {{anime}} anime, {{animeEpisodes}} anime episodes',
      });
    }
    return i18nT('tools.videoApi.scanCounts.shows', {
      count: shows,
      shows,
      episodes,
      defaultValue: '{{shows}} shows, {{episodes}} episodes',
    });
  }
  const movies = status.movies || 0;
  const shows = status.shows || 0;
  if (status.anime != null) {
    return i18nT('tools.videoApi.scanCounts.allWithAnime', {
      count: movies,
      movies,
      shows,
      anime: status.anime,
      defaultValue: '{{movies}} movies, {{shows}} shows, {{anime}} anime',
    });
  }
  return i18nT('tools.videoApi.scanCounts.all', {
    count: movies,
    movies,
    shows,
    defaultValue: '{{movies}} movies, {{shows}} shows',
  });
}

export function serverLabel(server: string | null | undefined): string {
  if (!server) return '';
  return server.charAt(0).toUpperCase() + server.slice(1);
}

export function backupSizeLabel(bytes: number): string {
  return bytes >= 1e6
    ? i18nT('tools.core.size.mb', {
        size: String(Math.round(bytes / 1e5) / 10),
        defaultValue: '{{size}} MB',
      })
    : i18nT('tools.core.size.kb', {
        size: String(Math.round(bytes / 1e3)),
        defaultValue: '{{size}} KB',
      });
}

export function mediaTargetLabel(target: VideoMediaTarget): string {
  if (target === 'movie') {
    return i18nT('tools.videoApi.mediaTarget.movie', { defaultValue: 'Movies' });
  }
  if (target === 'show') {
    return i18nT('tools.videoApi.mediaTarget.show', { defaultValue: 'TV' });
  }
  return i18nT('tools.videoApi.mediaTarget.all', { defaultValue: 'Movies + TV' });
}

// ── Leaving Soon (#2503) ─────────────────────────────────────────────────────

export type LeavingKind = 'movie' | 'show';
export type LeavingAction = 'recycle' | 'unmonitor' | 'unwish';

export interface LeavingCondition {
  field: string;
  op: string;
  value?: unknown;
}

export interface LeavingRule {
  id?: number;
  name: string;
  kind: LeavingKind;
  definition: { match: 'all' | 'any'; rules: LeavingCondition[] };
  grace_days: number;
  action: LeavingAction;
  enabled: boolean;
}

export interface LeavingFieldOption {
  value: number;
  label: string;
}

export interface LeavingField {
  field: string;
  label: string;
  /** number | text | date | days | bool | multi | person | decade | franchise | library */
  type: string;
  ops: string[];
  options?: Array<string | number | LeavingFieldOption>;
}

export interface LeavingRow {
  id: number;
  rule_id: number | null;
  kind: LeavingKind;
  item_id: number;
  tmdb_id: number | null;
  title: string;
  year: number | null;
  scheduled_at: number;
  leaves_at: number;
  action: LeavingAction;
  status: 'pending' | 'rescued' | 'done' | 'failed' | 'undone';
  reason: string | null;
  done_at: number | null;
  /** what the action did: recycle bin entries, for undo */
  result?: { trash_entries?: string[] } | null;
}

export interface LeavingSoonState {
  enabled: boolean;
  rules: LeavingRule[];
  pending: LeavingRow[];
  history: LeavingRow[];
  fields: Record<LeavingKind, LeavingField[]>;
  error?: string;
}

export interface LeavingPreviewItem {
  rule: string;
  kind: LeavingKind;
  item_id: number;
  title: string;
  year: number | null;
  action: LeavingAction;
  leaves_at: number;
}

export interface LeavingPreview {
  new?: LeavingPreviewItem[];
  pending?: LeavingRow[];
  due?: LeavingRow[];
  error?: string;
}

const LEAVING = '/api/video/repair/leaving-soon';

export function fetchLeavingSoon(): Promise<LeavingSoonState | null> {
  return getJson<LeavingSoonState>(LEAVING);
}

export function setLeavingSoonEnabled(on: boolean): Promise<{ enabled?: boolean; error?: string }> {
  return sendJson(`${LEAVING}/enabled`, 'POST', { on });
}

export function saveLeavingRule(
  rule: LeavingRule,
): Promise<{ rule?: LeavingRule; error?: string }> {
  return rule.id
    ? sendJson(`${LEAVING}/rules/${rule.id}`, 'PUT', rule)
    : sendJson(`${LEAVING}/rules`, 'POST', rule);
}

export function deleteLeavingRule(id: number): Promise<{ success?: boolean; error?: string }> {
  return sendJson(`${LEAVING}/rules/${id}`, 'DELETE');
}

export function previewLeaving(rule?: LeavingRule): Promise<LeavingPreview> {
  return sendJson(`${LEAVING}/preview`, 'POST', rule ? { rule } : {});
}

export function runLeavingSoon(): Promise<{
  added?: number;
  rescued?: number;
  done?: number;
  failed?: number;
  error?: string;
}> {
  return sendJson(`${LEAVING}/run`, 'POST');
}

export function keepLeaving(id: number): Promise<{ success?: boolean; error?: string }> {
  return sendJson(`${LEAVING}/${id}/keep`, 'POST');
}

export function undoLeaving(
  id: number,
): Promise<{ success?: boolean; message?: string; error?: string }> {
  return sendJson(`${LEAVING}/${id}/undo`, 'POST');
}

/** "Jan 3", from epoch seconds */
export function leavingDate(epoch: number): string {
  return new Date(epoch * 1000).toLocaleDateString(dateLocale(), {
    month: 'short',
    day: 'numeric',
  });
}

export const LEAVING_ACTIONS: Record<LeavingAction, string> = {
  get recycle() {
    return i18nT('tools.videoApi.leaving.recycle', {
      defaultValue: 'Delete to the recycle bin',
    });
  },
  get unmonitor() {
    return i18nT('tools.videoApi.leaving.unmonitor', { defaultValue: 'Stop following it' });
  },
  get unwish() {
    return i18nT('tools.videoApi.leaving.unwish', { defaultValue: 'Take it off the wishlist' });
  },
};

// ── Download cleanup (#2502): the ignore list and orphaned downloads ─────────

export interface DownloadIgnore {
  names: string[];
  trackers: string[];
  categories: string[];
  hashes: string[];
}

export interface OrphanItem {
  path: string;
  name: string;
  folder: string;
  size_bytes: number;
  age_days: number;
}

export interface OrphanRecycled {
  trash_path: string;
  original: string;
  at: number;
  size_bytes: number;
}

const CLEANUP = '/api/video/repair/download-cleanup';

export function fetchDownloadCleanup(): Promise<{
  ignore?: DownloadIgnore;
  recycled?: OrphanRecycled[];
} | null> {
  return getJson(CLEANUP);
}

export function saveDownloadIgnore(
  ignore: DownloadIgnore,
): Promise<{ ignore?: DownloadIgnore; error?: string }> {
  return sendJson(`${CLEANUP}/ignore`, 'POST', ignore);
}

export function findOrphans(olderThanDays: number): Promise<{
  items?: OrphanItem[];
  folders?: string[];
  skipped?: string[];
  /** why nothing was judged: a client couldn't say what it has, or a torrent's folder can't be reached */
  blocked?: string | null;
  /** download folders shared with another app or a library: not looked in */
  shared?: string[];
  /** each shared folder: what it's shared with */
  shared_with?: Record<string, string>;
  /** finished torrents the client says are in error (a local error, not tracker trouble) */
  missing?: string[];
  error?: string;
}> {
  return sendJson(`${CLEANUP}/orphans`, 'POST', { older_than_days: olderThanDays });
}

export function recycleOrphans(
  paths: string[],
  olderThanDays: number,
): Promise<{
  moved?: number;
  size_bytes?: number;
  skipped?: string[];
  errors?: string[];
  error?: string;
}> {
  return sendJson(`${CLEANUP}/orphans/recycle`, 'POST', { paths, older_than_days: olderThanDays });
}

export function putBackOrphan(trashPath: string): Promise<{ success?: boolean; error?: string }> {
  return sendJson(`${CLEANUP}/orphans/put-back`, 'POST', { trash_path: trashPath });
}
