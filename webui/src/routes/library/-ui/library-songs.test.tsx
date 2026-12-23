import { createMemoryHistory } from '@tanstack/react-router';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { AddToPlaylistHost, closeAddToPlaylist } from '@/features/playlists/add-to-playlist';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { LibrarySong } from '../-library-v2.songs';

/**
 * #1906: search your library by song title. Through the real router, like the
 * page's other tests: the view lives in the URL. Library v2: the Songs section
 * of the catalogue page (`?section=songs`), catalogue ids, and a removal goes
 * through the journaled album-scoped file delete.
 */

function song(over: Partial<LibrarySong> & { id: number | string }): LibrarySong {
  const trackId = Number.parseInt(String(over.id), 10);
  return {
    track_id: trackId,
    file_ids: [trackId * 10],
    title: `Song ${over.id}`,
    artist_name: 'Morgan Wallen',
    artist_id: 1,
    album_id: trackId,
    album_title: 'Dangerous',
    album_thumb_url: null,
    year: 2021,
    track_number: trackId,
    disc_number: 1,
    duration: 157000,
    bitrate: 900,
    format: 'FLAC',
    file_path: `/m/${over.id}.flac`,
    play_count: 0,
    copies: 1,
    ...over,
  };
}

const PROOF = [
  song({
    id: 1,
    title: 'You Proof',
    album_title: 'Dangerous',
    copies: 2,
    bit_depth: 24,
    sample_rate: 96000,
  }),
  song({
    id: 2,
    title: 'You Proof',
    album_title: 'Dangerous: The Double Album',
    copies: 2,
    format: 'MP3',
    bitrate: 320,
  }),
];

let requested: { url: string; method: string; body?: unknown }[] = [];
let canWrite = true;
let songs: LibrarySong[] = PROOF;
let songTotal = 2;
let capped = false;
/** #2548: pages past the first; 0 keeps the list to one page */
let songPages = 0;
let artistRows: { id: number; name: string }[] = [{ id: 1, name: 'Morgan Wallen' }];
let copiesRows: LibrarySong[] = [];
/** every id the filters match, for "select all matching" */
let matching: number[] = [];
let songsFail = false;
/** the disk refuses the delete: the route answers success with a failed item */
let fileDeleteFails = false;
/** a search whose request never answers, to see the list while it loads */
let holdSearch = '';

function stubFetch() {
  requested = [];
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = input instanceof Request ? input.url : String(input);
      const method = (input instanceof Request ? input.method : init?.method) || 'GET';
      const sent =
        input instanceof Request && method !== 'GET'
          ? await input.clone().text()
          : String(init?.body ?? '');
      requested.push({ url, method, ...(sent ? { body: JSON.parse(sent) } : {}) });
      let body: unknown = {};
      if (holdSearch && url.includes(`search=${holdSearch}`)) {
        return new Promise<Response>(() => {});
      }
      if (url.includes('/copies')) {
        body = { success: true, copies: copiesRows };
      } else if (url.includes('/api/user-playlists/liked')) {
        body = { success: true, id: 1, added: 1, removed: 1, track_count: 1 };
      } else if (url.includes('/api/library/v2/enabled')) {
        body = { success: true, enabled: true, can_write: canWrite };
      } else if (url.includes('/api/library/v2/import/status')) {
        body = { running: false, stage: 'idle', artwork_cache: { running: false } };
      } else if (url.includes('/api/library/v2/mirror-status')) {
        body = { success: true, pending: 0, failed: 0 };
      } else if (url.includes('/file-delete-preview')) {
        body = { success: true, preview_token: 'tok', unsafe_count: 0, files: [] };
      } else if (fileDeleteFails && url.includes('/file-delete')) {
        body = {
          success: true,
          operation: {
            id: 'op',
            status: 'partial',
            items: [{ status: 'failed', error: 'Permission denied' }],
          },
        };
      } else if (url.includes('/file-delete') || url.includes('/file-remove')) {
        body = { success: true, operation: { id: 'op', status: 'completed', items: [] } };
      } else if (url.includes('/api/library/v2/songs/ids')) {
        body = { success: true, ids: matching, total: matching.length, capped: false };
      } else if (songsFail && url.includes('/api/library/v2/songs')) {
        body = { success: false, error: 'database is busy' };
      } else if (matching.length && url.includes('owned_only=1')) {
        // the matches themselves, a page at a time as the server gives them
        const asked = new URL(url, 'http://x').searchParams;
        const limit = Number(asked.get('limit'));
        const page = Number(asked.get('page'));
        body = {
          success: true,
          songs: matching.slice((page - 1) * limit, page * limit).map((id) => song({ id })),
          pagination: { page, limit, has_next: page * limit < matching.length },
        };
      } else if (url.includes('/api/library/v2/songs')) {
        const page = Number(new URL(url, 'http://x').searchParams.get('page') ?? 1);
        body = {
          success: true,
          // a later page's songs are other songs: their ids move on
          songs:
            page > 1
              ? songs.map((x) => ({
                  ...x,
                  id: Number(x.id) + (page - 1) * 100,
                  track_id: Number(x.track_id) + (page - 1) * 100,
                }))
              : songs,
          pagination: {
            page,
            limit: 75,
            total_count: songTotal,
            total_capped: capped,
            total_pages: Math.max(1, Math.ceil(songTotal / 75)),
            has_prev: page > 1,
            has_next: page < songPages,
          },
        };
      } else if (url.includes('/api/library/v2/artists')) {
        body = {
          success: true,
          artists: artistRows,
          pagination: {
            page: 1,
            limit: 75,
            total_count: artistRows.length,
            total_pages: 1,
            has_prev: false,
            has_next: false,
          },
        };
      } else if (url.includes('/api/library/unmatched-summary')) {
        body = { success: true, count: 0, artist_id: null };
      }
      return new Response(JSON.stringify(body), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }),
  );
}

function renderPage(entry: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [entry] });
  const router = createAppRouter({ history, queryClient });
  return { router, ...render(<AppRouterProvider router={router} queryClient={queryClient} />) };
}

const songCalls = () => requested.filter((r) => r.url.includes('/api/library/v2/songs'));

beforeEach(() => {
  songs = PROOF;
  songTotal = 2;
  capped = false;
  songPages = 0;
  artistRows = [{ id: 1, name: 'Morgan Wallen' }];
  copiesRows = [];
  matching = [];
  songsFail = false;
  fileDeleteFails = false;
  holdSearch = '';
  canWrite = true;
  window.SoulSyncWebShellBridge = createShellBridge();
  window.showLibraryDownloadsSection = vi.fn();
  window.showToast = vi.fn();
  window.currentMusicSourceName = 'spotify';
  stubFetch();
});
afterEach(() => {
  vi.unstubAllGlobals();
  delete window.SoulSyncWebShellBridge;
  delete window.showLibraryDownloadsSection;
});

describe('the Songs view', () => {
  it('lists songs with their album, so two copies read as two copies', async () => {
    renderPage('/library?section=songs&q=you%20proof');
    const rows = await screen.findAllByText('You Proof');
    expect(rows).toHaveLength(2);
    expect(screen.getByText('Dangerous')).toBeTruthy();
    expect(screen.getByText('Dangerous: The Double Album')).toBeTruthy();
    expect(screen.getAllByText('2 copies')).toHaveLength(2);
    // the quality reads the way the track table prints it
    expect(screen.getByText('FLAC · 24bit/96kHz · 900 kbps')).toBeTruthy();
    expect(screen.getByText('MP3 · 320 kbps')).toBeTruthy();
    const params = new URL(songCalls().at(-1)!.url, 'http://x').searchParams;
    expect(params.get('search')).toBe('you proof');
    // the library's own list asks for wishlisted and enriched hits too; the
    // server answers every other caller (player, apps) with owned songs only
    expect(params.get('catalogue')).toBe('1');
    expect(screen.getByText('2 matches')).toBeTruthy();
  });

  it('plays the song and the list after it, from its file', async () => {
    const playTrackList = vi.fn(async () => ({}));
    window.playTrackList = playTrackList as never;
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByLabelText('Play You Proof')[0]);
    const [queue, context] = playTrackList.mock.calls[0] as unknown as [
      Record<string, unknown>[],
      string,
    ];
    // the catalogue id rides typed; `id` is the media server's, never a v2 id
    expect(queue.map((t) => t.lib2_track_id)).toEqual([1, 2]);
    expect(queue[0]).toMatchObject({ id: null, file_path: '/m/1.flac', is_library: true });
    expect(context).toBe('Your songs');
    delete window.playTrackList;
  });

  it('a capped count reads as "N+"', async () => {
    songs = [song({ id: 1, title: 'Love Story' })];
    songTotal = 1000;
    capped = true;
    renderPage('/library?section=songs&q=love');
    // the search's hit is marked, so the title is split around it
    await screen.findByRole('mark');
    expect(screen.getByText('1,000+ matches')).toBeTruthy();
  });

  it('an admin can delete a song, file and all, through the delete dialog', async () => {
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByLabelText('More for You Proof')[0]);
    fireEvent.click(await screen.findByText('Delete…'));
    fireEvent.click(await screen.findByText('Delete File Too'));
    // previewed, then deleted with that preview's token: the song's own file
    await waitFor(() =>
      expect(requested).toContainEqual({
        url: expect.stringContaining('/api/library/v2/albums/1/file-delete'),
        method: 'POST',
        body: { preview_token: 'tok', file_ids: [10] },
      }),
    );
    expect(
      requested.some((r) =>
        r.url.includes('/api/library/v2/albums/1/file-delete-preview?file_ids=10'),
      ),
    ).toBe(true);
    // the list refetches so the row is gone
    await waitFor(() => expect(songCalls().length).toBeGreaterThan(1));
  });

  it.each([
    ['Delete Files Too', true],
    ['Remove from Library', false],
  ])('several songs at once: %s', async (button, files) => {
    renderPage('/library?section=songs');
    const boxes = await screen.findAllByLabelText('Select You Proof');
    boxes.forEach((box) => fireEvent.click(box));
    fireEvent.click(await screen.findByText('Delete…'));
    fireEvent.click(await screen.findByText(button));
    await waitFor(() =>
      expect(requested).toContainEqual({
        url: expect.stringContaining('/api/library/v2/songs/bulk-delete'),
        method: 'POST',
        body: { ids: [1, 2], delete_files: files, blacklist: false, cleanup_empty: true },
      }),
    );
    // asked before anything went: which playlists have them
    expect(requested).toContainEqual({
      url: '/api/library/v2/playlists-holding',
      method: 'POST',
      body: { track_ids: [1, 2] },
    });
  });

  it('a song with two copies deletes only the file its row shows', async () => {
    // a FLAC + MP3 pair is one row; 3.6.1 removed that row's file, never both
    songs = [song({ id: 1, title: 'You Proof', copies: 2, file_ids: [10, 11], file_id: 11 })];
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByLabelText('More for You Proof')[0]);
    fireEvent.click(await screen.findByText('Delete…'));
    fireEvent.click(await screen.findByText('Delete File Too'));
    await waitFor(() =>
      expect(requested).toContainEqual({
        url: expect.stringContaining('/api/library/v2/albums/1/file-delete'),
        method: 'POST',
        body: { preview_token: 'tok', file_ids: [11] },
      }),
    );
    expect(requested.some((r) => r.url.includes('file_ids=10'))).toBe(false);
    // it still plays from the other file, so there's nothing to warn about
    expect(requested.some((r) => r.url.includes('playlists-holding'))).toBe(false);
    songs = PROOF;
  });

  it('everyone else gets play, playlist and open, but no delete', async () => {
    canWrite = false;
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByLabelText('More for You Proof')[0]);
    expect(await screen.findByText('Open album')).toBeTruthy();
    expect(screen.queryByText('Delete…')).toBeNull();
    expect(screen.getAllByLabelText('Add You Proof to a playlist').length).toBe(2);
  });

  it('clicking the artist name navigates directly to the artist in the library', async () => {
    songs = [song({ id: 1, title: 'You Proof', artist_id: 7, artist_name: 'Morgan Wallen' })];
    songTotal = 1;
    const { router } = renderPage('/library?section=songs&q=you%20proof');
    const artistLink = await screen.findByRole('link', { name: 'Morgan Wallen' });
    fireEvent.click(artistLink);
    await waitFor(() => {
      expect(router.state.location.search.artist).toBe(7);
      expect(router.state.location.search.album).toBeUndefined();
    });
  });

  it('renders wishlisted and enriched unowned search hits without play/delete and opens their album on click', async () => {
    const playTrackList = vi.fn(async () => ({}));
    window.playTrackList = playTrackList as never;
    songs = [
      song({
        id: 10,
        title: 'Before I Die',
        artist_id: 9,
        artist_name: 'ShadowStep',
        album_id: 42,
        album_title: 'Wanted Single',
        file_path: '',
        file_ids: [],
        format: '',
        bitrate: null,
        copies: 0,
        wishlisted: true,
      }),
      song({
        id: 11,
        title: 'Missing Album Track',
        artist_id: 9,
        artist_name: 'ShadowStep',
        album_id: 43,
        album_title: 'Enriched LP',
        file_path: '',
        file_ids: [],
        format: '',
        bitrate: null,
        copies: 0,
        wishlisted: false,
      }),
    ];
    songTotal = 2;
    const { router } = renderPage('/library?section=songs&q=shadow');
    await screen.findByText('Before I Die');
    expect(screen.getByText('Wishlisted')).toBeTruthy();
    expect(screen.getByText('Not downloaded')).toBeTruthy();
    expect(screen.queryByLabelText('Select Before I Die')).toBeNull();
    expect(screen.getByLabelText('Play Before I Die')).toBeDisabled();

    // More menu has Open album / Open artist, never Delete…
    fireEvent.click(screen.getByLabelText('More for Before I Die'));
    expect(await screen.findByText('Open album')).toBeTruthy();
    expect(screen.queryByText('Delete…')).toBeNull();

    // Clicking the unowned row opens its album instead of trying to play a missing file
    fireEvent.click(row(10));
    expect(playTrackList).not.toHaveBeenCalled();
    await waitFor(() => expect(router.state.location.search.album).toBe(42));
    delete window.playTrackList;
  });
});

describe('a library search finds songs from any view', () => {
  it('shows the best song matches above the artists, and goes to all of them', async () => {
    songTotal = 12;
    const { router } = renderPage('/library?q=you%20proof');
    const strip = await screen.findByRole('region', { name: 'Songs that match' });
    expect(within(strip).getAllByText('You Proof')).toHaveLength(2);
    // the strip asks for a few, regardless of the view's letter or page
    const params = new URL(songCalls()[0].url, 'http://x').searchParams;
    expect(params.get('limit')).toBe('5');
    fireEvent.click(within(strip).getByText('See all 12 songs →'));
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ section: 'songs', q: 'you proof' }),
    );
  });

  it('found songs but no artists is not "not in your library"', async () => {
    artistRows = [];
    renderPage('/library?q=you%20proof');
    await screen.findByRole('region', { name: 'Songs that match' });
    expect(await screen.findByText('No artists match this view')).toBeTruthy();
    expect(await screen.findByText('The songs above match.')).toBeTruthy();
  });

  it('no strip for a one-letter search, or in the Songs view itself', async () => {
    renderPage('/library?q=y');
    await screen.findByText('Morgan Wallen');
    expect(screen.queryByRole('region', { name: 'Songs that match' })).toBeNull();
    expect(songCalls()).toHaveLength(0);
  });
});

const lastSongsParams = () => new URL(songCalls().at(-1)!.url, 'http://x').searchParams;
const THREE = [
  song({ id: 1, title: 'Hangin On' }),
  song({ id: 2, title: 'You Proof' }),
  song({ id: 3, title: 'Sand in My Boots' }),
];
const row = (id: number) => document.querySelector(`[data-song-id="${id}"]`) as HTMLElement;

describe('best in class: playing', () => {
  it('a click on a row plays it and the rest of the list after it', async () => {
    songs = THREE;
    const playTrackList = vi.fn(async () => ({}));
    window.playTrackList = playTrackList as never;
    renderPage('/library?section=songs');
    await screen.findByText('You Proof');
    fireEvent.click(row(2));
    const queue = (playTrackList.mock.calls[0] as unknown as [{ lib2_track_id: number }[]])[0];
    expect(queue.map((t) => t.lib2_track_id)).toEqual([2, 3]);
    delete window.playTrackList;
  });

  it('Play all queues the whole view, up to 500, in its order', async () => {
    songs = THREE;
    const playTrackList = vi.fn(async () => ({}));
    window.playTrackList = playTrackList as never;
    renderPage('/library?section=songs&songSort=artist');
    await screen.findByText('You Proof');
    fireEvent.click(screen.getByText('Play all'));
    await waitFor(() => expect(playTrackList).toHaveBeenCalled());
    expect(lastSongsParams().get('limit')).toBe('500');
    expect(lastSongsParams().get('sort')).toBe('artist');
    const [queue, context] = playTrackList.mock.calls[0] as unknown as [
      { lib2_track_id: number }[],
      string,
    ];
    expect(queue.map((t) => t.lib2_track_id)).toEqual([1, 2, 3]);
    expect(context).toBe('Your songs');
    delete window.playTrackList;
  });

  it('Shuffle plays the whole library, and says when nothing is there', async () => {
    songs = THREE;
    const shuffle = vi.fn(async () => ({ status: 'played' }));
    const toast = vi.fn();
    window.shuffleLibraryView = shuffle;
    window.showToast = toast;
    renderPage('/library?section=songs');
    await screen.findByText('You Proof');
    expect(screen.getByText('Shuffle').title).toBe('Shuffle your whole library');
    fireEvent.click(screen.getByText('Shuffle'));
    await waitFor(() => expect(shuffle).toHaveBeenCalledWith({}, 'Your songs'));
    expect(toast).not.toHaveBeenCalled();
    shuffle.mockResolvedValue({ status: 'empty' });
    await waitFor(() =>
      expect((screen.getByText('Shuffle') as HTMLButtonElement).disabled).toBe(false),
    );
    fireEvent.click(screen.getByText('Shuffle'));
    await waitFor(() => expect(toast).toHaveBeenCalledWith('Nothing here to play', 'info'));
    delete window.shuffleLibraryView;
  });

  it('Shuffle on a filtered view plays everything the filters show', async () => {
    songs = THREE;
    const shuffle = vi.fn(async () => ({ status: 'played' }));
    window.shuffleLibraryView = shuffle;
    renderPage('/library?section=songs&dupes=true&quality=lossless&letter=y&q=proof');
    await screen.findByText(/Proof/);
    expect(screen.getByText('Shuffle').title).toBe('Shuffle all of these songs');
    fireEvent.click(screen.getByText('Shuffle'));
    await waitFor(() => expect(shuffle).toHaveBeenCalled());
    expect(shuffle.mock.calls).toEqual([
      [{ search: 'proof', letter: 'y', dupes: '1', quality: 'lossless' }, 'Songs matching "proof"'],
    ]);
    delete window.shuffleLibraryView;
  });

  it('#2548: no page numbers, the next page joins the list as you scroll', async () => {
    songs = THREE;
    songTotal = 75 * 3;
    songPages = 3;
    renderPage('/library?section=songs&page=6');
    await screen.findAllByText('You Proof', undefined, { timeout: 10_000 });
    expect(screen.queryByRole('navigation', { name: 'Pages' })).toBeNull();
    // the list starts at its top whatever page an old link names
    expect(lastSongsParams().get('page')).toBe('1');
    expect(screen.getByText('1 to 3 of 225 songs')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => expect(lastSongsParams().get('page')).toBe('2'), { timeout: 10_000 });
    // page two is added under page one, not swapped in for it
    await waitFor(() => expect(screen.getAllByText('You Proof')).toHaveLength(2), {
      timeout: 10_000,
    });
    // the filters ride along on every page
    expect(lastSongsParams().get('limit')).toBe('75');
  });

  it('#2548: while a new filter loads, the old list shows its first page only, nothing more', async () => {
    songs = THREE;
    songTotal = 75 * 3;
    songPages = 3;
    holdSearch = 'zzz';
    const { router } = renderPage('/library?section=songs');
    await screen.findAllByText('You Proof', undefined, { timeout: 10_000 });
    fireEvent.click(screen.getByRole('button', { name: 'Load more' }));
    await waitFor(() => expect(screen.getAllByText('You Proof')).toHaveLength(2), {
      timeout: 10_000,
    });
    await act(async () => {
      await router.navigate({ to: '/library', search: (p) => ({ ...p, q: 'zzz' }) as never });
    });
    await waitFor(() => expect(lastSongsParams().get('search')).toBe('zzz'), { timeout: 10_000 });
    // the old filter's second page is gone, and no Load more asks under it
    await waitFor(() => expect(screen.getAllByText('You Proof')).toHaveLength(1), {
      timeout: 10_000,
    });
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull();
  }, 30_000);

  it('the playing song wears moving bars, still ones when paused', async () => {
    songs = THREE;
    renderPage('/library?section=songs');
    await screen.findByText('You Proof');
    // the player announces the queue row: its catalogue id, a null server id
    fireEvent(
      window,
      new CustomEvent('ss:now-playing', { detail: { id: null, lib2_track_id: 2 } }),
    );
    await waitFor(() => expect(row(2).hasAttribute('data-playing')).toBe(true));
    expect(row(1).hasAttribute('data-playing')).toBe(false);
    fireEvent(window, new CustomEvent('ss:now-playing', { detail: null }));
    await waitFor(() => expect(row(2).hasAttribute('data-playing')).toBe(false));
  });
});

describe('best in class: choosing songs', () => {
  it('ticking a song turns a row click into a tick, and shift ticks a range', async () => {
    songs = THREE;
    const playTrackList = vi.fn(async () => ({}));
    window.playTrackList = playTrackList as never;
    renderPage('/library?section=songs');
    await screen.findByText('You Proof');
    fireEvent.click(screen.getByLabelText('Select Hangin On'));
    expect(screen.getByText('1 selected')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('Select Sand in My Boots'), { shiftKey: true });
    expect(screen.getByText('3 selected')).toBeTruthy();
    fireEvent.click(row(2));
    expect(screen.getByText('2 selected')).toBeTruthy();
    expect(playTrackList).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('Clear'));
    expect(screen.queryByText(/selected$/)).toBeNull();
    delete window.playTrackList;
  });

  describe('select all matching', () => {
    const upTo = (n: number) => Array.from({ length: n }, (_, i) => i + 1);
    const queued = (fn: ReturnType<typeof vi.fn>) =>
      (fn.mock.calls[0]![0] as { lib2_track_id: number }[]).map((t) => t.lib2_track_id);

    /** three songs on screen, ``n`` that match, all of them ticked */
    async function selectAll(n: number) {
      songs = THREE;
      songTotal = n;
      matching = upTo(n);
      renderPage('/library?section=songs&songSort=artist');
      await screen.findByText('You Proof');
      fireEvent.click(screen.getByLabelText('Select Hangin On'));
      fireEvent.click(screen.getByText(`Select all ${n.toLocaleString()} matching`));
      await screen.findByText(`${n.toLocaleString()} selected`);
    }

    it('Play and Add to queue take every match, in the order shown', async () => {
      const playTrackList = vi.fn(async () => ({}));
      const addTracksToQueue = vi.fn();
      window.playTrackList = playTrackList as never;
      window.addTracksToQueue = addTracksToQueue;
      await selectAll(1200);
      fireEvent.click(screen.getByText('▶ Play'));
      await waitFor(() => expect(playTrackList).toHaveBeenCalled());
      expect(queued(playTrackList)).toEqual(upTo(1200));
      expect(lastSongsParams().get('sort')).toBe('artist');
      fireEvent.click(await screen.findByText('Add to queue'));
      await waitFor(() => expect(addTracksToQueue).toHaveBeenCalled());
      expect(queued(addTracksToQueue)).toEqual(upTo(1200));
      expect(window.showToast).not.toHaveBeenCalled();
      delete window.playTrackList;
      delete window.addTracksToQueue;
    });

    it('leaves out a song unticked afterwards', async () => {
      const addTracksToQueue = vi.fn();
      window.addTracksToQueue = addTracksToQueue;
      await selectAll(600);
      fireEvent.click(row(2));
      await screen.findByText('599 selected');
      fireEvent.click(screen.getByText('Add to queue'));
      await waitFor(() => expect(addTracksToQueue).toHaveBeenCalled());
      expect(queued(addTracksToQueue)).toEqual(upTo(600).filter((id) => id !== 2));
      delete window.addTracksToQueue;
    });

    it('Like likes every match', async () => {
      await selectAll(600);
      fireEvent.click(screen.getByText('♥ Like'));
      await waitFor(() =>
        expect(window.showToast).toHaveBeenCalledWith('Liked 600 songs', 'success'),
      );
      // all of them, so the same button takes them back
      expect(screen.getByText('Unlike')).toBeTruthy();
    });

    it('Add to playlist hands the picker every match', async () => {
      await selectAll(600);
      render(<AddToPlaylistHost />);
      fireEvent.click(screen.getByText('Add to playlist'));
      const picker = await screen.findByRole('dialog', { name: 'Add to playlist' });
      expect(within(picker).getByText('600 songs')).toBeTruthy();
      act(() => closeAddToPlaylist());
    });

    it('past the cap it says how many it takes', async () => {
      const addTracksToQueue = vi.fn();
      window.addTracksToQueue = addTracksToQueue;
      await selectAll(5600);
      fireEvent.click(screen.getByText('Add to queue'));
      await waitFor(() => expect(addTracksToQueue).toHaveBeenCalled());
      expect(queued(addTracksToQueue)).toEqual(upTo(5000));
      expect(window.showToast).toHaveBeenCalledWith(
        '5,600 songs selected, using the first 5,000',
        'info',
      );
      delete window.addTracksToQueue;
    });

    it('says so when the songs will not load, and does nothing', async () => {
      const addTracksToQueue = vi.fn();
      window.addTracksToQueue = addTracksToQueue;
      await selectAll(600);
      songsFail = true;
      fireEvent.click(screen.getByText('Add to queue'));
      await waitFor(() =>
        expect(window.showToast).toHaveBeenCalledWith(
          "Couldn't load the selected songs: database is busy",
          'error',
        ),
      );
      expect(addTracksToQueue).not.toHaveBeenCalled();
      expect(screen.getByText('600 selected')).toBeTruthy();
      delete window.addTracksToQueue;
    });
  });

  it('the heart likes a song, and says so', async () => {
    songs = THREE;
    renderPage('/library?section=songs');
    await screen.findByText('You Proof');
    const heart = screen.getByLabelText('Like You Proof');
    fireEvent.click(heart);
    await waitFor(() =>
      expect(requested).toContainEqual(
        expect.objectContaining({
          url: expect.stringContaining('/api/user-playlists/liked'),
          method: 'POST',
        }),
      ),
    );
    expect(screen.getByLabelText('Unlike You Proof').getAttribute('aria-pressed')).toBe('true');
  });

  it('a liked song reads as liked', async () => {
    songs = [song({ id: 1, title: 'Hangin On', liked: true })];
    renderPage('/library?section=songs');
    expect(await screen.findByLabelText('Unlike Hangin On')).toBeTruthy();
  });
});

describe('best in class: filters, sorts, searching', () => {
  it('the filters and sorts go to the server and live in the url', async () => {
    const { router } = renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getByText('Duplicates'));
    await waitFor(() => expect(lastSongsParams().get('dupes')).toBe('1'));
    fireEvent.click(screen.getByText('Lossless'));
    await waitFor(() => expect(lastSongsParams().get('quality')).toBe('lossless'));
    fireEvent.change(screen.getByLabelText('Sort songs'), { target: { value: 'year' } });
    await waitFor(() => expect(lastSongsParams().get('sort')).toBe('year'));
    expect(router.state.location.search).toMatchObject({ dupes: true, quality: 'lossless' });
    // leaving songs drops the song-only filters
    fireEvent.click(screen.getByText('Artists'));
    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ dupes: false, quality: '' }),
    );
  });

  it('a new search keeps the last results on screen, dimmed, until it answers', async () => {
    const { router } = renderPage('/library?section=songs&q=proof');
    await screen.findAllByRole('mark');
    holdSearch = 'pending';
    void router.navigate({ to: '/library', search: { section: 'songs', q: 'pending' } });
    await waitFor(() =>
      expect(document.querySelector('#library-songs-list')?.hasAttribute('data-stale')).toBe(true),
    );
    expect(document.querySelectorAll('#library-songs-list li')).toHaveLength(2);
    // and the songs view never waits on an artists search it doesn't show
    expect(requested.some((r) => r.url.includes('/api/library/v2/artists'))).toBe(false);
  });
});

describe('best in class: copies', () => {
  it('compares the copies, best file first, and keeps the one you pick', async () => {
    // one row per file: `<track>:<file>`
    copiesRows = [
      song({ id: '1:10', title: 'You Proof', album_title: 'Dangerous', format: 'FLAC', copies: 2 }),
      song({
        id: '2:20',
        title: 'You Proof',
        album_title: 'Double Album',
        format: 'MP3',
        copies: 2,
      }),
    ];
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByText('2 copies')[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Copies of You Proof' });
    await within(dialog).findByText('Best file');
    const rows = within(dialog).getAllByRole('listitem');
    expect(rows[0].textContent).toContain('Dangerous');
    expect(rows[0].textContent).toContain('Best file');
    expect(rows[1].textContent).not.toContain('Best file');
    // keep the flac: the mp3 goes, from the library only
    fireEvent.click(within(dialog).getAllByText('Keep this one')[0]);
    fireEvent.click(await screen.findByText('Remove from Library'));
    await waitFor(() =>
      expect(requested).toContainEqual({
        url: expect.stringContaining('/api/library/v2/albums/2/file-remove'),
        method: 'POST',
        body: { file_ids: [20] },
      }),
    );
    expect(requested.some((r) => r.url.includes('/api/library/v2/albums/1/file-'))).toBe(false);
  });

  it('a copy whose file the disk would not delete is reported, not counted as removed', async () => {
    // review 5 W2-WL-1: the route answers success with a failed item
    fileDeleteFails = true;
    copiesRows = [
      song({ id: '1:10', title: 'You Proof', album_title: 'Dangerous', format: 'FLAC', copies: 2 }),
      song({ id: '2:20', title: 'You Proof', album_title: 'LP', format: 'MP3', copies: 2 }),
    ];
    renderPage('/library?section=songs');
    await screen.findAllByText('You Proof');
    fireEvent.click(screen.getAllByText('2 copies')[0]);
    const dialog = await screen.findByRole('dialog', { name: 'Copies of You Proof' });
    await within(dialog).findByText('Best file');
    fireEvent.click(within(dialog).getAllByText('Keep this one')[0]);
    fireEvent.click(await screen.findByText('Delete Their Files Too'));
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        "Removed 0 of 1 copies; 1 couldn't be (Permission denied)",
        'warning',
      ),
    );
    expect(window.showToast).not.toHaveBeenCalledWith(
      expect.stringContaining('Kept the'),
      'success',
    );
  });
});
