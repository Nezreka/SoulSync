import { useQueryClient } from '@tanstack/react-query';
import { Suspense, lazy, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { getShellProfileContext } from '@/platform/shell/bridge';

import { LIBRARY_V2_QUERY_KEY } from '../-library-v2.api';
import { wishlistUseFileTarget } from '../-library-v2.use-file';

const UseFileModal = lazy(() =>
  import('./use-file-modal').then((m) => ({ default: m.UseFileModal })),
);

/**
 * "Use a file I have" opened from outside an album page: a wishlist row, or a
 * search that found nothing good.
 * The row names a library track (lib2TrackId) or the server finds or makes
 * one for it, the way a wishlist add does. Admins only: linking changes the
 * library and reads the server's folders.
 */

interface UseFileTarget {
  trackId: number;
  title: string;
  artistName: string;
  albumTitle: string;
  /** says where it was opened from; a wishlist row when it doesn't */
  eyebrow?: string;
}

let current: (UseFileTarget & { key: number }) | null = null;
let opened = 0;
const listeners = new Set<() => void>();
const linkedListeners = new Set<() => void>();

function emit() {
  for (const listener of listeners) listener();
}

export function openUseFile(target: UseFileTarget) {
  opened += 1;
  current = { ...target, key: opened };
  emit();
}

function closeUseFile() {
  current = null;
  emit();
}

/** Called after a link lands (the wishlist page refetches its rows). */
export function onUseFileLinked(listener: () => void): () => void {
  linkedListeners.add(listener);
  return () => linkedListeners.delete(listener);
}

export function mayUseFile(): boolean {
  return getShellProfileContext()?.isAdmin === true;
}

export async function openWishlistUseFile(track: {
  id: string;
  track: string;
  artist: string;
  album: string;
  type?: 'album' | 'single';
  lib2TrackId?: number;
}): Promise<void> {
  try {
    const trackId = track.lib2TrackId || (await wishlistUseFileTarget(track.id));
    openUseFile({
      trackId,
      title: track.track,
      artistName: track.artist,
      albumTitle: track.type === 'single' ? '' : track.album,
    });
  } catch (error) {
    window.showToast?.(
      (error as Error).message ||
        i18nT('library.useFileHost.openFailed', { defaultValue: "Couldn't open it" }),
      'error',
    );
  }
}

/** Render once inside the app's providers. */
export function UseFileHost() {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const open = useSyncExternalStore(
    (listener) => {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    () => current,
  );
  if (!open) return null;
  return (
    <Suspense fallback={null}>
      <UseFileModal
        key={open.key}
        trackId={open.trackId}
        title={open.title}
        albumTitle={open.albumTitle}
        artistName={open.artistName}
        eyebrow={
          open.eyebrow ?? t('library.useFileHost.eyebrow', { defaultValue: 'On your wishlist' })
        }
        onLinked={() => {
          void queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY });
          for (const listener of linkedListeners) listener();
        }}
        onClose={closeUseFile}
      />
    </Suspense>
  );
}
