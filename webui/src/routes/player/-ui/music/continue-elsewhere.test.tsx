import { QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

const playItems = vi.fn();
vi.mock('../playback/use-player', () => ({
  getEngine: () => ({ playItems }),
  usePlayer: () => ({ item: null, status: 'idle' }),
}));

import { ContinueElsewhere } from './continue-elsewhere';

afterEach(() => {
  cleanup();
  playItems.mockReset();
  sessionStorage.clear();
});

const QUEUE = {
  device: 'Pixel 8',
  changed_at: '2026-12-02 10:00:00',
  index: 1,
  position_ms: 61000,
  rows: [
    {
      track_id: 5,
      track_title: 'Schism',
      artist_name: 'Tool',
      album_id: 2,
      album_title: 'Lateralus',
      duration: 403000,
    },
    {
      track_id: 9,
      track_title: 'Parabola',
      artist_name: 'Tool',
      album_id: 2,
      album_title: 'Lateralus',
      duration: 363000,
    },
  ],
};

const wrap = () =>
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <ContinueElsewhere />
    </QueryClientProvider>,
  );

describe('continue from another device', () => {
  it('offers the newest queue and picks it up at the same song and spot', async () => {
    server.use(
      http.get('*/api/player/queue/elsewhere', () =>
        HttpResponse.json({ success: true, queue: QUEUE }),
      ),
    );
    wrap();
    expect(await screen.findByText('Continue from Pixel 8')).toBeInTheDocument();
    expect(screen.getByText('Parabola')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Continue here' }));
    const [items, index, opts] = playItems.mock.calls[0];
    expect(items.map((i: { id: string }) => i.id)).toEqual(['5', '9']);
    expect(index).toBe(1);
    expect(opts).toEqual({ startAt: 61 });
  });

  it('not now hides it for that queue', async () => {
    server.use(
      http.get('*/api/player/queue/elsewhere', () =>
        HttpResponse.json({ success: true, queue: QUEUE }),
      ),
    );
    wrap();
    fireEvent.click(await screen.findByRole('button', { name: 'Not now' }));
    expect(screen.queryByText('Continue from Pixel 8')).toBeNull();
  });

  it('shows nothing when no other device left a queue', async () => {
    server.use(
      http.get('*/api/player/queue/elsewhere', () =>
        HttpResponse.json({ success: true, queue: null }),
      ),
    );
    wrap();
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole('region')).toBeNull();
  });
});
