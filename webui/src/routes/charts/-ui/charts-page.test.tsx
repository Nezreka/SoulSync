import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { moveLabel, moveTone } from '../-charts.api';
import { ChartsPage } from './charts-page';
import { TopChartsShelf } from './top-charts-shelf';

const row = (rank: number, over: Record<string, unknown> = {}) => ({
  rank,
  title: `Song ${rank}`,
  artist: `Artist ${rank}`,
  album: 'LP',
  image: null,
  owned: rank % 2 === 0,
  move: 0,
  peak: rank,
  days_on_chart: 3,
  days_at_1: 0,
  ...over,
});

const asked: URL[] = [];
const posts: { url: string; body: unknown }[] = [];

beforeEach(() => {
  asked.length = 0;
  posts.length = 0;
  window.showToast = vi.fn();
  window.openMirroredPlaylistModal = vi.fn();
  server.use(
    http.get('/api/discover/charts', ({ request }) => {
      const url = new URL(request.url);
      asked.push(url);
      const kind = url.searchParams.get('kind');
      return HttpResponse.json({
        success: true,
        region: 'fr',
        country: 'France',
        kind,
        day: '2026-12-02',
        source: kind === 'songs' ? 'deezer' : 'apple',
        fetched_at: Date.now() / 1000 - 3600,
        refreshing: false,
        can_save: kind === 'songs',
        rows: [
          row(1, { move: 'new', days_at_1: 3 }),
          row(2, { move: 4 }),
          row(3, { move: -2 }),
          ...Array.from({ length: 12 }, (_, i) => row(i + 4)),
        ],
      });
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
afterEach(cleanup);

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

  it('the page shows the #1, every row with its movement and ownership', async () => {
    wrap(<ChartsPage />);
    expect(await screen.findByRole('heading', { name: 'Top in France' })).toBeInTheDocument();
    const spot = screen.getByRole('region', { name: 'Number one' });
    expect(
      within(spot).getByText('#1 for 3 of the last 14 days', { exact: false }),
    ).toBeInTheDocument();
    const second = document.querySelector('[data-chart-row="2"]')!;
    expect(second.textContent).toContain('▲ 4');
    expect(second.textContent).toContain('In your library');
    expect(document.querySelector('[data-chart-row="3"]')!.textContent).toContain('Missing');
    expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(15);
  });

  it('albums ask for the album chart and can’t be kept as a playlist', async () => {
    wrap(<ChartsPage />);
    await screen.findByRole('heading', { name: 'Top in France' });
    fireEvent.click(screen.getByRole('button', { name: 'Albums' }));
    await waitFor(() =>
      expect(asked.some((u) => u.searchParams.get('kind') === 'albums')).toBe(true),
    );
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Keep as playlist' })).toBeNull(),
    );
  });

  it('get the missing ones keeps the chart and opens it', async () => {
    wrap(<ChartsPage />);
    const get = await screen.findByRole('button', { name: /Get the \d+ missing/ });
    await act(async () => {
      fireEvent.click(get);
    });
    await waitFor(() => expect(window.openMirroredPlaylistModal).toHaveBeenCalledWith(77));
    expect(posts).toContainEqual({ url: 'save', body: { region: 'fr' } });
  });

  it('changing the country saves it for the profile', async () => {
    wrap(<ChartsPage />);
    const pick = await screen.findByRole('combobox', { name: 'Country' });
    await waitFor(() => expect(within(pick).getAllByRole('option')).toHaveLength(2));
    await act(async () => {
      fireEvent.change(pick, { target: { value: 'de' } });
    });
    await waitFor(() => expect(posts).toContainEqual({ url: 'region', body: { region: 'de' } }));
  });

  it('the discover shelf shows the top ten and the way to the full chart', async () => {
    wrap(<TopChartsShelf />);
    await waitFor(() => expect(document.querySelectorAll('[data-chart-row]')).toHaveLength(10));
    expect(screen.getByRole('link', { name: 'Full chart' })).toHaveAttribute('href', '/charts');
    expect(screen.getByText(/Top in France/)).toBeInTheDocument();
  });
});
