/**
 * The games side's API: /api/games (the isolated games blueprint),
 * reached the way every other feature reaches its side — apiClient +
 * readJson, one typed function per endpoint, called directly from
 * the pages' useQuery queryFns (the podcasts pattern).
 */

import { HTTPError, isNetworkError } from 'ky';

import type { RemotePlaySession } from '@/features/settings/tabs/remote-bridge.api';

import { apiClient, readJson } from '@/app/api-client';

import type {
  CoreSettings,
  CoreVersions,
  GamesBlockedRelease,
  GamesBiosChecklist,
  GamesBiosUploadResult,
  GamesChatMessage,
  GamesChdmanStatus,
  GamesClientCapability,
  GamesCompanyDetail,
  GamesConsoleHub,
  GamesCoreItem,
  GamesDashboard,
  GamesDetail,
  GamesDownloadItem,
  GamesDownloadsResponse,
  GamesEnrichOutcome,
  GamesFileSearchResponse,
  GamesImportReport,
  GamesImportScanPreview,
  GamesLibraryPage,
  GamesLoopCleanupReport,
  GamesLrps2Spike,
  GamesSavesResponse,
  GamesSearchResponse,
  GamesSession,
  GamesSessionStartResponse,
  GamesSettingsBody,
  GamesSetup,
  GamesTitleDetail,
  GamesUnverifiedFileItem,
  GamesWatchGlobalConfig,
  GamesWatchItem,
  GamesWatchRuleConfig,
  GamesWishBlock,
  GamesWishlistItem,
  GamesWishlistResponse,
} from './-games.types';
import type { SurroundSound } from './-ui/stream-offer';

// what the server answers when it's done, not in the client's usual 10
// seconds: it said "failed" while the server carried on. a running game has 45
// seconds to save or load a state (core/games/emu_host.py)
const LONG = 180_000;

export function fetchGamesSetup(): Promise<GamesSetup> {
  return readJson<GamesSetup>(apiClient.get('games/setup'));
}

export async function saveGamesSettings(body: GamesSettingsBody): Promise<GamesSetup> {
  return readJson<GamesSetup>(apiClient.post('games/settings', { json: body }));
}

export function fetchGamesDashboard(): Promise<GamesDashboard> {
  return readJson<GamesDashboard>(apiClient.get('games/dashboard'));
}

export interface GamesLibraryParams {
  q?: string;
  system?: string;
  owned?: 'owned' | 'missing' | 'all';
  page?: number;
  perPage?: number;
}

export function fetchGamesLibrary(params: GamesLibraryParams): Promise<GamesLibraryPage> {
  const search = new URLSearchParams();
  if (params.q) search.set('q', params.q);
  if (params.system) search.set('system', params.system);
  if (params.owned && params.owned !== 'all') search.set('owned', params.owned);
  search.set('page', String(params.page ?? 1));
  search.set('per_page', String(params.perPage ?? 48));
  return readJson<GamesLibraryPage>(apiClient.get(`games/library?${search}`));
}

export function searchGamesCatalog(
  q: string,
  system?: string,
  options?: { includeIgdb?: boolean },
): Promise<GamesSearchResponse> {
  const search = new URLSearchParams({ q });
  if (system) search.set('system', system);
  if (options?.includeIgdb) search.set('include_igdb', '1');
  return readJson<GamesSearchResponse>(apiClient.get(`games/search?${search}`));
}

export function searchGamesFiles(body: {
  query: string;
  system: string;
  sources?: string[];
  /** a catalog game: the server searches that game's own system */
  game_id?: number | null;
}): Promise<GamesFileSearchResponse> {
  return readJson<GamesFileSearchResponse>(
    apiClient.post('games/search/files', { json: body, timeout: 60_000 }),
  );
}

export function browseGamesConsole(
  system: string,
  limit = 24,
): Promise<{
  system: string;
  system_label: string;
  results: import('./-games.types').GamesIgdbSearchHit[];
  configured: boolean;
  error: string | null;
}> {
  const qs = new URLSearchParams({ system, limit: String(limit) });
  return readJson(apiClient.get(`games/browse?${qs}`));
}

export function grabGameFile(body: {
  ref_key: string;
  system: string;
  title: string;
  game_id?: number | null;
  igdb_id?: number | null;
  cover_url?: string | null;
  release_year?: string | null;
  developer?: string | null;
  publisher?: string | null;
  summary?: string | null;
  rating?: number | null;
  genres?: string[] | null;
}): Promise<{
  outcome: string;
  reason: string;
  download: GamesDownloadItem | null;
  client_ref?: string;
}> {
  return readJson(apiClient.post('games/search/grab', { json: body, timeout: 30_000 }));
}

export function wishlistGameTitle(body: {
  name: string;
  system: string;
  igdb_id?: number | null;
  cover_url?: string | null;
  search_now?: boolean;
  region_preference?: string;
  upgrade_policy?: string;
  system_name?: string | null;
  year?: number | null;
}): Promise<{
  mode?: 'wishlist' | 'watchlist';
  item?: GamesWishlistItem;
  watch?: GamesWatchItem;
  search?: { outcome: string; reason?: string } | null;
  /** games.get on Require approval: it went to an admin as a request */
  requested?: boolean;
  already?: boolean;
}> {
  return readJson(
    apiClient.post('games/title/wishlist', {
      json: body,
      timeout: body.search_now ? 60_000 : 20_000,
    }),
  );
}

/** what a Get did, in words: wishlisted (and grabbed), watched, or asked
 *  for (games.get on Require approval) */
export function gameGetMessage(
  res: {
    mode?: 'wishlist' | 'watchlist';
    search?: { outcome: string } | null;
    requested?: boolean;
    already?: boolean;
  },
  name: string,
): { text: string; tone: 'success' | 'info' } {
  if (res.requested) {
    return res.already
      ? { text: `You've already asked for ${name}.`, tone: 'info' }
      : { text: `Asked for ${name}. You'll hear when it's approved.`, tone: 'success' };
  }
  if (res.mode === 'watchlist') {
    return {
      text: 'Added to Games Watchlist (will auto-wishlist once this system DAT matches).',
      tone: 'success',
    };
  }
  return {
    text:
      res.search?.outcome === 'grabbed'
        ? 'Added to Games Wishlist & started download.'
        : 'Added to Games Wishlist.',
    tone: 'success',
  };
}

/** admin: take an owned game out of the library; with deleteFiles its files
 *  (every disc, and a set's .m3u) are deleted too. saves are kept */
export function removeGameFromLibrary(
  gameId: number,
  deleteFiles: boolean,
): Promise<{ forgotten: number; deleted: number; failed: string[] }> {
  return readJson(
    apiClient.post(`games/library/${gameId}/remove`, {
      json: { delete_files: deleteFiles },
      timeout: LONG,
    }),
  );
}

/** admin: delete the game's files and get a fresh verified copy */
export function redownloadGame(
  gameId: number,
): Promise<{ deleted: number; search?: string; download?: unknown }> {
  return readJson(apiClient.post(`games/library/${gameId}/redownload`, { timeout: 60_000 }));
}

export function fetchGameDetail(gameId: number): Promise<GamesDetail> {
  return readJson<GamesDetail>(apiClient.get(`games/library/${gameId}`));
}

export function fetchGameTitleDetail(system: string, titleId: string): Promise<GamesTitleDetail> {
  return readJson<GamesTitleDetail>(
    apiClient.get(`games/title/${encodeURIComponent(system)}/${encodeURIComponent(titleId)}`),
  );
}

export function fetchGameConsoleHub(system: string, limit = 36): Promise<GamesConsoleHub> {
  const qs = new URLSearchParams({ limit: String(limit) });
  return readJson<GamesConsoleHub>(
    apiClient.get(`games/console/${encodeURIComponent(system)}?${qs}`),
  );
}

export function fetchGameCompanyDetail(
  companyRef: string,
  limit = 48,
): Promise<GamesCompanyDetail> {
  const qs = new URLSearchParams({ limit: String(limit) });
  return readJson<GamesCompanyDetail>(
    apiClient.get(`games/company/${encodeURIComponent(companyRef)}?${qs}`),
  );
}

export function importReviewedGame(
  folder: string,
  system: string,
  selection: { relative_path: string; sha1: string; game_id: number },
) {
  return readJson<{ name: string; moved: boolean; unchecked: boolean }>(
    apiClient.post('games/import', { json: { folder, system, selection }, timeout: 900_000 }),
  );
}

export async function importGamesFolder(
  folder: string,
  system?: string,
): Promise<GamesImportReport> {
  return readJson<GamesImportReport>(
    apiClient.post('games/import', {
      json: { folder, ...(system ? { system } : {}) },
      timeout: 900_000,
    }),
  );
}

/** a preview scan running on the server (#2736) */
export interface GamesScanJob {
  job_id: string;
  status: 'running' | 'done' | 'cancelled' | 'failed';
  phase: string;
  processed: number;
  total: number | null;
  elapsed_s: number;
  error?: string | null;
  preview?: GamesImportScanPreview;
}

/**
 * Preview a folder as a background job and follow it to the end. A big
 * collection can take many minutes; the page shows the job's progress and
 * can cancel it, and the same folder + system joins a scan already running.
 * `reuse` shows a scan that just finished again instead of redoing it.
 */
export async function scanGamesImportFolder(
  folder: string,
  system: string,
  opts: {
    reuse?: boolean;
    onProgress?: (job: GamesScanJob) => void;
    /** cancels the scan on the server */
    signal?: AbortSignal;
    /** only stops following it (leaving the page): the scan keeps going */
    stop?: AbortSignal;
  } = {},
): Promise<GamesImportScanPreview> {
  let job = await readJson<GamesScanJob>(
    apiClient.post('games/import/scan', {
      json: { folder, system, background: true, reuse: Boolean(opts.reuse) },
      timeout: 30_000,
    }),
  );
  for (;;) {
    opts.onProgress?.(job);
    if (job.status === 'done' && job.preview) return job.preview;
    if (job.status === 'cancelled') throw new Error('Scan cancelled.');
    if (job.status === 'failed') throw new Error(job.error || 'Folder scan failed.');
    if (opts.signal?.aborted) {
      await apiClient.post(`games/import/scan/${job.job_id}/cancel`).catch(() => undefined);
      throw new Error('Scan cancelled.');
    }
    if (opts.stop?.aborted) throw new DOMException('stopped following the scan', 'AbortError');
    await new Promise((r) => setTimeout(r, 1500));
    job = await readJson<GamesScanJob>(
      apiClient.get(`games/import/scan/${job.job_id}`, { timeout: 30_000 }),
    );
  }
}

export async function syncGamesDat(
  system?: string,
  force = false,
): Promise<{
  systems: Array<{ system: string; synced: boolean; games?: number; roms?: number }>;
  synced_count: number;
  errors?: Array<{ system: string; error: string }>;
}> {
  return readJson(
    apiClient.post('games/dats/sync', {
      json: { ...(system ? { system } : {}), force },
      timeout: 60_000,
    }),
  );
}

export function fetchGamesUnverifiedFiles(
  system?: string,
): Promise<{ items: GamesUnverifiedFileItem[]; count: number }> {
  const qs = system ? `?system=${encodeURIComponent(system)}` : '';
  return readJson(apiClient.get(`games/import/unverified${qs}`));
}

export function deleteGamesUnverifiedFile(id: number): Promise<{ deleted: boolean; id: number }> {
  return readJson(apiClient.delete(`games/import/unverified/${id}`));
}

export async function enrichGame(gameId: number): Promise<GamesEnrichOutcome> {
  return readJson<GamesEnrichOutcome>(
    apiClient.post(`games/enrich/${gameId}`, { json: {}, timeout: LONG }),
  );
}

export interface GamesWorkerState {
  service: 'igdb' | 'screenscraper';
  enabled: boolean;
  running: boolean;
  paused: boolean;
  idle: boolean;
  current_item: { type?: string; name?: string } | null;
  progress: { games?: { matched: number; total: number } };
  stats: { matched: number; not_found: number; errors: number };
}

export interface GamesWorkersPayload {
  services: {
    igdb: GamesWorkerState;
    screenscraper: GamesWorkerState;
  };
}

export async function fetchGamesWorkers(): Promise<GamesWorkersPayload> {
  return readJson<GamesWorkersPayload>(apiClient.get('games/enrichment/status-all'));
}

export async function runGamesWorkerAction(
  service: 'igdb' | 'screenscraper',
  action: 'pause' | 'resume' | 'run',
): Promise<GamesWorkersPayload> {
  return readJson<GamesWorkersPayload>(
    apiClient.post(`games/enrichment/${service}/${action}`, { json: {} }),
  );
}

export interface GamesWishlistParams {
  system?: string;
  status?: string;
  monitored?: boolean;
}

export function fetchGamesWishlist(
  params: GamesWishlistParams = {},
): Promise<GamesWishlistResponse> {
  const search = new URLSearchParams();
  if (params.system) search.set('system', params.system);
  if (params.status) search.set('status', params.status);
  if (typeof params.monitored === 'boolean') search.set('monitored', String(params.monitored));
  const qs = search.toString();
  return readJson<GamesWishlistResponse>(
    apiClient.get(qs ? `games/wishlist?${qs}` : 'games/wishlist'),
  );
}

export async function addGameToWishlist(body: {
  game_id: number;
  region_preference?: string;
  monitored?: boolean;
  upgrade_policy?: string;
  search_now?: boolean;
}): Promise<{ item: GamesWishlistItem; search?: { outcome: string; reason?: string } }> {
  return readJson(apiClient.post('games/wishlist', { json: body }));
}

export async function updateGamesWishlistItem(
  wishlistId: number,
  body: { monitored?: boolean; region_preference?: string; upgrade_policy?: string },
): Promise<{ item: GamesWishlistItem }> {
  return readJson(apiClient.patch(`games/wishlist/${wishlistId}`, { json: body }));
}

export async function removeGamesWishlistItem(
  wishlistId: number,
): Promise<{ removed: boolean; id: number }> {
  return readJson(apiClient.delete(`games/wishlist/${wishlistId}`));
}

export async function searchGamesWishlistItem(wishlistId: number): Promise<{
  outcome: string;
  reason?: string;
  download: GamesDownloadItem | null;
  item: GamesWishlistItem | null;
}> {
  return readJson(
    apiClient.post(`games/wishlist/${wishlistId}/search`, { json: {}, timeout: 60_000 }),
  );
}

/** Every monitored wish, one after the other. The server does it by itself. */
export async function searchAllGamesWishlist(
  system?: string,
): Promise<{ started: boolean; busy?: boolean; paused?: string | null }> {
  return readJson(
    apiClient.post('games/wishlist/search-all', {
      json: { background: true, ...(system ? { system } : {}) },
    }),
  );
}

export async function cleanupGamesWishlist(
  body: {
    system?: string;
    remove_not_found?: boolean;
    max_not_found_days?: number;
  } = {},
): Promise<{
  checked: number;
  removed_owned: number;
  removed_stale: number;
  remaining: number;
}> {
  return readJson(apiClient.post('games/wishlist/cleanup', { json: body }));
}

export async function clearGamesWishlist(system?: string): Promise<{ removed: number }> {
  const qs = system ? `?system=${encodeURIComponent(system)}` : '';
  return readJson(apiClient.delete(`games/wishlist/clear${qs}`));
}

export function fetchGamesDownloads(
  params: {
    /** a stored status, or a group: 'active', 'failed' (failed + cancelled) */
    status?: string;
    system?: string;
    jobType?: string;
    jobStatus?: string;
    limit?: number;
    offset?: number;
    jobLimit?: number;
    jobOffset?: number;
  } = {},
): Promise<GamesDownloadsResponse> {
  const search = new URLSearchParams();
  if (params.status) search.set('status', params.status);
  if (params.system) search.set('system', params.system);
  if (params.jobType) search.set('job_type', params.jobType);
  if (params.jobStatus) search.set('job_status', params.jobStatus);
  if (params.limit != null) search.set('limit', String(params.limit));
  if (params.offset) search.set('offset', String(params.offset));
  if (params.jobLimit != null) search.set('job_limit', String(params.jobLimit));
  if (params.jobOffset) search.set('job_offset', String(params.jobOffset));
  const qs = search.toString();
  return readJson<GamesDownloadsResponse>(
    apiClient.get(qs ? `games/downloads?${qs}` : 'games/downloads'),
  );
}

/** retry a failed download, or drop an active one's release and grab the
 * next (its data is kept unless deleteFiles) */
export async function retryGamesDownload(
  downloadId: number,
  opts: { deleteFiles?: boolean } = {},
): Promise<{
  outcome: string;
  reason?: string;
  download: GamesDownloadItem | null;
}> {
  return readJson(
    apiClient.post(`games/downloads/${downloadId}/retry`, {
      json: opts.deleteFiles ? { delete_files: true } : {},
      timeout: LONG,
    }),
  );
}

/** a release given up on as stalled may be grabbed again */
export async function allowGamesReleaseAgain(downloadId: number): Promise<{ allowed: boolean }> {
  return readJson(apiClient.post(`games/downloads/${downloadId}/allow-again`, { json: {} }));
}

/** releases blocklisted as stalled or skipped, still there after Clear failed */
export async function fetchGamesBlockedReleases(
  gameId?: number,
): Promise<{ releases: GamesBlockedRelease[] }> {
  const q = gameId ? `?game_id=${gameId}` : '';
  return readJson(apiClient.get(`games/downloads/blocklist${q}`));
}

/** every release of a game given up on as stalled may be grabbed again */
export async function clearGamesBlocklist(gameId: number): Promise<{ cleared: number }> {
  return readJson(apiClient.post('games/downloads/blocklist/clear', { json: { game_id: gameId } }));
}

/** resume games downloads after the breaker paused them */
export async function resumeGamesDownloads(): Promise<{ paused: boolean }> {
  return readJson(apiClient.post('games/downloads/resume', { json: {} }));
}

/** what failed for one wish: files, checksums and peers never tried for it again */
export async function fetchGamesWishBlocklist(
  wishlistId: number,
): Promise<{ entries: GamesWishBlock[] }> {
  return readJson(apiClient.get(`games/downloads/wishes/${wishlistId}/blocklist`));
}

/** a fresh attempt budget for a wish; clearBlocklist empties its blocklist too */
export async function resetGamesWish(
  wishlistId: number,
  opts: { clearBlocklist?: boolean } = {},
): Promise<{ wishlist_id: number; status: string; blocklist_cleared: boolean }> {
  return readJson(
    apiClient.post(`games/downloads/wishes/${wishlistId}/reset`, {
      json: opts.clearBlocklist ? { clear_blocklist: true } : {},
    }),
  );
}

/** stop a wish's queued and active downloads and report what a download loop
 * left behind (touches no file) */
export async function cleanupGamesWishLoop(wishlistId: number): Promise<GamesLoopCleanupReport> {
  return readJson(
    apiClient.post(`games/downloads/wishes/${wishlistId}/loop-cleanup`, {
      json: {},
      timeout: LONG,
    }),
  );
}

/** "Keep waiting": don't give up on this download as stalled for a while */
export async function keepWaitingGamesDownload(
  downloadId: number,
  hours?: number,
): Promise<{ download: GamesDownloadItem }> {
  return readJson(
    apiClient.post(`games/downloads/${downloadId}/keep-waiting`, {
      json: hours ? { hours } : {},
    }),
  );
}

export async function cancelGamesDownload(
  downloadId: number,
): Promise<{ download: GamesDownloadItem }> {
  return readJson(
    apiClient.post(`games/downloads/${downloadId}/cancel`, { json: {}, timeout: LONG }),
  );
}

export async function deleteGamesDownload(
  downloadId: number,
): Promise<{ removed: boolean; id: number }> {
  return readJson(apiClient.delete(`games/downloads/${downloadId}`));
}

export async function clearFailedGamesDownloads(): Promise<{ cleared: number }> {
  return readJson(apiClient.post('games/downloads/clear-failed', { json: {} }));
}

export async function pollGamesDownloads(): Promise<{
  polled: number;
  completed: number;
  failed: number;
  active: number;
}> {
  return readJson(apiClient.post('games/downloads/poll', { json: {}, timeout: LONG }));
}

export async function sweepGamesSeeding(): Promise<{
  checked: number;
  released: number;
  seeding: number;
}> {
  return readJson(apiClient.post('games/downloads/seeding/sweep', { json: {}, timeout: LONG }));
}

// ── Watchlist & Tools (§4) ────────────────────────────────────────────────

export function fetchGamesWatchlist(): Promise<{
  items: GamesWatchItem[];
  global_config?: GamesWatchGlobalConfig;
}> {
  return readJson(apiClient.get('games/watchlist'));
}

export async function addGamesWatch(body: {
  kind: string;
  target: string;
  system?: string;
  region_preference?: string;
  auto_wishlist?: boolean;
  config?: Partial<GamesWatchRuleConfig>;
}): Promise<{ item: GamesWatchItem }> {
  return readJson(apiClient.post('games/watchlist', { json: body }));
}

export async function updateGamesWatch(
  watchId: number,
  body: {
    auto_wishlist?: boolean;
    region_preference?: string;
    system_code?: string;
    use_global_defaults?: boolean;
    config?: Partial<GamesWatchRuleConfig> | null;
  },
): Promise<{ item: GamesWatchItem }> {
  return readJson(apiClient.patch(`games/watchlist/${watchId}`, { json: body }));
}

export async function removeGamesWatch(watchId: number): Promise<{ removed: boolean }> {
  return readJson(apiClient.delete(`games/watchlist/${watchId}`));
}

export async function scanGamesWatchlist(): Promise<{
  watches_checked: number;
  matches_found: number;
  wishlisted_new: number;
}> {
  return readJson(apiClient.post('games/watchlist/scan', { json: {}, timeout: LONG }));
}

export async function scanSingleGamesWatch(watchId: number): Promise<{
  watches_checked: number;
  matches_found: number;
  wishlisted_new: number;
}> {
  // it asks IGDB, page after page for a big studio
  return readJson(apiClient.post(`games/watchlist/${watchId}/scan`, { json: {}, timeout: 60_000 }));
}

export function fetchGamesWatchlistConfig(): Promise<GamesWatchGlobalConfig> {
  return readJson<GamesWatchGlobalConfig>(apiClient.get('games/watchlist/config'));
}

export async function saveGamesWatchlistConfig(
  body: Partial<GamesWatchGlobalConfig>,
): Promise<GamesWatchGlobalConfig> {
  return readJson<GamesWatchGlobalConfig>(apiClient.put('games/watchlist/config', { json: body }));
}

export async function resetGamesWatchlistDefaults(): Promise<{
  reset_count: number;
  global_config: GamesWatchGlobalConfig;
}> {
  return readJson(apiClient.post('games/watchlist/config/reset', { json: {} }));
}

export interface GamesFileProblem {
  game_id: number;
  game_name: string;
  system: string;
  rom_name: string;
}

export interface GamesFileCheck {
  status: 'idle' | 'running' | 'done' | 'stopped' | 'failed';
  done?: number;
  total?: number | null;
  error?: string | null;
  result?: {
    healthy: boolean;
    hash_drift: GamesFileProblem[];
    hash_drift_count: number;
    missing_on_disk: GamesFileProblem[];
    missing_on_disk_count: number;
    unreadable: GamesFileProblem[];
    unreadable_count: number;
  } | null;
}

/** Reading every file again: hours for a big library, so the server does it by itself. */
export function gamesFileCheck(method: 'get' | 'post' | 'delete'): Promise<GamesFileCheck> {
  return readJson(apiClient(`games/tools/file-check`, { method }));
}

export function fetchGamesAudit(): Promise<{
  systems: Array<{
    code: string;
    name: string;
    total_games: number;
    owned_games: number;
    partial_games: number;
    missing_games: number;
  }>;
}> {
  return readJson(apiClient.get('games/tools/audit', { timeout: 60_000 }));
}

export function fetchGames1G1R(system: string): Promise<{
  system: string;
  total_input: number;
  kept_count: number;
  collapsed_count: number;
  kept: Array<{ id: number; name: string; region: string | null; owned: boolean }>;
  collapsed: Array<{ id: number; name: string; superseded_by: string }>;
}> {
  return readJson(apiClient.get(`games/tools/1g1r?system=${encodeURIComponent(system)}`));
}

export function fetchGamesDuplicates(): Promise<{
  groups: Array<{
    system: string;
    recommended_keep: string;
    duplicates: Array<{ id: number; name: string }>;
  }>;
  duplicate_count: number;
}> {
  return readJson(apiClient.get('games/tools/duplicates'));
}

export async function migrateGamesFrontend(body: {
  xml_path: string;
  system: string;
  frontend: string;
}): Promise<{
  frontend: string;
  entries_parsed: number;
  folders_scanned: number;
  counts: { imported: number; already_present: number; skipped: number; failed: number };
}> {
  return readJson(apiClient.post('games/tools/migrate', { json: body, timeout: LONG }));
}

export function fetchGamesChdmanStatus(): Promise<GamesChdmanStatus> {
  return readJson<GamesChdmanStatus>(apiClient.get('games/tools/chdman'));
}

export async function installGamesChdman(): Promise<GamesChdmanStatus> {
  return readJson<GamesChdmanStatus>(
    apiClient.post('games/tools/chdman/install', { json: {}, timeout: 240_000 }),
  );
}

// ── Cores, BIOS, LRPS2 Spike, Saves & Clients (§7, §9, §10, §12) ──────────

export function fetchGamesCores(): Promise<{ cores: GamesCoreItem[] }> {
  return readJson(apiClient.get('games/cores'));
}

export async function installGamesCore(coreId: string): Promise<{ core: GamesCoreItem }> {
  return readJson(
    apiClient.post(`games/cores/${encodeURIComponent(coreId)}/install`, {
      json: {},
      timeout: LONG,
    }),
  );
}

/** the native game host (play runs on it): installed, built from this
 *  server's source, and whether this server can install it in one click */
export interface GameHostStatus {
  installed: boolean;
  path: string | null;
  fingerprint: string;
  installed_fingerprint: string | null;
  outdated: boolean;
  can_install: boolean;
  download_url: string;
  /** the host renders through Vulkan (PS3 / Xbox prefer it, Xbox 360 needs it) */
  vulkan?: boolean;
}

export function fetchGameHost(): Promise<GameHostStatus> {
  return readJson(apiClient.get('games/host'));
}

/** download this server's build (a Windows server), check it, put it in place */
export function installGameHost(): Promise<GameHostStatus> {
  return readJson(apiClient.post('games/host/install', { json: {}, timeout: 300_000 }));
}

export async function removeGamesCore(coreId: string): Promise<{ removed: boolean }> {
  return readJson(apiClient.delete(`games/cores/${encodeURIComponent(coreId)}`));
}

export function fetchGamesBios(): Promise<GamesBiosChecklist> {
  return readJson(apiClient.get('games/bios'));
}

export async function uploadGamesBiosFiles(files: File[]): Promise<GamesBiosUploadResult> {
  const form = new FormData();
  for (const file of files) {
    form.append('files', file);
  }
  return readJson(apiClient.post('games/bios/upload', { body: form, timeout: false }));
}

export async function organizeGamesBios(): Promise<{
  organized: Array<{ source: string; saved_as: string; system: string; md5: string }>;
  count: number;
  checklist: GamesBiosChecklist;
}> {
  return readJson(apiClient.post('games/bios/organize', { json: {}, timeout: LONG }));
}

export function fetchGamesLrps2Spike(): Promise<GamesLrps2Spike> {
  return readJson(apiClient.get('games/lrps2-spike'));
}

export function fetchGamesClients(): Promise<{ clients: GamesClientCapability[] }> {
  return readJson(apiClient.get('games/clients'));
}

export function fetchGameSaves(gameId: number): Promise<GamesSavesResponse> {
  return readJson(apiClient.get(`games/saves/${gameId}`));
}

export async function backupGameSave(gameId: number): Promise<{ backup: { id: number } }> {
  return readJson(apiClient.post(`games/saves/${gameId}/backup`, { json: {}, timeout: LONG }));
}

export async function restoreGameBackup(backupId: number): Promise<{ sram: { id: number } }> {
  return readJson(
    apiClient.post(`games/saves/backups/${backupId}/restore`, { json: {}, timeout: LONG }),
  );
}

export async function deleteGameSaveState(
  stateId: number,
): Promise<{ removed: boolean; id: number }> {
  return readJson(apiClient.delete(`games/saves/states/${stateId}`));
}

export async function saveGameOverride(
  gameId: number,
  body: {
    core_id?: string | null;
    run_ahead_frames?: number | null;
    crt_shader?: string;
    core_version_hash?: string | null;
    core_settings?: Record<string, string>;
  },
): Promise<{ override: Record<string, unknown> }> {
  return readJson(apiClient.post(`games/overrides/${gameId}`, { json: body }));
}

// ── versions of one core, and its own settings (admins) ──────────────────

const coreUrl = (coreId: string) => `games/cores/${encodeURIComponent(coreId)}`;

export function fetchCoreVersions(coreId: string): Promise<CoreVersions> {
  return readJson(apiClient.get(`${coreUrl(coreId)}/versions`));
}

export function fetchCoreReleases(coreId: string): Promise<{ releases: string[] }> {
  return readJson(apiClient.get(`${coreUrl(coreId)}/releases`));
}

export function addCoreRelease(coreId: string, release: string): Promise<unknown> {
  return readJson(apiClient.post(`${coreUrl(coreId)}/versions`, { json: { release } }));
}

export function uploadCoreVersion(coreId: string, file: File): Promise<CoreVersions> {
  const body = new FormData();
  body.append('file', file);
  return readJson(apiClient.post(`${coreUrl(coreId)}/versions/upload`, { body, timeout: false }));
}

export function setDefaultCoreVersion(coreId: string, hash: string): Promise<CoreVersions> {
  return readJson(apiClient.put(`${coreUrl(coreId)}/versions/${hash}/default`));
}

export function removeCoreVersion(coreId: string, hash: string): Promise<CoreVersions> {
  return readJson(apiClient.delete(`${coreUrl(coreId)}/versions/${hash}`));
}

export function fetchCoreSettings(coreId: string, version?: string | null): Promise<CoreSettings> {
  return readJson(
    apiClient.get(`${coreUrl(coreId)}/settings`, {
      searchParams: version ? { version } : {},
    }),
  );
}

export function saveCoreSettings(
  coreId: string,
  settings: Record<string, string>,
): Promise<{ saved: Record<string, string> }> {
  return readJson(apiClient.put(`${coreUrl(coreId)}/settings`, { json: { settings } }));
}

// ── Play Sessions, Handoff, Co-op & Spectating (§6, §8) ───────────────────

/** a session the cap counted: the page offers to park or end it right there */
export interface RunningGameSession {
  id: string;
  game_id: number;
  game_name: string | null;
  system_code: string | null;
  started_at: string | null;
  state: string;
  mine: boolean;
  can_control: boolean;
}

/** what a refused start says beyond its words: why (code), the core to
 *  install, or what's running when the cap is reached */
export interface GameStartError {
  message: string;
  code?: string;
  coreId?: string;
  sessions?: RunningGameSession[];
  /** nobody was there to refuse it */
  away?: boolean;
}

class ServerAwayError extends Error {}

export function gameStartError(
  err: unknown,
  fallback = 'Could not launch game session.',
): GameStartError {
  const message = err instanceof Error && err.message ? err.message : fallback;
  if (err instanceof ServerAwayError) return { message, away: true };
  if (!(err instanceof HTTPError) || !err.data || typeof err.data !== 'object') return { message };
  const data = err.data as { code?: unknown; core_id?: unknown; sessions?: unknown };
  return {
    message,
    code: typeof data.code === 'string' ? data.code : undefined,
    coreId: typeof data.core_id === 'string' ? data.core_id : undefined,
    sessions: Array.isArray(data.sessions) ? (data.sessions as RunningGameSession[]) : undefined,
  };
}

/** nobody there: no connection, a proxy that says so, or a server that's still
 *  starting. what SoulSync itself says about a game has a code */
function serverIsAway(err: unknown): boolean {
  if (err instanceof HTTPError) return err.response.status >= 502 && !gameStartError(err).code;
  return isNetworkError(err);
}

/** nginx and Cloudflare, when the server takes longer than they wait */
function cutShort(err: unknown): boolean {
  return err instanceof HTTPError && [504, 524].includes(err.response.status);
}

/** the browser and a proxy say it for developers. a server that's still starting
 *  says so itself */
function inPlainWords(err: unknown): unknown {
  const itsOwn = err instanceof HTTPError && !!err.data && typeof err.data === 'object';
  if (itsOwn || !serverIsAway(err)) return err;
  if (cutShort(err)) return new Error('The game takes too long to start.');
  return new ServerAwayError(UNREACHABLE);
}

/** asked on its own: a start takes minutes when all is well, and one to a
 *  computer that's off just as long */
async function serverState(): Promise<'up' | 'starting' | 'gone'> {
  try {
    const answer = await apiClient.get('startup-status', {
      timeout: 5_000,
      throwHttpErrors: false,
    });
    if (answer.status >= 500) return 'gone';
    // one that has nothing to say about it answers too, so it's up
    const said = await answer.json<{ status?: string } | null>().catch(() => null);
    return said?.status === 'starting' ? 'starting' : 'up';
  } catch {
    return 'gone';
  }
}

const UNREACHABLE = "Can't reach SoulSync.";
/** a server that restarts is back sooner */
const SERVER_BACK_MS = 60_000;
/** as long as the apps wait for a start */
const START_MS = 10 * 60_000;
const ASK_EVERY_MS = 2_000;

/** `again`: the game stopped, maybe because the server did. it's back in a
 *  moment, so a press that comes too early counts too (`onAway`: it's waiting
 *  for that). and a proxy that lost patience isn't the end of a start: asking
 *  again joins it */
export async function startGameSession(
  body: { game_id: number; client_kind?: string; instant_resume?: boolean },
  { again = false, onAway }: { again?: boolean; onAway?: (away: boolean) => void } = {},
): Promise<GamesSessionStartResponse> {
  const pressed = Date.now();
  const within = (ms: number) => Date.now() - pressed < ms;
  const pause = () => new Promise((resolve) => window.setTimeout(resolve, ASK_EVERY_MS));
  for (let ask = again; ; ask = true) {
    while (ask) {
      const state = await serverState();
      if (state === 'up') break;
      if (!within(SERVER_BACK_MS)) {
        throw new ServerAwayError(
          state === 'starting' ? 'SoulSync is still starting.' : UNREACHABLE,
        );
      }
      onAway?.(true);
      await pause();
    }
    onAway?.(false);
    try {
      // a zipped disc is unpacked first, and a PS3 game gets three minutes
      return await readJson(apiClient.post('games/sessions/start', { json: body, timeout: false }));
    } catch (err) {
      const goesOn = cutShort(err)
        ? within(START_MS)
        : again && serverIsAway(err) && within(SERVER_BACK_MS);
      if (!goesOn) throw inPlainWords(err);
    }
    await pause();
  }
}

export function isRemoteGameSession(sessionId: string): boolean {
  return sessionId.startsWith('remote-');
}

type GameSessionAnswer = {
  current_profile_id?: number;
  session: GamesSession;
  quick_actions: Array<{ id: string; label: string }>;
};

/** a PC's or a PlayStation's stream, as the play and watch pages know a game */
function remoteAsGame(r: RemotePlaySession): GameSessionAnswer {
  return {
    session: {
      id: r.session_id,
      game_id: 0,
      game_name: r.app_title || r.host_name,
      system_code: r.kind === 'chiaki' ? 'ps5' : 'pc',
      core_id: r.kind,
      state: 'playing',
      handoff_state: 'host_driving',
      handoff_epoch: 1,
      host_profile_id: r.host_profile_id,
      driver_profile_id: r.host_profile_id,
      active_disc_index: 0,
      disc_count: 1,
      run_ahead_active: 0,
      slots: {},
      viewers: [],
      viewer_count: 0,
      max_players: 1,
      coop_available: false,
      telemetry: {},
      hls_url: '',
      insurance_checkpoints: [],
      // the console's own reason the stream ended (a PS5 asking for its
      // passcode, remote play in use), shown instead of "no video"
      remote_quit_reason: r.upstream_connected
        ? null
        : (r.quit_reason ?? r.unavailable_reason ?? null),
      remote_stream: r.stream
        ? {
            ...r.stream,
            width: r.width,
            height: r.height,
            hdr: r.hdr,
            channels: r.sound?.channels,
          }
        : null,
      remote_can_rest: Boolean(r.can_rest && r.native_bridge),
      remote_pad_kinds: Boolean(r.pad_kinds && r.native_bridge),
    } as unknown as GamesSession,
    quick_actions: [],
  };
}

export async function fetchGameSession(sessionId: string): Promise<GameSessionAnswer> {
  if (!isRemoteGameSession(sessionId))
    return readJson(apiClient.get(`games/sessions/${encodeURIComponent(sessionId)}`));
  const { session } = await readJson<{ session: RemotePlaySession }>(
    apiClient.get(`games/remote/sessions/${encodeURIComponent(sessionId)}`),
  );
  return remoteAsGame(session);
}

/** the session somebody watches. a PC's or a PlayStation's own page is for
 *  whoever plays it: a watcher asks the list, where what they may watch is */
export async function fetchWatchedSession(sessionId: string): Promise<GameSessionAnswer> {
  if (!isRemoteGameSession(sessionId)) return fetchGameSession(sessionId);
  const { sessions } = await readJson<{ sessions: RemotePlaySession[] }>(
    apiClient.get('games/remote/sessions'),
  );
  const session = sessions.find((s) => s.session_id === sessionId);
  if (!session) throw new Error('This stream has ended.');
  return remoteAsGame(session);
}

/** the profiles' names by id, for who's playing and who's chatting */
export async function fetchProfileNames(): Promise<Map<number, string>> {
  const { profiles } = await readJson<{ profiles?: Array<{ id: number; name: string }> }>(
    apiClient.get('profiles'),
  );
  return new Map((profiles ?? []).map((p) => [p.id, p.name]));
}

export async function pauseGameSession(sessionId: string): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/pause`, {
      json: {},
      timeout: LONG,
    }),
  );
}

/** a paused game plays on, from where it stood */
export async function resumeGameSession(sessionId: string): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/resume`, {
      json: {},
      timeout: LONG,
    }),
  );
}

/** `leftEarly`: its player was gone before it was up. the server keeps it for
 *  somebody who came to it meanwhile, or who pressed Play a second time */
export async function parkGameSession(
  sessionId: string,
  { leftEarly = false } = {},
): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/park`, {
      json: leftEarly ? { left_early: true } : {},
      timeout: LONG,
    }),
  );
}

/** [rest]: a PlayStation goes to rest mode with it */
export async function endGameSession(
  sessionId: string,
  rest = false,
): Promise<{ session: GamesSession }> {
  if (isRemoteGameSession(sessionId)) {
    return readJson(
      apiClient.post(`games/remote/sessions/${encodeURIComponent(sessionId)}/end`, {
        json: rest ? { rest: true } : {},
        timeout: LONG,
      }),
    );
  }
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/end`, {
      json: {},
      timeout: LONG,
    }),
  );
}

export async function swapGameDisc(
  sessionId: string,
  discIndex: number,
): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/disc`, {
      json: { disc_index: discIndex },
      timeout: LONG,
    }),
  );
}

export async function saveGameSessionState(
  sessionId: string,
  slot = 0,
): Promise<{ state: { id: number; slot: number } }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/save-state`, {
      json: { slot, label: `Slot ${slot}` },
      timeout: LONG,
    }),
  );
}

export async function loadGameSessionState(
  sessionId: string,
  stateId: number,
): Promise<{ loaded: boolean; toast?: string; error?: string }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/load-state`, {
      json: { state_id: stateId },
      timeout: LONG,
    }),
  );
}

export async function openGameHelp(sessionId: string): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/help`, { json: {} }),
  );
}

export async function beginGamePreflight(
  sessionId: string,
  clientKind = 'desktop',
): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/preflight/start`, {
      json: { client_kind: clientKind },
      timeout: LONG,
    }),
  );
}

export async function completeGamePreflight(
  sessionId: string,
  body: { controller_confirmed: boolean; rtt_ms?: number },
): Promise<{ accepted: boolean; reason?: string; session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/preflight/complete`, {
      json: body,
      timeout: LONG,
    }),
  );
}

export function pingGameSession(sessionId: string): Promise<{ ok: boolean }> {
  return readJson(apiClient.get(`games/sessions/${encodeURIComponent(sessionId)}/ping`));
}

/** Measure transport RTT via lightweight no-DB pings (median of 3 probes) so
 *  handoff preflight isn't skewed by a single DB-writing POST or cold TLS setup. */
export async function measureGameSessionRttMs(
  sessionId: string,
  probes = 3,
): Promise<number | null> {
  const samples: number[] = [];
  for (let i = 0; i < probes; i++) {
    const t0 = performance.now();
    try {
      await pingGameSession(sessionId);
      samples.push(Math.max(1, Math.round(performance.now() - t0)));
    } catch {
      return null;
    }
  }
  if (!samples.length) return null;
  samples.sort((a, b) => a - b);
  return samples[Math.floor(samples.length / 2)];
}

export async function takeGameControl(
  sessionId: string,
  controller: boolean,
  observedRttMs?: number,
) {
  if (!controller)
    throw new Error('Connect a controller and press a button before taking control.');
  const pingRtt =
    typeof observedRttMs === 'number' && Number.isFinite(observedRttMs) && observedRttMs > 0
      ? Math.round(observedRttMs)
      : await measureGameSessionRttMs(sessionId);
  const started = performance.now();
  await beginGamePreflight(sessionId, 'desktop');
  const rttMs = pingRtt ?? Math.round(performance.now() - started);
  const result = await completeGamePreflight(sessionId, {
    controller_confirmed: true,
    rtt_ms: rttMs,
  });
  if (!result.accepted) throw new Error(result.reason || 'Could not take control.');
  return result;
}

export function returnGameControl(sessionId: string): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/return-control`, {
      json: {},
      timeout: LONG,
    }),
  );
}

export async function restoreGameInsurance(
  sessionId: string,
  index = 0,
): Promise<{ loaded: boolean; toast?: string; error?: string }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/insurance/restore`, {
      json: { index },
      timeout: LONG,
    }),
  );
}

export async function joinGameWatch(
  sessionId: string,
  clientKind = 'desktop',
  preferRtc = false,
): Promise<{
  session: GamesSession;
  hls_url: string;
  watch_ice?: RTCIceServer[] | null;
  can_request_control: boolean;
  can_join_coop: boolean;
}> {
  if (isRemoteGameSession(sessionId)) {
    return readJson(
      apiClient.post(`games/remote/sessions/${encodeURIComponent(sessionId)}/watch/join`, {
        json: { client_kind: clientKind, prefer_rtc: preferRtc },
      }),
    );
  }
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/watch/join`, {
      json: { client_kind: clientKind, prefer_rtc: preferRtc },
    }),
  );
}

export function signalGameWatcher(
  sessionId: string,
  token: string,
  action: 'offer' | 'renew' | 'close' | 'ice',
  sdp?: string,
  ice?: { candidate: string; sdpMid?: string | null },
): Promise<GameWebRtcAnswer> {
  const base = isRemoteGameSession(sessionId) ? 'games/remote/sessions' : 'games/sessions';
  return readJson(
    apiClient.post(`${base}/${encodeURIComponent(sessionId)}/watch/rtc`, {
      json: {
        token,
        action,
        ...(sdp !== undefined ? { sdp } : {}),
        ...(ice ? { candidate: ice.candidate, sdpMid: ice.sdpMid ?? '' } : {}),
      },
    }),
  );
}

export async function joinGameCoop(
  sessionId: string,
  slot?: number,
  local = false,
): Promise<{ slot: number; session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/coop/join`, {
      json: { slot, local },
    }),
  );
}

export async function leaveGameCoop(
  sessionId: string,
  slot: number,
): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/coop/leave`, {
      json: { slot },
    }),
  );
}

export function fetchGameChat(sessionId: string): Promise<{
  messages: GamesChatMessage[];
  quick_actions: Array<{ id: string; label: string }>;
}> {
  // a remote play stream has no chat of its own
  if (isRemoteGameSession(sessionId)) return Promise.resolve({ messages: [], quick_actions: [] });
  return readJson(apiClient.get(`games/sessions/${encodeURIComponent(sessionId)}/chat`));
}

export async function postGameChat(
  sessionId: string,
  body: string,
  kind = 'message',
): Promise<{ message: GamesChatMessage }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/chat`, {
      json: { body, kind },
    }),
  );
}

export async function leaveGameWatch(sessionId: string): Promise<{ session: GamesSession }> {
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/watch/leave`, { json: {} }),
  );
}

export function fetchGameWebRtcConfig(sessionId: string): Promise<{
  session_id: string;
  native_host: boolean;
  /** why there's no native host for this session, when there isn't */
  unavailable_reason?: string;
  reason?: GameHostUnavailable;
  ice_servers: RTCIceServer[];
  encode: Record<string, unknown> | null;
  /** a PC's surround sound: the offer has to ask for it in these words */
  sound?: SurroundSound | null;
  webrtc: {
    signaling_mode: string;
    playout_delay_hint_s: number;
    data_channel: { label: string; ordered: boolean; maxRetransmits: number };
  };
}> {
  // an empty id would ask for games/sessions//webrtc/ice-config (#2852)
  if (!sessionId) return Promise.reject(new Error('No game session yet.'));
  const base = isRemoteGameSession(sessionId) ? 'games/remote/sessions' : 'games/sessions';
  return readJson(apiClient.get(`${base}/${encodeURIComponent(sessionId)}/webrtc/ice-config`));
}

/** why a session can't stream: no game host on this server, the system's
 *  core not downloaded, or the host failed to start (its own words in error) */
export type GameHostUnavailable = 'no_host' | 'no_core' | 'needs_3d' | 'host_failed';

export interface GameWebRtcAnswer {
  ok: boolean;
  sdp?: string;
  type?: RTCSdpType;
  simulated?: boolean;
  error?: string;
  reason?: GameHostUnavailable;
  /** the server saw only addresses this device can't reach (Docker's bridge network, #2852) */
  network_hint?: string;
  /** the newest input the host reads (2: how far a trigger is pulled, 3: numbered presses) */
  input_version?: number;
}

export async function sendGameWebRtcOffer(
  sessionId: string,
  sdp: string,
  type = 'offer',
  pixelScale = false,
): Promise<GameWebRtcAnswer> {
  const base = isRemoteGameSession(sessionId) ? 'games/remote/sessions' : 'games/sessions';
  try {
    return await readJson<GameWebRtcAnswer>(
      apiClient.post(`${base}/${encodeURIComponent(sessionId)}/webrtc/offer`, {
        json: { sdp, type, ...(pixelScale ? { pixel_scale: true } : {}) },
        timeout: 30_000, // the game host has 20 seconds for it
      }),
    );
  } catch (err) {
    // 503: the server answered, it just can't stream this session. its
    // answer says why, which the play page shows instead of a black screen
    if (
      err instanceof HTTPError &&
      err.response.status === 503 &&
      err.data &&
      typeof err.data === 'object'
    ) {
      return { ok: false, simulated: true, ...(err.data as Partial<GameWebRtcAnswer>) };
    }
    throw err;
  }
}

export async function sendGameWebRtcIce(
  sessionId: string,
  candidate: string,
  sdpMid: string,
): Promise<{ ok: boolean }> {
  const base = isRemoteGameSession(sessionId) ? 'games/remote/sessions' : 'games/sessions';
  return readJson(
    apiClient.post(`${base}/${encodeURIComponent(sessionId)}/webrtc/ice`, {
      json: { candidate, sdpMid },
    }),
  );
}

/** the game host's own numbers, live (the server asks the host each second) */
export interface GameHostStats {
  /** the game can be typed in (few consoles take a keyboard) */
  keyboard?: boolean;
  emu_fps: number | null;
  sent_fps: number | null;
  target_fps: number | null;
  audio_work_ms?: number | null;
  frame_ms: number | null;
  readback_ms: number | null;
  scale_ms?: number | null;
  encode_ms: number | null;
  emu_to_send_ms?: number | null;
  frame_budget_ms: number | null;
  frames_skipped: number | null;
  video_codec?: string | null;
  encoder: string | null;
  renderer: string | null;
  stream_width?: number | null;
  stream_height?: number | null;
  is_2d?: boolean | null;
  zero_copy_requested?: boolean | null;
  zero_copy_active?: boolean | null;
  zero_copy_frames?: number | null;
  paused?: boolean;
  waiting_for_viewer?: boolean;
  webrtc_connected?: boolean;
  /** the bitrate the host sends at now (it drops under loss), and its ceiling */
  bitrate_kbps?: number | null;
  bitrate_ceiling_kbps?: number | null;
  /** an encoder that can't change bitrate while open (AMF, QSV): it stays at the ceiling */
  bitrate_fixed?: boolean | null;
  /** keyframes sent (only when asked for, with intra refresh), and the last one's size */
  keyframes_sent?: number | null;
  keyframe_kb?: number | null;
  intra_refresh?: boolean | null;
  /** how far from its time a frame starts, and the worst of them lately */
  frame_late_ms?: number | null;
  frame_late_max_ms?: number | null;
  /** why the game's own save isn't on the server's disk (none when it is) */
  save_error?: string | null;
  /** gaps the host left in the sound so it never fell behind the picture */
  audio_gaps?: number | null;
}

export interface ControllerProfile {
  id?: number;
  profile_id?: number;
  name: string;
  system_code: string;
  mapping: {
    keys?: Record<string, number>;
    gamepad?: Record<string, number>;
  };
  rumble_enabled: boolean;
}

export function fetchControllerProfiles(): Promise<{ profiles: ControllerProfile[] }> {
  return readJson(apiClient.get('games/controllers'));
}

export function saveControllerProfile(body: {
  name: string;
  system_code?: string;
  mapping: { keys?: Record<string, number>; gamepad?: Record<string, number> };
  rumble_enabled?: boolean;
}): Promise<{ profile: ControllerProfile }> {
  return readJson(apiClient.post('games/controllers', { json: body }));
}

export async function postGameTelemetry(
  sessionId: string,
  telemetry: {
    rtt_ms?: number;
    decode_ms?: number;
    jitter_ms?: number;
    packet_loss_pct?: number;
    fps?: number;
    bitrate_kbps?: number;
    frames_dropped?: number;
    freeze_count?: number;
    input_latency_ms?: number;
    input_latency_p90_ms?: number;
    audio_buffer_ms?: number;
    video_buffer_ms?: number;
    audio_concealed_pct?: number;
  },
): Promise<{ telemetry: Record<string, unknown> & { host?: GameHostStats } }> {
  // a remote play stream has no game host of ours to report on
  if (isRemoteGameSession(sessionId)) return Promise.resolve({ telemetry: {} });
  return readJson(
    apiClient.post(`games/sessions/${encodeURIComponent(sessionId)}/telemetry`, {
      json: telemetry,
    }),
  );
}

// ── collections indexed in place, and their jobs (#2766-#2775) ──────────

/** a collection's platform folder: its console and what it holds (#2740 #2770 #2771) */
export interface GamesPlatformFolder {
  folder: string;
  path: string;
  system: string | null;
  options: string[];
  state: 'mapped' | 'ambiguous' | 'unsupported' | 'unknown' | 'skipped';
  chosen: boolean;
  /** game candidates (the files indexing reads), their size, and other files */
  files?: number;
  bytes?: number;
  meta_files?: number;
  content?: 'games' | 'metadata' | 'empty' | 'error' | 'missing';
  errors?: string[];
  /** since the last look: a folder that appeared or went away */
  change?: 'new' | 'missing' | null;
}

export type GamesJobState = 'running' | 'paused' | 'interrupted' | 'done' | 'cancelled' | 'failed';

export interface GamesIndexSystemRow {
  folder: string;
  system: string;
  state: 'waiting' | 'running' | 'done' | 'failed';
  error: string | null;
  files_total: number;
  files_done: number;
  bytes_total: number;
  bytes_done: number;
  verified: number;
  new: number;
  already: number;
  updated: number;
  unverified: number;
  failed: number;
  playlists: number;
  rechecked: number;
  games: number | null;
  disc_sets: number | null;
  reused: boolean;
  reasons?: Record<string, number>;
  samples?: { file: string; status: string; reason: string }[];
  /** sub-folders that couldn't be listed: partly indexed, nothing forgotten */
  partial?: boolean;
  walk_errors?: string[];
  /** indexed files that looked gone but were kept (a mount that's down?) */
  missing?: number;
  missing_note?: string | null;
}

export interface GamesIndexSummary {
  systems: number;
  systems_done: number;
  systems_failed: number;
  files: number;
  verified: number;
  new: number;
  already: number;
  updated: number;
  unverified: number;
  failed: number;
  playlists: number;
  games: number;
  disc_sets: number;
  skipped_folders: number;
  unsupported_folders: number;
  forgotten: number;
  missing?: number;
  systems_partial?: number;
}

export interface GamesDatSyncRow {
  system: string;
  status: 'waiting' | 'syncing' | 'done' | 'failed';
  games: number | null;
  /** the catalog's titles, counted the way the Import header counts them (#2767) */
  titles: number | null;
  error: string | null;
}

/** a durable job: indexing a collection, or syncing catalogs. the same
 *  shape for both, so any page (and an activity view) can list them */
export interface GamesJob {
  job_id: string;
  kind: 'index' | 'dat_sync';
  title: string;
  collection_id: number | null;
  state: GamesJobState;
  phase: string;
  started_at: number;
  finished_at: number | null;
  updated_at: number | null;
  elapsed_s: number;
  error: string | null;
  params: Record<string, unknown>;
  can_pause: boolean;
  can_resume: boolean;
  can_cancel: boolean;
  progress: {
    files_total?: number;
    files_done?: number;
    bytes_total?: number;
    bytes_done?: number;
    counted?: boolean;
    current?: { folder: string; system: string; file: string; index: number; of: number } | null;
    systems: GamesIndexSystemRow[] | GamesDatSyncRow[];
    eta_s?: number | null;
  };
  summary: Partial<GamesIndexSummary> & { done?: number };
  report?: {
    root: string | null;
    systems: GamesIndexSystemRow[];
    skipped_folders: { folder: string; reason: string }[];
    summary: GamesIndexSummary;
  };
  /** catalog sync rows (dat_sync jobs) */
  systems?: GamesDatSyncRow[];
}

export interface GamesCollection {
  id: number;
  root: string;
  name: string;
  folder_map: Record<string, string>;
  folders: GamesPlatformFolder[];
  systems: string[];
  detected_at: number | null;
  available: boolean;
  active_job: GamesJob | null;
  last_job: GamesJob | null;
}

export interface GamesCollectionDetect {
  collection: GamesCollection;
  available: boolean;
  access: { exists: boolean; readable: boolean; writable: boolean; read_only: boolean };
  error: string | null;
  folders: GamesPlatformFolder[];
}

export interface GamesCatalogReadiness {
  system: string;
  name: string;
  state: 'ready' | 'missing' | 'outdated' | 'unsupported';
  titles: number;
  synced_at: number | null;
}

export function fetchGamesJobs(
  params: {
    kind?: GamesJob['kind'];
    collection_id?: number;
    active?: boolean;
    limit?: number;
  } = {},
): Promise<{ jobs: GamesJob[] }> {
  const searchParams: Record<string, string> = {};
  if (params.kind) searchParams.kind = params.kind;
  if (params.collection_id != null) searchParams.collection_id = String(params.collection_id);
  if (params.active != null) searchParams.active = params.active ? '1' : '0';
  if (params.limit != null) searchParams.limit = String(params.limit);
  return readJson(apiClient.get('games/jobs', { searchParams }));
}

export function fetchGamesJob(jobId: string): Promise<GamesJob> {
  return readJson(apiClient.get(`games/jobs/${encodeURIComponent(jobId)}`));
}

export function gamesJobAction(
  jobId: string,
  action: 'pause' | 'resume' | 'cancel',
): Promise<GamesJob> {
  return readJson(apiClient.post(`games/jobs/${encodeURIComponent(jobId)}/${action}`));
}

export function fetchGamesCollections(): Promise<{ collections: GamesCollection[] }> {
  return readJson(apiClient.get('games/collections'));
}

export function createGamesCollection(root: string, name?: string): Promise<GamesCollection> {
  return readJson(
    apiClient.post('games/collections', { json: { root, ...(name ? { name } : {}) } }),
  );
}

export function updateGamesCollection(
  id: number,
  body: { name?: string; root?: string; folder_map?: Record<string, string | null> },
): Promise<GamesCollection> {
  return readJson(apiClient.patch(`games/collections/${id}`, { json: body }));
}

export function deleteGamesCollection(id: number): Promise<{ deleted: boolean }> {
  return readJson(apiClient.delete(`games/collections/${id}`));
}

/** look at a collection's folders again: no hashing, but a big share on a
 *  slow NAS still takes a while to list. the server looks in the background
 *  (one look per collection at a time) and this follows it to the end */
export async function detectGamesCollection(
  id: number,
  opts: { pollMs?: number } = {},
): Promise<GamesCollectionDetect> {
  type Looking = { looking: true };
  let res: GamesCollectionDetect | Looking;
  try {
    res = await readJson<GamesCollectionDetect | Looking>(
      apiClient.post(`games/collections/${id}/detect`, { timeout: 60_000 }),
    );
  } catch (err) {
    // a look already running (a reload, a second click): follow that one
    if (!(err instanceof HTTPError) || err.response.status !== 409) throw err;
    res = { looking: true };
  }
  while ('looking' in res) {
    await new Promise((r) => setTimeout(r, opts.pollMs ?? 2000));
    res = await readJson<GamesCollectionDetect | Looking>(
      apiClient.get(`games/collections/${id}/detect`, { timeout: 30_000 }),
    );
  }
  return res;
}

export function indexGamesCollection(id: number, folders?: string[]): Promise<GamesJob> {
  return readJson(
    apiClient.post(`games/collections/${id}/index`, { json: folders ? { folders } : {} }),
  );
}

export function fetchGamesCatalogReadiness(
  systems: string[],
): Promise<{ systems: GamesCatalogReadiness[] }> {
  return readJson(apiClient.post('games/dats/readiness', { json: { systems } }));
}

/** sync catalogs as a durable job (one at a time: a running one is returned) */
export function startGamesDatSync(systems: string[] | 'all', force = false): Promise<GamesJob> {
  return readJson(
    apiClient.post('games/dats/sync', {
      json: { systems, background: true, force },
      timeout: 30_000,
    }),
  );
}

/** live game sessions anyone may watch (Watching now), filtered by the
 *  profile's age rating on the server. needs no Games access */
export async function fetchLiveGameSessions(): Promise<GamesSession[]> {
  const res = await readJson<{ sessions: GamesSession[] }>(apiClient.get('games/sessions'));
  return res.sessions ?? [];
}
