export interface GuestTrackRef {
  id: string;
  title: string;
  artist: string;
  album?: string;
  mbid?: string;
  isrc?: string;
}

export interface GuestPlaylist {
  id: string;
  name: string;
  tracks: GuestTrackRef[];
  updatedAt: number;
}

export interface GuestCollection {
  version: 1;
  favorites: GuestTrackRef[];
  playlists: GuestPlaylist[];
}

export const GUEST_STORAGE_KEY = 'soulsync.demo.guestCollection.v1';

function emptyCollection(): GuestCollection {
  return { version: 1, favorites: [], playlists: [] };
}

export function loadGuestCollection(
  storage: Pick<Storage, 'getItem'> = globalThis.localStorage,
): GuestCollection {
  try {
    const raw = storage.getItem(GUEST_STORAGE_KEY);
    if (!raw) return emptyCollection();
    const parsed = JSON.parse(raw) as Partial<GuestCollection>;
    return {
      version: 1,
      favorites: Array.isArray(parsed.favorites) ? parsed.favorites : [],
      playlists: Array.isArray(parsed.playlists) ? parsed.playlists : [],
    };
  } catch {
    return emptyCollection();
  }
}

export function saveGuestCollection(
  collection: GuestCollection,
  storage: Pick<Storage, 'setItem'> = globalThis.localStorage,
): void {
  storage.setItem(GUEST_STORAGE_KEY, JSON.stringify(collection));
}

export function toggleGuestFavorite(
  track: GuestTrackRef,
  storage: Pick<Storage, 'getItem' | 'setItem'> = globalThis.localStorage,
): GuestCollection {
  const current = loadGuestCollection(storage);
  const exists = current.favorites.some((t) => t.id === track.id);
  const next: GuestCollection = {
    ...current,
    favorites: exists
      ? current.favorites.filter((t) => t.id !== track.id)
      : [...current.favorites, track],
  };
  saveGuestCollection(next, storage);
  return next;
}

export function createGuestPlaylist(
  name: string,
  tracks: GuestTrackRef[] = [],
  storage: Pick<Storage, 'getItem' | 'setItem'> = globalThis.localStorage,
): GuestCollection {
  const cleaned = name.trim();
  if (!cleaned) return loadGuestCollection(storage);
  const current = loadGuestCollection(storage);
  const id = `guest-pl-${Date.now()}-${current.playlists.length + 1}`;
  const next: GuestCollection = {
    ...current,
    playlists: [
      ...current.playlists,
      { id, name: cleaned, tracks: [...tracks], updatedAt: Date.now() },
    ],
  };
  saveGuestCollection(next, storage);
  return next;
}

export function addTrackToGuestPlaylist(
  playlistId: string,
  track: GuestTrackRef,
  storage: Pick<Storage, 'getItem' | 'setItem'> = globalThis.localStorage,
): GuestCollection {
  const current = loadGuestCollection(storage);
  const next: GuestCollection = {
    ...current,
    playlists: current.playlists.map((pl) =>
      pl.id === playlistId && !pl.tracks.some((t) => t.id === track.id)
        ? { ...pl, tracks: [...pl.tracks, track], updatedAt: Date.now() }
        : pl,
    ),
  };
  saveGuestCollection(next, storage);
  return next;
}

export function clearGuestCollection(
  storage: Pick<Storage, 'removeItem'> = globalThis.localStorage,
): void {
  storage.removeItem(GUEST_STORAGE_KEY);
}

export interface GuestImportResponse {
  success: boolean;
  favorites_imported: number;
  playlists_imported: number;
  tracks_matched_in_library: number;
}

/**
 * 1-click guest-to-server import: uploads client-side localStorage favorites
 * and playlists to a live SoulSync server and clears guest storage on success.
 */
export async function importGuestCollectionToServer(
  postFn: (path: string, body: GuestCollection) => Promise<GuestImportResponse>,
  storage: Pick<Storage, 'getItem' | 'removeItem'> = globalThis.localStorage,
): Promise<GuestImportResponse> {
  const payload = loadGuestCollection(storage);
  const result = await postFn('player/music/guest-import', payload);
  if (result.success) {
    clearGuestCollection(storage);
  }
  return result;
}
