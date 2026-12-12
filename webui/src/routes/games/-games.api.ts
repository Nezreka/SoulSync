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
  GamesEnrichOutcome,
  GamesImportReport,
  GamesLibraryItem,
  GamesLibraryPage,
  GamesSettingsBody,
  GamesSetup,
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
