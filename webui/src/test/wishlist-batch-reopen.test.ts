import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * #1982 (cremonies): opening a running wishlist batch showed "0 tracks" and
 * an empty table while 32 downloaded. The modal re-fetched the wishlist by
 * the batch's cycle; a playlist run's cycle is "playlist", which no wishlist
 * track is. It builds the rows from the batch's own tasks now, each at its
 * track_index, where the status poll looks for it.
 */
const SRC = readFileSync(resolve(process.cwd(), 'static/downloads.js'), 'utf8');

function load(): (batchId: string) => Promise<{ name: string; artists: string[] }[] | null> {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(
    `${extractFunction('_wishlistBatchRows', SRC)}; ${extractFunction('_wishlistBatchTracks', SRC)}; return _wishlistBatchTracks;`,
  )();
}

afterEach(() => vi.unstubAllGlobals());

describe('reopening a running wishlist batch', () => {
  it('builds the rows from the batch tasks, in track_index order', async () => {
    const fetchMock = vi.fn(
      async () =>
        new Response(
          JSON.stringify({
            tasks: [
              { track_index: 2, track_info: { name: 'Run Away', artist: 'Ritual Mental' } },
              {
                track_index: 0,
                track_info: { track_name: 'Where Do You Go', artists: ['No Mercy'] },
              },
            ],
          }),
        ),
    );
    vi.stubGlobal('fetch', fetchMock);
    const tracks = await load()('batch-7');
    expect(fetchMock).toHaveBeenCalledWith('/api/playlists/batch-7/download_status');
    expect(tracks?.map((t) => [t.name, t.artists])).toEqual([
      ['Where Do You Go', ['No Mercy']],
      ['…', []],
      ['Run Away', ['Ritual Mental']],
    ]);
  });

  it('gives null while a batch with no tasks names no rows (an older server)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ tasks: [] }))),
    );
    expect(await load()('batch-7')).toBeNull();
  });

  // #2782 (gskinner): one hearted song opened as "the whole album, every
  // track On Wishlist". With no tasks yet the modal read the whole wishlist
  // and called it this batch. It shows the batch's own rows now.
  it('shows only the batch rows while it has no tasks, never the whole wishlist', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/wishlist/tracks'
        ? new Response(
            JSON.stringify({
              tracks: [
                { spotify_track_id: 'trk-1::alb-1', name: 'Song 1', artists: ['Singer'] },
                { spotify_track_id: 'trk-3::alb-1', name: 'Hit Song', artists: ['Singer'] },
                { spotify_track_id: 'trk-5::alb-1', name: 'Song 5', artists: ['Singer'] },
              ],
            }),
          )
        : new Response(
            JSON.stringify({ phase: 'queued', wishlist_rows: [{ key: 'trk-3::alb-1', index: 1 }] }),
          ),
    );
    vi.stubGlobal('fetch', fetchMock);
    const tracks = await load()('batch-7');
    expect(tracks?.map((t) => t.name)).toEqual(['…', 'Hit Song']);
  });

  it('reads the wishlist as before when the batch names an empty list', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response(JSON.stringify({ phase: 'queued', wishlist_rows: [] }))),
    );
    expect(await load()('batch-7')).toBeNull();
  });

  it('shows an empty batch when its rows have left the wishlist', async () => {
    const fetchMock = vi.fn(async (url: string) =>
      url === '/api/wishlist/tracks'
        ? new Response(JSON.stringify({ tracks: [{ spotify_track_id: 'other', name: 'Other' }] }))
        : new Response(
            JSON.stringify({ phase: 'analysis', wishlist_rows: [{ key: 'gone', index: 0 }] }),
          ),
    );
    vi.stubGlobal('fetch', fetchMock);
    expect(await load()('batch-7')).toEqual([]);
  });

  it('never filters the wishlist by a cycle that is not a category', () => {
    expect(SRC).toMatch(/if \(category !== 'albums' && category !== 'singles'\) category = null;/);
    const spotify = readFileSync(resolve(process.cwd(), 'static/sync-spotify.js'), 'utf8');
    expect(spotify).toContain('openDownloadMissingWishlistModal(current_cycle, null, batch_id)');
  });
});
