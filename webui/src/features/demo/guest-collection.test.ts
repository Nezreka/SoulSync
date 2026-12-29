import { describe, expect, it } from 'vitest';

import {
  addTrackToGuestPlaylist,
  createGuestPlaylist,
  importGuestCollectionToServer,
  loadGuestCollection,
  toggleGuestFavorite,
  type GuestTrackRef,
} from './guest-collection';

function makeMemoryStorage() {
  const map = new Map<string, string>();
  return {
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => {
      map.set(k, v);
    },
    removeItem: (k: string) => {
      map.delete(k);
    },
  };
}

const SAMPLE_TRACK: GuestTrackRef = {
  id: 'cc0-gymnopedie-1',
  title: 'Gymnopédie No. 1',
  artist: 'Erik Satie',
  album: 'Three Gymnopédies',
};

describe('guest-collection (Zero-Install CC0 Demo Mode)', () => {
  it('stores favorites and playlists in localStorage and toggles cleanly', () => {
    const storage = makeMemoryStorage();
    expect(loadGuestCollection(storage).favorites).toEqual([]);

    toggleGuestFavorite(SAMPLE_TRACK, storage);
    expect(loadGuestCollection(storage).favorites).toHaveLength(1);

    const withPl = createGuestPlaylist('Late Night Piano', [], storage);
    expect(withPl.playlists).toHaveLength(1);
    const plId = withPl.playlists[0].id;

    addTrackToGuestPlaylist(plId, SAMPLE_TRACK, storage);
    addTrackToGuestPlaylist(plId, SAMPLE_TRACK, storage); // deduplicated
    expect(loadGuestCollection(storage).playlists[0].tracks).toHaveLength(1);

    toggleGuestFavorite(SAMPLE_TRACK, storage);
    expect(loadGuestCollection(storage).favorites).toHaveLength(0);
  });

  it('imports guest collection to server and clears localStorage on success', async () => {
    const storage = makeMemoryStorage();
    toggleGuestFavorite(SAMPLE_TRACK, storage);
    createGuestPlaylist('Favorites Export', [SAMPLE_TRACK], storage);

    let capturedPath = '';
    const res = await importGuestCollectionToServer(async (path, body) => {
      capturedPath = path;
      expect(body.favorites).toHaveLength(1);
      expect(body.playlists).toHaveLength(1);
      return {
        success: true,
        favorites_imported: 1,
        playlists_imported: 1,
        tracks_matched_in_library: 0,
      };
    }, storage);

    expect(capturedPath).toBe('player/music/guest-import');
    expect(res.success).toBe(true);
    expect(loadGuestCollection(storage).favorites).toEqual([]);
    expect(loadGuestCollection(storage).playlists).toEqual([]);
  });
});
