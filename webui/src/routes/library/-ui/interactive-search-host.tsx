import { Suspense, lazy, useSyncExternalStore } from 'react';

import { apiClient, readJson } from '@/app/api-client';
import { t as i18nT } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

// on every page, opened on few
const InteractiveSearchModal = lazy(() =>
  import('./interactive-search').then((m) => ({ default: m.InteractiveSearchModal })),
);

/**
 * The one Interactive Search for a song (#2751), opened from outside the
 * library. Every opener gets the same window; only what a grab does differs:
 * - A wishlist row linked to a library track opens it for that track when
 *   this profile may grab from the library; every other wishlist row opens
 *   it in wishlist mode, whose grab is a pinned one-file download through
 *   /api/wishlist/inspect/download (download permission is enough).
 * - A failed, not-found, or quarantined download task opens it in task mode,
 *   whose grab retries that task inside its batch (/download-candidate) so
 *   playlist folders, batch totals, and wishlist cleanup stay intact. The
 *   classic pages reach it through window.openDownloadTaskInspector.
 * - "Wrong song" in Downloads review opens it in wishlist mode.
 * - A request held for a pick (#2199) opens it in request mode: searched as
 *   the requester, the pick lands in their library.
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
    }
  | {
      kind: 'request';
      profileId: number;
      trackId: string;
      label: string;
      onPicked?: () => void;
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
    openLibrarySearch({
      kind: 'wishlist',
      wishlistTrackId: track.id,
      label:
        [track.artist, track.track].filter(Boolean).join(' ') ||
        i18nT('library.searchHost.unknownTrack', { defaultValue: 'Unknown track' }),
    });
    return;
  }
  openLibrarySearch({
    kind: 'library',
    trackId: track.lib2TrackId,
    label: `${track.artist} ${track.track}`,
  });
}

/** May this profile search for a failed download? Retrying a task is an
 *  admin's (the search and /download-candidate both answer 403 otherwise),
 *  so a member doesn't get the action at all. No profile yet counts as
 *  admin, like the rest of the shell; the server is the real gate. */
export function canSearchDownloadTask(): boolean {
  const profile = getShellProfileContext();
  return !profile || profile.isAdmin || profile.profileId === 1;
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
    label:
      [track.artist, track.name].filter(Boolean).join(' ') ||
      i18nT('library.searchHost.unknownTrack', { defaultValue: 'Unknown track' }),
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
    label:
      [track.artist, track.name].filter(Boolean).join(' ') ||
      i18nT('library.searchHost.unknownTrack', { defaultValue: 'Unknown track' }),
  });
}

/** Requests -> a held ask's track: pick the file for the requester (#2199). */
export function openRequestPickSearch(track: {
  profileId: number;
  trackId: string;
  name: string;
  artist?: string;
  onPicked?: () => void;
}): void {
  openLibrarySearch({
    kind: 'request',
    profileId: track.profileId,
    trackId: track.trackId,
    label:
      [track.artist, track.name].filter(Boolean).join(' ') ||
      i18nT('library.searchHost.unknownTrack', { defaultValue: 'Unknown track' }),
    onPicked: track.onPicked,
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
    <Suspense fallback={null}>
      <InteractiveSearchModal
        key={open.key}
        canWrite
        initialQuery={open.label}
        entity={open.kind === 'library' ? { trackId: open.trackId } : undefined}
        downloadTaskId={open.kind === 'task' ? open.taskId : undefined}
        wishlistTrackId={open.kind === 'wishlist' ? open.wishlistTrackId : undefined}
        requestPick={
          open.kind === 'request' ? { profileId: open.profileId, trackId: open.trackId } : undefined
        }
        onPicked={open.kind === 'request' ? open.onPicked : undefined}
        onClose={closeLibrarySearch}
      />
    </Suspense>
  );
}
