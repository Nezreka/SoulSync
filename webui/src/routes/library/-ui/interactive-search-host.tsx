import { useSyncExternalStore } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { openWishlistInspector } from '@/features/downloads/inspector-modal';

import { InteractiveSearchModal } from './interactive-search';

/**
 * The library's Interactive Search, opened from outside the library:
 * - A wishlist row linked to a library track opens it when this profile may
 *   grab from the library (everyone else, and rows without a library track,
 *   fall back to the wishlist inspector, which only needs download permission).
 * - A failed or not-found download task opens the same window in task mode,
 *   whose grab retries that task inside its batch (/download-candidate) so
 *   playlist folders, batch totals, and wishlist cleanup stay intact.
 * - "Wrong song" in Downloads review opens it in wishlist mode, whose grab
 *   picks the replacement through /api/wishlist/inspect/download.
 */

type LibrarySearchTarget =
  | {
      kind: 'library';
      trackId: number;
      /** Shown while nothing was searched yet; the server picks the queries. */
      label: string;
    }
  | {
      kind: 'task';
      taskId: string;
      label: string;
    }
  | {
      kind: 'wishlist';
      wishlistTrackId: string;
      label: string;
    };

let current: (LibrarySearchTarget & { key: number }) | null = null;
let opened = 0;
const listeners = new Set<() => void>();

function openLibrarySearch(target: LibrarySearchTarget) {
  opened += 1;
  current = { ...target, key: opened };
  for (const listener of listeners) listener();
}

function closeLibrarySearch() {
  current = null;
  for (const listener of listeners) listener();
}

async function mayGrabFromLibrarySearch(): Promise<boolean> {
  try {
    const payload = await readJson<{ can_grab?: boolean }>(apiClient.get('library/v2/enabled'));
    return payload.can_grab === true;
  } catch {
    return false;
  }
}

export async function openWishlistSearch(track: {
  id: string;
  track: string;
  artist: string;
  album: string;
  lib2TrackId?: number;
}): Promise<void> {
  if (!track.lib2TrackId || !(await mayGrabFromLibrarySearch())) {
    openWishlistInspector({
      id: track.id,
      name: track.track,
      artist: track.artist,
      album: track.album,
    });
    return;
  }
  openLibrarySearch({
    kind: 'library',
    trackId: track.lib2TrackId,
    label: `${track.artist} ${track.track}`,
  });
}

/** A failed or not-found download: opens the library's Interactive Search in
 *  task mode, so its grab retries this exact task inside its batch instead of
 *  starting a separate download. */
export async function openDownloadTaskSearch(
  taskId: string,
  track: { name?: string; artist?: string; album?: string },
): Promise<void> {
  openLibrarySearch({
    kind: 'task',
    taskId,
    label: [track.artist, track.name].filter(Boolean).join(' ') || 'Unknown track',
  });
}

/** Review -> "Wrong song": opens the library's Interactive Search for the
 *  re-wishlisted track and grabs through the pinned wishlist route. */
export function openWrongSongSearch(track: {
  id: string;
  name: string;
  artist?: string;
  album?: string;
}): void {
  openLibrarySearch({
    kind: 'wishlist',
    wishlistTrackId: track.id,
    label: [track.artist, track.name].filter(Boolean).join(' ') || 'Unknown track',
  });
}

/** Render once inside the app's providers. */
export function LibrarySearchHost() {
  const open = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => current,
  );
  if (!open) return null;
  // The server decides whether this profile may grab; a refusal shows on the row.
  return (
    <InteractiveSearchModal
      key={open.key}
      canWrite
      initialQuery={open.label}
      entity={open.kind === 'library' ? { trackId: open.trackId } : undefined}
      downloadTaskId={open.kind === 'task' ? open.taskId : undefined}
      wishlistTrackId={open.kind === 'wishlist' ? open.wishlistTrackId : undefined}
      onClose={closeLibrarySearch}
    />
  );
}
