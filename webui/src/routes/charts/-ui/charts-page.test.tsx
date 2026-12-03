import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { moveLabel, moveTone } from '../-charts.api';
import { chartTracks } from './chart-play';
import { ChartsPage, GIVE_UP_MS, REST_PREVIEW } from './charts-page';
import { TopChartsShelf } from './top-charts-shelf';

const row = (rank: number, over: Record<string, unknown> = {}) => ({
  rank,
  title: `Song ${rank}`,
  artist: `Artist ${rank}`,
  album: 'LP',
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
        regions: [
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
    await waitFor(() => expect(within(pick).getAllByRole('option')).toHaveLength(2));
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

  it('a missing song with auto-download off says why instead of failing in the player', async () => {
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Play Song 3' }));
    });
    expect(window.playTrackList).not.toHaveBeenCalled();
    expect(window.showToast).toHaveBeenCalledWith(expect.stringContaining('auto-download'), 'info');
  });

  it('with auto-download on, missing songs go in the queue too', () => {
    const rows = [row(1), row(2)] as Parameters<typeof chartTracks>[0];
    expect(chartTracks(rows, 0, true)).toHaveLength(2);
    expect(chartTracks(rows, 0, false)).toHaveLength(1);
  });

  it('the discover shelf shows the top ten and the way to the full chart', async () => {
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    expect(screen.getByRole('link', { name: 'Full chart' })).toHaveAttribute('href', '/charts');
    expect(screen.getByText(/Top in France/)).toBeInTheDocument();
  });
});
