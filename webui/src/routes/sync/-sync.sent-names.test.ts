// Names the page makes up when the source gave none are sent on with the song.
// The server knows exactly these, in English: "Unknown Artist" is nobody, and
// "Various Artists" is the folder for a mixed list. Translated, it would look
// for a band of that name and file the songs under it.

import { describe, expect, it, vi } from 'vitest';

import { phaseText } from './-sync.core';
import { syncHistoryDownloadArtist, syncHistoryResyncTracks } from './-sync.history';
import { buildDownloadTracks } from './-sync.modal-core';

vi.mock('@/i18n', async (load) => ({
  ...(await load<typeof import('@/i18n')>()),
  t: (key: string) => `translated ${key}`,
}));

describe('names that go to the server are not translated', () => {
  it('while the words on the page are', () => {
    expect(phaseText('fresh')).toMatch(/^translated /);
  });

  it('a list synced again', () => {
    expect(syncHistoryResyncTracks([{ name: 'A' }])[0].artists).toEqual(['Unknown Artist']);
  });

  it('a download from the identify window', () => {
    const [track] = buildDownloadTracks([{ spotify_track: 'Song', status_class: 'found' }]);
    expect(track).toMatchObject({ name: 'Song', artists: ['Unknown Artist'] });
  });

  it('a mixed list downloaded again', () => {
    expect(syncHistoryDownloadArtist(null)).toEqual({
      id: 'resync_artist',
      name: 'Various Artists',
    });
    const kept = { id: '7', name: 'Bonobo' };
    expect(syncHistoryDownloadArtist(kept)).toBe(kept);
  });
});
