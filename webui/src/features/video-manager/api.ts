/** the video library manager's server calls (api/video/manager.py, bulk.py). */

import type {
  BulkAction,
  BulkStatus,
  Facets,
  FileChange,
  FilesPage,
  Filters,
  SavedView,
  SeasonEpisodes,
  Side,
  Sort,
  TitleKind,
  TitlesPage,
} from './types';

export class ManagerError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

async function send<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: {
      Accept: 'application/json',
      ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
    },
  });
  let data: (T & { error?: string; success?: boolean; ok?: boolean }) | null = null;
  try {
    data = (await response.json()) as T & { error?: string; success?: boolean; ok?: boolean };
  } catch {
    data = null;
  }
  if (!response.ok || !data || data.error || data.success === false || data.ok === false) {
    throw new ManagerError(data?.error || `Request failed (${response.status})`, response.status);
  }
  return data;
}

/** the filters as query parameters; empty ones are left out */
export function filterParams(filters: Filters): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (key === 'needs') continue;
    if (value) params.set(key, String(value));
  }
  if (filters.needs.length) params.set('needs', filters.needs.join(','));
  return params;
}

function listParams(side: Side, filters: Filters, sort: Sort, page: number, limit: number) {
  const params = filterParams(filters);
  params.set('kind', side);
  params.set('sort', sort.by);
  params.set('dir', sort.dir);
  params.set('page', String(page));
  params.set('limit', String(limit));
  return params;
}

export function fetchTitles(
  side: Side,
  filters: Filters,
  sort: Sort,
  page: number,
  limit: number,
): Promise<TitlesPage> {
  return send<TitlesPage>(
    `/api/video/manager/titles?${listParams(side, filters, sort, page, limit)}`,
  );
}

export function fetchFiles(
  side: Side,
  filters: Filters,
  sort: Sort,
  page: number,
  limit: number,
  titleId?: number,
): Promise<FilesPage> {
  const params = listParams(side, filters, sort, page, limit);
  if (titleId) params.set('title_id', String(titleId));
  return send<FilesPage>(`/api/video/manager/files?${params}`);
}

export function fetchFacets(side: Side): Promise<Facets> {
  return send<Facets>(`/api/video/manager/facets?kind=${side}`);
}

export function fetchMatchingIds(
  side: Side,
  filters: Filters,
): Promise<{ ids: number[]; truncated: boolean }> {
  const params = filterParams(filters);
  params.set('kind', side);
  return send<{ ids: number[]; truncated: boolean }>(`/api/video/manager/ids?${params}`);
}

export interface RenameChange {
  file_id: number;
  current: string;
  expected: string;
  /** both under the library folder, and which part changes (#2658, #2660) */
  current_rel?: string;
  expected_rel?: string;
  change?: 'none' | 'folder' | 'name' | 'both' | 'case';
  /** another file already sits at the new path: it is skipped, never overwritten */
  collision?: boolean;
}

/** the one library a preview is scoped to, and the template its files get */
export interface RenameLibrary {
  id: number;
  name: string;
  /** no template of its own: the one in Settings > Naming */
  inherited: boolean;
  template: string;
}

export interface RenamePreview {
  files: number;
  to_rename: number;
  already_named: number;
  unreachable: number;
  changes: RenameChange[];
  more: number;
  library?: RenameLibrary | null;
  /** files of these titles in other libraries, left alone (#2660) */
  other_library?: number;
}

/** ``videoLibrary``: only the titles' files in that library (#2660) */
export function fetchRenamePreview(
  kind: TitleKind,
  ids: number[],
  videoLibrary = '',
): Promise<RenamePreview> {
  const lib = videoLibrary ? `&video_library=${encodeURIComponent(videoLibrary)}` : '';
  return send<RenamePreview>(
    `/api/video/manager/rename-preview?kind=${kind}&ids=${ids.join(',')}${lib}`,
  );
}

/** the files view's picked files, before anything moves */
export function fetchFilesRenamePreview(
  fileIds: number[],
  videoLibrary = '',
): Promise<RenamePreview> {
  const lib = videoLibrary ? `&video_library=${encodeURIComponent(videoLibrary)}` : '';
  return send<RenamePreview>(`/api/video/files/rename-preview?file_ids=${fileIds.join(',')}${lib}`);
}

export interface DeletePreview {
  titles: number;
  sample: string[];
  files: number;
  size_bytes: number;
  blocked: { title: string; reason: string }[];
}

export function fetchDeletePreview(kind: TitleKind, ids: number[]): Promise<DeletePreview> {
  return send<DeletePreview>(`/api/video/manager/delete-preview?kind=${kind}&ids=${ids.join(',')}`);
}

export function startBulk(
  kind: TitleKind,
  ids: number[],
  action: BulkAction,
  params: Record<string, unknown> = {},
): Promise<{ ok: boolean; total?: number; label?: string; added?: number; skipped?: number }> {
  return send('/api/video/bulk/start', {
    method: 'POST',
    body: JSON.stringify({ kind, ids, action, params }),
  });
}

export async function fetchBulkStatus(): Promise<BulkStatus> {
  const response = await fetch('/api/video/bulk/status', {
    headers: { Accept: 'application/json' },
  });
  return (await response.json()) as BulkStatus;
}

export interface CollectionRef {
  id: number;
  name: string;
  media_type: string;
}

export async function fetchCollections(kind: TitleKind): Promise<CollectionRef[]> {
  const response = await fetch('/api/video/collections', {
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) return [];
  const data = (await response.json()) as { collections?: CollectionRef[] };
  return (data.collections ?? []).filter((c) => (c.media_type || 'movie') === kind);
}

/** the legacy list, for a profile the manager is not for (posters only) */
export interface LegacyItem {
  id: number | string;
  title: string;
  display_title?: string | null;
  year?: number | null;
  has_poster?: boolean;
  resolution?: string | null;
  status?: string | null;
  episode_count?: number;
  episode_owned?: number;
  thumb_url?: string | null;
  video_count?: number;
}

export async function fetchLegacyLibrary(
  kind: Side | 'channels',
  search: string,
  sort: string,
  page: number,
  limit: number,
): Promise<{ items: LegacyItem[]; pagination: TitlesPage['pagination'] }> {
  const params = new URLSearchParams({ kind, sort, page: String(page), limit: String(limit) });
  if (search) params.set('search', search);
  return send(`/api/video/library?${params}`);
}

/** the library tabs this profile can use: movies and shows by its access,
 *  anime while an anime library is usable and anime is part of the profile,
 *  channels while a YouTube library folder is set and channels are part of
 *  it. null from a server that doesn't say (every tab is drawn, as before) */
export interface UsableSides {
  movies: boolean;
  shows: boolean;
  anime: boolean;
  channels: boolean;
}

/** what the library names any profile can read say about the tabs: whether
 *  there is an anime side, and which tabs this profile can use */
export async function fetchSides(): Promise<{ animeSide: boolean; sides: UsableSides | null }> {
  const data = await send<{ anime_side?: boolean; sides?: Partial<UsableSides> }>(
    '/api/video/library/video-libraries',
  );
  const sides = data.sides
    ? {
        movies: data.sides.movies === true,
        shows: data.sides.shows === true,
        anime: data.sides.anime === true,
        channels: data.sides.channels === true,
      }
    : null;
  return { animeSide: Boolean(data.anime_side), sides };
}

export interface TitleDetail {
  id: number;
  title: string;
  sort_title?: string | null;
  year: number | null;
  overview?: string | null;
  tagline?: string | null;
  content_rating?: string | null;
  genres?: string[];
  studio?: string | null;
  network?: string | null;
  locked_fields?: string[];
  tmdb_id?: number | null;
  quality_profile_id?: number | null;
  series_type?: string | null;
  /** the padlock */
  hands_off?: boolean;
}

/** an order TMDB keeps for a show besides its own (#2861) */
export interface EpisodeGroup {
  id: string;
  name: string;
  type_name: string;
  seasons: number;
  episodes: number;
  description: string;
}

export interface PackNumbering {
  current: { id: string; name: string } | null;
  groups: EpisodeGroup[];
  note?: string;
}

export function fetchPackNumbering(id: number): Promise<PackNumbering> {
  return send<PackNumbering>(`/api/video/detail/show/${id}/pack-numbering`);
}

/** null puts the show's packs back on the library's own numbering */
export function savePackNumbering(
  id: number,
  groupId: string | null,
): Promise<{ current: { id: string; name: string } | null; episodes?: number }> {
  return send(`/api/video/detail/show/${id}/pack-numbering`, {
    method: 'PUT',
    body: JSON.stringify({ group_id: groupId }),
  });
}

/* ── the order a show is kept in (#3224) ─────────────────────────────────── */

export interface SeasonOrderState {
  current: { id: string; name: string } | null;
  /** the order was changed at TMDB or TVDB after it was taken over */
  newer: boolean;
  running: boolean;
  phase: 'server' | 'files' | 'library' | 'done' | 'back' | null;
  done: number;
  total: number;
  failed: string | null;
  /** the media server hasn't found the renamed files yet */
  waiting: boolean;
  /** stopped in the middle, and the files can't be reached to put them back */
  cut_off: boolean;
  server: string | null;
}

export interface SeasonOrders extends SeasonOrderState {
  orders: (EpisodeGroup & { usable: boolean; why: string | null })[];
  note?: string;
}

export interface SeasonOrderPlan {
  can: boolean;
  problems: string[];
  blocked: { filename: string; from: string; to: string; why: string }[];
  episodes: number;
  files: number;
  moves: { filename: string; new_name: string; from: string; to: string; title: string }[];
  order?: { id: string | null; name: string } | null;
  seasons?: { season: number; name: string; episodes: number; owned: number }[];
  /** episodes you have that the order doesn't list */
  not_listed?: string[];
  server?: string | null;
  digest?: string;
}

const seasonOrderUrl = (showId: number) => `/api/video/manager/season-order/${showId}`;

export function fetchSeasonOrders(showId: number): Promise<SeasonOrders> {
  return send<SeasonOrders>(seasonOrderUrl(showId));
}

export function fetchSeasonOrderState(showId: number): Promise<SeasonOrderState> {
  return send<SeasonOrderState>(`${seasonOrderUrl(showId)}?state=1`);
}

/** null is the usual order. nothing changes yet */
export function planSeasonOrder(showId: number, orderId: string | null): Promise<SeasonOrderPlan> {
  return send<SeasonOrderPlan>(seasonOrderUrl(showId), {
    method: 'POST',
    body: JSON.stringify({ order_id: orderId }),
  });
}

/** make the change a plan showed, and only that one */
export function applySeasonOrder(
  showId: number,
  orderId: string | null,
  digest: string,
): Promise<{ files: number; episodes: number }> {
  return send(seasonOrderUrl(showId), {
    method: 'POST',
    body: JSON.stringify({ order_id: orderId, apply: true, digest }),
  });
}

export function fetchTitleDetail(kind: TitleKind, id: number): Promise<TitleDetail> {
  return send<TitleDetail>(`/api/video/detail/${kind}/${id}`);
}

export function saveTitleFields(
  kind: TitleKind,
  id: number,
  changes: Record<string, unknown>,
): Promise<{ ok: boolean; applied: string[]; locked: string[]; pushed: boolean }> {
  return send(`/api/video/detail/${kind}/${id}/metadata`, {
    method: 'PUT',
    body: JSON.stringify({ changes }),
  });
}

export function setFieldLock(
  kind: TitleKind,
  id: number,
  field: string,
  locked: boolean,
): Promise<{ ok: boolean }> {
  return send(`/api/video/detail/${kind}/${id}/lock`, {
    method: 'POST',
    body: JSON.stringify({ field, locked }),
  });
}

export interface HistoryRow {
  id: number;
  title?: string | null;
  release_title?: string | null;
  /** completed | import_failed | failed | cancelled */
  outcome?: string | null;
  quality_label?: string | null;
  resolution?: string | null;
  source?: string | null;
  size_bytes?: number | null;
  season_number?: number | null;
  episode_number?: number | null;
  episode_title?: string | null;
  error?: string | null;
  grabbed_at?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
}

export async function fetchTitleHistory(kind: TitleKind, id: number): Promise<HistoryRow[]> {
  const data = await send<{ history: HistoryRow[] }>(`/api/video/detail/${kind}/${id}/history`);
  return data.history ?? [];
}

/* ── move to another library ─────────────────────────────────────────────── */

/** one folder a library keeps its titles in: a library can sit on many drives */
export interface LibraryFolder {
  path: string;
  /** the folder new titles are filed into */
  primary: boolean;
  free_bytes: number | null;
}

export interface LibraryRef {
  id: number;
  name: string;
  path: string;
  is_default: boolean;
  /** every folder of the library, the primary one first */
  folders?: LibraryFolder[];
}

/** where a move goes: a library, and which of its folders */
export interface MoveTarget {
  libraryId: number;
  /** absent for the library's primary folder */
  folder?: string;
  /** only these files of the title: one copy, the others stay (#2656) */
  fileIds?: number[];
  /** the title takes the destination library's quality profile */
  adoptProfile?: boolean;
}

export async function fetchLibraries(kind: TitleKind): Promise<LibraryRef[]> {
  const data = await send<{ libraries: LibraryRef[] }>(`/api/video/manager/libraries?kind=${kind}`);
  return data.libraries ?? [];
}

export interface MovePreview {
  files: number;
  size_bytes: number;
  /** what crosses to another drive, so is copied and takes room */
  copy_bytes: number;
  skipped: number;
  /** the commonest reason a file is left where it is */
  skipped_why?: string | null;
  held: number;
  free_bytes: number | null;
  enough_room: boolean;
  moves: { from: string; to: string }[];
  /** hardlinked files (a torrent may still seed them) crossing to another
   *  drive: the copy there is not linked any more. a move on one drive keeps it */
  links_broken?: number;
  /** the destination library's own quality profile, when it has one */
  profile?: { id: number; name: string } | null;
}

export function fetchMovePreview(
  kind: TitleKind,
  ids: number[],
  target: MoveTarget,
  byHand = false,
): Promise<MovePreview> {
  const params = new URLSearchParams({
    kind,
    library_id: String(target.libraryId),
    ids: ids.join(','),
  });
  if (target.folder) params.set('folder', target.folder);
  if (target.fileIds?.length) params.set('file_ids', target.fileIds.join(','));
  if (byHand) params.set('by_hand', '1');
  return send<MovePreview>(`/api/video/manager/move-preview?${params}`);
}

/* ── history and undo ────────────────────────────────────────────────────── */

export function fetchChanges(
  title?: { kind: TitleKind; id: number },
  limit = 100,
): Promise<{ items: FileChange[]; total: number }> {
  const params = new URLSearchParams({ limit: String(limit) });
  if (title) {
    params.set('kind', title.kind);
    params.set('id', String(title.id));
  }
  return send(`/api/video/manager/history?${params}`);
}

export function undoChange(id: number): Promise<{ success: boolean; message?: string }> {
  return send(`/api/video/manager/history/${id}/undo`, { method: 'POST' });
}

export async function undoBatch(
  batch: string,
): Promise<{ undone: number; not_renamed: number; failed: { id: number; error: string }[] }> {
  const response = await fetch('/api/video/manager/history/undo-batch', {
    method: 'POST',
    headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
    body: JSON.stringify({ batch }),
  });
  const data = (await response.json()) as {
    undone?: number;
    not_renamed?: number;
    failed?: { id: number; error: string }[];
    error?: string;
  };
  if (!data.undone && !data.failed?.length)
    throw new ManagerError(data.error || 'Nothing could be put back', response.status);
  return {
    undone: data.undone ?? 0,
    not_renamed: data.not_renamed ?? 0,
    failed: data.failed ?? [],
  };
}

/* ── saved views ─────────────────────────────────────────────────────────── */

export async function fetchViews(): Promise<SavedView[]> {
  const data = await send<{ views: SavedView[] }>('/api/video/manager/views');
  return data.views ?? [];
}

export async function saveViews(views: SavedView[]): Promise<SavedView[]> {
  const data = await send<{ views: SavedView[] }>('/api/video/manager/views', {
    method: 'PUT',
    body: JSON.stringify({ views }),
  });
  return data.views ?? [];
}

/* ── episodes and renumbering ────────────────────────────────────────────── */

export async function fetchEpisodes(showId: number): Promise<SeasonEpisodes[]> {
  const data = await send<{ seasons: SeasonEpisodes[] }>(`/api/video/manager/episodes/${showId}`);
  return data.seasons ?? [];
}

export interface RenumberPlan {
  moves: { file_id: number; filename: string; from: string; to: string }[];
  files: number;
}

export function planRenumber(
  showId: number,
  fileIds: number[],
  season: number,
  startEpisode: number,
): Promise<RenumberPlan> {
  return send<RenumberPlan>(`/api/video/manager/renumber/${showId}`, {
    method: 'POST',
    body: JSON.stringify({ file_ids: fileIds, season, start_episode: startEpisode }),
  });
}

export function applyRenumber(
  showId: number,
  fileIds: number[],
  season: number,
  startEpisode: number,
): Promise<{ moved: number; not_renamed: number; batch: string | null }> {
  return send(`/api/video/manager/renumber/${showId}`, {
    method: 'POST',
    body: JSON.stringify({
      file_ids: fileIds,
      season,
      start_episode: startEpisode,
      apply: true,
    }),
  });
}

/** files that sit under their pack's own numbers, and where the order the
 * show's packs follow puts each (#3036) */
export interface OrderPlan {
  order: string;
  /** how many go when it is applied to the same ticks */
  files: number;
  moves: {
    file_id: number;
    filename: string;
    from: string;
    to: string;
    title: string;
    /** known to be the pack's number; the rest only the person can tell */
    sure: boolean;
  }[];
  blocked: { file_id: number; filename: string; from: string; to: string; why: string }[];
}

/** without ``fileIds``: every sure one */
export function planByOrder(showId: number, fileIds?: number[]): Promise<OrderPlan> {
  return send<OrderPlan>(`/api/video/manager/renumber/${showId}`, {
    method: 'POST',
    body: JSON.stringify({ by_order: true, ...(fileIds ? { file_ids: fileIds } : {}) }),
  });
}

export function applyByOrder(
  showId: number,
  fileIds: number[],
): Promise<{ moved: number; not_renamed: number; batch: string | null }> {
  return send(`/api/video/manager/renumber/${showId}`, {
    method: 'POST',
    body: JSON.stringify({ by_order: true, file_ids: fileIds, apply: true }),
  });
}

/* ── artwork ─────────────────────────────────────────────────────────────── */

export interface PosterOption {
  thumb: string;
  full: string;
  lang?: string | null;
}

export async function fetchPosterOptions(kind: TitleKind, tmdbId: number): Promise<PosterOption[]> {
  const response = await fetch(`/api/video/poster/options/${kind}/${tmdbId}`, {
    headers: { Accept: 'application/json' },
  });
  if (!response.ok) return [];
  const data = (await response.json()) as { posters?: PosterOption[] };
  return (data.posters ?? []).filter((p) => p && p.full);
}

export function setPoster(kind: TitleKind, id: number, posterUrl: string): Promise<unknown> {
  return send('/api/video/poster/set', {
    method: 'POST',
    body: JSON.stringify({ kind, id, poster_url: posterUrl }),
  });
}
