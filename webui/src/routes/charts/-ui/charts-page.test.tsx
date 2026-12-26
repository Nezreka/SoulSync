import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { ADULT, LISTEN_ONLY, TEEN, clearPerms, stubPerms } from '@/test/perms';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { moveLabel, moveTone } from '../-charts.api';
import { chartSearchTrack, chartTracks, chartWishlistBody } from './chart-play';
import { ChartsPage, GIVE_UP_MS, REST_PREVIEW } from './charts-page';
import { TopChartsShelf } from './top-charts-shelf';

const row = (rank: number, over: Record<string, unknown> = {}) => ({
  rank,
  title: `Song ${rank}`,
  artist: `Artist ${rank}`,
  album: 'LP',
  album_id: `al${rank}`,
  image: null,
  owned: rank % 2 === 0,
  file_path: rank % 2 === 0 ? `/music/${rank}.flac` : null,
  move: 0,
  peak: rank,
  days_on_chart: 3,
  days_at_1: 0,
  ...over,
});

const chartBody = (kind: string | null, region: string, over: Record<string, unknown> = {}) => ({
  success: true,
  region,
  country: region === 'de' ? 'Germany' : 'France',
  kind,
  day: '2026-12-02',
  source: kind === 'songs' ? 'deezer' : 'apple',
  fetched_at: Date.now() / 1000 - 3600,
  refreshing: false,
  can_save: kind === 'songs',
  rows: [
    row(1, { move: 'new', days_at_1: 3, title: kind === 'albums' ? 'Album 1' : 'Song 1' }),
    row(2, { move: 4 }),
    row(3, { move: -2 }),
    ...Array.from({ length: 97 }, (_, i) => row(i + 4)),
  ],
  ...over,
});

const asked: URL[] = [];
const posts: { url: string; body: unknown }[] = [];

beforeEach(() => {
  asked.length = 0;
  posts.length = 0;
  window.showToast = vi.fn();
  window.openMirroredPlaylistModal = vi.fn();
  window.playTrackList = vi.fn();
  window.isQueueAutoDownloadEnabled = () => false;
  server.use(
    http.get('/api/discover/charts', ({ request }) => {
      const url = new URL(request.url);
      asked.push(url);
      return HttpResponse.json(
        chartBody(url.searchParams.get('kind'), url.searchParams.get('region') ?? 'fr'),
      );
    }),
    http.get('/api/discover/charts/regions', () =>
      HttpResponse.json({
        success: true,
        region: 'fr',
        styles: [
          { id: 'rap', name: 'Rap & Hip-Hop' },
          { id: 'rock', name: 'Rock' },
        ],
        regions: [
          { code: 'world', name: 'Worldwide', deezer: true },
          { code: 'fr', name: 'France', deezer: true },
          { code: 'de', name: 'Germany', deezer: true },
        ],
      }),
    ),
    http.put('/api/discover/charts/region', async ({ request }) => {
      posts.push({ url: 'region', body: await request.json() });
      return HttpResponse.json({ success: true, region: 'de' });
    }),
    http.post('/api/discover/charts/save', async ({ request }) => {
      posts.push({ url: 'save', body: await request.json() });
      return HttpResponse.json({ success: true, playlist_id: 77 });
    }),
  );
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  clearPerms();
  delete window.SoulSyncWebShellBridge;
  delete window.openDownloadMissingModalForArtistAlbum;
});

const wrap = (node: React.ReactNode) =>
  render(<QueryClientProvider client={createTestQueryClient()}>{node}</QueryClientProvider>);

describe('charts', () => {
  it('movement reads plainly', () => {
    expect([
      moveLabel(4),
      moveLabel(-2),
      moveLabel('new'),
      moveLabel('back'),
      moveLabel(0),
    ]).toEqual(['▲ 4', '▼ 2', 'New', 'Back', '']);
    expect([moveTone(4), moveTone(-1), moveTone('back'), moveTone(null)]).toEqual([
      'up',
      'down',
      'new',
      'same',
    ]);
  });

  it('the #1 large, 2 to 10 as cards, then 20 more until Show all', async () => {
    wrap(<ChartsPage />);
    expect(await screen.findByRole('heading', { name: 'Top in France' })).toBeInTheDocument();
    const spot = screen.getByRole('region', { name: 'Number one' });
    expect(
      within(spot).getByText('#1 for 3 of the last 14 days', { exact: false }),
    ).toBeInTheDocument();
    const cards = screen.getByRole('list', { name: '2 to 10' });
    expect(within(cards).getAllByRole('listitem')).toHaveLength(9);
    const second = document.querySelector('[data-chart-row="2"]')!;
    expect(second.textContent).toContain('▲ 4');
    expect(second.textContent).toContain('In your library');
    expect(second.hasAttribute('data-owned')).toBe(true);
    expect(document.querySelector('[data-chart-row="3"]')!.hasAttribute('data-owned')).toBe(false);
    // not a 100-row scroll
    expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10 + REST_PREVIEW);
    fireEvent.click(screen.getByRole('button', { name: 'Show all 100' }));
    expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(100);
    expect(screen.getByRole('button', { name: 'Show fewer' })).toBeInTheDocument();
  });

  // #3044
  it('one style, and the whole world', async () => {
    server.use(
      http.get('/api/discover/charts', ({ request }) => {
        const url = new URL(request.url);
        asked.push(url);
        const region = url.searchParams.get('region') ?? 'fr';
        return HttpResponse.json(
          chartBody('songs', region, {
            country: region === 'world' ? 'Worldwide' : 'France',
            source: region === 'world' ? 'deezer' : 'itunes',
          }),
        );
      }),
    );
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    fireEvent.change(screen.getByRole('combobox', { name: 'Style' }), {
      target: { value: 'rock' },
    });
    expect(await screen.findByRole('heading', { name: 'Top Rock in France' })).toBeInTheDocument();
    expect(await screen.findByText(/sells most on iTunes/)).toBeInTheDocument();
    expect(asked.at(-1)!.searchParams.get('style')).toBe('rock');

    fireEvent.change(screen.getByRole('combobox', { name: 'Country' }), {
      target: { value: 'world' },
    });
    expect(
      await screen.findByRole('heading', { name: 'Top Rock in the world' }),
    ).toBeInTheDocument();
    expect(screen.getByRole('option', { name: 'Worldwide' })).toBeInTheDocument();
    expect(await screen.findByText(/Deezer’s worldwide chart/)).toBeInTheDocument();
    fireEvent.change(screen.getByRole('combobox', { name: 'Style' }), { target: { value: '' } });
    expect(await screen.findByRole('heading', { name: 'Top in the world' })).toBeInTheDocument();
    expect(asked.at(-1)!.searchParams.has('style')).toBe(false);
  });

  it('albums ask for the album chart and show it, not the song list', async () => {
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    fireEvent.click(screen.getByRole('button', { name: 'Albums' }));
    await waitFor(() =>
      expect(asked.some((u) => u.searchParams.get('kind') === 'albums')).toBe(true),
    );
    expect(await screen.findByText('Album 1')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Add as playlist/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /^Play / })).toBeNull();
  });

  it('the button says it adds a playlist and gets the missing ones, then opens it', async () => {
    wrap(<ChartsPage />);
    const get = await screen.findByRole('button', { name: 'Add as playlist · get 50 missing' });
    await act(async () => {
      fireEvent.click(get);
    });
    await waitFor(() => expect(window.openMirroredPlaylistModal).toHaveBeenCalledWith(77));
    expect(posts).toContainEqual({ url: 'save', body: { region: 'fr' } });
  });

  it('changing the country asks for that country and saves it for the profile', async () => {
    wrap(<ChartsPage />);
    const pick = await screen.findByRole('combobox', { name: 'Country' });
    await waitFor(() => expect(within(pick).getAllByRole('option')).toHaveLength(3));
    await act(async () => {
      fireEvent.change(pick, { target: { value: 'de' } });
    });
    await waitFor(() => expect(posts).toContainEqual({ url: 'region', body: { region: 'de' } }));
    expect(await screen.findByRole('heading', { name: 'Top in Germany' })).toBeInTheDocument();
    expect(asked.some((u) => u.searchParams.get('region') === 'de')).toBe(true);
  });

  it('a cold chart shows a skeleton, then the rows, never the last list', async () => {
    let calls = 0;
    server.use(
      http.get('/api/discover/charts', ({ request }) => {
        const url = new URL(request.url);
        calls += 1;
        return HttpResponse.json(
          calls === 1
            ? chartBody(url.searchParams.get('kind'), 'fr', { rows: [], refreshing: true })
            : chartBody(url.searchParams.get('kind'), 'fr'),
        );
      }),
    );
    wrap(<ChartsPage />);
    expect(await screen.findByTestId('chart-skeleton')).toBeInTheDocument();
    expect(await screen.findByText(/Getting today’s chart/)).toBeInTheDocument();
    // asked again in 2 s while there's nothing to show
    expect(
      await screen.findByRole('region', { name: 'Number one' }, { timeout: 4000 }),
    ).toBeTruthy();
    expect(screen.queryByTestId('chart-skeleton')).toBeNull();
  });

  it('a chart that failed says so and Try again fetches it now', async () => {
    server.use(
      http.get('/api/discover/charts', ({ request }) => {
        const url = new URL(request.url);
        asked.push(url);
        if (url.searchParams.get('refresh') === '1')
          return HttpResponse.json(chartBody('songs', 'fr'));
        return HttpResponse.json(
          chartBody('songs', 'fr', { rows: [], refreshing: false, error: 'apple said 503' }),
        );
      }),
    );
    wrap(<ChartsPage />);
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('Couldn’t get the song chart for France');
    await act(async () => {
      fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }));
    });
    expect(await screen.findByRole('region', { name: 'Number one' })).toBeInTheDocument();
    expect(asked.some((u) => u.searchParams.get('refresh') === '1')).toBe(true);
  });

  it('a server error is a retry state, not a spinner', async () => {
    server.use(
      http.get('/api/discover/charts', () =>
        HttpResponse.json({ success: false, error: 'boom' }, { status: 500 }),
      ),
    );
    wrap(<ChartsPage />);
    const alert = await screen.findByRole('alert');
    expect(within(alert).getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(screen.queryByTestId('chart-skeleton')).toBeNull();
  });

  it('a chart stuck fetching gives up after a while', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    server.use(
      http.get('/api/discover/charts', () =>
        HttpResponse.json(chartBody('songs', 'fr', { rows: [], refreshing: true })),
      ),
    );
    wrap(<ChartsPage />);
    expect(await screen.findByTestId('chart-skeleton')).toBeInTheDocument();
    await act(async () => {
      vi.advanceTimersByTime(GIVE_UP_MS + 100);
    });
    const alert = await screen.findByRole('alert');
    expect(alert.textContent).toContain('taking too long');
  });

  it('play starts the chart from that row, owned songs from the library', async () => {
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Play Song 2' }));
    });
    expect(window.playTrackList).toHaveBeenCalledTimes(1);
    const [queued, label] = (window.playTrackList as ReturnType<typeof vi.fn>).mock.calls[0];
    expect(label).toBe('Top in France');
    expect(queued[0]).toMatchObject({
      title: 'Song 2',
      file_path: '/music/2.flac',
      is_library: true,
    });
    expect(queued.every((t: { file_path?: string }) => t.file_path)).toBe(true);
  });

  it('#2545: a missing song with auto-download off plays its preview from the stream source', async () => {
    const bridge = createShellBridge();
    window.SoulSyncWebShellBridge = bridge;
    const streamAsks: unknown[] = [];
    server.use(
      // not in the library (yet): resolve misses
      http.post('/api/stats/resolve-track', () => HttpResponse.json({ success: false })),
      // the server picks the source from Settings > Stream and preview source
      http.post('/api/enhanced-search/stream-track', async ({ request }) => {
        streamAsks.push(await request.json());
        return HttpResponse.json({
          success: true,
          result: { username: 'deezer_preview', filename: 'clip.mp3', preview: true },
        });
      }),
    );
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Play Song 3' }));
    });
    await waitFor(() => expect(bridge.startStream).toHaveBeenCalledTimes(1));
    expect(streamAsks[0]).toMatchObject({ track_name: 'Song 3', artist_name: 'Artist 3' });
    expect(bridge.startStream).toHaveBeenCalledWith(
      expect.objectContaining({ filename: 'clip.mp3', preview: true }),
    );
    // never a queue of songs that would stop on "auto-download is disabled"
    expect(window.playTrackList).not.toHaveBeenCalled();
  });

  it('with auto-download on, missing songs go in the queue too', () => {
    const rows = [row(1), row(2)] as Parameters<typeof chartTracks>[0];
    expect(chartTracks(rows, 0, true)).toHaveLength(2);
    expect(chartTracks(rows, 0, false)).toHaveLength(1);
  });

  it('#2545: a missing song offers playlist, wishlist and download; an owned one only playlist', async () => {
    stubPerms(ADULT, { isAdmin: true });
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    const missing = document.querySelector('[data-chart-row="3"]') as HTMLElement;
    const owned = document.querySelector('[data-chart-row="2"]') as HTMLElement;
    expect(within(missing).getByRole('button', { name: 'Add Song 3 to a playlist' })).toBeTruthy();
    expect(within(missing).getByRole('button', { name: 'Add to wishlist Song 3' })).toBeTruthy();
    expect(within(missing).getByRole('button', { name: 'Download Song 3' })).toBeTruthy();
    expect(within(owned).getByRole('button', { name: 'Add Song 2 to a playlist' })).toBeTruthy();
    expect(within(owned).queryByRole('button', { name: /wishlist|Download/ })).toBeNull();
  });

  it('#2545: download opens the same single track modal search uses', async () => {
    stubPerms(ADULT, { isAdmin: true });
    const open = vi.fn(async () => undefined);
    window.openDownloadMissingModalForArtistAlbum = open as never;
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Download Song 3' }));
    });
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    const [, name, tracks] = open.mock.calls[0] as unknown as [string, string, { name: string }[]];
    expect(name).toBe('Artist 3 - Song 3');
    expect(tracks[0]).toMatchObject({ name: 'Song 3' });
  });

  it('#2545: wishlist posts the song with its album, the route refuses one without', async () => {
    stubPerms(ADULT, { isAdmin: true });
    const sent: unknown[] = [];
    server.use(
      http.post('/api/add-album-to-wishlist', async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ success: true, message: "Added 'Song 3' to wishlist" });
      }),
    );
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Add to wishlist Song 3' }));
    });
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0]).toMatchObject({
      track: { name: 'Song 3', artists: ['Artist 3'], album: { id: 'al3', name: 'LP' } },
      artist: { name: 'Artist 3' },
      album: { id: 'al3', name: 'LP' },
      source_type: 'chart',
    });
    // the real album, nothing made up: no "single" of one track
    const body = sent[0] as { album: Record<string, unknown> };
    expect(body.album.album_type).toBeUndefined();
    expect(body.album.total_tracks).toBeUndefined();
    expect(window.showToast).toHaveBeenCalledWith("Added 'Song 3' to wishlist", 'success');
  });

  it('#2545: download and wishlist file the song under the same album', async () => {
    stubPerms(ADULT, { isAdmin: true });
    const open = vi.fn(async () => undefined);
    window.openDownloadMissingModalForArtistAlbum = open as never;
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Download Song 3' }));
    });
    await waitFor(() => expect(open).toHaveBeenCalledTimes(1));
    const [, , tracks] = open.mock.calls[0] as unknown as [string, string, { album: unknown }[]];
    expect(tracks[0].album).toEqual(chartWishlistBody(row(3) as never).track.album);
    expect(chartSearchTrack(row(3) as never)).toMatchObject({ album_id: 'al3' });
  });

  it('#2545: a song with no known album (apple) skips the wishlist and goes through the modal', async () => {
    stubPerms(ADULT, { isAdmin: true });
    server.use(
      http.get('/api/discover/charts', () =>
        HttpResponse.json(
          chartBody('songs', 'fr', {
            source: 'apple',
            rows: Array.from({ length: 12 }, (_, i) => row(i + 1, { album_id: null })),
          }),
        ),
      ),
    );
    const { unmount } = wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    let missing = document.querySelector('[data-chart-row="3"]') as HTMLElement;
    expect(within(missing).queryByRole('button', { name: /wishlist/ })).toBeNull();
    expect(within(missing).getByRole('button', { name: 'Download Song 3' })).toBeTruthy();
    unmount();

    // asking first, the request goes through the modal: still one Request
    stubPerms(TEEN);
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    missing = document.querySelector('[data-chart-row="3"]') as HTMLElement;
    expect(within(missing).getAllByRole('button', { name: 'Request Song 3' })).toHaveLength(1);
  });

  it('#2545: a wishlist click posts once, then the row says it is in the wishlist', async () => {
    stubPerms(ADULT, { isAdmin: true });
    const sent: unknown[] = [];
    let answer: (() => void) | undefined;
    server.use(
      http.post('/api/add-album-to-wishlist', async ({ request }) => {
        sent.push(await request.json());
        await new Promise<void>((r) => {
          answer = r;
        });
        return HttpResponse.json({ success: true });
      }),
    );
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    const star = screen.getByRole('button', { name: 'Add to wishlist Song 3' });
    fireEvent.click(star);
    fireEvent.click(star);
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(star).toBeDisabled();
    act(() => answer?.());
    const done = await screen.findByRole('button', { name: 'In wishlist Song 3' });
    expect(done).toBeDisabled();
    fireEvent.click(done);
    await new Promise((r) => setTimeout(r, 20));
    expect(sent).toHaveLength(1);
  });

  it('#2545: the #1 and the 2 to 10 cards carry the same actions', async () => {
    stubPerms(ADULT, { isAdmin: true });
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    const hero = screen.getByRole('region', { name: 'Number one' });
    expect(within(hero).getByRole('button', { name: 'Add to wishlist Song 1' })).toBeTruthy();
    expect(within(hero).getByRole('button', { name: 'Download Song 1' })).toBeTruthy();
    const cards = screen.getByRole('list', { name: '2 to 10' });
    expect(within(cards).getByRole('button', { name: 'Download Song 3' })).toBeTruthy();
    expect(within(cards).getByRole('button', { name: 'Add Song 2 to a playlist' })).toBeTruthy();
  });

  it('#2752: a clean profile gets what the server allows, and its reason when nothing', async () => {
    stubPerms({ ...ADULT, 'music.hide_explicit': true });
    const bridge = createShellBridge();
    window.SoulSyncWebShellBridge = bridge;
    const streamAsks: unknown[] = [];
    server.use(
      http.post('/api/stats/resolve-track', () => HttpResponse.json({ success: false })),
      http.post('/api/enhanced-search/stream-track', async ({ request }) => {
        streamAsks.push(await request.json());
        return HttpResponse.json(
          {
            success: false,
            restricted: true,
            error: 'Only songs in your library and clean clips play on this profile',
          },
          { status: 404 },
        );
      }),
    );
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Play Song 3' }));
    });
    await waitFor(() =>
      expect(window.showToast).toHaveBeenCalledWith(
        'Only songs in your library and clean clips play on this profile',
        'info',
      ),
    );
    expect(streamAsks.length).toBe(1);
    expect(bridge.startStream).not.toHaveBeenCalled();
  });

  it('#2545: a profile that asks first says Request; one that cannot get music has neither', async () => {
    stubPerms(TEEN);
    const { unmount } = wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    const missing = document.querySelector('[data-chart-row="3"]') as HTMLElement;
    expect(within(missing).getAllByRole('button', { name: 'Request Song 3' })).toHaveLength(1);
    expect(within(missing).queryByRole('button', { name: 'Download Song 3' })).toBeNull();
    unmount();

    stubPerms(LISTEN_ONLY);
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    const row3 = document.querySelector('[data-chart-row="3"]') as HTMLElement;
    expect(within(row3).queryByRole('button', { name: /Request|Download|wishlist/ })).toBeNull();
    // a playlist add is not getting music: it stays
    expect(within(row3).getByRole('button', { name: 'Add Song 3 to a playlist' })).toBeTruthy();
  });

  it('the discover shelf shows the top ten and the way to the full chart', async () => {
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    expect(screen.getByRole('link', { name: 'Full chart' })).toHaveAttribute('href', '/charts');
    expect(screen.getByText(/Top in France/)).toBeInTheDocument();
  });
});
