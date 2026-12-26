import type { ResponsePromise } from 'ky';

import { infiniteQueryOptions, queryOptions, type QueryClient } from '@tanstack/react-query';

import type { CandidateDecision } from '@/features/downloads/decisions';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type {
  LibraryV2AlbumDetail,
  LibraryV2ArtistPageHeader,
  LibraryV2ArtistAliasMember,
  LibraryV2ArtistDetail,
  LibraryV2ArtistSettings,
  LibraryV2AlbumListItem,
  LibraryV2ArtistSummary,
  LibraryV2EnhanceTrack,
  LibraryV2FileTags,
  LibraryV2ImportState,
  LibraryV2JobState,
  LibraryV2Pagination,
  LibraryV2ArtCandidate,
  LibraryV2ManualSkip,
  LibraryV2MatchService,
  LibraryV2QualityProfile,
  LibraryV2QueueStatusResponse,
  LibraryV2ReorganizePreview,
  LibraryV2ReorganizeQueueItem,
  LibraryV2ReorganizeQueueSnapshot,
  LibraryV2Search,
  LibraryV2Track,
  LibraryV2TrackDownload,
  LibraryV2ArtistTableColumns,
  LibraryV2TrackTableColumns,
  LibraryV2UiPreferences,
  LibraryV2WantedKind,
  LibraryV2WantedRow,
} from './-library-v2.types';

import { bitrateKbps } from './-bitrate';
import { recallPage, rememberPage } from './-library-v2.remembered';

export const LIBRARY_V2_QUERY_KEY = ['library-v2'] as const;

type Ok = { success: boolean; error?: string };

/** A Library v2 answer; `success: false` throws its error (or `fallback`). */
async function lib2Json<T extends Ok = Ok>(request: ResponsePromise, fallback: string): Promise<T> {
  const payload = await readJson<T>(request as ResponsePromise<T>);
  if (!payload.success) throw new Error(payload.error || fallback);
  return payload;
}

interface EnabledResponse extends Ok {
  enabled: boolean;
  /** iss29-C10: whether THIS profile may mutate the catalogue at all. */
  can_write?: boolean;
  /** E-13: whether it may monitor and search in the library it looks at. */
  can_wish?: boolean;
  /** a wish that downloads right away (Automatic Search, Enhance) is allowed */
  can_download?: boolean;
  /** an Interactive Search pick may name a library row */
  can_grab?: boolean;
  /** #2209: may it follow artists (the Watchlist part of its profile) */
  can_watch?: boolean;
  /** #2210: may it write tags / ReplayGain into files (its own library's) */
  can_tag?: boolean;
}

export interface LibraryV2Availability {
  enabled: boolean;
  /** False for a non-admin profile: every mutating endpoint answers 403. */
  canWrite: boolean;
  /** True for the admin, and for a profile in a library of its own (#1199). */
  canWish: boolean;
  /** #2173: Automatic Search, Enhance Quality and Upgrade start a download.
   *  false for a profile that asks first or can't get music. */
  canDownload: boolean;
  /** #2173: Interactive Search may grab into a library row. */
  canGrab: boolean;
  /** #2209: may follow artists on its own Watchlist. false for a member
   *  whose profile has no Watchlist. */
  canWatch: boolean;
  /** #2210: may write tags and ReplayGain into files: the admin, or a
   *  profile in a library of its own. never a shared-library member. */
  canTag: boolean;
}
interface ArtistsResponse extends Ok {
  artists: LibraryV2ArtistSummary[];
  pagination: LibraryV2Pagination;
}
interface ArtistResponse extends Ok {
  artist?: LibraryV2ArtistDetail;
}
interface AlbumResponse extends Ok {
  album?: LibraryV2AlbumDetail;
}
interface TrackResponse extends Ok {
  track?: LibraryV2Track;
}
interface QualityProfilesResponse extends Ok {
  profiles: LibraryV2QualityProfile[];
}

export async function fetchLibraryV2Enabled(): Promise<LibraryV2Availability> {
  const payload = await readJson<EnabledResponse>(apiClient.get('library/v2/enabled'));
  return {
    enabled: Boolean(payload.enabled),
    // Missing capability data is not permission to mutate.
    canWrite: payload.can_write === true,
    canWish: payload.can_wish === true || payload.can_write === true,
    // missing data is not permission to download either
    canDownload: payload.can_download === true || payload.can_write === true,
    canGrab: payload.can_grab === true || payload.can_write === true,
    canWatch: payload.can_watch === true || payload.can_write === true,
    canTag: payload.can_tag === true || payload.can_write === true,
  };
}

/** The old library page's filters, on the v2 lists: the alphabet bar, has or
 *  has no provider id ("!spotify"), and "could be better". All optional. */
export interface LibraryV2ListFilters {
  letter?: string;
  source?: string;
  quality?: string;
  /** #2046: 'reviewed' | 'unreviewed' (artists); #2223: locked or not (albums) */
  review?: string;
  /** #2332: albums only: 'only' holiday music, or 'hide' it */
  holiday?: string;
  /** ask for each artist card's "could be better" count */
  includeUpgradable?: boolean;
  /** #2107: sort direction, collection filters, featured-only artists */
  dir?: string;
  completion?: string;
  missingMin?: number;
  missingMax?: number;
  pctMin?: number;
  pctMax?: number;
  credit?: string;
}

function setListFilters(params: URLSearchParams, filters: LibraryV2ListFilters) {
  if (filters.letter && filters.letter !== 'all') params.set('letter', filters.letter);
  if (filters.source) params.set('source', filters.source);
  if (filters.quality === 'upgradable') params.set('quality', 'upgradable');
  if (filters.review === 'reviewed' || filters.review === 'unreviewed') {
    params.set('review', filters.review);
  }
  if (filters.holiday === 'only' || filters.holiday === 'hide') {
    params.set('holiday', filters.holiday);
  }
  if (filters.dir) params.set('dir', filters.dir);
  if (filters.completion) params.set('completion', filters.completion);
  if (filters.missingMin != null) params.set('missing_min', String(filters.missingMin));
  if (filters.missingMax != null) params.set('missing_max', String(filters.missingMax));
  if (filters.pctMin != null) params.set('pct_min', String(filters.pctMin));
  if (filters.pctMax != null) params.set('pct_max', String(filters.pctMax));
  if (filters.credit) params.set('credit', filters.credit);
}

export async function fetchLibraryV2Artists(
  search: Pick<LibraryV2Search, 'q' | 'sort' | 'page' | 'monitored'> & {
    includeSize?: boolean;
  } & LibraryV2ListFilters,
): Promise<ArtistsResponse> {
  const params = new URLSearchParams();
  if (search.q) params.set('search', search.q);
  params.set('sort', search.sort);
  params.set('monitored', search.monitored);
  params.set('page', String(search.page));
  // rev25-06/rev25-11: the disk-space roll-up is expensive, so it's opt-in —
  // but via a request parameter the caller sets, not a stored preference the
  // server used to derive it from. That silently zeroed the field for every
  // other consumer of this endpoint and didn't invalidate an already-fetched
  // list when the preference was toggled.
  const include = [search.includeSize ? 'size' : '', search.includeUpgradable ? 'upgradable' : '']
    .filter(Boolean)
    .join(',');
  if (include) params.set('include', include);
  setListFilters(params, search);
  return lib2Json<ArtistsResponse>(
    apiClient.get('library/v2/artists', { searchParams: params }),
    i18nT('library.api.loadLibraryFailed', { defaultValue: 'Failed to load library' }),
  );
}

/** #2109: every artist id the list's filters match, for "select all" */
export async function fetchLibraryV2ArtistIds(
  search: Pick<LibraryV2Search, 'q' | 'sort' | 'monitored'> & LibraryV2ListFilters,
): Promise<number[]> {
  const params = new URLSearchParams();
  if (search.q) params.set('search', search.q);
  params.set('sort', search.sort);
  params.set('monitored', search.monitored);
  setListFilters(params, search);
  const payload = await lib2Json<Ok & { ids: number[] }>(
    apiClient.get('library/v2/artists/ids', { searchParams: params }),
    i18nT('library.api.selectAllArtistsFailed', { defaultValue: 'Could not select every artist' }),
  );
  return payload.ids ?? [];
}

interface AlbumsResponse extends Ok {
  albums: LibraryV2AlbumListItem[];
  pagination: LibraryV2Pagination;
}

/** The library by release (A07). */
export async function fetchLibraryV2Albums(
  search: Pick<LibraryV2Search, 'q' | 'albumSort' | 'page' | 'monitored'> &
    Pick<LibraryV2ListFilters, 'letter' | 'source' | 'review' | 'holiday'>,
): Promise<AlbumsResponse> {
  const params = new URLSearchParams();
  if (search.q) params.set('search', search.q);
  params.set('sort', search.albumSort);
  params.set('monitored', search.monitored);
  params.set('page', String(search.page));
  setListFilters(params, {
    letter: search.letter,
    source: search.source,
    review: search.review,
    holiday: search.holiday,
  });
  return lib2Json<AlbumsResponse>(
    apiClient.get('library/v2/albums', { searchParams: params }),
    i18nT('library.api.loadAlbumsFailed', { defaultValue: 'Failed to load albums' }),
  );
}

interface WantedResponse extends Ok {
  kind: LibraryV2WantedKind;
  tracks: LibraryV2WantedRow[];
  pagination: LibraryV2Pagination;
}

/** §64 I2: library-wide Missing / Cutoff Unmet lists. */
export async function fetchLibraryV2Wanted(
  search: Pick<LibraryV2Search, 'q' | 'page' | 'wantedKind'> & { wantedArtist?: number },
): Promise<WantedResponse> {
  const params = new URLSearchParams();
  params.set('kind', search.wantedKind);
  if (search.q) params.set('search', search.q);
  if (search.wantedArtist) params.set('artist', String(search.wantedArtist));
  params.set('page', String(search.page));
  return lib2Json<WantedResponse>(
    apiClient.get('library/v2/wanted', { searchParams: params }),
    i18nT('library.api.loadWantedFailed', { defaultValue: 'Failed to load wanted tracks' }),
  );
}

export function libraryV2WantedQueryOptions(
  search: Pick<LibraryV2Search, 'q' | 'page' | 'wantedKind'> & { wantedArtist?: number },
) {
  return queryOptions({
    queryKey: [
      ...LIBRARY_V2_QUERY_KEY,
      'wanted',
      search.wantedKind,
      search.q,
      search.page,
      search.wantedArtist ?? 0,
    ],
    queryFn: () => fetchLibraryV2Wanted(search),
  });
}

export async function setLibraryV2Monitored(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
  monitored: boolean,
): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/${entity}/${id}/monitor`, { json: { monitored } }),
    i18nT('library.api.updateListFailed', { defaultValue: 'Could not update your list' }),
  );
}

/** Turn a missing album slot into a real track row (legacy "Add to Library"
 *  prerequisite). Returns the new/existing track id; monitoring is a separate
 *  setLibraryV2Monitored call so it runs through the proven wishlist mirror. */
export async function materializeLibraryV2MissingTrack(
  albumId: number,
  slot: { track_number: number; disc_number?: number; title?: string },
): Promise<{ track_id: number; created: boolean }> {
  const payload = await lib2Json<Ok & { track_id: number; created: boolean }>(
    apiClient.post(`library/v2/albums/${albumId}/missing-tracks/materialize`, { json: slot }),
    i18nT('library.api.addTrackToLibraryFailed', {
      defaultValue: 'Failed to add track to library',
    }),
  );
  return { track_id: payload.track_id, created: payload.created };
}

export async function fetchLibraryV2QualityProfiles(): Promise<LibraryV2QualityProfile[]> {
  const payload = await lib2Json<QualityProfilesResponse>(
    apiClient.get('library/v2/quality-profiles'),
    i18nT('library.api.loadQualityProfilesFailed', {
      defaultValue: 'Failed to load quality profiles',
    }),
  );
  return payload.profiles;
}

export async function setLibraryV2QualityProfile(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
  qualityProfileId: number | null,
  cascade = true,
  monitorExisting = false,
): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/${entity}/${id}/quality-profile`, {
      json: {
        ...(qualityProfileId === null
          ? { inherit: true }
          : { quality_profile_id: qualityProfileId, inherit: false }),
        cascade,
        // Assigning a profile is a quality decision; monitoring the entity's
        // tracks for upgrades (a wanted-action) is a separate, explicit
        // opt-in (audit P1-15).
        monitor_existing: monitorExisting,
      },
    }),
    i18nT('library.api.updateQualityProfileFailed', {
      defaultValue: 'Failed to update quality profile',
    }),
  );
}

export async function refreshLibraryV2(entity: 'artists' | 'albums', id: number): Promise<string> {
  /**
   * iss29-C02: a 409 means "this scan is ALREADY running", and the server
   * returns the running job's id in the body so the client can attach to it.
   * Without `throwHttpErrors: false`, ky (created with `retry: 0`) threw before
   * the body was ever read, so a second tab, a remount, or the album page's
   * separate banner instance turned a perfectly healthy job into a red error.
   * Same shape as `startLibraryV2DiscographyRefresh`.
   */
  const payload = await readJson<{ success: boolean; job_id?: string; error?: string }>(
    apiClient.post(`library/v2/${entity}/${id}/refresh`, {
      json: {},
      throwHttpErrors: false,
    }),
  );
  if (!payload.job_id)
    throw new Error(
      payload.error || i18nT('library.api.refreshFailed', { defaultValue: 'Failed to refresh' }),
    );
  return payload.job_id;
}

export async function fetchLibraryV2Artist(artistId: number): Promise<LibraryV2ArtistDetail> {
  const payload = await readJson<ArtistResponse>(apiClient.get(`library/v2/artists/${artistId}`));
  if (!payload.success || !payload.artist)
    throw new Error(
      payload.error || i18nT('library.api.artistNotFound', { defaultValue: 'Artist not found' }),
    );
  return payload.artist;
}

export async function fetchLibraryV2Album(
  albumId: number,
  options: { resolve?: boolean } = {},
): Promise<LibraryV2AlbumDetail> {
  const params = new URLSearchParams();
  if (options.resolve) params.set('resolve', '1');
  const payload = await readJson<AlbumResponse>(
    apiClient.get(`library/v2/albums/${albumId}`, { searchParams: params }),
  );
  if (!payload.success || !payload.album)
    throw new Error(
      payload.error || i18nT('library.api.albumNotFound', { defaultValue: 'Album not found' }),
    );
  return payload.album;
}

/** Provider match chips for an artist (legacy Enhanced-View parity). */
/** ldp-05: `enrichment_coverage` is the per-provider share of this artist's
 *  TRACKS that carry a qualified id — the legacy hero's ring panel. It rides
 *  along with the chips because it answers the same question one level down,
 *  and a separate endpoint would mean a second round trip per header. */
export interface LibraryV2ArtistMatchStatus {
  services: LibraryV2MatchService[];
  enrichmentCoverage: Record<string, number> & { total_tracks?: number };
}

export async function fetchLibraryV2ArtistMatchStatus(
  artistId: number,
): Promise<LibraryV2ArtistMatchStatus> {
  const payload = await lib2Json<
    Ok & { services: LibraryV2MatchService[]; enrichment_coverage?: Record<string, number> }
  >(
    apiClient.get(`library/v2/artists/${artistId}/match-status`),
    i18nT('library.api.loadMatchStatusFailed', { defaultValue: 'Failed to load match status' }),
  );
  return {
    services: payload.services ?? [],
    enrichmentCoverage: payload.enrichment_coverage ?? {},
  };
}

export interface LibraryV2AlbumMatchBundle {
  album: LibraryV2MatchService[];
  tracks: Record<number, LibraryV2MatchService[]>;
}

/** Album chips + per-track chip map in one batched read. */
export async function fetchLibraryV2AlbumMatchStatus(
  albumId: number,
): Promise<LibraryV2AlbumMatchBundle> {
  const payload = await lib2Json<
    Ok & { album: LibraryV2MatchService[]; tracks: Record<number, LibraryV2MatchService[]> }
  >(
    apiClient.get(`library/v2/albums/${albumId}/match-status`),
    i18nT('library.api.loadMatchStatusFailed', { defaultValue: 'Failed to load match status' }),
  );
  return { album: payload.album ?? [], tracks: payload.tracks ?? {} };
}

/** §40 — the artist's full alias group (canonical + linked aliases). Works
 *  whether ``artistId`` is itself the canonical row or one of its aliases.
 *  See docs/library-v2.md §24. */
export async function fetchLibraryV2ArtistAliases(
  artistId: number,
): Promise<{ canonicalArtistId: number; aliases: LibraryV2ArtistAliasMember[] }> {
  const payload = await lib2Json<
    Ok & { canonical_artist_id?: number; aliases?: LibraryV2ArtistAliasMember[] }
  >(
    apiClient.get(`library/v2/artists/${artistId}/aliases`),
    i18nT('library.api.loadAliasesFailed', { defaultValue: 'Failed to load aliases' }),
  );
  return {
    canonicalArtistId: payload.canonical_artist_id ?? artistId,
    aliases: payload.aliases ?? [],
  };
}

/** §40: mark ``artistId`` as an alias of ``aliasOfId`` — the same real artist
 *  under a different, unlinked provider identity. Both rows keep their own
 *  albums/tracks (soft link), unless ``moveMusic`` (#2948): then they become
 *  the main artist's, like whatever comes in under the alias from now on.
 *  Answers how many albums moved. No file is touched. */
export async function linkLibraryV2ArtistAlias(
  artistId: number,
  aliasOfId: number,
  moveMusic = false,
): Promise<number> {
  const payload = await lib2Json<Ok & { moved_albums?: number | null }>(
    apiClient.post(`library/v2/artists/${artistId}/link-alias`, {
      json: moveMusic ? { alias_of: aliasOfId, move_music: true } : { alias_of: aliasOfId },
    }),
    i18nT('library.api.linkFailed', { defaultValue: 'Link failed' }),
  );
  return payload.moved_albums ?? 0;
}

/** §40: detach ``artistId`` from its canonical artist, if any — it becomes a
 *  standalone entry again, with the music that was moved from it. */
export async function unlinkLibraryV2ArtistAlias(artistId: number): Promise<void> {
  await lib2Json(
    apiClient.delete(`library/v2/artists/${artistId}/link-alias`),
    i18nT('library.api.unlinkFailed', { defaultValue: 'Unlink failed' }),
  );
}

/** Manually match an entity to a provider id. Answers the watched artists
 *  that followed the new match and those left alone (#1901). */
export async function manualMatchLibraryV2Entity(input: {
  entity_type: 'artist' | 'album' | 'track';
  library_v2_entity_id?: number | null;
  service: string;
  service_id: string;
  watchlist_row_id?: number;
}): Promise<{ watchlistUpdated: string[]; watchlistSkipped: string[] }> {
  if (input.library_v2_entity_id == null)
    throw new Error(
      i18nT('library.api.noMatchableEntityId', { defaultValue: 'No matchable entity id' }),
    );
  const payload = await lib2Json<
    Ok & { watchlist_updated?: string[]; watchlist_skipped?: string[] }
  >(
    apiClient.put(`library/v2/${input.entity_type}s/${input.library_v2_entity_id}/manual-match`, {
      json: {
        service: input.service,
        service_id: input.service_id,
        ...(input.watchlist_row_id ? { watchlist_row_id: input.watchlist_row_id } : {}),
      },
    }),
    i18nT('library.api.manualMatchFailed', { defaultValue: 'Manual match failed' }),
  );
  return {
    watchlistUpdated: payload.watchlist_updated ?? [],
    watchlistSkipped: payload.watchlist_skipped ?? [],
  };
}

/** #2145: one release of an album, as the Other versions picker lists it. */
export interface LibraryV2AlbumVersion {
  source: string;
  id: string;
  title: string;
  date: string | null;
  year: number | null;
  track_count: number | null;
  label: string | null;
  country: string | null;
  format: string | null;
  disambiguation: string | null;
  status: string | null;
  album_type: string | null;
  image_url: string | null;
  current: boolean;
  /** #2978: whose release it is, when it isn't this album's artist's */
  by?: string | null;
  /** #2978: how many of this album's songs were found on it by their code */
  songs?: number;
}

export interface LibraryV2AlbumVersionGroup {
  source: string;
  label: string;
  versions: LibraryV2AlbumVersion[];
  error?: string;
  /** instead of versions: why there are none */
  note?: string;
  /** #2978: over the versions: why other artists' releases are listed */
  hint?: string;
}

export interface LibraryV2AlbumVersions {
  album?: {
    id: number;
    title: string;
    artist_name: string;
    track_count: number | null;
    release_ids: Record<string, string>;
    pinned: { source: string; id: string } | null;
  };
  groups: LibraryV2AlbumVersionGroup[];
}

export interface LibraryV2AlbumVersionPreview {
  source: string;
  release_id: string;
  track_count_before: number | null;
  track_count_after: number;
  owned_count: number;
  mapped_count: number;
  unmapped_count: number;
  pairings: {
    local_title: string;
    local_track_number: number | null;
    target_title: string | null;
    target_track_number: number | null;
    matched_by: string;
    mapped: boolean;
  }[];
  tracks: { title: string | null; track_number: number | null; disc_number: number | null }[];
  held_by: { id: number; title: string } | null;
  /** #2178: the album already points at this version */
  already_current?: boolean;
  /** #2178: albums that are this version too. `holds`: that one already is
   *  it and stays, this one folds into it */
  merge_with?: LibraryV2AlbumMergeCandidate[];
  /** #2978: the release isn't this album's artist's: whose it is, and the
   *  artist the album goes to with the switch */
  by?: string | null;
  moves_to?: string | null;
}

export interface LibraryV2AlbumMergeCandidate {
  id: number;
  title: string;
  /** #2978: its artist, when that isn't this album's. then it is filed right
   *  and stays, whether it holds the version's id or not */
  artist?: string | null;
  holds: boolean;
  owned_count: number;
  track_count: number | null;
  locked: boolean;
}

export interface LibraryV2AlbumVersionApplied {
  /** the album left standing */
  album_id: number;
  merged_album_id: number | null;
  /** #2978: the artist it moved to, null when it stayed */
  filed_under?: string | null;
}

/** #2145: the album's other versions; `query` searches instead, this artist's
 *  releases first and everybody else's after them (#2978). */
export async function fetchLibraryV2AlbumVersions(
  albumId: number,
  query?: string,
): Promise<LibraryV2AlbumVersions> {
  return lib2Json<Ok & LibraryV2AlbumVersions>(
    apiClient.get(`library/v2/albums/${albumId}/versions`, {
      ...(query !== undefined ? { searchParams: { q: query } } : {}),
      timeout: 60_000,
    }),
    i18nT('library.api.loadOtherVersionsFailed', { defaultValue: 'Could not load other versions' }),
  );
}

export async function previewLibraryV2AlbumVersion(
  albumId: number,
  version: { source: string; id: string; title?: string },
): Promise<LibraryV2AlbumVersionPreview> {
  return lib2Json<Ok & LibraryV2AlbumVersionPreview>(
    apiClient.post(`library/v2/albums/${albumId}/versions/preview`, {
      json: { source: version.source, release_id: version.id, title: version.title },
      timeout: 60_000,
    }),
    i18nT('library.api.readVersionFailed', { defaultValue: 'Could not read that version' }),
  );
}

/** #2178: `version` carries the picked row's title, date, type and track
 *  count onto the album; `mergeAlbumId` merges an album that is it too. */
export async function applyLibraryV2AlbumVersion(
  albumId: number,
  version: LibraryV2AlbumVersion,
  mergeAlbumId?: number,
): Promise<LibraryV2AlbumVersionApplied> {
  return lib2Json<Ok & LibraryV2AlbumVersionApplied>(
    apiClient.post(`library/v2/albums/${albumId}/versions/apply`, {
      json: {
        source: version.source,
        release_id: version.id,
        version: {
          title: version.title,
          date: version.date,
          album_type: version.album_type,
          track_count: version.track_count,
        },
        ...(mergeAlbumId !== undefined ? { merge_album_id: mergeAlbumId } : {}),
      },
    }),
    mergeAlbumId !== undefined
      ? i18nT('library.api.mergeAlbumsFailed', { defaultValue: 'Merging the albums failed' })
      : i18nT('library.api.switchVersionFailed', { defaultValue: 'Switching version failed' }),
  );
}

/** One tag an edition retag changes in one file. `after` empty: it comes out. */
export interface LibraryV2EditionTagChange {
  key: string;
  label: string;
  before: string;
  after: string;
}

export interface LibraryV2EditionRetagFile {
  file_id: number;
  track_id: number;
  name: string;
  title: string;
  /** recording | isrc | position | title: why this file is that track */
  matched_by: string;
  target: { title: string; track_number: number | null; disc_number: number };
  changes: LibraryV2EditionTagChange[];
  /** sent back with the write: a file that changed since is left alone */
  token: string;
}

/** What writing a release into the album's files changes, file by file. */
export interface LibraryV2EditionRetagPlan {
  album_id: number;
  source: string;
  release_id: string;
  release_title: string;
  release_date: string;
  track_count: number;
  disc_count: number;
  release_token: string;
  files: LibraryV2EditionRetagFile[];
  skipped: { file_id: number; track_id: number; name: string; reason: string; why: string }[];
  unmatched: { track_id: number; title: string; files: string[]; reason: string | null }[];
  unchanged: number;
  matched: number;
  owned: number;
  hand_tagged: boolean;
  tags_locked: boolean;
  notes: string[];
}

/** The tag changes for a version (not pinned yet), or the pinned one. */
export async function previewLibraryV2EditionRetag(
  albumId: number,
  version?: { source: string; id: string },
): Promise<LibraryV2EditionRetagPlan> {
  return lib2Json<Ok & LibraryV2EditionRetagPlan>(
    apiClient.post(`library/v2/albums/${albumId}/edition-retag/preview`, {
      json: version ? { source: version.source, release_id: version.id } : {},
      timeout: 120_000,
    }),
    i18nT('library.api.readFilesForVersionFailed', {
      defaultValue: 'Could not read your files for that version',
    }),
  );
}

/** Starts the write in the background; answers the job id to poll. */
export async function startLibraryV2EditionRetag(
  albumId: number,
  plan: Pick<LibraryV2EditionRetagPlan, 'release_token' | 'files'>,
): Promise<string> {
  const payload = await lib2Json<Ok & { job_id: string }>(
    apiClient.post(`library/v2/albums/${albumId}/edition-retag`, {
      json: { release_token: plan.release_token, tokens: plan.files.map((f) => f.token) },
    }),
    i18nT('library.api.startRetagFailed', { defaultValue: 'Could not start the retag' }),
  );
  return payload.job_id;
}

/** Undo a whole edition retag run, the way Tools > Filled tags does. */
export async function undoLibraryV2EditionRetag(batchId: string): Promise<void> {
  await lib2Json(
    apiClient.post('repair/tag-fills/undo-run', { json: { run: batchId } }),
    i18nT('library.api.undoRetagFailed', { defaultValue: 'Could not undo the retag' }),
  );
}

/** Clear a wrong provider identity, optionally with the linked Watchlist row
 * in the same transaction. */
export async function clearLibraryV2EntityMatch(input: {
  entity_type: 'artist' | 'album' | 'track';
  library_v2_entity_id?: number | null;
  service: string;
  watchlist_row_id?: number;
}): Promise<void> {
  if (input.library_v2_entity_id == null)
    throw new Error(
      i18nT('library.api.noMatchableEntityId', { defaultValue: 'No matchable entity id' }),
    );
  await lib2Json(
    apiClient.delete(
      `library/v2/${input.entity_type}s/${input.library_v2_entity_id}/manual-match`,
      {
        json: {
          service: input.service,
          ...(input.watchlist_row_id ? { watchlist_row_id: input.watchlist_row_id } : {}),
        },
      },
    ),
    i18nT('library.api.clearMatchFailed', { defaultValue: 'Clear match failed' }),
  );
}

export interface LibraryV2MatchSearchResult {
  id: string;
  name: string;
  extra?: string;
  image?: string;
  provider?: string;
  /** §52.5: only Spotify and Deezer artist search actually supply these —
   *  0/undefined means "not provided by this provider", not a real zero. */
  followers?: number;
  popularity?: number;
}

export interface LibraryV2MatchRelease {
  id: string;
  title: string;
  image?: string | null;
  release_date?: string | null;
  album_type?: string | null;
  total_tracks?: number | null;
}

export interface LibraryV2MatchReleasePreview {
  supported: boolean;
  albums: LibraryV2MatchRelease[];
}

/** Search a provider for candidate matches (reuses the app-wide endpoint). */
export async function searchLibraryV2MatchService(input: {
  service: string;
  entity_type: 'artist' | 'album' | 'track';
  query: string;
}): Promise<LibraryV2MatchSearchResult[]> {
  const payload = await lib2Json<Ok & { results: LibraryV2MatchSearchResult[] }>(
    apiClient.post('library/search-service', { json: input }),
    i18nT('library.api.providerSearchFailed', { defaultValue: 'Provider search failed' }),
  );
  return payload.results ?? [];
}

/** Exact-provider album context for disambiguating an artist candidate. */
export async function fetchLibraryV2MatchArtistReleases(input: {
  service: string;
  artist_id: string;
  artist_name: string;
  limit?: number;
}): Promise<LibraryV2MatchReleasePreview> {
  const payload = await lib2Json<Ok & { supported?: boolean; albums?: LibraryV2MatchRelease[] }>(
    apiClient.post('library/match-artist-releases', { json: input }),
    i18nT('library.api.releasePreviewFailed', { defaultValue: 'Release preview failed' }),
  );
  return { supported: payload.supported !== false, albums: payload.albums ?? [] };
}

interface SourceInfoResponse extends Ok {
  downloads: LibraryV2TrackDownload[];
  manual_skips?: LibraryV2ManualSkip[];
}

export interface LibraryV2TrackSourceInfo {
  downloads: LibraryV2TrackDownload[];
  manual_skips: LibraryV2ManualSkip[];
}

/** Download provenance + manual check-skip audit for a track (legacy
 *  "Source Info" popover parity, extended with the §18.3 lifecycle log). */
export async function fetchLibraryV2TrackSourceInfo(
  trackId: number,
  fileId?: number,
): Promise<LibraryV2TrackSourceInfo> {
  const payload = await lib2Json<SourceInfoResponse>(
    apiClient.get(`library/v2/tracks/${trackId}/source-info`, fileSearch(fileId)),
    i18nT('library.api.loadSourceInfoFailed', { defaultValue: 'Failed to load source info' }),
  );
  return { downloads: payload.downloads ?? [], manual_skips: payload.manual_skips ?? [] };
}

/** Blacklist a download source so the pipeline skips it (reuses the app-wide route). */
export async function blacklistLibraryV2Source(input: {
  track_title: string;
  track_artist?: string;
  blocked_filename: string;
  blocked_username: string;
}): Promise<void> {
  await lib2Json(
    apiClient.post('library/blacklist', {
      json: { reason: 'user_rejected', track_artist: '', ...input },
    }),
    i18nT('library.api.blacklistSourceFailed', { defaultValue: 'Failed to blacklist source' }),
  );
}

/** Start the provider discography walk. Returns the background job to poll.
 *
 *  This used to be a plain request that answered with the stats. A prolific
 *  artist is a ~70-release catalogue plus tracklists — measured at 55s on a
 *  real library — so the answer regularly arrived after any client timeout we
 *  could justify, and the browser reported a failure for work the server
 *  completed. A 409 means the same artist is already being walked; its job id
 *  comes back so the caller attaches to that instead of starting a second one.
 */
export async function startLibraryV2DiscographyRefresh(artistId: number): Promise<string> {
  const payload = await readJson<{ success: boolean; error?: string; job_id?: string }>(
    apiClient.post(`library/v2/artists/${artistId}/discography/refresh`, {
      json: {},
      throwHttpErrors: false,
    }),
  );
  if (!payload.job_id)
    throw new Error(
      payload.error ||
        i18nT('library.api.discographyRefreshFailed', {
          defaultValue: 'Discography refresh failed',
        }),
    );
  return payload.job_id;
}

// --- ldp-01/ldp-02/ldp-05: provider-artist discovery ------------------------

/** One release card exactly as the shared provider discography endpoint
 *  returns it — the same payload the legacy artist page rendered, reused
 *  verbatim rather than reshaped (issues §28.5). */
export interface ProviderRelease {
  id: string;
  title?: string;
  name?: string;
  album_type?: string;
  release_date?: string | null;
  year?: number | null;
  image_url?: string | null;
  explicit?: boolean;
  owned?: boolean | null;
  musicbrainz_release_id?: string | null;
  /** MusicBrainz release-group secondary types ('live', 'soundtrack', ...) */
  secondary_types?: string[] | null;
  track_completion?: {
    owned_tracks?: number;
    total_tracks?: number;
    missing_tracks?: number;
  } | null;
}

/** Read-only: the catalogue id for a provider artist, or `null` when there is
 *  none yet. Opening a search result must not create anything (§28.6 q1). */
export async function resolveLibraryV2DiscoveryArtist(input: {
  source: string;
  providerId: string;
  name: string;
}): Promise<number | null> {
  const payload = await lib2Json<Ok & { artist_id: number | null }>(
    apiClient.get('library/v2/discovery/artist', {
      searchParams: { source: input.source, provider_id: input.providerId, name: input.name },
    }),
    i18nT('library.api.artistLookupFailed', { defaultValue: 'Artist lookup failed' }),
  );
  return payload.artist_id;
}

/** The same read-only lookup, plus whether the row has live files here. */
export async function resolveLibraryV2DiscoveryArtistOwnership(input: {
  source: string;
  providerId: string;
  name: string;
  /** a provider album id from an ?album= link, resolved to its release here */
  albumProviderId?: string;
}): Promise<{
  artistId: number | null;
  owned: boolean;
  inLibrary: boolean;
  albumId: number | null;
}> {
  const payload = await lib2Json<
    Ok & {
      artist_id: number | null;
      owned?: boolean;
      in_library?: boolean;
      album_id?: number | null;
    }
  >(
    apiClient.get('library/v2/discovery/artist', {
      searchParams: {
        source: input.source,
        provider_id: input.providerId,
        name: input.name,
        ...(input.albumProviderId ? { album_provider_id: input.albumProviderId } : {}),
      },
    }),
    i18nT('library.api.artistLookupFailed', { defaultValue: 'Artist lookup failed' }),
  );
  return {
    artistId: payload.artist_id,
    owned: payload.owned === true,
    inLibrary: payload.in_library === true || payload.owned === true,
    albumId: payload.album_id ?? null,
  };
}

/** Create and monitor exactly one provider release; browsing never calls this. */
export async function monitorLibraryV2DiscoveryAlbum(input: {
  source: string;
  artistSource: string;
  artistProviderId: string;
  artistName: string;
  albumProviderId: string;
  albumName: string;
  albumType?: string;
  releaseDate?: string | null;
  imageUrl?: string | null;
  trackCount?: number | null;
}): Promise<{ artistId: number; albumId: number }> {
  const payload = await lib2Json<Ok & { artist_id: number; album_id: number }>(
    apiClient.post('library/v2/discovery/album', {
      json: {
        source: input.source,
        artist_source: input.artistSource,
        artist_provider_id: input.artistProviderId,
        artist_name: input.artistName,
        album_provider_id: input.albumProviderId,
        album_name: input.albumName,
        album_type: input.albumType || 'album',
        release_date: input.releaseDate ?? null,
        image_url: input.imageUrl ?? null,
        track_count: input.trackCount ?? null,
      },
    }),
    i18nT('library.api.addReleaseToWishlistFailed', {
      defaultValue: 'Could not add this release to your Wishlist',
    }),
  );
  return { artistId: payload.artist_id, albumId: payload.album_id };
}

/** ldp-06: which of these top-track titles the catalogue already has, and whether they are wanted.
 *  The bookmark tick must survive a reload — it is a fact about the library, not this component. */
export async function fetchLibraryV2DiscoveryTrackStatus(input: {
  source: string;
  artistName: string;
  artistProviderId?: string | null;
  titles: string[];
}): Promise<Record<string, { track_id: number; monitored: boolean }>> {
  if (!input.titles.length || !input.artistName) return {};
  const params = new URLSearchParams({ artist_name: input.artistName, source: input.source });
  if (input.artistProviderId) params.set('artist_provider_id', input.artistProviderId);
  for (const title of input.titles) params.append('title', title);
  const payload = await readJson<{
    success: boolean;
    statuses?: Record<string, { track_id: number; monitored: boolean }>;
  }>(apiClient.get('library/v2/discovery/track-status', { searchParams: params }));
  return payload.statuses ?? {};
}

/** Which of these provider releases are on this profile's Wishlist, keyed by
 *  provider album id. Without it a release card's tick was gone on reload. */
export async function fetchLibraryV2DiscoveryAlbumStatus(input: {
  source: string;
  ids: string[];
}): Promise<Record<string, { album_id: number; wished: boolean }>> {
  if (!input.ids.length || !input.source) return {};
  const params = new URLSearchParams({ source: input.source });
  for (const id of input.ids) params.append('id', id);
  const payload = await readJson<{
    success: boolean;
    statuses?: Record<string, { album_id: number; wished: boolean }>;
  }>(apiClient.get('library/v2/discovery/album-status', { searchParams: params }));
  return payload.statuses ?? {};
}

/** Atomically materialize and monitor one provider track. */
export async function monitorLibraryV2DiscoveryTrack(input: {
  source: string;
  artistSource?: string;
  artistName: string;
  artistProviderId?: string | null;
  trackTitle: string;
  trackProviderId?: string | null;
  trackNumber?: number | null;
  discNumber?: number | null;
  albumTitle?: string | null;
  albumProviderId?: string | null;
  albumType?: string | null;
}): Promise<number> {
  const payload = await lib2Json<Ok & { track_id: number }>(
    apiClient.post('library/v2/discovery/track', {
      json: {
        source: input.source,
        artist_source: input.artistSource ?? input.source,
        artist_name: input.artistName,
        artist_provider_id: input.artistProviderId ?? null,
        track_title: input.trackTitle,
        track_provider_id: input.trackProviderId ?? null,
        track_number: input.trackNumber ?? null,
        disc_number: input.discNumber ?? null,
        album_title: input.albumTitle ?? null,
        album_provider_id: input.albumProviderId ?? null,
        album_type: input.albumType ?? 'album',
        monitored: true,
      },
    }),
    i18nT('library.api.addTrackToWishlistFailed', {
      defaultValue: 'Could not add this track to your Wishlist',
    }),
  );
  return payload.track_id;
}

/** "+ Other sources" (#1067): releases that OTHER configured metadata sources
 *  list and the base source does not. Reuses the legacy endpoint unchanged —
 *  it is deliberately conservative (only sources with a verified artist id,
 *  no fuzzy name search) and re-deriving that here would be a second, weaker
 *  copy of the same policy. */
export async function fetchArtistDiscographyGapFill(input: {
  providerId: string;
  artistName: string;
  baseSource?: string | null;
  /** the Library artist page: diff against the catalogue it lists (#2050) */
  libraryArtistId?: number | null;
}): Promise<Array<ProviderRelease & { gap_source?: string; _bucket: 'album' | 'ep' | 'single' }>> {
  const params = new URLSearchParams({ artist_name: input.artistName });
  if (input.baseSource) params.set('base_source', input.baseSource);
  if (input.libraryArtistId) params.set('library_artist', String(input.libraryArtistId));
  const payload = await readJson<{
    success: boolean;
    gaps?: { albums?: ProviderRelease[]; eps?: ProviderRelease[]; singles?: ProviderRelease[] };
  }>(
    apiClient.get(`artist/${encodeURIComponent(input.providerId)}/discography/gap-fill`, {
      searchParams: params,
      timeout: 60_000,
    }),
  );
  if (!payload.success) return [];
  const gaps = payload.gaps ?? {};
  return [
    ...(gaps.albums ?? []).map((r) => ({ ...r, _bucket: 'album' as const })),
    ...(gaps.eps ?? []).map((r) => ({ ...r, _bucket: 'ep' as const })),
    ...(gaps.singles ?? []).map((r) => ({ ...r, _bucket: 'single' as const })),
  ];
}

/** ldp-05: every number the rich header can show. `followers` is the one
 *  that survives an instance without a Last.fm key, which is why it is here
 *  rather than left to the chips. */
export interface ArtistHeroStats {
  listeners: number | null;
  playcount: number | null;
  followers: number | null;
  bio: string | null;
}

export async function fetchArtistHeroStats(input: {
  name: string;
  spotifyId?: string | null;
  deezerId?: string | null;
}): Promise<ArtistHeroStats> {
  const params = new URLSearchParams({ name: input.name });
  if (input.spotifyId) params.set('spotify_id', input.spotifyId);
  if (input.deezerId) params.set('deezer_id', input.deezerId);
  const payload = await readJson<{ success: boolean } & Partial<ArtistHeroStats>>(
    apiClient.get('artist/hero-stats', { searchParams: params }),
  ).catch(() => null);
  return {
    listeners: payload?.listeners ?? null,
    playcount: payload?.playcount ?? null,
    followers: payload?.followers ?? null,
    bio: payload?.bio ?? null,
  };
}

export interface ArtistTopTrack {
  name: string;
  playcount?: number | null;
  /** Only present on provider (Spotify/Deezer) results, which carry enough
   *  metadata for the Bookmark action to materialize a real track. */
  album?: { id?: string; name?: string } | null;
  artists?: Array<{ id?: string; name?: string }> | null;
  id?: string;
}

/** Legacy's exact two-pass ladder (`library.js:1625-1745`): the primary
 *  metadata source's popularity ranking first — it returns full track objects,
 *  so each row can be bookmarked — and Last.fm's display-only playcounts when
 *  the configured source has no popularity API at all. */
export async function fetchArtistTopTracks(input: {
  providerId: string | null;
  name: string;
}): Promise<{
  kind: 'provider' | 'lastfm';
  /** The provider that ACTUALLY answered, plus the id it resolved to. The
   *  endpoint routes by the configured primary source, so asking with a
   *  Spotify artist id can come back with Deezer track objects — writing
   *  those ids into a Spotify slot is exactly what guide §2.5 forbids. */
  source: string;
  resolvedArtistId: string | null;
  tracks: ArtistTopTrack[];
}> {
  if (input.providerId) {
    const payload = await readJson<{
      success: boolean;
      source?: string;
      resolved_artist_id?: string;
      tracks?: ArtistTopTrack[];
    }>(
      apiClient.get(`artist/${encodeURIComponent(input.providerId)}/top-tracks`, {
        searchParams: { limit: 10 },
      }),
    ).catch(() => null);
    if (payload?.success && payload.tracks?.length) {
      return {
        kind: 'provider',
        source: payload.source ?? '',
        resolvedArtistId: payload.resolved_artist_id ?? input.providerId,
        tracks: payload.tracks,
      };
    }
  }
  // by name: Last.fm, else ListenBrainz / Deezer (Last.fm keys need Pro from
  // 1 December 2026). `source` says which answered
  const fallback = await readJson<{ success: boolean; source?: string; tracks?: ArtistTopTrack[] }>(
    apiClient.get('artist/0/lastfm-top-tracks', { searchParams: { name: input.name, limit: 10 } }),
  ).catch(() => null);
  return {
    kind: 'lastfm',
    source: fallback?.source || 'lastfm',
    resolvedArtistId: null,
    tracks: (fallback?.tracks ?? []).slice(0, 10),
  };
}

export async function bulkMonitorLibraryV2Releases(
  artistId: number,
  scope: 'albums' | 'eps' | 'singles' | 'all' | 'missing',
  monitored: boolean,
  albumIds?: number[],
): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post(`library/v2/artists/${artistId}/releases/monitor`, {
      json: { scope, monitored, ...(albumIds ? { album_ids: albumIds } : {}) },
    }),
    i18nT('library.api.updateWishlistFailed', { defaultValue: 'Could not update your Wishlist' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.wishlistUpdateNotStarted', {
        defaultValue: 'The Wishlist update did not start',
      }),
    );
  return payload.job_id;
}

/** §52.5/§56.2: on-demand Spotify stats for the current-match identity card —
 *  omitted entirely when the artist has no linked spotify id or the live
 *  lookup failed/was rate-limited, never a fake zero. */
export interface LibraryV2ArtistStats {
  followers: number;
  popularity: number;
  name?: string | null;
  image_url?: string | null;
  genres?: string[];
}

export interface LibraryV2ArtistSettingsResponse {
  settings: LibraryV2ArtistSettings;
  metadata_sources: string[];
  global_metadata_source: string | null;
  artist_stats: LibraryV2ArtistStats | null;
}

export async function fetchLibraryV2ArtistSettings(
  artistId: number,
): Promise<LibraryV2ArtistSettingsResponse> {
  const payload = await readJson<{
    success: boolean;
    error?: string;
    settings?: LibraryV2ArtistSettings;
    metadata_sources?: string[];
    global_metadata_source?: string | null;
    artist_stats?: LibraryV2ArtistStats | null;
  }>(apiClient.get(`library/v2/artists/${artistId}/settings`));
  if (!payload.success || !payload.settings) {
    throw new Error(
      payload.error ||
        i18nT('library.api.artistSettingsLoadFailed', {
          defaultValue: 'Artist settings could not be loaded',
        }),
    );
  }
  return {
    settings: payload.settings,
    metadata_sources: payload.metadata_sources ?? [],
    global_metadata_source: payload.global_metadata_source ?? null,
    artist_stats: payload.artist_stats ?? null,
  };
}

/** #2165: what new downloads of an artist are filed and tagged as. */
export interface LibraryV2ArtistNaming {
  artist_id: number;
  /** the name the library uses: a pinned name, else the scanned one */
  library_name: string;
  scanned_name: string;
  pinned: boolean;
  /** what the download source calls them, when it could say */
  source: { provider: string; label: string; id: string; name: string } | null;
  /** the source spells them differently and downloads take the library's name */
  renamed: boolean;
  /** the source spells them differently and downloads keep the source's name */
  kept_source_name: boolean;
  /** the folder a new album goes to, null when file organization is off */
  folder: string | null;
}

export async function fetchLibraryV2ArtistNaming(artistId: number): Promise<LibraryV2ArtistNaming> {
  const payload = await lib2Json<Ok & Partial<LibraryV2ArtistNaming>>(
    apiClient.get(`library/v2/artists/${artistId}/naming`),
    i18nT('library.api.artistNameLoadFailed', {
      defaultValue: 'The artist name could not be loaded',
    }),
  );
  return {
    artist_id: payload.artist_id ?? artistId,
    library_name: payload.library_name ?? '',
    scanned_name: payload.scanned_name ?? '',
    pinned: payload.pinned === true,
    source: payload.source ?? null,
    renamed: payload.renamed === true,
    kept_source_name: payload.kept_source_name === true,
    folder: payload.folder ?? null,
  };
}

export async function updateLibraryV2ArtistSettings(
  artistId: number,
  settings: Pick<
    LibraryV2ArtistSettings,
    | 'monitor_new_items'
    | 'include_albums'
    | 'include_eps'
    | 'include_singles'
    | 'include_live'
    | 'include_live_tracks'
    | 'include_remixes'
    | 'include_acoustic'
    | 'include_compilations'
    | 'include_instrumentals'
    | 'include_other_artists'
    | 'release_statuses'
    | 'auto_download'
    | 'lookback_days'
    | 'preferred_metadata_source'
  >,
): Promise<LibraryV2ArtistSettingsResponse> {
  const payload = await readJson<{
    success: boolean;
    error?: string;
    settings?: LibraryV2ArtistSettings;
    metadata_sources?: string[];
    global_metadata_source?: string | null;
  }>(
    apiClient.put(`library/v2/artists/${artistId}/settings`, {
      json: {
        monitor_new_items: settings.monitor_new_items,
        include_albums: settings.include_albums,
        include_eps: settings.include_eps,
        include_singles: settings.include_singles,
        include_live: settings.include_live,
        include_live_tracks: settings.include_live_tracks,
        include_remixes: settings.include_remixes,
        include_acoustic: settings.include_acoustic,
        include_compilations: settings.include_compilations,
        include_instrumentals: settings.include_instrumentals,
        include_other_artists: settings.include_other_artists,
        // #2175: null follows the library-wide statuses
        release_statuses: settings.release_statuses ?? null,
        auto_download: settings.auto_download,
        lookback_days: settings.lookback_days,
        preferred_metadata_source: settings.preferred_metadata_source,
      },
    }),
  );
  if (!payload.success || !payload.settings) {
    throw new Error(
      payload.error ||
        i18nT('library.api.artistSettingsSaveFailed', {
          defaultValue: 'Artist settings could not be saved',
        }),
    );
  }
  return {
    settings: payload.settings,
    metadata_sources: payload.metadata_sources ?? [],
    global_metadata_source: payload.global_metadata_source ?? null,
    artist_stats: null,
  };
}

export const LIBRARY_V2_ALBUM_TYPES = ['album', 'ep', 'single', 'compilation', 'live'] as const;
export type LibraryV2AlbumType = (typeof LIBRARY_V2_ALBUM_TYPES)[number];

/** Entity names accepted by the central field-level metadata override store. */
export type LibraryV2MetadataEntity =
  | 'artist'
  | 'release_group'
  | 'track'
  | 'release_edition'
  | 'recording';

export interface LibraryV2MetadataOverrideOptions {
  writeToFiles?: boolean;
  autoLock?: boolean;
  onWriteJob?: (jobId: string) => void;
}

export interface LibraryV2OverrideWriteJob {
  job_id: string;
  entity_type: string;
  entity_id: number;
  status: 'queued' | 'running' | 'completed' | 'failed';
  applied_files?: number;
  changed_fields?: number;
  batch_id?: string | null;
  locked_fields?: string[];
  errors?: string[];
  error?: string | null;
}

export async function getLibraryV2OverrideWriteJob(
  jobId: string,
): Promise<LibraryV2OverrideWriteJob> {
  const payload = await lib2Json<Ok & { job: LibraryV2OverrideWriteJob }>(
    apiClient.get(`library/v2/metadata-overrides/write-jobs/${encodeURIComponent(jobId)}`),
    i18nT('library.api.checkTagWriteJobFailed', { defaultValue: 'Could not check tag write job' }),
  );
  return payload.job;
}

export async function updateLibraryV2MetadataOverrides(
  entity: LibraryV2MetadataEntity,
  entityId: number,
  values: Record<string, unknown>,
  clear: string[] = [],
  options?: LibraryV2MetadataOverrideOptions,
): Promise<Record<string, unknown>> {
  const body: Record<string, unknown> = { set: values, clear };
  if (options?.writeToFiles) {
    body.write_to_files = true;
    body.auto_lock = Boolean(options.autoLock);
  }
  const payload = await lib2Json<
    Ok & { overrides?: Record<string, unknown>; write_job?: { job_id?: string; status?: string } }
  >(
    apiClient.patch(`library/v2/metadata-overrides/${entity}/${entityId}`, {
      json: body,
    }),
    i18nT('library.api.editFailed', { defaultValue: 'Edit failed' }),
  );
  const jobId = payload.write_job?.job_id;
  if (jobId && options?.onWriteJob) {
    options.onWriteJob(jobId);
  }
  return payload.overrides ?? {};
}

/** Trigger the wishlist processor — the real "Search Monitored": every
 *  monitored missing/upgradable track is mirrored to the wishlist, so
 *  processing it searches and downloads them through the normal pipeline. */
export async function processWishlist(): Promise<string> {
  const payload = await readJson<{
    success: boolean;
    message?: string;
    data?: { message?: string } | null;
    error?: string | { message?: string } | null;
  }>(apiClient.post('wishlist/process', { json: {} }));
  const error = typeof payload.error === 'string' ? payload.error : payload.error?.message;
  if (!payload.success)
    throw new Error(
      error ||
        i18nT('library.api.wishlistProcessStartFailed', {
          defaultValue: 'Wishlist processing failed to start',
        }),
    );
  return (
    payload.message ??
    payload.data?.message ??
    i18nT('library.api.wishlistProcessStarted', { defaultValue: 'Wishlist processing started' })
  );
}

export async function deleteLibraryV2Entity(
  entity: 'artists' | 'albums',
  id: number,
): Promise<void> {
  await lib2Json(
    apiClient.delete(`library/v2/${entity}/${id}`),
    i18nT('library.api.deleteFailed', { defaultValue: 'Delete failed' }),
  );
}

/** #2333: what deleting the files of several artists would do. */
export interface LibraryV2BulkFileDeletePreview {
  artists: number;
  albums: number;
  files: number;
  total_size: number;
  /** files already gone from disk: only their rows go */
  missing: number;
  /** artists a file delete refuses (a file outside the library folders) */
  blocked: { id: number; name: string; reason: string }[];
  not_found: number;
  /** quarantine: into the deleted-files folder, restorable */
  mode: 'quarantine' | 'permanent';
  /** how long the deleted-files folder keeps them; 0 keeps them until emptied */
  keep_days: number;
}

export async function previewLibraryV2BulkFileDelete(
  ids: number[],
): Promise<LibraryV2BulkFileDeletePreview> {
  return lib2Json<Ok & LibraryV2BulkFileDeletePreview>(
    apiClient.post('library/v2/artists/delete-files/preview', { json: { ids } }),
    i18nT('library.api.deletePreviewFailed', { defaultValue: 'Delete preview failed' }),
  );
}

export interface LibraryV2BulkFileDeleteResult {
  deleted: number;
  failed: number;
  files_deleted: number;
  results: { id: number; ok: boolean; error?: string; files_deleted?: number }[];
}

/** #2333: each artist's files into the deleted-files folder, then the artist
 *  off the library, the way the single delete does it. */
export async function deleteLibraryV2ArtistsWithFiles(
  ids: number[],
): Promise<LibraryV2BulkFileDeleteResult> {
  return lib2Json<Ok & LibraryV2BulkFileDeleteResult>(
    apiClient.post('library/v2/artists/delete-files', { json: { ids } }),
    i18nT('library.api.deleteFailed', { defaultValue: 'Delete failed' }),
  );
}

/** Impact preview for artist delete: owned releases cascade, featured
 *  appearances on other artists' releases are only detached. */
export interface LibraryV2ArtistDeletePreview {
  artist: string;
  albums: number;
  tracks: number;
  file_links: number;
  detached_albums: number;
  /** media servers that know this artist; its next sync adds it back */
  media_servers?: string[];
  returns_on_rescan?: boolean;
}

export async function fetchLibraryV2ArtistDeletePreview(
  id: number,
): Promise<LibraryV2ArtistDeletePreview> {
  return lib2Json<Ok & LibraryV2ArtistDeletePreview>(
    apiClient.get(`library/v2/artists/${id}/delete-preview`),
    i18nT('library.api.deletePreviewFailed', { defaultValue: 'Delete preview failed' }),
  );
}

export interface LibraryV2FileDeletePreviewItem {
  file_ids: number[];
  track_ids: number[];
  stored_paths: string[];
  path: string | null;
  root: string | null;
  size: number | null;
  deletable: boolean;
  reason: string | null;
  album_title: string | null;
  track_titles: string[];
}

export interface LibraryV2FileDeletePreview {
  entity: 'artists' | 'albums';
  entity_id: number;
  title: string;
  configured_roots: string[];
  files: LibraryV2FileDeletePreviewItem[];
  file_count: number;
  deletable_count: number;
  shared_reference_count?: number;
  /** Paths that exist but lie outside the library — these block the delete. */
  unsafe_count: number;
  /** Rows whose file is already gone: nothing to unlink, only a row to retire.
   *  Counted apart from `unsafe_count` because one already-deleted file used
   *  to veto deleting every other file on the album. */
  missing_count?: number;
  total_size: number;
  preview_token: string;
}

export interface LibraryV2FileDeleteOperation {
  id: string;
  status: 'planned' | 'executing' | 'completed' | 'partial';
  mode: 'database_only' | 'permanent';
  actor: string;
  actor_profile_id: number | null;
  file_count: number;
  total_size: number;
  items: Array<{
    id: number;
    status: 'planned' | 'deleting' | 'deleted' | 'removed' | 'failed';
    error: string | null;
    resolved_path: string;
    file_ids: number[];
  }>;
}

export async function removeLibraryV2FileRecords(
  entity: 'artists' | 'albums',
  id: number,
  fileIds?: number[],
  unmonitor = false,
): Promise<LibraryV2FileDeleteOperation> {
  const payload = await readJson<{
    success: boolean;
    error?: string;
    operation?: LibraryV2FileDeleteOperation;
  }>(
    apiClient.post(`library/v2/${entity}/${id}/file-remove`, {
      json: {
        ...(fileIds?.length ? { file_ids: fileIds } : {}),
        ...(unmonitor ? { unmonitor } : {}),
      },
    }),
  );
  if (!payload.success || !payload.operation) {
    throw new Error(
      payload.error ||
        i18nT('library.api.removeFileRecordsFailed', {
          defaultValue: 'File records could not be removed',
        }),
    );
  }
  return payload.operation;
}

export async function fetchLibraryV2FileDeletePreview(
  entity: 'artists' | 'albums',
  id: number,
  fileIds?: number[],
): Promise<LibraryV2FileDeletePreview> {
  const searchParams = fileIds?.length
    ? new URLSearchParams({ file_ids: fileIds.join(',') })
    : undefined;
  return lib2Json<Ok & LibraryV2FileDeletePreview>(
    apiClient.get(`library/v2/${entity}/${id}/file-delete-preview`, { searchParams }),
    i18nT('library.api.fileDeletePreviewFailed', { defaultValue: 'File delete preview failed' }),
  );
}

export async function deleteLibraryV2Files(
  entity: 'artists' | 'albums',
  id: number,
  previewToken: string,
  fileIds?: number[],
  unmonitor = false,
): Promise<LibraryV2FileDeleteOperation> {
  const payload = await readJson<{
    success: boolean;
    error?: string;
    operation?: LibraryV2FileDeleteOperation;
  }>(
    apiClient.post(`library/v2/${entity}/${id}/file-delete`, {
      json: {
        preview_token: previewToken,
        ...(fileIds?.length ? { file_ids: fileIds } : {}),
        ...(unmonitor ? { unmonitor } : {}),
      },
    }),
  );
  if (!payload.success || !payload.operation) {
    throw new Error(
      payload.error ||
        i18nT('library.api.deleteFilesFailed', { defaultValue: 'Physical file deletion failed' }),
    );
  }
  return payload.operation;
}

export interface LibraryV2ArtistTrackFile {
  file_id: number;
  track_id: number;
  track_title: string | null;
  track_number: number | null;
  disc_number: number | null;
  album_id: number;
  album_title: string | null;
  path: string;
  size: number | null;
  format: string | null;
  bitrate: number | null;
  sample_rate: number | null;
  bit_depth: number | null;
  quality_tier: string | null;
  file_state: string;
  is_primary: boolean;
  primary_manual?: boolean;
  file_role?: 'master' | 'derivative' | 'alternate';
  derived_from_file_id?: number | null;
  acquired_quality_json?: string | null;
  retention_json?: string | null;
  added_at: string | null;
}

/**
 * One playable file per track for the artist Play button.
 *
 * A superset of the Manage-Track-Files row in the fields the queue needs, and
 * a different SCOPE: it follows track credits, so a release the artist only
 * guests on is included, and each row names the artist actually credited on
 * that track instead of leaving the page's artist to stand in for all of them.
 */
export interface LibraryV2ArtistPlaybackFile {
  file_id: number;
  track_id: number;
  track_title: string | null;
  track_number: number | null;
  disc_number: number | null;
  duration: number | null;
  album_id: number;
  album_title: string | null;
  album_image_url: string | null;
  artist_id: number | null;
  artist_name: string | null;
  path: string;
  format: string | null;
  bitrate: number | null;
  file_state: string;
  is_primary: boolean;
}

/** C2 (Manage Track Files): every physical file this artist owns, flat and
 *  paginated — feeds the "Files" tab whose selection drives the ADR-05
 *  preview/delete above. */
export async function fetchLibraryV2ArtistTrackFiles(
  artistId: number,
  { search = '', page = 1, limit = 100 }: { search?: string; page?: number; limit?: number } = {},
): Promise<{ files: LibraryV2ArtistTrackFile[]; pagination: LibraryV2Pagination }> {
  const params = new URLSearchParams();
  if (search) params.set('search', search);
  params.set('page', String(page));
  params.set('limit', String(limit));
  const payload = await lib2Json<
    Ok & { files?: LibraryV2ArtistTrackFile[]; pagination?: LibraryV2Pagination }
  >(
    apiClient.get(`library/v2/artists/${artistId}/track-files`, { searchParams: params }),
    i18nT('library.api.trackFilesFailed', { defaultValue: 'Track files failed' }),
  );
  return {
    files: payload.files ?? [],
    pagination: payload.pagination ?? {
      page,
      limit,
      total_count: 0,
      total_pages: 0,
      has_prev: false,
      has_next: false,
    },
  };
}

/** One page of the artist's play queue (credit-scoped, one file per track). */
export async function fetchLibraryV2ArtistPlaybackFiles(
  artistId: number,
  { page = 1, limit = 100 }: { page?: number; limit?: number } = {},
): Promise<{ files: LibraryV2ArtistPlaybackFile[]; pagination: LibraryV2Pagination }> {
  const params = new URLSearchParams();
  params.set('page', String(page));
  params.set('limit', String(limit));
  const payload = await lib2Json<
    Ok & { files?: LibraryV2ArtistPlaybackFile[]; pagination?: LibraryV2Pagination }
  >(
    apiClient.get(`library/v2/artists/${artistId}/play-queue`, { searchParams: params }),
    i18nT('library.api.playQueueFailed', { defaultValue: 'Play queue failed' }),
  );
  return {
    files: payload.files ?? [],
    pagination: payload.pagination ?? {
      page,
      limit,
      total_count: 0,
      total_pages: 0,
      has_prev: false,
      has_next: false,
    },
  };
}

/** Every file of a track, each as the track with that file in it (primary
 *  first) — the rows its "N versions" label expands into. */
export async function fetchLibraryV2TrackVersions(trackId: number): Promise<LibraryV2Track[]> {
  const payload = await lib2Json<Ok & { versions?: LibraryV2Track[] }>(
    apiClient.get(`library/v2/tracks/${trackId}/versions`),
    i18nT('library.api.loadVersionsFailed', { defaultValue: 'Failed to load versions' }),
  );
  return payload.versions ?? [];
}

export async function setLibraryV2PrimaryTrackFile(trackId: number, fileId: number): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/tracks/${trackId}/files/${fileId}/primary`),
    i18nT('library.api.changePrimaryFileFailed', {
      defaultValue: 'Primary file could not be changed',
    }),
  );
}

export type LibraryV2HistoryCategory =
  | 'grabbed'
  | 'imported'
  | 'failed'
  | 'quarantined'
  | 'blocklist'
  | 'moved'
  | 'deleted'
  | 'override'
  | 'maintenance'
  | 'info';

export interface LibraryV2HistoryEntry {
  date: string | null;
  event_type: string;
  category: LibraryV2HistoryCategory;
  title: string | null;
  detail: string | null;
  source: string | null;
  status?: string | null;
  /** Legacy maintenance events resolve today's file verdict, not a snapshot. */
  status_basis?: 'current_file' | null;
  track_id?: number | null;
  track_title?: string | null;
  album_id?: number | null;
  album_title?: string | null;
  changed_fields?: string[];
  job_id?: string | null;
  payload?: Record<string, unknown>;
  /** `title_healed`: the scan took the file's title back (#2549); undone with
   *  `undoLibraryV2TitleHeal`. */
  heal_id?: number;
  /** `metadata_changed`: the changes its undo takes back, with
   *  `undoLibraryV2MetadataChanges`. */
  change_ids?: number[];
  undone?: boolean;
}

/** Put back what these catalogue changes replaced. The next refresh doesn't
 *  write the same values again. */
export async function undoLibraryV2MetadataChanges(changeIds: number[]): Promise<void> {
  await lib2Json<Ok>(
    apiClient.post('library/v2/metadata-history/revert', {
      json: { change_ids: changeIds, dry_run: false },
    }),
    i18nT('library.api.undoMetadataChangeFailed', { defaultValue: 'Could not undo the change' }),
  );
}

/** Put a title the scan took back from its file the way it was. The scan never
 *  heals that track again. */
export async function undoLibraryV2TitleHeal(healId: number): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/title-heals/${healId}/undo`),
    i18nT('library.api.undoTitleChangeFailed', { defaultValue: 'Could not undo the title change' }),
  );
}

export async function fetchLibraryV2ArtistHistory(
  artistId: number,
  limit = 50,
): Promise<LibraryV2HistoryEntry[]> {
  const payload = await lib2Json<Ok & { history?: LibraryV2HistoryEntry[] }>(
    apiClient.get(`library/v2/artists/${artistId}/history`, { searchParams: { limit } }),
    i18nT('library.api.historyFailed', { defaultValue: 'History failed' }),
  );
  return payload.history ?? [];
}

/** §52.9: the merged search→grab→quality→quarantine→import pipeline for one
 * track, including attempts that never produced a `lib2_track_files` row. */
export async function fetchLibraryV2TrackHistory(
  trackId: number,
): Promise<LibraryV2HistoryEntry[]> {
  const payload = await lib2Json<Ok & { history?: LibraryV2HistoryEntry[] }>(
    apiClient.get(`library/v2/tracks/${trackId}/history`),
    i18nT('library.api.historyFailed', { defaultValue: 'History failed' }),
  );
  return payload.history ?? [];
}

/** §52.9 album branch: same merged resolver as artist/track history, scoped
 * to just this release. */
export async function fetchLibraryV2AlbumHistory(
  albumId: number,
  limit = 50,
): Promise<LibraryV2HistoryEntry[]> {
  const payload = await lib2Json<Ok & { history?: LibraryV2HistoryEntry[] }>(
    apiClient.get(`library/v2/albums/${albumId}/history`, { searchParams: { limit } }),
    i18nT('library.api.historyFailed', { defaultValue: 'History failed' }),
  );
  return payload.history ?? [];
}

export interface LibraryV2TagDiffField {
  field: string;
  file_value: unknown;
  db_value: unknown;
  changed: boolean;
  /** True when `db_value` is a value someone set by hand. It wins by default;
   *  the preview offers it as a choice rather than deciding for them. */
  manual?: boolean;
  /** What the catalogue would have written instead. Present only alongside
   *  `manual` — there is nothing to choose between otherwise. */
  provider_value?: string;
  /** The key `overwrite_manual` looks up. Neither `field` (a display label)
   *  nor the tag name is that key, so the row carries it rather than making
   *  the client keep its own copy of the mapping. */
  manual_key?: string;
  /** Why re-tag leaves this row alone. `version_word`: the file's title is the
   *  library's plus a version qualifier like "(Instrumental)" (#2549). */
  reason?: 'version_word';
}

export interface LibraryV2TagPreviewTrack {
  track_id: number;
  title: string | null;
  track_number: number | null;
  album_id: number;
  album_title: string | null;
  album_type: string | null;
  file_path: string | null;
  diff: LibraryV2TagDiffField[];
  /** Rows re-tag keeps as they are on purpose, each with its `reason`. */
  kept?: LibraryV2TagDiffField[];
  has_changes: boolean;
  /** Whether any changing field on this track is hand-set. */
  has_manual_conflict?: boolean;
  protected?: boolean;
  error?: string;
}

export interface LibraryV2RetagPolicy {
  mode: 'overwrite' | 'fill_missing';
  cover_art: 'replace' | 'fill_missing' | 'skip';
  lyrics: 'fetch' | 'skip';
  source: string;
}

export async function fetchLibraryV2TagPreview(
  entity: 'artists' | 'albums',
  id: number,
  depth: 'light' | 'full' = 'light',
  policy?: LibraryV2RetagPolicy,
): Promise<{
  tracks: LibraryV2TagPreviewTrack[];
  changed_count: number;
  truncated: boolean;
  refresh?: { refreshed: number; unavailable?: number; errors: unknown[] } | null;
  /** the active media server, for Write Tags' "Sync to Plex/Jellyfin" */
  server_type: string | null;
}> {
  const payload = await lib2Json<
    Ok & {
      tracks?: LibraryV2TagPreviewTrack[];
      changed_count?: number;
      truncated?: boolean;
      refresh?: { refreshed: number; unavailable?: number; errors: unknown[] } | null;
      server_type?: string | null;
    }
  >(
    apiClient.get(
      `library/v2/${entity}/${id}/tag-preview?${new URLSearchParams({ depth, ...policy })}`,
      { timeout: 120_000 },
    ),
    i18nT('library.api.tagPreviewFailed', { defaultValue: 'Tag preview failed' }),
  );
  return {
    tracks: payload.tracks ?? [],
    changed_count: payload.changed_count ?? 0,
    truncated: payload.truncated ?? false,
    refresh: payload.refresh,
    server_type: payload.server_type ?? null,
  };
}

export async function writeLibraryV2Tags(
  trackIds: number[],
  embedCover = true,
  /** The hand-set fields the user released back to the catalogue, as
   *  [track_id, field] pairs. Omitted, every hand-set value is kept — which is
   *  the rule everywhere else in Library v2. */
  overwriteManual: [number, string][] = [],
  policy?: LibraryV2RetagPolicy,
  /** G15-5: push the written values to Plex / scan Jellyfin, as 3.6.1 did */
  syncToServer = false,
): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post('library/v2/tags/write', {
      json: {
        track_ids: trackIds,
        embed_cover: embedCover,
        ...(syncToServer ? { sync_to_server: true } : {}),
        ...policy,
        ...(overwriteManual.length ? { overwrite_manual: overwriteManual } : {}),
      },
    }),
    i18nT('library.api.writeTagsFailed', { defaultValue: 'Write tags failed' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.tagWriterNoJobId', { defaultValue: 'Tag writer did not return a job id' }),
    );
  return payload.job_id;
}

/** iss27-02: the "N tag gaps" click — re-fetches the track's album metadata
 *  from providers (best-effort) before writing tags, so a field the
 *  catalogue never had a chance to get (not just one it already had). */
export async function fillLibraryV2TagGaps(trackId: number): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post(`library/v2/tracks/${trackId}/fill-tag-gaps`, { json: {} }),
    i18nT('library.api.fillTagGapsFailed', { defaultValue: 'Fill tag gaps failed' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.fillTagGapsNoJobId', {
        defaultValue: 'Fill tag gaps did not return a job id',
      }),
    );
  return payload.job_id;
}

export interface LibraryV2DuplicateSide {
  track_id: number;
  album_title: string | null;
  monitored: boolean;
  file: {
    path: string;
    format: string | null;
    bitrate: number | null;
    sample_rate: number | null;
    bit_depth: number | null;
  } | null;
  /** Media-server playlists that point at this version; removing its file
   *  drops it from them. Empty without a connected server. */
  playlists?: string[];
}

export interface LibraryV2DuplicatePair {
  title: string | null;
  single: LibraryV2DuplicateSide;
  album: LibraryV2DuplicateSide;
}

/** Re-home every file link onto the other track of a validated duplicate pair.
 *  Files on disk are untouched (run Rename/Reorganize afterwards); the now
 *  fileless source is unmonitored so it is not immediately re-downloaded. */
export async function moveLibraryV2TrackFile(
  fromTrackId: number,
  toTrackId: number,
): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/tracks/${fromTrackId}/move-file`, {
      json: { to_track_id: toTrackId },
    }),
    i18nT('library.api.moveFailed', { defaultValue: 'Move failed' }),
  );
}

/** Unlink a duplicate pair: the single stops pointing at the album version
 *  (it becomes its own canonical recording again). */
export async function unlinkLibraryV2Duplicate(trackId: number): Promise<void> {
  await lib2Json(
    apiClient.post(`library/v2/tracks/${trackId}/canonical`, {
      json: { canonical_track_id: null },
    }),
    i18nT('library.api.unlinkFailed', { defaultValue: 'Unlink failed' }),
  );
}

export async function fetchLibraryV2Duplicates(
  artistId: number,
): Promise<LibraryV2DuplicatePair[]> {
  const payload = await lib2Json<Ok & { pairs?: LibraryV2DuplicatePair[] }>(
    apiClient.get(`library/v2/artists/${artistId}/duplicates`),
    i18nT('library.api.duplicatesFailed', { defaultValue: 'Duplicates failed' }),
  );
  return payload.pairs ?? [];
}

/** Trigger a repair job (Stats → Repair jobs) immediately. Artist scope uses
 *  the lib2 id so the server can derive an exact file allowlist. */
export async function runRepairJob(
  jobId: string,
  artist?: { id: number; name: string },
): Promise<void> {
  const payload = await readJson<{ success?: boolean; error?: string }>(
    apiClient.post(`repair/jobs/${jobId}/run`, {
      json: artist ? { artist_id: artist.id, artist_name: artist.name } : {},
    }),
  );
  if (payload.error) throw new Error(payload.error);
}

/** Heal the unmapped-native-artist backlog: resolve featured/wishlist/
 *  discography artists (no legacy row) by name — id + artwork — and split true
 *  collaboration names into their real components. Returns a job id to poll via
 *  fetchLibraryV2JobStatus; the result carries `{scanned, matched, split,
 *  unmatched}`. */
export async function reconcileUnmappedArtists(): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post('library/v2/maintenance/reconcile-unmapped-artists', { json: {} }),
    i18nT('library.api.reconcileFailed', { defaultValue: 'Reconcile failed' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.reconcileNoJobId', { defaultValue: 'Reconcile did not return a job id' }),
    );
  return payload.job_id;
}

/** Re-assert the wanted projection into the Wishlist (§69.1): re-add
 *  monitored+missing tracks whose Wishlist entry was downloaded/cleared/aged
 *  away and prune no-longer-wanted entries. Returns a job id to poll via
 *  fetchLibraryV2JobStatus; the result carries `{scanned, wanted, wishlisted,
 *  mirrored}`. */
export async function reconcileWishlist(): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post('library/v2/maintenance/reconcile-wishlist', { json: {} }),
    i18nT('library.api.reconcileFailed', { defaultValue: 'Reconcile failed' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.reconcileNoJobId', { defaultValue: 'Reconcile did not return a job id' }),
    );
  return payload.job_id;
}

export async function startLibraryV2UpgradeScan(): Promise<string> {
  // iss29-C02: same 409-is-not-an-error contract as `refreshLibraryV2` — the
  // global Automatic Search is exactly the button two tabs are most likely to
  // press at once, and the server hands back the running job's id.
  const payload = await readJson<{ success: boolean; job_id?: string; error?: string }>(
    apiClient.post('library/v2/upgrade-scan', { json: {}, throwHttpErrors: false }),
  );
  if (!payload.job_id)
    throw new Error(
      payload.error ||
        i18nT('library.api.upgradeScanFailed', { defaultValue: 'Upgrade scan failed' }),
    );
  return payload.job_id;
}

/** Pull this artist's mapped media-server contributions through the shared scanner. */
export async function startLibraryV2ArtistServerSync(id: number): Promise<string> {
  const payload = await readJson<{ success: boolean; job_id?: string; error?: string }>(
    apiClient.post(`library/v2/artists/${id}/sync`, { json: {}, throwHttpErrors: false }),
  );
  if (!payload.job_id)
    throw new Error(
      payload.error ||
        i18nT('library.api.mediaServerSyncFailed', { defaultValue: 'Media-server sync failed' }),
    );
  return payload.job_id;
}

/** Lidarr-style scoped Automatic Search (deep-dive C1): searches missing
 *  tracks AND, if the quality profile allows it, upgrades — for exactly this
 *  artist/album/track, never the whole wishlist. Replaces the client-side
 *  best-pick heuristic (A4) and the mislabeled album-row global search (A3).
 *  Returns a job id to poll via fetchLibraryV2JobStatus; the job's `result`
 *  carries `{checked, queued, searching, batch_id}`. */
export async function startLibraryV2ScopedSearch(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
): Promise<string> {
  const payload = await readJson<{ success: boolean; job_id?: string; error?: string }>(
    apiClient.post(`library/v2/${entity}/${id}/search`, {
      json: {},
      throwHttpErrors: false,
    }),
  );
  // 409 means this exact scoped job is already running. The server returns
  // its job id so another tab/remount attaches to it instead of showing an
  // error while the real search continues.
  if (!payload.job_id)
    throw new Error(
      payload.error ||
        i18nT('library.api.searchNoJobId', { defaultValue: 'Search did not return a job id' }),
    );
  return payload.job_id;
}

/** Enhance Quality: the files of an artist/album its profile would still
 *  upgrade, monitored or not. ``targetProfileId`` asks what that profile
 *  would upgrade instead of each track's own ("upgrade to"). */
export function libraryV2EnhanceQueryOptions(
  entity: 'artists' | 'albums',
  id: number,
  targetProfileId: number | null = null,
) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'enhance', entity, id, targetProfileId ?? 'own'],
    queryFn: () =>
      lib2Json<Ok & { tracks: LibraryV2EnhanceTrack[] }>(
        apiClient.get(`library/v2/${entity}/${id}/enhance`, {
          searchParams: targetProfileId != null ? { quality_profile_id: targetProfileId } : {},
        }),
        i18nT('library.api.loadQualityUpgradesFailed', {
          defaultValue: 'Failed to load quality upgrades',
        }),
      ),
  });
}

/** Monitor the picked tracks for upgrade and start their scoped search; the
 *  job id polls like `startLibraryV2ScopedSearch`'s (a 409 hands back the
 *  running search). */
export async function startLibraryV2Enhance(
  entity: 'artists' | 'albums',
  id: number,
  trackIds: number[],
  targetProfileId: number | null = null,
): Promise<string> {
  const payload = await readJson<{ success: boolean; job_id?: string; error?: string }>(
    apiClient.post(`library/v2/${entity}/${id}/enhance`, {
      json:
        targetProfileId != null
          ? { track_ids: trackIds, quality_profile_id: targetProfileId }
          : { track_ids: trackIds },
      throwHttpErrors: false,
    }),
  );
  if (!payload.job_id)
    throw new Error(
      payload.error ||
        i18nT('library.api.enhanceNoJobId', { defaultValue: 'Enhance did not return a job id' }),
    );
  return payload.job_id;
}

/** §73/I6: live download-queue status for this scope's tracks — a plain GET,
 *  never throws on its own absence of data (see queryOptions below, which
 *  swallows fetch errors so the badge is a pure overlay, never blocking). */
export async function fetchLibraryV2QueueStatus(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
): Promise<LibraryV2QueueStatusResponse> {
  return readJson<LibraryV2QueueStatusResponse>(
    apiClient.get(`library/v2/${entity}/${id}/queue-status`),
  );
}

export function libraryV2QueueStatusQueryOptions(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'queue-status', entity, id],
    queryFn: () => fetchLibraryV2QueueStatus(entity, id),
    enabled: id > 0,
    // brisk while something is in flight, a slow heartbeat on an idle page
    refetchInterval: (query) =>
      Object.keys(query.state.data?.tracks ?? {}).length > 0 ? 3000 : 15000,
    // A nice-to-have overlay must never surface as a page error or a
    // console-visible failure — callers read `.data?.tracks ?? {}` and treat
    // "no data yet" the same as "nothing in flight."
    retry: false,
    throwOnError: false,
  });
}

/** Analyze an album's files and write track+album ReplayGain tags. Returns a
 *  job id to poll via fetchLibraryV2JobStatus (legacy Enrich→ReplayGain). */
export async function startLibraryV2AlbumReplayGain(albumId: number): Promise<string> {
  const payload = await lib2Json<Ok & { job_id?: string }>(
    apiClient.post(`library/v2/albums/${albumId}/replaygain`, { json: {} }),
    i18nT('library.api.replayGainAnalysisFailed', { defaultValue: 'ReplayGain analysis failed' }),
  );
  if (!payload.job_id)
    throw new Error(
      i18nT('library.api.replayGainNoJobId', {
        defaultValue: 'ReplayGain did not return a job id',
      }),
    );
  return payload.job_id;
}

/** #2594: stop wanting the album's songs you don't have. each is un-hearted
 *  as your own choice; the album's heart takes them back. returns how many */
export async function unwantLibraryV2AlbumMissing(albumId: number): Promise<number> {
  const payload = await lib2Json<Ok & { unwanted?: number }>(
    apiClient.post(`library/v2/albums/${albumId}/unwant-missing`, { json: {} }),
    i18nT('library.api.changeWantedFailed', { defaultValue: "Couldn't change what's wanted" }),
  );
  return payload.unwanted ?? 0;
}

/** Analyze one track and write its track-level ReplayGain tags (synchronous).
 *  Returns the track gain in dB. */
export async function analyzeLibraryV2TrackReplayGain(trackId: number): Promise<number | null> {
  const payload = await lib2Json<Ok & { track_gain_db?: number | null }>(
    apiClient.post(`library/v2/tracks/${trackId}/replaygain`, { json: {} }),
    i18nT('library.api.replayGainAnalysisFailed', { defaultValue: 'ReplayGain analysis failed' }),
  );
  return payload.track_gain_db ?? null;
}

/** Fetch + write lyrics for one track from LRClib (synchronous) — the "LR"
 *  badge's missing→click path (deep-dive B3). */
export async function fetchLibraryV2TrackLyrics(trackId: number): Promise<void> {
  await lib2Json<Ok & { fetched?: boolean }>(
    apiClient.post(`library/v2/tracks/${trackId}/fetch-lyrics`, { json: {} }),
    i18nT('library.api.lyricsFetchFailed', { defaultValue: 'Lyrics fetch failed' }),
  );
}

export interface LibraryV2GenerateLyricsResult {
  synced?: string;
  lrc_path?: string;
  embedded?: boolean;
  already_exists?: boolean;
  source?: string;
  model?: string;
}

/** Generate synced .lrc lyrics locally with faster-whisper and embed them (#2427). */
export async function generateLibraryV2TrackLyrics(
  trackId: number,
  options: { overwrite?: boolean; model?: string; language?: string } = {},
): Promise<LibraryV2GenerateLyricsResult> {
  const payload = await lib2Json<Ok & LibraryV2GenerateLyricsResult>(
    apiClient.post(`library/v2/tracks/${trackId}/generate-lyrics`, {
      json: options,
      timeout: 300_000,
    }),
    i18nT('library.api.whisperLyricsFailed', { defaultValue: 'Whisper lyrics generation failed' }),
  );
  return {
    synced: payload.synced,
    lrc_path: payload.lrc_path,
    embedded: payload.embedded,
    already_exists: payload.already_exists,
    source: payload.source,
    model: payload.model,
  };
}

/** Re-query one metadata provider for one entity (legacy Enrich parity, §44).
 *  Delegates to the same per-provider worker the legacy Enhanced View's
 *  Enrich dropdown uses, then resyncs the refreshed fields onto the lib2 row. */
export async function enrichLibraryV2Entity(
  entity: 'artists' | 'albums' | 'tracks',
  id: number,
  service: string,
): Promise<{ message?: string; resynced: boolean }> {
  const payload = await readJson<{
    success: boolean;
    message?: string;
    error?: string;
    resynced: boolean;
  }>(apiClient.post(`library/v2/${entity}/${id}/enrich`, { json: { service } }));
  if (!payload.success)
    throw new Error(
      payload.error ||
        payload.message ||
        i18nT('library.api.enrichmentFailed', { defaultValue: 'Enrichment failed' }),
    );
  return { message: payload.message, resynced: payload.resynced };
}

/** Preview current-vs-proposed file paths for one lib2 album, without moving
 *  anything (docs §50). */
export async function previewLibraryV2AlbumReorganize(
  albumId: number,
  _options: Record<string, never> = {},
): Promise<LibraryV2ReorganizePreview> {
  return lib2Json<LibraryV2ReorganizePreview & { error?: string }>(
    apiClient.post(`library/v2/albums/${albumId}/reorganize/preview`, {
      // The plan comes from the catalogue, so the body names no source and no
      // mode. The long timeout stays: it was needed for a cold provider lookup
      // that no longer happens, and a big album is still a lot of path work.
      json: {},
      timeout: 120_000,
    }),
    i18nT('library.api.reorganizePreviewFailed', { defaultValue: 'Reorganize preview failed' }),
  );
}

/** #2141: how many files of each album Preview rename would move. */
export interface LibraryV2RenameCheck {
  /** false while organizing is off, the template doesn't render, or for a non-admin */
  enabled: boolean;
  /** album id: files there that aren't where the template puts them */
  albums: Record<string, number>;
  /** the tracks those files belong to */
  tracks: number[];
}

interface RenameCheckSlice extends Ok, LibraryV2RenameCheck {
  next: number | null;
}

/** kept apart from LIBRARY_V2_QUERY_KEY: every library write invalidates that,
 *  and this plans every album of the artist. a reorganize refreshes it. */
export const RENAME_CHECK_QUERY_KEY = ['library-v2-rename-check'] as const;

/** the server plans in time-bounded slices; walk them all */
export async function fetchLibraryV2ArtistRenameCheck(
  artistId: number,
  signal?: AbortSignal,
): Promise<LibraryV2RenameCheck> {
  const out: LibraryV2RenameCheck = { enabled: true, albums: {}, tracks: [] };
  let start: number | null = 0;
  // a slice plans at least one album, so this ends; the cap is a backstop
  for (let slice = 0; start !== null && slice < 1000; slice += 1) {
    const page: RenameCheckSlice = await lib2Json<RenameCheckSlice>(
      apiClient.get(`library/v2/artists/${artistId}/rename-check`, {
        searchParams: { start },
        signal,
        timeout: 60_000,
      }),
      i18nT('library.api.renameCheckFailed', { defaultValue: 'Rename check failed' }),
    );
    if (!page.enabled) return { enabled: false, albums: {}, tracks: [] };
    Object.assign(out.albums, page.albums);
    out.tracks.push(...page.tracks);
    start = page.next;
  }
  return out;
}

export function libraryV2ArtistRenameCheckQueryOptions(artistId: number) {
  return queryOptions({
    queryKey: [...RENAME_CHECK_QUERY_KEY, artistId],
    queryFn: ({ signal }) => fetchLibraryV2ArtistRenameCheck(artistId, signal),
    enabled: artistId > 0,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
    retry: false,
  });
}

/** Enqueue one lib2 album for reorganize — returns immediately, the queue
 *  worker processes items FIFO (docs §50). */
export async function applyLibraryV2AlbumReorganize(
  albumId: number,
  // `options` is kept as an empty-object parameter rather than dropped: the
  // artist-wide variant still takes one, and the two call sites read alike.
  _options: Record<string, never> = {},
): Promise<{ queued: boolean; queueId?: string; reason?: string }> {
  const payload = await lib2Json<Ok & { queued?: boolean; queue_id?: string; reason?: string }>(
    apiClient.post(`library/v2/albums/${albumId}/reorganize`, { json: {} }),
    i18nT('library.api.reorganizeFailed', { defaultValue: 'Reorganize failed' }),
  );
  return { queued: Boolean(payload.queued), queueId: payload.queue_id, reason: payload.reason };
}

/** Enqueue every album of one lib2 artist for reorganize (docs §50). Same
 *  source/mode pick applied to every album — no per-album overrides. */
export async function applyLibraryV2ArtistReorganizeAll(
  artistId: number,
  options: { source?: string | null; mode?: 'api' | 'tags' } = {},
): Promise<{ enqueued: number; alreadyQueued: number; totalAlbums: number }> {
  const payload = await lib2Json<
    Ok & { enqueued?: number; already_queued?: number; total_albums?: number }
  >(
    apiClient.post(`library/v2/artists/${artistId}/reorganize-all`, {
      json: { source: options.source ?? null, mode: options.mode ?? 'api' },
    }),
    i18nT('library.api.reorganizeAllFailed', { defaultValue: 'Reorganize-all failed' }),
  );
  return {
    enqueued: payload.enqueued ?? 0,
    alreadyQueued: payload.already_queued ?? 0,
    totalAlbums: payload.total_albums ?? 0,
  };
}

interface RawReorganizeQueueItem {
  queue_id: string;
  album_id: string;
  album_title: string;
  artist_name: string;
  status: LibraryV2ReorganizeQueueItem['status'];
  result_status: string | null;
  current_track: string | null;
  progress_total: number;
  progress_processed: number;
  finished_at: number | null;
}

function normalizeReorganizeQueueItem(raw: RawReorganizeQueueItem): LibraryV2ReorganizeQueueItem {
  return {
    queueId: raw.queue_id,
    albumId: raw.album_id,
    albumTitle: raw.album_title,
    artistName: raw.artist_name,
    status: raw.status,
    resultStatus: raw.result_status ?? null,
    currentTrack: raw.current_track ?? null,
    progressTotal: raw.progress_total ?? 0,
    progressProcessed: raw.progress_processed ?? 0,
    finishedAt: raw.finished_at ?? null,
  };
}

/** Snapshot of the (legacy, shared) reorganize queue — the lib2 Reorganize
 *  modals poll this so an enqueued move has visible live status instead of
 *  being fire-and-forget (deep-dive G7). Same endpoint the legacy Enhanced
 *  View's status panel uses; album/artist ids in items are LEGACY ids
 *  (the lib2→legacy reorganize bridge, docs §50), so lib2 callers match by
 *  `queueId` (per-album apply) or `artistName` (best-effort for the
 *  artist-wide bulk apply, which doesn't get per-item ids back). */
export async function fetchLibraryV2ReorganizeQueueSnapshot(): Promise<LibraryV2ReorganizeQueueSnapshot> {
  const payload = await lib2Json<
    Ok & {
      active?: RawReorganizeQueueItem | null;
      queued?: RawReorganizeQueueItem[];
      recent?: RawReorganizeQueueItem[];
    }
  >(
    apiClient.get('library/reorganize/queue'),
    i18nT('library.api.loadReorganizeQueueFailed', {
      defaultValue: 'Failed to load the reorganize queue',
    }),
  );
  return {
    active: payload.active ? normalizeReorganizeQueueItem(payload.active) : null,
    queued: (payload.queued ?? []).map(normalizeReorganizeQueueItem),
    recent: (payload.recent ?? []).map(normalizeReorganizeQueueItem),
  };
}

/** Candidate cover-art images for an album, for the art picker (docs §49). */
export async function fetchLibraryV2AlbumArtOptions(
  albumId: number,
  options: { refresh?: boolean } = {},
): Promise<LibraryV2ArtCandidate[]> {
  const params = new URLSearchParams();
  if (options.refresh) params.set('refresh', '1');
  const payload = await lib2Json<Ok & { candidates: LibraryV2ArtCandidate[] }>(
    apiClient.get(`library/v2/albums/${albumId}/art-options`, {
      searchParams: params,
      // iss27-03: the backend fans out to ~7 providers under its own bounded
      // budget (core.metadata.artist_image._CANDIDATE_GATHER_TIMEOUT_S) —
      // ky's 10s default was tighter than that budget plus network/JSON
      // overhead, so a fully-successful backend answer could still arrive
      // after the client had already given up and blanked the picker.
      timeout: 20_000,
    }),
    i18nT('library.api.loadCoverArtOptionsFailed', {
      defaultValue: 'Failed to load cover art options',
    }),
  );
  return payload.candidates;
}

/** Apply a cover chosen in the picker (docs §49). Pins the choice so a later
 *  refresh won't clobber it; returns the local artwork URL to re-render. */
/** What an applied cover or photo reached beyond SoulSync (3.6.1 said so). */
export interface ArtApplyOutcome {
  image_url: string;
  server_updated?: boolean;
  cover_written?: boolean;
  disk_written?: boolean;
  disk_skipped?: string | null;
  embed_warning?: string;
}

type ArtApplyPayload = Partial<ArtApplyOutcome> & { success: boolean; error?: string };

export async function applyLibraryV2AlbumArt(
  albumId: number,
  url: string,
): Promise<ArtApplyOutcome> {
  const payload = await readJson<ArtApplyPayload>(
    apiClient.post(`library/v2/albums/${albumId}/art`, {
      json: { url },
      // dd28-01: the apply path is strictly slower than the art-options GET it
      // follows — a bounded remote download (up to 5 revalidated redirect hops
      // at (3.05, 15)s each), two optimize=True JPEG encodes, a DB write and
      // the per-entity artwork build lock. ky's 10s default aborted the client
      // while the server went on to finish the change, surfacing a raw ky
      // error over an apply that had actually succeeded.
      timeout: 45_000,
    }),
  );
  if (!payload.success || !payload.image_url) {
    throw new Error(
      payload.error ||
        i18nT('library.api.applyCoverArtFailed', { defaultValue: 'Failed to apply cover art' }),
    );
  }
  return { ...payload, image_url: payload.image_url };
}

/** Stop overriding an album cover. The current image remains until the next
 * artwork rebuild/server refresh supplies the baseline again. */
export async function releaseLibraryV2AlbumArt(albumId: number): Promise<void> {
  await lib2Json(
    apiClient.delete(`library/v2/albums/${albumId}/art`),
    i18nT('library.api.releaseCoverArtFailed', { defaultValue: 'Failed to release cover art' }),
  );
}

/** Candidate photos for an artist, for the image picker (deep-dive A9). */
export async function fetchLibraryV2ArtistArtOptions(
  artistId: number,
  options: { refresh?: boolean } = {},
): Promise<LibraryV2ArtCandidate[]> {
  const params = new URLSearchParams();
  if (options.refresh) params.set('refresh', '1');
  const payload = await lib2Json<Ok & { candidates: LibraryV2ArtCandidate[] }>(
    apiClient.get(`library/v2/artists/${artistId}/art-options`, {
      searchParams: params,
      // iss27-03: see the matching comment on fetchLibraryV2AlbumArtOptions.
      timeout: 20_000,
    }),
    i18nT('library.api.loadPhotoOptionsFailed', { defaultValue: 'Failed to load photo options' }),
  );
  return payload.candidates;
}

/** Apply a photo chosen in the picker (deep-dive A9). Pins the choice so a
 *  later refresh won't clobber it; returns the local artwork URL to re-render. */
export async function applyLibraryV2ArtistArt(
  artistId: number,
  url: string,
): Promise<ArtApplyOutcome> {
  const payload = await readJson<ArtApplyPayload>(
    apiClient.post(`library/v2/artists/${artistId}/art`, {
      json: { url },
      // dd28-01: see the matching comment on applyLibraryV2AlbumArt.
      timeout: 45_000,
    }),
  );
  if (!payload.success || !payload.image_url) {
    throw new Error(
      payload.error ||
        i18nT('library.api.applyPhotoFailed', { defaultValue: 'Failed to apply photo' }),
    );
  }
  return { ...payload, image_url: payload.image_url };
}

/** Stop overriding an artist photo and follow automatic/server artwork again. */
export async function releaseLibraryV2ArtistArt(artistId: number): Promise<void> {
  await lib2Json(
    apiClient.delete(`library/v2/artists/${artistId}/art`),
    i18nT('library.api.releaseArtistPhotoFailed', {
      defaultValue: 'Failed to release artist photo',
    }),
  );
}

export async function fetchLibraryV2JobStatus(jobId?: string): Promise<LibraryV2JobState> {
  const params = new URLSearchParams();
  if (jobId) params.set('job_id', jobId);
  return readJson<LibraryV2JobState>(
    apiClient.get('library/v2/jobs/status', { searchParams: params }),
  );
}

export async function fetchLibraryV2Track(trackId: number): Promise<LibraryV2Track> {
  const payload = await readJson<TrackResponse>(apiClient.get(`library/v2/tracks/${trackId}`));
  if (!payload.success || !payload.track)
    throw new Error(
      payload.error || i18nT('library.api.trackNotFound', { defaultValue: 'Track not found' }),
    );
  return payload.track;
}

/** The import endpoint's `already_completed` refusal, told apart from every
 *  other failure so the caller can offer the `force` the message names.
 *  Without this the one affordance an empty library has — the Import tile —
 *  is a button that reports a remedy the UI has no way to send. */
export class LibraryV2ImportAlreadyCompletedError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'LibraryV2ImportAlreadyCompletedError';
  }
}

/** True when a thrown error is the endpoint's `already_completed` refusal —
 *  either raised below, or surfaced by ky as an HTTPError whose pre-parsed
 *  body carries the code (a 409 rejects before `readJson` sees the payload). */
export function isLibraryV2ImportAlreadyCompleted(error: unknown): boolean {
  if (error instanceof LibraryV2ImportAlreadyCompletedError) return true;
  const data = (error as { data?: unknown } | null)?.data;
  return (
    typeof data === 'object' &&
    data !== null &&
    (data as { code?: unknown }).code === 'already_completed'
  );
}

export async function startLibraryV2Import(reset = false, force = false): Promise<void> {
  const payload = await readJson<{ success: boolean; error?: string; code?: string }>(
    apiClient.post('library/v2/import', { json: { reset, force } }),
  );
  if (!payload.success) {
    const message =
      payload.error ||
      i18nT('library.api.startImportFailed', { defaultValue: 'Failed to start import' });
    if (payload.code === 'already_completed') {
      throw new LibraryV2ImportAlreadyCompletedError(message);
    }
    throw new Error(message);
  }
}

export async function fetchLibraryV2ImportStatus(): Promise<LibraryV2ImportState> {
  return readJson<LibraryV2ImportState>(apiClient.get('library/v2/import/status'));
}

/** UI-03: the slowest and fastest we watch a migration that reported `failed`
 * but is still being retried by the server. */
export const MIGRATION_RETRY_MIN_POLL_MS = 5_000;
export const MIGRATION_RETRY_MAX_POLL_MS = 60_000;

export function libraryV2ImportStatusQueryOptions(refetchIntervalMs = 1000) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'import-status'],
    queryFn: fetchLibraryV2ImportStatus,
    /**
     * iss29-A03: `running` is the IN-PROCESS flag, and only the manual Import
     * button ever sets it. The autostart bootstrap — the one an upgrading
     * installation actually runs — never touches it, and `bootstrap.status` is
     * its only descriptor. Polling on `running` alone meant the first status
     * fetch saw `bootstrap.status === 'running'`, React Query stopped the
     * timer, and the predicate was only re-evaluated after a fetch that would
     * now never happen (`refetchOnWindowFocus` is globally false). The page sat
     * on the same percentage for the entire migration.
     */
    refetchInterval: (query) => {
      const state = query.state.data;
      if (!state) return false;
      if (
        state.running ||
        state.artwork_cache?.running ||
        state.bootstrap?.status === 'running' ||
        state.bootstrap?.status === 'pending'
      ) {
        return refetchIntervalMs;
      }
      /**
       * UI-03: `failed` is NOT terminal for the automatic migration. The
       * server loop keeps retrying it with backoff, but returning `false` here
       * stopped the timer — and with `refetchOnWindowFocus` globally off,
       * nothing was ever going to fetch again. The page sat on the failure
       * forever while the server migrated (or finished) behind it, showing
       * "It retries on its own" next to a retry the user could not observe,
       * which invites a manual import while the automatic one holds the lock.
       *
       * Keep watching, slowly: the retry is on a 30s-to-30min backoff, so a
       * one-second poll would be pure noise. This backs off in the same
       * direction the server does, and the first `running`/`done` answer puts
       * the query back on the live interval above.
       */
      if (state.bootstrap?.status === 'failed') {
        return Math.min(
          MIGRATION_RETRY_MAX_POLL_MS,
          Math.max(
            MIGRATION_RETRY_MIN_POLL_MS,
            refetchIntervalMs * 2 ** Math.min(query.state.dataUpdateCount, 8),
          ),
        );
      }
      return false;
    },
  });
}

export type LibraryScopeOption = {
  id: string;
  name: string;
  root?: string | null;
  files?: number;
};

export type LibraryScopes = {
  /** false unless the caller is an admin AND more than one directory exists */
  switchable: boolean;
  /** anything to tell apart at all: some profile keeps a library of its own */
  separated: boolean;
  current: string;
  currentName: string;
  /** where a download started now would land */
  target: string;
  targetName: string;
  options: LibraryScopeOption[];
};

const NO_SCOPES: LibraryScopes = {
  switchable: false,
  separated: false,
  current: 'shared',
  currentName: i18nT('library.api.sharedLibrary', { defaultValue: 'Shared library' }),
  target: 'shared',
  targetName: i18nT('library.api.sharedLibrary', { defaultValue: 'Shared library' }),
  options: [],
};

async function fetchLibraryScopes(signal?: AbortSignal): Promise<LibraryScopes> {
  // with a signal the shared GET dedupe never replays an answer from before a switch
  const res = await fetch('/api/library/v2/scopes', { signal });
  // a server error is retried, not remembered as "one library"
  if (res.status >= 500) {
    throw new Error(
      i18nT('library.api.scopesFailed', {
        defaultValue: 'Library scopes failed ({{status}})',
        status: res.status,
      }),
    );
  }
  if (!res.ok) return NO_SCOPES;
  const data = await res.json();
  const text = (value: unknown, fallback: string) =>
    typeof value === 'string' && value ? value : fallback;
  return {
    switchable: data?.switchable === true,
    separated: data?.separated === true,
    current: text(data?.current, 'shared'),
    currentName: text(
      data?.current_name,
      i18nT('library.api.sharedLibrary', { defaultValue: 'Shared library' }),
    ),
    target: text(data?.target, 'shared'),
    targetName: text(
      data?.target_name,
      i18nT('library.api.sharedLibrary', { defaultValue: 'Shared library' }),
    ),
    options: Array.isArray(data?.options) ? data.options : [],
  };
}

export function libraryScopesQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'scopes'],
    queryFn: ({ signal }) => fetchLibraryScopes(signal),
  });
}

export function libraryV2EnabledQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'enabled'],
    queryFn: fetchLibraryV2Enabled,
  });
}

/** #2548: the next page after this one, or none at the end */
export function nextListPage(last: {
  pagination?: LibraryV2Pagination | null;
}): number | undefined {
  const p = last.pagination;
  return p?.has_next ? p.page + 1 : undefined;
}

/** #2548: the page before the window's first one, or none at the top */
export function previousListPage(first: {
  pagination?: LibraryV2Pagination | null;
}): number | undefined {
  const p = first.pagination;
  return p?.has_prev && p.page > 1 ? p.page - 1 : undefined;
}

/** a scrolling list keeps this many pages (6 x 75 = 450 rows). past it the
 *  far end is dropped and loads again when you scroll back to it, so the dom
 *  stays bounded and a refresh asks for 6 pages at most, not every page you
 *  scrolled past one after another */
export const LIST_WINDOW_PAGES = 6;

/** the window shared by every scrolling list */
export const LIST_WINDOW = {
  maxPages: LIST_WINDOW_PAGES,
  // fresh a minute: the trip to an artist and back shows the same window
  // without asking for it again
  staleTime: 60_000,
  // and kept half an hour, so the scroll it comes back to still fits
  gcTime: 30 * 60_000,
} as const;

type ArtistsListSearch = Pick<LibraryV2Search, 'q' | 'sort' | 'monitored'> & {
  includeSize?: boolean;
} & LibraryV2ListFilters;

/** #2548: the artists list, one page at a time as the user scrolls. same
 *  endpoint and page size as before, only the next page is asked for */
export function libraryV2ArtistsListQueryOptions(search: ArtistsListSearch) {
  const keyOf = (page: number) => [
    ...LIBRARY_V2_QUERY_KEY,
    'artists',
    search.q,
    search.sort,
    search.monitored,
    page,
    Boolean(search.includeSize),
    search.letter ?? 'all',
    search.source ?? '',
    search.quality === 'upgradable' ? 'upgradable' : '',
    Boolean(search.includeUpgradable),
    search.review ?? '',
    search.dir ?? '',
    search.completion ?? '',
    search.missingMin ?? '',
    search.missingMax ?? '',
    search.pctMin ?? '',
    search.pctMax ?? '',
    search.credit ?? '',
  ];
  const firstKey = keyOf(1);
  return infiniteQueryOptions({
    queryKey: [...firstKey.slice(0, 5), 'scroll', ...firstKey.slice(6)],
    initialPageParam: 1,
    queryFn: async ({ pageParam }) => {
      const data = await fetchLibraryV2Artists({ ...search, page: pageParam });
      if (pageParam === 1) rememberPage(firstKey, data);
      return data;
    },
    getNextPageParam: nextListPage,
    getPreviousPageParam: previousListPage,
    ...LIST_WINDOW,
    // a fresh load paints the last first page this browser saw, then refetches
    // at once (updated at 0 = stale): cards in a frame, the real list right after
    initialData: () => {
      const first = recallPage<ArtistsResponse>(firstKey);
      return first ? { pages: [first], pageParams: [1] } : undefined;
    },
    initialDataUpdatedAt: 0,
  });
}

type AlbumsListSearch = Pick<LibraryV2Search, 'q' | 'albumSort' | 'monitored'> &
  Pick<LibraryV2ListFilters, 'letter' | 'source' | 'review' | 'holiday'>;

/** #2548: the albums list, a page at a time as the user scrolls */
export function libraryV2AlbumsListQueryOptions(search: AlbumsListSearch) {
  return infiniteQueryOptions({
    queryKey: [
      ...LIBRARY_V2_QUERY_KEY,
      'albums',
      'scroll',
      search.q,
      search.albumSort,
      search.monitored,
      search.letter ?? 'all',
      search.source ?? '',
      search.review ?? '',
      search.holiday ?? '',
    ],
    initialPageParam: 1,
    queryFn: ({ pageParam }) => fetchLibraryV2Albums({ ...search, page: pageParam }),
    getNextPageParam: nextListPage,
    getPreviousPageParam: previousListPage,
    ...LIST_WINDOW,
  });
}

export function libraryV2ArtistQueryOptions(artistId: number) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist', artistId],
    queryFn: () => fetchLibraryV2Artist(artistId),
    enabled: artistId > 0,
  });
}

export function libraryV2AlbumQueryOptions(albumId: number, options: { resolve?: boolean } = {}) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'album', albumId, options.resolve ?? false],
    queryFn: () => fetchLibraryV2Album(albumId, options),
    enabled: albumId > 0,
    // Resolving a provider tracklist is a chain of blocking provider calls,
    // so the server does it off the request thread and says `pending`. Poll
    // until it lands instead of making the user wait on the open request —
    // that was what hung the page and held the DB write lock.
    refetchInterval: (query) =>
      query.state.data?.tracklist_sync?.status === 'pending' ? 2000 : false,
  });
}

export function libraryV2ArtistMatchStatusQueryOptions(artistId: number) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist-match', artistId],
    queryFn: () => fetchLibraryV2ArtistMatchStatus(artistId),
    enabled: artistId > 0,
    staleTime: 30_000,
  });
}

export function libraryV2ArtistAliasesQueryOptions(artistId: number) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'artist-aliases', artistId],
    queryFn: () => fetchLibraryV2ArtistAliases(artistId),
    enabled: artistId > 0,
  });
}

export function libraryV2AlbumMatchStatusQueryOptions(albumId: number) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'album-match', albumId],
    queryFn: () => fetchLibraryV2AlbumMatchStatus(albumId),
    enabled: albumId > 0,
    staleTime: 30_000,
  });
}

export function libraryV2TrackSourceInfoQueryOptions(
  trackId: number,
  enabled: boolean,
  fileId?: number,
) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-source-info', trackId, fileId ?? null],
    queryFn: () => fetchLibraryV2TrackSourceInfo(trackId, fileId),
    enabled: enabled && trackId > 0,
    staleTime: 30_000,
  });
}

interface FileTagsResponse extends LibraryV2FileTags {
  success: boolean;
  error?: string;
}

/** A version row names its file; without one the track's primary is meant. */
function fileSearch(fileId?: number) {
  return fileId == null ? undefined : { searchParams: { file_id: String(fileId) } };
}

/** Live embedded tags + lyrics read straight from the file (§18.1). */
export async function fetchLibraryV2TrackFileTags(
  trackId: number,
  fileId?: number,
): Promise<LibraryV2FileTags> {
  return lib2Json<FileTagsResponse>(
    apiClient.get(`library/v2/tracks/${trackId}/file-tags`, fileSearch(fileId)),
    i18nT('library.api.readFileTagsFailed', { defaultValue: 'Failed to read file tags' }),
  );
}

export async function editTrackFileTag(
  trackId: number,
  key: string,
  value: string,
  fileId?: number,
  overrideLock = false,
): Promise<void> {
  const payload: Record<string, unknown> = { key, value };
  if (fileId != null) payload.file_id = fileId;
  if (overrideLock) payload.override_lock = true;
  await lib2Json(
    apiClient.post(`library/v2/tracks/${trackId}/file-tags/edit`, { json: payload }),
    i18nT('library.api.editTagFailed', { defaultValue: 'Failed to edit tag' }),
  );
}

export async function toggleTrackFileTagLock(
  trackId: number,
  key: string,
  action: 'lock' | 'unlock',
  fileId?: number,
): Promise<string[]> {
  const payload: Record<string, unknown> = { key, action };
  if (fileId != null) payload.file_id = fileId;
  const res = await lib2Json<Ok & { locked_fields?: string[] }>(
    apiClient.post(`library/v2/tracks/${trackId}/file-tags/edit`, { json: payload }),
    i18nT('library.api.updateTagLockFailed', { defaultValue: 'Failed to update tag lock' }),
  );
  return res.locked_fields ?? [];
}

export function libraryV2TrackFileTagsQueryOptions(
  trackId: number,
  enabled: boolean,
  fileId?: number,
) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'track-file-tags', trackId, fileId ?? null],
    queryFn: () => fetchLibraryV2TrackFileTags(trackId, fileId),
    enabled: enabled && trackId > 0,
    staleTime: 30_000,
  });
}

/** The "these never got matched" banner's payload (#1202). */
export interface LibraryV2UnmatchedSummary {
  success?: boolean;
  /** Tracks currently filed under Unknown Artist; 0 means no banner. */
  count: number;
  /** The catalogue artist holding the most of them, for the link. */
  artist_id: number | null;
  /** how many have a strong match waiting, found in the background */
  ready?: number;
}

/**
 * How many tracks landed under "Unknown Artist" because their tags were
 * unreadable on import (#1202).
 *
 * Its own query rather than a field on the artists response: the grid refetches
 * on every letter, search and page change, and this number does not move with
 * any of them. Failure is not worth surfacing — a missing banner is strictly
 * better than an error where a banner would go — so the caller treats a
 * rejected query as "nothing to report".
 */
export function libraryV2UnmatchedQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'unmatched'] as const,
    queryFn: () => readJson<LibraryV2UnmatchedSummary>(apiClient.get('library/unmatched-summary')),
    staleTime: 60_000,
  });
}

/** a file filed under Unknown Artist, with what its folder and name suggest */
export interface LibraryV2UnmatchedTrack {
  track_id: number;
  file_id: number;
  album_id: number;
  artist_id: number;
  file_path: string;
  file_name: string;
  folder: string;
  format: string;
  bitrate: number | null;
  duration: number | null;
  title: string;
  guess: {
    title: string;
    track_number: number | null;
    album: string | null;
    artist: string | null;
    query: string;
    copy: boolean;
  };
  duplicate_of: {
    track_id: number;
    title: string;
    album_id: number;
    album_title: string;
    artist_id: number;
    artist_name: string;
  } | null;
  /** re-identified and waiting for the import pass: the release it goes to */
  filing: {
    album_name: string;
    artist_name: string;
    /** the import pass turned the staged copy down: why */
    failed: string | null;
    /** the import inbox row to retry it with */
    retry_id: number | null;
  } | null;
  /** what the background matcher found, null until it has looked */
  identified: LibraryV2UnmatchedIdentify | null;
}

/** the background matcher's progress through the files */
export interface LibraryV2UnmatchedMatcher {
  running: boolean;
  done: number;
  total: number;
}

export interface LibraryV2UnmatchedList {
  tracks: LibraryV2UnmatchedTrack[];
  /** null when the background matcher isn't running on this server */
  matcher: LibraryV2UnmatchedMatcher | null;
}

/** send a re-file the import turned down through the import again */
export async function retryUnmatchedFiling(retryId: number): Promise<void> {
  const data = await readJson<Ok>(apiClient.post(`auto-import/retry/${retryId}`));
  if (!data.success)
    throw new Error(
      data.error || i18nT('library.api.tryAgainFailed', { defaultValue: 'Could not try again' }),
    );
}

/** wake the background matcher now */
export async function nudgeUnmatchedMatcher(): Promise<void> {
  await lib2Json(
    apiClient.post('library/v2/unmatched/match'),
    i18nT('library.api.startMatchingFailed', { defaultValue: 'Could not start matching' }),
  );
}

/** one release the file could be, ranked by what backs it */
export interface LibraryV2UnmatchedCandidate {
  source: string;
  track_id: string;
  track_title: string;
  artist_name: string;
  album_name: string;
  album_type: string;
  year: string | number | null;
  total_tracks: number | null;
  image_url: string;
  isrc: string | null;
  confidence: number;
  /** short facts behind the confidence: "Fingerprint 97%", "Same length" */
  reasons: string[];
}

export interface LibraryV2UnmatchedIdentify {
  /** matched: ranked candidates. duplicate: already_have names the copy.
   *  no_match / unavailable / missing / error: message says why */
  status: 'matched' | 'duplicate' | 'no_match' | 'unavailable' | 'missing' | 'error';
  method: 'fingerprint' | 'name';
  heard: { title: string; artist: string; score: number } | null;
  candidates: LibraryV2UnmatchedCandidate[];
  already_have: {
    track_id: number;
    title: string;
    album_id: number;
    album_title: string;
    artist_name: string;
  } | null;
  message: string;
}

/** fingerprint the file with AcoustID and look its release up */
export async function identifyUnmatchedTrack(fileId: number): Promise<LibraryV2UnmatchedIdentify> {
  const data = await lib2Json<Ok & LibraryV2UnmatchedIdentify>(
    apiClient.post(`library/v2/unmatched/${fileId}/identify`, { timeout: 90_000 }),
    i18nT('library.api.identifyFileFailed', { defaultValue: 'Could not identify the file' }),
  );
  return data;
}

export function libraryV2UnmatchedTracksQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'unmatched', 'tracks'] as const,
    queryFn: () =>
      lib2Json<Ok & LibraryV2UnmatchedList>(
        apiClient.get('library/v2/unmatched'),
        i18nT('library.api.loadUnmatchedFailed', {
          defaultValue: 'Could not load the unmatched tracks',
        }),
      ).then(
        (data): LibraryV2UnmatchedList => ({
          tracks: data.tracks,
          matcher: data.matcher ?? null,
        }),
      ),
  });
}

export function libraryV2QualityProfilesQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'quality-profiles'],
    queryFn: fetchLibraryV2QualityProfiles,
  });
}

// --- UI display preferences (B5) ---------------------------------------------

interface UiPreferencesResponse extends Ok {
  preferences: LibraryV2UiPreferences;
}

/** Deep-partial patch for the PUT endpoint's shallow-merge-per-section
 *  contract (core/library2/ui_preferences.py's ``_merge_section``): each
 *  section field, and each field within `columns`, is independently optional. */
type UiPreferencesPatch = {
  track_table?: {
    columns?: Partial<LibraryV2TrackTableColumns>;
    column_order?: (keyof LibraryV2TrackTableColumns)[];
    column_widths?: Record<string, number | null>;
    show_all_match_providers?: boolean;
    visible_match_providers?: Record<string, boolean>;
    quality_show_format?: boolean;
    quality_show_resolution?: boolean;
    quality_show_bitrate?: boolean;
    edit_via_title?: boolean;
  };
  artist_table?: {
    columns?: Partial<LibraryV2ArtistTableColumns>;
    column_order?: (keyof LibraryV2ArtistTableColumns)[];
  };
  artist_toolbar?: LibraryV2UiPreferences['artist_toolbar'];
  artist_page?: LibraryV2UiPreferences['artist_page'];
};

export async function fetchLibraryV2UiPreferences(): Promise<LibraryV2UiPreferences> {
  const payload = await lib2Json<UiPreferencesResponse>(
    apiClient.get('library/v2/ui-preferences'),
    i18nT('library.api.loadUiPreferencesFailed', { defaultValue: 'Failed to load UI preferences' }),
  );
  return payload.preferences;
}

/** Deep-partial patch — merged server-side onto the stored (or default)
 *  preferences one section deep, so callers only send what changed. */
export async function updateLibraryV2UiPreferences(
  patch: UiPreferencesPatch,
): Promise<LibraryV2UiPreferences> {
  const payload = await lib2Json<UiPreferencesResponse>(
    apiClient.put('library/v2/ui-preferences', { json: patch }),
    i18nT('library.api.updateUiPreferencesFailed', {
      defaultValue: 'Failed to update UI preferences',
    }),
  );
  return payload.preferences;
}

export function libraryV2UiPreferencesQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'ui-preferences'],
    queryFn: fetchLibraryV2UiPreferences,
    staleTime: 60_000,
  });
}

/** The header an artist opens with when the visit comes from outside the
 *  library (search, discover), as this profile picked it in View Settings.
 *  For a route's redirect, which runs before any page has the preferences. */
export async function artistHeaderFromElsewhere(
  queryClient: QueryClient,
): Promise<LibraryV2ArtistPageHeader> {
  const prefs = await queryClient
    .ensureQueryData(libraryV2UiPreferencesQueryOptions())
    .catch(() => null);
  return prefs?.artist_page?.header_elsewhere ?? 'rich';
}

/** The header an artist opens with when the visit starts in the library. */
export async function artistHeaderFromLibrary(
  queryClient: QueryClient,
): Promise<LibraryV2ArtistPageHeader> {
  const prefs = await queryClient
    .ensureQueryData(libraryV2UiPreferencesQueryOptions())
    .catch(() => null);
  return prefs?.artist_page?.header ?? 'rich';
}

// --- Mirror outbox (lib2 → legacy wishlist/watchlist, audit P0-04) -----------

export interface LibraryV2MirrorStatus {
  pending: number;
  failed: number;
}

export async function fetchLibraryV2MirrorStatus(): Promise<LibraryV2MirrorStatus> {
  const payload = await lib2Json<Ok & { pending?: number; failed?: number }>(
    apiClient.get('library/v2/mirror-status'),
    i18nT('library.api.loadMirrorStatusFailed', { defaultValue: 'Failed to load mirror status' }),
  );
  return { pending: payload.pending ?? 0, failed: payload.failed ?? 0 };
}

export async function retryLibraryV2Mirror(): Promise<void> {
  await lib2Json(
    apiClient.post('library/v2/mirror-retry', { json: {} }),
    i18nT('library.api.mirrorRetryFailed', { defaultValue: 'Mirror retry failed' }),
  );
}

export function libraryV2MirrorStatusQueryOptions() {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'mirror-status'],
    queryFn: fetchLibraryV2MirrorStatus,
    refetchInterval: 60_000,
  });
}

export function invalidateLibraryV2(queryClient: QueryClient) {
  return queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
}

// --- Interactive Search → SoulSync download pipeline -------------------------
// Reuses the existing multi-source file search (`/api/search`) and download
// (`/api/download`) endpoints — the same pipeline the main Search page drives,
// honouring the configured source priorities (download_source.mode/hybrid_order).

export interface SourceSearchResult {
  result_type: 'track' | 'album';
  source?: string;
  username: string;
  filename: string;
  size: number;
  bitrate?: number | null;
  sample_rate?: number | null;
  bit_depth?: number | null;
  duration?: number | null;
  quality?: string | null;
  artist?: string | null;
  title?: string | null;
  album?: string | null;
  release_title?: string | null;
  matched_album_title?: string | null;
  matched_track_title?: string | null;
  track_count?: number | null;
  free_upload_slots?: number | null;
  upload_speed?: number | null;
  queue_length?: number | null;
  quality_score?: number | null;
  // Album-result fields (when result_type === 'album'):
  album_title?: string | null;
  album_path?: string | null;
  dominant_quality?: string | null;
  total_size?: number | null;
  tracks?: Array<Record<string, unknown>>;
  _source_metadata?: {
    protocol?: string;
    indexer?: string;
    grabs?: number;
    seeders?: number;
    leechers?: number;
    publish_date?: string | null;
    release_title?: string | null;
  } | null;
  /** The download pipeline's verdict on this hit, for a library-entity search. */
  decision?: CandidateDecision;
  /** The exact track a pasted Tidal/Qobuz/Deezer link names (#932, #2751). */
  linked?: boolean;
  /** Found by a failed download's own automatic search (its cached candidates). */
  cached?: boolean;
}

/** Rank a search result's quality for sorting/picking (lossless hi-res >
 *  lossless > high lossy > rest). The SINGLE shared implementation for both
 *  Interactive Search's "Quality" column/tiebreak and Automatic Search's
 *  auto-grab pick (review A12) — two independent copies had drifted apart
 *  before, so extending one (e.g. AIFF/DSD) silently didn't extend the
 *  other, letting Interactive Search show a different "best" result than
 *  Automatic Search actually grabbed. */
export function rankSearchResultQuality(r: SourceSearchResult): number {
  const q = ((r.result_type === 'album' ? r.dominant_quality : r.quality) ?? '').toLowerCase();
  const bitDepth = r.bit_depth ?? 0;
  const lossless = q.includes('flac') || q.includes('alac') || q.includes('wav');
  if (lossless && bitDepth > 16) return 4;
  if (lossless) return 3;
  const kbps = bitrateKbps(r.bitrate, q) ?? 0;
  if (kbps >= 256 || q.includes('320')) return 2;
  if (q) return 1;
  return 0;
}

export interface DownloadOptions {
  skipAcoustid?: boolean;
  qualityCheck?: boolean;
}

/** The Library-v2 entity a manual grab acts for. Only the ids travel — the
 *  server re-validates them and resolves the entity's EFFECTIVE quality
 *  profile itself, so the client can't dictate the profile (audit P1-16).
 *  `qualityProfileId` is display-only (search-modal preview badge). */
export interface Lib2EntityRef {
  trackId?: number;
  albumId?: number;
  qualityProfileId?: number;
}

function lib2EntityFields(entity?: Lib2EntityRef): Record<string, number> {
  return {
    ...(entity?.trackId ? { lib2_track_id: entity.trackId } : {}),
    ...(entity?.albumId ? { lib2_album_id: entity.albumId } : {}),
  };
}

/** The library song or release an entity search is for, with everyone on it. */
export interface SourceSearchTarget {
  title?: string | null;
  album?: string | null;
  artists: string[];
  /** The song's length, when known: each hit's Length is read against it. */
  duration_ms?: number | null;
}

export interface SourceSearchResponse {
  results: SourceSearchResult[];
  /** What the server searched for: the text given, or for a library entity
   *  without one, the queries an automatic download would ask. */
  queries: string[];
  target?: SourceSearchTarget;
  /** Effective quality profile resolved server-side for task/wishlist searches. */
  quality_profile_id?: number | null;
  /** Why the song needs a hand: a failed download's error (#2751). */
  note?: string;
  /** The row's own title and artist (every credited artist joined): where
   *  Edit search starts, so a retype is only what someone changed. */
  edit?: TypedSearch;
  /** The server searched a pasted link (its source, its exact track first). */
  linked_query?: boolean;
}

/** An approved request held for an approver to pick its file (#2199). */
export interface RequestPickRef {
  profileId: number;
  trackId: string;
}

/** The title/artist typed over a song's own, or a pasted link in `name`. */
export interface TypedSearch {
  name: string;
  artist: string;
}

export interface SearchScopeRef {
  downloadTaskId?: string;
  wishlistTrackId?: string;
  requestPick?: RequestPickRef;
  typed?: TypedSearch;
}

/** Search one source. With no query a library entity, failed download task, or
 *  wishlist track is searched for by the server itself, and every hit carries
 *  the download pipeline's verdict. */
export async function searchSources(
  query: string | undefined,
  source?: string,
  entity?: Lib2EntityRef,
  scope?: SearchScopeRef,
): Promise<SourceSearchResponse> {
  const payload = await readJson<{
    results?: SourceSearchResult[];
    queries?: string[];
    target?: SourceSearchTarget;
    quality_profile_id?: number | null;
    note?: string;
    edit?: TypedSearch;
    linked_query?: boolean;
    error?: string;
  }>(
    // a held request is searched as its requester, behind its own route
    apiClient.post(scope?.requestPick ? 'requests/music/pick/search' : 'search', {
      json: {
        ...(query ? { query } : {}),
        ...(source ? { source } : {}),
        ...lib2EntityFields(entity),
        ...(scope?.downloadTaskId ? { download_task_id: scope.downloadTaskId } : {}),
        ...(scope?.wishlistTrackId ? { wishlist_track_id: scope.wishlistTrackId } : {}),
        ...(scope?.requestPick
          ? { profile_id: scope.requestPick.profileId, track_id: scope.requestPick.trackId }
          : {}),
        ...(scope?.typed ? { name: scope.typed.name, artist: scope.typed.artist } : {}),
      },
      timeout: 90_000, // source search (Soulseek etc.) can take up to ~75s
    }),
  );
  if (payload.error) throw new Error(payload.error);
  return {
    results: payload.results ?? [],
    queries: payload.queries ?? (query ? [query] : []),
    ...(payload.target ? { target: payload.target } : {}),
    ...(payload.quality_profile_id != null
      ? { quality_profile_id: payload.quality_profile_id }
      : {}),
    ...(payload.note ? { note: payload.note } : {}),
    ...(payload.edit ? { edit: payload.edit } : {}),
    ...(payload.linked_query ? { linked_query: true } : {}),
  };
}

/** What a failed download's own automatic search found (#2751: shown at
 *  once while the fresh search runs, as the old candidates window did). */
export async function fetchTaskCandidates(taskId: string): Promise<SourceSearchResult[]> {
  try {
    const payload = await readJson<{ candidates?: Array<Record<string, unknown>> }>(
      apiClient.get(`downloads/task/${encodeURIComponent(taskId)}/candidates`, {
        timeout: 15_000,
      }),
    );
    return (payload.candidates ?? [])
      .filter((c) => c && c.username && c.filename)
      .map(
        (c) =>
          ({
            ...(c as object),
            result_type: 'track',
            cached: true,
          }) as SourceSearchResult,
      );
  } catch {
    return [];
  }
}

export interface DownloadSearchSource {
  name: string;
  display_name: string;
}

export interface DownloadSearchSources {
  mode: string;
  sources: DownloadSearchSource[];
  /** Usable without being part of the download setup (YouTube, SoundCloud). */
  extra: DownloadSearchSource[];
}

type RawSearchSources = Array<{ name?: string; display_name?: string } | string> | undefined;

function searchSourceList(raw: RawSearchSources): DownloadSearchSource[] {
  return (raw ?? [])
    .map((source) => {
      const name = typeof source === 'string' ? source : (source.name ?? '');
      const displayName =
        typeof source === 'string' ? source : (source.display_name ?? source.name ?? '');
      return { name, display_name: displayName };
    })
    .filter((source) => source.name);
}

export async function listSearchSources(): Promise<DownloadSearchSources> {
  try {
    const payload = await readJson<{
      mode?: string;
      sources?: RawSearchSources;
      extra?: RawSearchSources;
    }>(apiClient.get('search/sources'));
    return {
      mode: payload.mode ?? 'unknown',
      sources: searchSourceList(payload.sources),
      extra: searchSourceList(payload.extra),
    };
  } catch {
    return { mode: 'unknown', sources: [], extra: [] };
  }
}

export async function startSourceDownload(
  result: SourceSearchResult,
  options: DownloadOptions = {},
  entity?: Lib2EntityRef,
): Promise<void> {
  const checks = {
    skip_acoustid: options.skipAcoustid === true,
    quality_check: options.qualityCheck !== false,
    ...lib2EntityFields(entity),
  };
  // The track payload is rebuilt field by field rather than passed through,
  // and it used to omit two the server reads: `bitrate` (web_server.py:7732,
  // recorded on the download row) and `album_name` (:7730, and the import
  // pipeline's album folder). A track result carries its album in `album`, not
  // `album_title` -- only album results use that key -- which is how the field
  // went missing on exactly the path that needs it (frontend-audit FE-03).
  //
  // Still an explicit allowlist, not a spread of the whole result: the server
  // sanitizes client metadata (`sanitize_client_import_metadata`), and a blind
  // passthrough would send provider internals and `_source_metadata` with every
  // grab.
  const json =
    result.result_type === 'album'
      ? {
          result_type: 'album',
          album_name: result.album_title,
          tracks: result.tracks ?? [],
          ...checks,
        }
      : {
          result_type: 'track',
          username: result.username,
          filename: result.filename,
          size: result.size,
          title: result.title,
          artist: result.artist,
          album_name: result.album ?? result.album_title ?? undefined,
          quality: result.quality,
          bitrate: result.bitrate ?? undefined,
          sample_rate: result.sample_rate ?? undefined,
          bit_depth: result.bit_depth ?? undefined,
          duration: result.duration ?? undefined,
          ...checks,
        };
  /**
   * `throwHttpErrors: false` for the same reason `refreshLibraryV2` uses it
   * (iss29-C02): the meaning is in the BODY, not the status. A blocklisted
   * artist answers 409 with `{success:false, blocked:true, blocked_entity_type,
   * blocked_name}` -- no `error`, no `message`. ky is created with `retry: 0`
   * and default `throwHttpErrors`, so `readJson` threw an HTTPError before
   * `payload.blocked` was ever evaluated: the blocklist branch below was
   * unreachable, and the user saw a bare HTTP status string instead of being
   * told which artist is blocked and why.
   */
  const payload = await readJson<{
    success?: boolean;
    error?: string;
    message?: string;
    blocked?: boolean;
    blocked_entity_type?: string;
    blocked_name?: string;
  }>(apiClient.post('download', { json, timeout: 30_000, throwHttpErrors: false }));
  if (payload.blocked) {
    const what = payload.blocked_name
      ? `${payload.blocked_entity_type || i18nT('library.api.blockedEntityFallback', { defaultValue: 'This' })} "${payload.blocked_name}"`
      : i18nT('library.api.thisArtist', { defaultValue: 'This artist' });
    throw new Error(
      i18nT('library.api.blocklisted', {
        defaultValue: '{{what}} is blocklisted. Remove it from the blocklist to download.',
        what,
      }),
    );
  }
  if (payload.error) throw new Error(payload.error);
  // A non-2xx with neither `blocked` nor `error` must still fail -- without
  // this, dropping throwHttpErrors turns every other server error into a
  // silent success.
  if (payload.success === false)
    throw new Error(
      payload.message ||
        i18nT('library.api.downloadRefused', { defaultValue: 'Download was refused' }),
    );
}

function taskCandidateFields(result: SourceSearchResult) {
  return {
    username: result.username,
    filename: result.filename,
    size: result.size ?? 0,
    bitrate: result.bitrate ?? 0,
    duration: result.duration ?? 0,
    quality: result.quality ?? '',
    free_upload_slots: result.free_upload_slots ?? 0,
    upload_speed: result.upload_speed ?? 0,
    queue_length: result.queue_length ?? 0,
    artist: result.artist ?? '',
    title: result.title ?? '',
    album: result.album ?? result.album_title ?? '',
  };
}

function decisionOverride(result: SourceSearchResult) {
  const d = result.decision;
  return d && !d.accepted ? { code: d.code, stage: d.stage } : undefined;
}

/** Retry a failed or not-found download task inside its own batch using a
 *  result chosen in Interactive Search. Preserves batch totals, playlist
 *  folder placement, and wishlist cleanup. */
export async function retryDownloadTaskCandidate(
  taskId: string,
  result: SourceSearchResult,
  options: DownloadOptions = {},
): Promise<void> {
  const payload = await readJson<{ success?: boolean; error?: string; message?: string }>(
    apiClient.post(`downloads/task/${encodeURIComponent(taskId)}/download-candidate`, {
      json: {
        ...taskCandidateFields(result),
        quality_check: options.qualityCheck !== false,
        skip_acoustid: options.skipAcoustid === true,
        override: decisionOverride(result),
      },
      timeout: 30_000,
      throwHttpErrors: false,
    }),
  );
  if (payload.error) throw new Error(payload.error);
  if (payload.success === false)
    throw new Error(
      payload.message || i18nT('library.api.retryRefused', { defaultValue: 'Retry was refused' }),
    );
}

/** Grab a specific track result for a wishlist row (e.g. opened from Review ->
 *  "Wrong song") through the pinned wishlist download route. */
export async function grabWishlistCandidate(
  trackId: string,
  result: SourceSearchResult,
  options: DownloadOptions = {},
  typed?: TypedSearch,
): Promise<void> {
  const payload = await readJson<{ success?: boolean; error?: string; message?: string }>(
    apiClient.post('wishlist/inspect/download', {
      json: {
        track_id: trackId,
        candidate: taskCandidateFields(result),
        quality_check: options.qualityCheck !== false,
        skip_acoustid: options.skipAcoustid === true,
        override: decisionOverride(result),
        // the pick downloads as what was searched for, not what the row said
        ...typedFields(typed),
      },
      timeout: 30_000,
      throwHttpErrors: false,
    }),
  );
  if (payload.error) throw new Error(payload.error);
  if (payload.success === false)
    throw new Error(
      payload.message ||
        i18nT('library.api.downloadRefused', { defaultValue: 'Download was refused' }),
    );
}

const LINK_HOSTS =
  /(^|\.)(tidal\.com|qobuz\.com|deezer\.com|deezer\.page\.link|soundcloud\.com|snd\.sc)$/i;

/** A Tidal/Qobuz/Deezer/SoundCloud link pasted where the title goes: one
 *  word on one of those hosts, with or without the scheme ("Mr.Blue/Sky" is
 *  a title). The server says whether it searched it as one (linked_query). */
export function isPastedLink(text: string): boolean {
  const raw = text.trim();
  if (!raw || /\s/.test(raw)) return false;
  try {
    const url = new URL(raw.includes('://') ? raw : `https://${raw}`);
    return LINK_HOSTS.test(url.hostname) && url.pathname.length > 1;
  } catch {
    return false;
  }
}

/** A retyped title/artist travels with a pick; a pasted link doesn't (it is
 *  where the search looked, not what the song is called). */
function typedFields(typed?: TypedSearch) {
  if (!typed || isPastedLink(typed.name)) return {};
  return { name: typed.name, artist: typed.artist };
}

/** Pick the file for a held request (#2199): it downloads into the
 *  requester's library and the request moves on. */
export async function grabRequestPickCandidate(
  pick: RequestPickRef,
  result: SourceSearchResult,
  options: DownloadOptions = {},
  typed?: TypedSearch,
): Promise<void> {
  const payload = await readJson<{ success?: boolean; error?: string; message?: string }>(
    apiClient.post('requests/music/pick/download', {
      json: {
        profile_id: pick.profileId,
        track_id: pick.trackId,
        candidate: taskCandidateFields(result),
        quality_check: options.qualityCheck !== false,
        skip_acoustid: options.skipAcoustid === true,
        override: decisionOverride(result),
        ...typedFields(typed),
      },
      timeout: 30_000,
      throwHttpErrors: false,
    }),
  );
  if (payload.error) throw new Error(payload.error);
  if (payload.success === false)
    throw new Error(
      payload.message ||
        i18nT('library.api.downloadRefused', { defaultValue: 'Download was refused' }),
    );
}

/** Auto-grab: search and download the best result (for non-interactive "Search"). */
export async function autoGrabBest(
  query: string,
  options: DownloadOptions = {},
  entity?: Lib2EntityRef,
): Promise<SourceSearchResult | null> {
  const { results: all } = await searchSources(query, undefined, entity);
  if (all.length === 0) return null;
  // A track action must not grab a release-bundle result (audit P1-18):
  // the pipeline would import one arbitrary file of a whole album. Nor a hit
  // the pipeline's own checks passed over (wrong artist, wrong length, ...).
  const pool = all.filter(
    (r) => r.decision?.accepted !== false && (!entity?.trackId || r.result_type === 'track'),
  );
  if (pool.length === 0) return null;
  // Prefer the same quality tier Interactive Search ranks best, then
  // highest quality_score, then most upload slots.
  const score = (r: SourceSearchResult) =>
    rankSearchResultQuality(r) * 1e6 + (r.quality_score ?? 0) * 100 + (r.free_upload_slots ?? 0);
  const best = [...pool].sort((a, b) => score(b) - score(a))[0];
  await startSourceDownload(best, options, entity);
  return best;
}

/** rev25-02: state of a cover the server resolves in the background. */
export type LibraryV2ArtworkState =
  | { state: 'ready'; version: number }
  | { state: 'pending' }
  | { state: 'unavailable' };

interface ArtworkStatusResponse extends Ok {
  states: Record<string, LibraryV2ArtworkState>;
}

/** Ask which of these entities' covers finished building.
 *
 *  A cold cover answers 404 and builds off-thread, but an `<img>` cannot read
 *  the pending header and a fixed retry ladder expires before a slow provider
 *  walk does. One batched poll per tick replaces up to four blind retries per
 *  image. */
export async function fetchLibraryV2ArtworkStatus(
  kind: 'artist' | 'album',
  ids: number[],
): Promise<Record<string, LibraryV2ArtworkState>> {
  if (ids.length === 0) return {};
  const payload = await readJson<ArtworkStatusResponse>(
    apiClient.get('library/v2/artwork/status', {
      searchParams: { kind, ids: ids.join(',') },
    }),
  );
  return payload.states ?? {};
}

/** #2107: the library at a glance, over the artist list */
export interface LibraryV2Overview {
  artists: number;
  owned_tracks: number;
  missing_tracks: number;
  complete_artists: number;
  incomplete_artists: number;
  unchecked_artists: number;
  watchlist_artists: number;
}

export function libraryV2OverviewQueryOptions(enabled = true) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'overview'],
    queryFn: () =>
      lib2Json<LibraryV2Overview & Ok>(
        apiClient.get('library/v2/artists/overview'),
        i18nT('library.api.loadOverviewFailed', { defaultValue: 'Could not load the overview' }),
      ),
    enabled,
    staleTime: 30_000,
  });
}

/** the could-be-better part on its own: the first count can take a while */
export function libraryV2OverviewUpgradesQueryOptions(enabled = true) {
  return queryOptions({
    queryKey: [...LIBRARY_V2_QUERY_KEY, 'overview', 'upgrades'],
    queryFn: () =>
      lib2Json<{ upgrade_artists: number; upgrade_tracks: number } & Ok>(
        apiClient.get('library/v2/artists/overview', { searchParams: { part: 'upgrades' } }),
        i18nT('library.api.countUpgradesFailed', { defaultValue: 'Could not count upgrades' }),
      ),
    enabled,
    staleTime: 60_000,
  });
}

/** #2332: holiday music, set by hand or worked out */
export type LibraryV2HolidayEntity = 'artist' | 'album' | 'track';

export interface LibraryV2HolidayState {
  holiday: boolean;
  /** 'track' | 'album' | 'artist' when a hand flag decided, else 'auto' */
  decided_by: string;
  /** the hand flag on this very row; null is automatic */
  override: boolean | null;
  detected: boolean;
  season: { mode: string; in_season: boolean; allows_holiday: boolean };
}

export async function fetchLibraryV2Holiday(
  entity: LibraryV2HolidayEntity,
  id: number,
): Promise<LibraryV2HolidayState> {
  return lib2Json<Ok & LibraryV2HolidayState>(
    apiClient.get(`library/v2/holiday/${entity}/${id}`),
    i18nT('library.api.readHolidayFailed', { defaultValue: 'Could not read holiday music' }),
  );
}

export async function setLibraryV2Holiday(
  entity: LibraryV2HolidayEntity,
  id: number,
  holiday: boolean | null,
): Promise<LibraryV2HolidayState> {
  return lib2Json<Ok & LibraryV2HolidayState>(
    apiClient.post(`library/v2/holiday/${entity}/${id}`, { json: { holiday } }),
    i18nT('library.api.saveHolidayFailed', { defaultValue: 'Could not save holiday music' }),
  );
}

// ── the original cover, kept when one is first picked (core/library/art_backup.py) ──

export type ArtKind = 'album' | 'artist';

export async function fetchArtOriginal(kind: ArtKind, id: number): Promise<{ kept: boolean }> {
  const data = await readJson<{ success?: boolean; kept?: boolean }>(
    apiClient.get(`${kind}/${id}/art/original`),
  );
  return { kept: Boolean(data.kept) };
}

export async function revertArtToOriginal(
  kind: ArtKind,
  id: number,
): Promise<{ restored: number; server_updated: boolean }> {
  const data = await readJson<{
    success?: boolean;
    error?: string;
    restored?: number;
    server_updated?: boolean;
  }>(apiClient.post(`${kind}/${id}/art/revert`, { throwHttpErrors: false }));
  if (!data.success)
    throw new Error(
      data.error ||
        i18nT('library.api.restoreOriginalFailed', {
          defaultValue: "Couldn't put the original back",
        }),
    );
  return { restored: data.restored ?? 0, server_updated: Boolean(data.server_updated) };
}

// Phase 7: music tag batch history and one-click undo.

export interface LibraryV2TagBatch {
  batch_id: string;
  label: string;
  file_count: number;
  created_at: string;
  undone_at: string | null;
}

export async function fetchLibraryV2TagBatches(limit = 10): Promise<LibraryV2TagBatch[]> {
  const payload = await readJson<Ok & { batches?: LibraryV2TagBatch[] }>(
    apiClient.get('library/v2/tag-history/batches', {
      searchParams: { limit: String(limit) },
      throwHttpErrors: false,
    }),
  );
  return payload.success && Array.isArray(payload.batches) ? payload.batches : [];
}

export async function undoLibraryV2TagBatch(batchId: string): Promise<{
  batch_id: string;
  restored_files: number;
  restored_fields: number;
  already_undone?: boolean;
  errors: string[];
}> {
  const res = await lib2Json<
    Ok & {
      batch_id?: string;
      restored_files?: number;
      restored_fields?: number;
      already_undone?: boolean;
      errors?: string[];
    }
  >(
    apiClient.post(`library/v2/tag-history/batches/${encodeURIComponent(batchId)}/undo`),
    i18nT('library.api.undoTagBatchFailed', { defaultValue: 'Failed to undo tag batch' }),
  );
  return {
    batch_id: res.batch_id ?? batchId,
    restored_files: res.restored_files ?? 0,
    restored_fields: res.restored_fields ?? 0,
    already_undone: res.already_undone,
    errors: res.errors ?? [],
  };
}
