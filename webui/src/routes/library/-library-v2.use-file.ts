/**
 * Use a file I have: fill a wanted or missing track from a file you already
 * have instead of downloading it. A library track is relinked (the slot
 * move), a folder file goes through the import, a read-only folder's file is
 * linked where it is. Backed by /api/library/v2/tracks/<id>/use-file[/check]
 * and /api/library/v2/use-file/{browse,search,wishlist-target}.
 */

import type { ResponsePromise } from 'ky';

import { HTTPError } from 'ky';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';

import type { SlotMovePreview } from './-library-v2.slot-move';

export interface UseFileRoot {
  key: string;
  label: string;
  path: string;
  name: string;
  read_only: boolean;
}

export interface UseFileEntry {
  name: string;
  path: string;
  size?: number;
  folder?: string;
}

export interface UseFileListing {
  success: boolean;
  roots: UseFileRoot[];
  root?: UseFileRoot;
  path: string | null;
  parent: string | null;
  read_only?: boolean;
  dirs: UseFileEntry[];
  files: UseFileEntry[];
  truncated?: boolean;
}

export type UseFileVerdict = 'match' | 'unsure' | 'mismatch' | 'unchecked';
export type UseFilePlan = 'relink' | 'import' | 'link_in_place';

export interface UseFileCheck {
  success: boolean;
  plan: UseFilePlan;
  read_only: boolean;
  folder: string;
  verdict: UseFileVerdict;
  heard: { title?: string | null; artist?: string | null; score?: number } | null;
  message?: string;
  needs_override: boolean;
  source_track_id?: number;
  target: {
    id: number;
    title: string;
    artist: string;
    album_title: string | null;
    duration_ms: number | null;
  };
  file: {
    path: string;
    name: string;
    format: string;
    size?: number | null;
    duration_ms?: number | null;
    bitrate?: number | null;
    sample_rate?: number | null;
    bit_depth?: number | null;
    tags?: { title?: string; artist?: string; album?: string };
  };
  duration: { delta_s: number; close: boolean } | null;
  move?: SlotMovePreview;
}

export interface UseFileResult {
  success: boolean;
  plan: UseFilePlan;
  track_id: number;
  final_path?: string | null;
  read_only: boolean;
  kept_original?: boolean;
  overridden?: boolean;
  organize?: { queued?: boolean; reason?: string };
}

/** What a pick names: a library track, or a file in a folder. */
export type UseFilePick = { sourceTrackId: number } | { path: string };

/** The server's message, and its code ("needs_override"), not ky's status line. */
async function call<T extends { success?: boolean; error?: string }>(
  request: ResponsePromise<T>,
  fallback: string,
): Promise<T> {
  try {
    const payload = await readJson<T>(request);
    if (payload.success === false) throw new Error(payload.error || fallback);
    return payload;
  } catch (error) {
    if (error instanceof HTTPError) {
      const data = (error.data ?? null) as { code?: unknown } | null;
      const wrapped = new Error(error.message || fallback) as Error & { code?: string };
      if (data && typeof data.code === 'string') wrapped.code = data.code;
      throw wrapped;
    }
    throw error;
  }
}

function pickBody(pick: UseFilePick): Record<string, unknown> {
  return 'path' in pick ? { path: pick.path } : { source_track_id: pick.sourceTrackId };
}

export function browseFolders(path?: string | null): Promise<UseFileListing> {
  return call<UseFileListing>(
    apiClient.get('library/v2/use-file/browse', {
      searchParams: path ? { path } : {},
    }),
    i18nT('library.useFile.openFolderFailed', { defaultValue: "Couldn't open that folder" }),
  );
}

export async function searchFolderFiles(
  query: string,
): Promise<{ files: UseFileEntry[]; truncated: boolean }> {
  const payload = await call<{ success: boolean; files?: UseFileEntry[]; truncated?: boolean }>(
    apiClient.get('library/v2/use-file/search', { searchParams: { q: query } }),
    i18nT('library.useFile.searchFailed', { defaultValue: 'Search failed' }),
  );
  return { files: payload.files ?? [], truncated: Boolean(payload.truncated) };
}

export function checkUseFile(trackId: number, pick: UseFilePick): Promise<UseFileCheck> {
  return call<UseFileCheck>(
    apiClient.post(`library/v2/tracks/${trackId}/use-file/check`, {
      json: pickBody(pick),
      // fingerprinting a file takes a few seconds
      timeout: 120_000,
    }),
    i18nT('library.useFile.checkFailed', { defaultValue: "Couldn't check the file" }),
  );
}

export function linkUseFile(
  trackId: number,
  pick: UseFilePick,
  options: { useAnyway?: boolean; keepOriginal?: boolean } = {},
): Promise<UseFileResult> {
  return call<UseFileResult>(
    apiClient.post(`library/v2/tracks/${trackId}/use-file`, {
      json: {
        ...pickBody(pick),
        use_anyway: options.useAnyway === true,
        keep_original: options.keepOriginal === true,
      },
      timeout: 300_000,
    }),
    i18nT('library.useFile.linkFailed', { defaultValue: "Couldn't link the file" }),
  );
}

/** The library track behind a wishlist row (the server makes one if needed). */
export async function wishlistUseFileTarget(wishlistTrackId: string): Promise<number> {
  const payload = await call<{ success: boolean; track_id?: number }>(
    apiClient.post('library/v2/use-file/wishlist-target', {
      json: { wishlist_track_id: wishlistTrackId },
    }),
    i18nT('library.useFile.targetNotFound', { defaultValue: "Couldn't find the library track" }),
  );
  return Number(payload.track_id);
}

/** "FLAC · 24/96" / "MP3 · 320 kbps" */
export function fileQuality(file: UseFileCheck['file']): string {
  const parts: string[] = [];
  if (file.format) parts.push(file.format);
  if (file.bit_depth && file.sample_rate)
    parts.push(`${file.bit_depth}/${Math.round(file.sample_rate / 1000)}`);
  else if (file.bitrate) parts.push(`${file.bitrate} kbps`);
  return parts.join(' · ');
}

/** "12.4 MB" */
export function fileSize(bytes: number | null | undefined): string {
  if (!bytes) return '';
  if (bytes >= 1024 * 1024 * 1024) return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
  if (bytes >= 1024 * 1024) return `${(bytes / 1024 ** 2).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}
