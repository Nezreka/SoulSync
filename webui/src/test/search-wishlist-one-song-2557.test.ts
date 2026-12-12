import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * #2557: Add to Wishlist on a song opened from search put it on the wishlist
 * twice. the search dialog makes up an album for the one song (no id), and
 * one picked song out of one counted as "the whole release", so the album
 * got wishlisted too and its mirror queued the song again.
 */

const WISHLIST = readFileSync(resolve(process.cwd(), 'static/wishlist-tools.js'), 'utf8');

function loadAdd(processes: Record<string, unknown>) {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(
    'activeDownloadProcesses',
    'showToast',
    'previewModalOwnership',
    'checkMusicRequestQuota',
    'getDownloadModalQualityProfileId',
    'closeDownloadMissingModal',
    'wishlistAddLabel',
    'WISHLIST_ADD_LABEL',
    'announceWishlistRequest',
    '_withLockedAlbumType',
    [
      extractFunction('addModalTracksToWishlist', WISHLIST),
      'return addModalTracksToWishlist;',
    ].join('\n'),
  )(
    processes,
    vi.fn(),
    async () => {},
    async () => true,
    () => null,
    async () => {},
    () => 'Add to Wishlist',
    'Add to Wishlist',
    () => false,
    (a: unknown) => a,
  ) as (id: string) => Promise<void>;
}

const song = {
  id: 'dz1',
  name: "Choosin' Texas",
  artists: ['Ella Langley'],
  album: { name: "Choosin' Texas", id: null },
};

afterEach(() => {
  vi.unstubAllGlobals();
  delete (window as { monitorAddedTracks?: unknown }).monitorAddedTracks;
});

describe('one song from search is never its whole release', () => {
  it.each([
    ['search song, made-up album', { name: "Choosin' Texas", id: null }, false],
    ['artist page album, every track', { name: 'Real Album', id: 'al1' }, true],
  ])('%s', async (_label, album, whole) => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        json: () => Promise.resolve({ success: true, lib2_album_id: 7 }),
      }),
    );
    const monitor = vi.fn(
      async (_added: number, _rows: unknown[], _whole?: boolean) =>
        'Added 1 track to your Wishlist',
    );
    (window as { monitorAddedTracks?: unknown }).monitorAddedTracks = monitor;
    const add = loadAdd({ s1: { status: 'idle', tracks: [song], ownedIndices: new Set(), album } });
    await add('s1');
    expect(monitor).toHaveBeenCalledTimes(1);
    expect(monitor.mock.calls[0][2]).toBe(whole);
  });
});
