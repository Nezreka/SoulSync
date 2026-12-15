/**
 * Games metadata migration, source priority, field locks, RomM and media
 * used in place (#2776-#2781): the /api/games/metadata, /romm and /media
 * routes. Admin only, except the media files themselves.
 */

import { HTTPError } from 'ky';

import { apiClient, readJson } from '@/app/api-client';

export type MetaSource = 'gamelist' | 'romm';
export type MetaLayout = 'batocera' | 'esde';
export type MetaMode = 'fill_gaps' | 'import_only' | 'scrape' | 'defer';
export type MetaMediaMode = 'reference' | 'copy';
export type MetaPriorityGroup = 'gamelist' | 'romm' | 'online';

export type MetaRowStatus =
  | 'matched'
  | 'duplicate'
  | 'ambiguous'
  | 'not_in_library'
  | 'missing_path'
  | 'inaccessible'
  | 'unsupported_system'
  | 'folder_entry';

export type MetaFieldAction =
  | 'fill'
  | 'same'
  | 'replace'
  | 'keep_locked'
  | 'keep_curated'
  | 'keep_better';

export interface MetaRemap {
  from: string;
  to: string;
}

export interface MetaRommConfig {
  url: string;
  username: string;
  has_password: boolean;
  has_token: boolean;
  library_path: string;
  resources_path: string;
  platform_map: Record<string, string>;
}

export interface MetaMediaSummary {
  total: number;
  by_status: Record<string, number>;
  by_kind: Record<string, number>;
  /** reachable is null while a slow mount is still being checked */
  roots: Array<{ id: string; path: string; reachable: boolean | null }>;
}

export interface MetaGaps {
  owned: number;
  needs_online: number;
  complete: number;
}

export interface MetaJobBrief {
  job_id: string;
  kind: 'preview' | 'apply' | 'fill';
  source: string;
  /** lost: the server restarted and the job is gone */
  status: 'running' | 'done' | 'cancelled' | 'failed' | 'lost';
  phase: string;
  processed: number;
  total: number | null;
  elapsed_s: number;
  error: string | null;
}

export interface MetaPreviewSummary {
  source: MetaSource;
  entries: number;
  counts: Record<MetaRowStatus, number>;
  systems: Array<{
    folder: string;
    system: string | null;
    name?: string;
    state?: string;
    entries: number;
    error: string | null;
  }>;
  fields: Record<string, Partial<Record<MetaFieldAction, number>>>;
  media: Record<string, Record<string, number>>;
  media_status: Record<string, number>;
  unresolved_media: number;
  conflicts: number;
  needs_online: number;
  complete: number;
}

export interface MetaApplyResult {
  mode: MetaMode;
  deferred?: boolean;
  games?: number;
  fields_written?: number;
  media_added?: number;
  media_skipped?: number;
  overridden?: number;
  errors?: string[];
  online?: Record<string, number> | null;
}

export interface MetaJob extends MetaJobBrief {
  result: (MetaPreviewSummary & MetaApplyResult) | Record<string, number> | null;
}

export interface MetaOverview {
  deferred: { source: MetaSource; config: Record<string, unknown>; saved_at: string } | null;
  jobs: MetaJobBrief[];
  gaps: MetaGaps;
  priority: MetaPriorityGroup[];
  media: MetaMediaSummary;
  remaps: MetaRemap[];
  romm: MetaRommConfig;
}

export interface MetaFieldPlan {
  action: MetaFieldAction;
  incoming: unknown;
  current: unknown;
  current_source: string | null;
}

export interface MetaPreviewRow {
  key: string;
  folder: string;
  system: string | null;
  path: string;
  title: string | null;
  status: MetaRowStatus;
  how: string | null;
  game_id: number | null;
  game_name: string | null;
  duplicate_of: string | null;
  candidates: Array<{ game_id: number; name: string | null }>;
  fields: Record<string, MetaFieldPlan>;
  media: Record<string, { action?: string; status: string }>;
  needs_online: string[];
}

export interface MetaRowsPage {
  total: number;
  offset: number;
  limit: number;
  rows: MetaPreviewRow[];
}

export interface MetaDiscovered {
  systems: Array<{
    folder: string;
    system: string | null;
    options: string[];
    state: string;
    has_media_dir: boolean;
  }>;
}

export interface MetaPreviewBody {
  source: MetaSource;
  layout?: MetaLayout;
  root?: string;
  gamelist_root?: string;
  media_root?: string;
  media_roots?: string[];
  remaps?: MetaRemap[];
  platforms?: Array<{ id: number; system?: string | null }>;
}

export interface MetaApplyBody {
  mode: MetaMode;
  fields?: string[];
  media_kinds?: string[];
  media_mode?: MetaMediaMode;
  replace?: boolean;
  overrides?: string[];
}

export interface MetaRommPlatform {
  id: number;
  slug: string;
  name: string;
  rom_count: number;
  system: string | null;
  options: string[];
}

export interface MetaRommTest {
  ok: boolean;
  version?: string;
  platforms?: number;
  roms?: number;
  error?: string;
}

export interface MetaFieldState {
  field: string;
  kind: 'field' | 'art';
  value: unknown;
  source: string | null;
  locked: boolean;
  status?: string | null;
  in_place?: boolean;
}

export interface MetaGameFields {
  game_id: number;
  fields: MetaFieldState[];
}

export function fetchMetaOverview(): Promise<MetaOverview> {
  return readJson<MetaOverview>(apiClient.get('games/metadata/migration'));
}

export function discoverGamelists(body: MetaPreviewBody): Promise<MetaDiscovered> {
  return readJson<MetaDiscovered>(
    apiClient.post('games/metadata/migration/discover', { json: body }),
  );
}

export function startMetaPreview(body: MetaPreviewBody): Promise<MetaJob> {
  return readJson<MetaJob>(apiClient.post('games/metadata/migration/preview', { json: body }));
}

export async function fetchMetaJob(jobId: string): Promise<MetaJob> {
  try {
    return await readJson<MetaJob>(apiClient.get(`games/metadata/migration/jobs/${jobId}`));
  } catch (err) {
    // jobs live in the server's memory: after a restart the id is unknown
    if (err instanceof HTTPError && err.response.status === 404) {
      return {
        job_id: jobId,
        kind: 'preview',
        source: '',
        status: 'lost',
        phase: 'Lost',
        processed: 0,
        total: null,
        elapsed_s: 0,
        error: 'SoulSync restarted and this job is gone. Run it again.',
        result: null,
      };
    }
    throw err;
  }
}

export function fetchMetaRows(
  jobId: string,
  opts: { status?: string; conflicts?: boolean; offset?: number; limit?: number },
): Promise<MetaRowsPage> {
  const searchParams: Record<string, string> = {
    offset: String(opts.offset ?? 0),
    limit: String(opts.limit ?? 50),
  };
  if (opts.status) searchParams.status = opts.status;
  if (opts.conflicts) searchParams.conflicts = '1';
  return readJson<MetaRowsPage>(
    apiClient.get(`games/metadata/migration/jobs/${jobId}/rows`, { searchParams }),
  );
}

export function cancelMetaJob(jobId: string): Promise<MetaJob> {
  return readJson<MetaJob>(apiClient.post(`games/metadata/migration/jobs/${jobId}/cancel`));
}

export function applyMetaPreview(jobId: string, body: MetaApplyBody): Promise<MetaJob> {
  return readJson<MetaJob>(
    apiClient.post(`games/metadata/migration/jobs/${jobId}/apply`, { json: body }),
  );
}

export function startFillGaps(system?: string): Promise<MetaJob> {
  return readJson<MetaJob>(
    apiClient.post('games/metadata/fill-gaps', { json: system ? { system } : {} }),
  );
}

export function saveMetaPriority(
  order: MetaPriorityGroup[],
): Promise<{ order: MetaPriorityGroup[] }> {
  return readJson(apiClient.post('games/metadata/priority', { json: { order } }));
}

export function fetchGameFields(gameId: number): Promise<MetaGameFields> {
  return readJson<MetaGameFields>(apiClient.get(`games/metadata/${gameId}/fields`));
}

export function saveGameField(
  gameId: number,
  body: { field: string; value?: unknown; lock?: boolean },
): Promise<MetaGameFields> {
  return readJson<MetaGameFields>(
    apiClient.post(`games/metadata/${gameId}/fields`, { json: body }),
  );
}

export function lockGameFields(body: {
  game_ids?: number[];
  scope?: 'imported' | 'system';
  system?: string;
  fields: string[] | 'all';
  locked: boolean;
}): Promise<{ games: number; changed: number }> {
  return readJson(apiClient.post('games/metadata/locks', { json: body }));
}

export function saveRommConfig(
  body: Partial<MetaRommConfig> & {
    password?: string;
    api_token?: string;
    clear_credentials?: boolean;
  },
): Promise<MetaRommConfig> {
  return readJson<MetaRommConfig>(apiClient.post('games/romm', { json: body }));
}

export function testRomm(body: {
  url?: string;
  username?: string;
  password?: string;
  api_token?: string;
}): Promise<MetaRommTest> {
  return readJson<MetaRommTest>(apiClient.post('games/romm/test', { json: body }));
}

export function fetchRommPlatforms(): Promise<{ platforms: MetaRommPlatform[] }> {
  return readJson(apiClient.get('games/romm/platforms'));
}

export function verifyMedia(): Promise<{ counts: Record<string, number> }> {
  return readJson(apiClient.post('games/media/verify'));
}

export function saveMediaRemaps(remaps: MetaRemap[]): Promise<MetaMediaSummary> {
  return readJson<MetaMediaSummary>(apiClient.post('games/media/roots', { json: { remaps } }));
}

export const FIELD_LABELS: Record<string, string> = {
  name: 'Title',
  summary: 'Description',
  release_date: 'Release date',
  developer: 'Developer',
  publisher: 'Publisher',
  genres: 'Genre',
  max_players_offline: 'Players',
  rating: 'Rating',
  age_rating: 'Age rating',
  'art:boxart': 'Box art',
  'art:screenshot': 'Screenshot',
  'art:title_screen': 'Title screen',
  'art:marquee': 'Marquee',
  'art:fanart': 'Fan art',
  'art:backcover': 'Back cover',
  'art:video': 'Video',
  'art:manual': 'Manual',
};

export const SOURCE_LABELS: Record<string, string> = {
  user: 'Edited by hand',
  gamelist: 'Gamelist',
  romm: 'RomM',
  igdb: 'IGDB',
  screenscraper: 'ScreenScraper',
  libretro: 'libretro',
  online: 'Online',
};

export const IMPORT_FIELDS = [
  'name',
  'summary',
  'release_date',
  'developer',
  'publisher',
  'genres',
  'max_players_offline',
  'rating',
] as const;

export const MEDIA_KINDS = [
  'boxart',
  'screenshot',
  'title_screen',
  'marquee',
  'fanart',
  'backcover',
  'video',
  'manual',
] as const;

/** A preview field value as a short line of text. */
export function fieldText(value: unknown): string {
  if (value == null || value === '') return '';
  if (typeof value === 'string' && value.startsWith('[')) {
    try {
      const parsed: unknown = JSON.parse(value);
      if (Array.isArray(parsed)) return parsed.join(', ');
    } catch {
      return value;
    }
  }
  return String(value);
}
