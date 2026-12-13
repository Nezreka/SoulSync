/**
 * The games side's API: /api/games (the isolated games blueprint),
 * reached the way every other feature reaches its side — apiClient +
 * readJson, one typed function per endpoint, called directly from
 * the pages' useQuery queryFns (the podcasts pattern).
 */

import { apiClient, readJson } from '@/app/api-client';

import type {
  GamesDashboard,
  GamesDetail,
  GamesDownloadItem,
  GamesDownloadsResponse,
  GamesEnrichOutcome,
  GamesImportReport,
  GamesLibraryItem,
  GamesLibraryPage,
  GamesSettingsBody,
  GamesSetup,
  GamesWishlistItem,
  GamesWishlistResponse,
} from './-games.types';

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
): Promise<{ results: GamesLibraryItem[]; query: string }> {
  const search = new URLSearchParams({ q });
  if (system) search.set('system', system);
  return readJson(apiClient.get(`games/search?${search}`));
}

export function fetchGameDetail(gameId: number): Promise<GamesDetail> {
  return readJson<GamesDetail>(apiClient.get(`games/library/${gameId}`));
}

export async function importGamesFolder(
  folder: string,
  system?: string,
): Promise<GamesImportReport> {
  return readJson<GamesImportReport>(
    apiClient.post('games/import', { json: { folder, ...(system ? { system } : {}) } }),
  );
}

export async function enrichGame(gameId: number): Promise<GamesEnrichOutcome> {
  return readJson<GamesEnrichOutcome>(apiClient.post(`games/enrich/${gameId}`, { json: {} }));
}

export async function enrichGamesCatalog(system?: string): Promise<{
  attempted: number;
  enriched: number;
  no_match: number;
  failed: number;
}> {
  return readJson(apiClient.post('games/enrich', { json: system ? { system } : {} }));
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
  return readJson(apiClient.post(`games/wishlist/${wishlistId}/search`, { json: {} }));
}

export async function searchAllGamesWishlist(system?: string): Promise<{
  checked: number;
  grabbed: number;
  not_found: number;
  fulfilled: number;
  skipped: number;
}> {
  return readJson(apiClient.post('games/wishlist/search-all', { json: system ? { system } : {} }));
}

export function fetchGamesDownloads(
  params: {
    status?: string;
    system?: string;
    jobType?: string;
  } = {},
): Promise<GamesDownloadsResponse> {
  const search = new URLSearchParams();
  if (params.status) search.set('status', params.status);
  if (params.system) search.set('system', params.system);
  if (params.jobType) search.set('job_type', params.jobType);
  const qs = search.toString();
  return readJson<GamesDownloadsResponse>(
    apiClient.get(qs ? `games/downloads?${qs}` : 'games/downloads'),
  );
}

export async function retryGamesDownload(downloadId: number): Promise<{
  outcome: string;
  reason?: string;
  download: GamesDownloadItem | null;
}> {
  return readJson(apiClient.post(`games/downloads/${downloadId}/retry`, { json: {} }));
}

export async function cancelGamesDownload(
  downloadId: number,
): Promise<{ download: GamesDownloadItem }> {
  return readJson(apiClient.post(`games/downloads/${downloadId}/cancel`, { json: {} }));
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
  return readJson(apiClient.post('games/downloads/poll', { json: {} }));
}

export async function sweepGamesSeeding(): Promise<{
  checked: number;
  released: number;
  seeding: number;
}> {
  return readJson(apiClient.post('games/downloads/seeding/sweep', { json: {} }));
}
