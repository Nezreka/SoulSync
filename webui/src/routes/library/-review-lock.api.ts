import { queryOptions } from '@tanstack/react-query';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import { LIBRARY_V2_QUERY_KEY } from './-library-v2.api';

/** #2046: reviewed and locked albums and artists. */

export type LockEntity = 'album' | 'artist';
export type LockScope = 'tags' | 'artwork' | 'metadata' | 'files' | 'match' | 'upgrades';

export interface LockSkip {
  scope: LockScope;
  what: string;
  first_at: string | null;
  last_at: string | null;
  times: number;
}

export interface LockState {
  entity_type: LockEntity;
  entity_id: number;
  locked: boolean;
  scopes: LockScope[];
  locked_at: string | null;
  locked_by_profile_id: number | null;
  /** a file of the album changed after it was reviewed */
  changed_since_review: boolean;
  /** the single-field locks that were there before the padlock */
  field_locks: { artwork: boolean; genres: boolean; edition: boolean };
  scope_options: { scope: LockScope; label: string }[];
  /** what automation was kept from doing here, newest first */
  skips: LockSkip[];
  can_lock: boolean;
  /** artists only: how many of their albums with files are reviewed */
  review?: { albums: number; reviewed: number };
}

export interface ArtistReview {
  albums: number;
  reviewed: number;
  reviewed_album_ids: number[];
  changed_album_ids: number[];
  next_album_id: number | null;
}

export interface LockedIds {
  albums: number[];
  artists: number[];
}

type Ok = { success: boolean; error?: string };

async function ok<T extends Ok>(request: ReturnType<typeof apiClient.get>, fallback: string) {
  const payload = await readJson<T>(request as never);
  if (!payload.success) throw new Error(payload.error || fallback);
  return payload;
}

const path = (entity: LockEntity, id: number) => `library/v2/${entity}s/${id}/lock`;

export const LOCK_QUERY_KEY = [...LIBRARY_V2_QUERY_KEY, 'review-lock'] as const;

export async function fetchLock(entity: LockEntity, id: number): Promise<LockState> {
  const payload = await ok<Ok & { lock: LockState }>(
    apiClient.get(path(entity, id)),
    i18nT('library.lockApi.couldNotReadLock', { defaultValue: 'Could not read the lock' }),
  );
  return payload.lock;
}

export async function saveLock(
  entity: LockEntity,
  id: number,
  input: { scopes?: LockScope[]; review?: boolean; albums?: boolean } = {},
): Promise<LockState> {
  const payload = await ok<Ok & { lock: LockState }>(
    apiClient.put(path(entity, id), { json: input }),
    i18nT('library.lockApi.couldNotLock', { defaultValue: 'Could not lock it' }),
  );
  return payload.lock;
}

export async function removeLock(entity: LockEntity, id: number): Promise<LockState> {
  const payload = await ok<Ok & { lock: LockState }>(
    apiClient.delete(path(entity, id)),
    i18nT('library.lockApi.couldNotUnlock', { defaultValue: 'Could not unlock it' }),
  );
  return payload.lock;
}

export async function fetchLockedIds(): Promise<LockedIds> {
  const payload = await ok<Ok & LockedIds>(
    apiClient.get('library/v2/locks'),
    i18nT('library.lockApi.couldNotReadLocks', { defaultValue: 'Could not read locks' }),
  );
  return { albums: payload.albums ?? [], artists: payload.artists ?? [] };
}

export async function fetchArtistReview(artistId: number, after?: number): Promise<ArtistReview> {
  const query = after ? `?after=${after}` : '';
  return ok<Ok & ArtistReview>(
    apiClient.get(`library/v2/artists/${artistId}/review${query}`),
    i18nT('library.lockApi.couldNotReadReview', {
      defaultValue: 'Could not read the review progress',
    }),
  );
}

export async function setLocksBulk(
  entity: LockEntity,
  ids: number[],
  locked: boolean,
): Promise<number> {
  const payload = await ok<Ok & { updated: number }>(
    apiClient.post('library/v2/locks', { json: { entity_type: entity, ids, locked } }),
    i18nT('library.lockApi.couldNotChangeLocks', { defaultValue: 'Could not change the locks' }),
  );
  return payload.updated ?? 0;
}

export function lockQueryOptions(entity: LockEntity, id: number, enabled = true) {
  return queryOptions({
    queryKey: [...LOCK_QUERY_KEY, entity, id],
    queryFn: () => fetchLock(entity, id),
    enabled: enabled && id > 0,
    staleTime: 15_000,
  });
}

/** every locked id in one request: what the padlocks on a page of cards read */
export function lockedIdsQueryOptions() {
  return queryOptions({
    queryKey: [...LOCK_QUERY_KEY, 'ids'],
    queryFn: fetchLockedIds,
    staleTime: 30_000,
  });
}

export function artistReviewQueryOptions(artistId: number) {
  return queryOptions({
    queryKey: [...LOCK_QUERY_KEY, 'artist-review', artistId],
    queryFn: () => fetchArtistReview(artistId),
    enabled: artistId > 0,
    staleTime: 15_000,
  });
}

/** what each switch on the sheet promises, in plain words */
export function scopeCopy(scope: LockScope, entity: LockEntity): string {
  if (scope === 'tags') {
    return entity === 'album'
      ? i18nT('library.lockApi.scopeTagsAlbum', {
          defaultValue: 'Titles, artists, numbers, genres, lyrics and ReplayGain inside the files',
        })
      : i18nT('library.lockApi.scopeTagsArtist', {
          defaultValue: 'Artist names written into the files',
        });
  }
  if (scope === 'artwork') {
    return entity === 'album'
      ? i18nT('library.lockApi.scopeArtworkAlbum', {
          defaultValue: 'The cover, in the library and in the files',
        })
      : i18nT('library.lockApi.scopeArtworkArtist', { defaultValue: 'The artist photo' });
  }
  if (scope === 'metadata') {
    return entity === 'album'
      ? i18nT('library.lockApi.scopeMetadataAlbum', {
          defaultValue: 'Title, year, genres, type and ids the library holds',
        })
      : i18nT('library.lockApi.scopeMetadataArtist', {
          defaultValue: 'Name, genres, bio and ids the library holds',
        });
  }
  if (scope === 'files') {
    return entity === 'album'
      ? i18nT('library.lockApi.scopeFilesAlbum', {
          defaultValue: 'Renaming and moving the files',
        })
      : i18nT('library.lockApi.scopeFilesArtist', {
          defaultValue: 'The artist folder and what is written into it',
        });
  }
  if (scope === 'match') {
    return entity === 'album'
      ? i18nT('library.lockApi.scopeMatchAlbum', {
          defaultValue: 'Which release and edition it is matched to',
        })
      : i18nT('library.lockApi.scopeMatchArtist', {
          defaultValue: 'Which artist it is matched to on each source',
        });
  }
  if (scope === 'upgrades' && entity === 'album') {
    return i18nT('library.lockApi.scopeUpgradesAlbum', {
      defaultValue: 'Replacing a file with a better copy',
    });
  }
  return '';
}

/** the switches an artist's sheet shows: its files live on its albums */
export const ARTIST_SCOPES: LockScope[] = ['artwork', 'metadata', 'files', 'match'];
