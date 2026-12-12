import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { SetupExtras, gb } from './setup-extras';

const puts: { url: string; body: unknown }[] = [];

beforeEach(() => {
  puts.length = 0;
  server.use(
    http.get('/api/background-work/settings', () =>
      HttpResponse.json({
        success: true,
        mode: 'smart',
        thumbs: { location: 'beside', folder: '', fallback_path: '/data/previews', cap_gb: 10 },
        libraries: [
          {
            id: null,
            name: 'YouTube',
            kind: 'youtube',
            mode: 'new',
            videos: 40,
            est_bytes: 1e8,
            free_bytes: null,
          },
          {
            id: 3,
            name: '4K Movies',
            kind: 'movie',
            mode: 'all',
            videos: 1240,
            est_bytes: 3.3e9,
            free_bytes: 2.2e11,
          },
        ],
      }),
    ),
    http.put('/api/background-work/settings', async ({ request }) => {
      puts.push({ url: 'settings', body: await request.json() });
      return HttpResponse.json({ success: true });
    }),
    http.put('/api/video/libraries/folders/:id', async ({ request, params }) => {
      puts.push({ url: `library:${String(params.id)}`, body: await request.json() });
      return HttpResponse.json({ success: true });
    }),
  );
});
afterEach(cleanup);

function mount() {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <SetupExtras />
    </QueryClientProvider>,
  );
}

describe('player setup: Extras', () => {
  it('shows each library with what its previews take and its drive room', async () => {
    mount();
    const rows = await screen.findAllByText(/videos|as they arrive/);
    expect(rows.length).toBeGreaterThan(0);
    expect(
      screen.getByText(/About 3\.1 GB for 1,240 videos · 205 GB free on its drive/),
    ).toBeInTheDocument();
    const group = screen.getByRole('radiogroup', { name: '4K Movies previews' });
    expect(within(group).getByRole('radio', { name: 'Everything' })).toHaveAttribute(
      'aria-checked',
      'true',
    );
  });

  it('saves a library on its own, youtube with the server settings, and the modes', async () => {
    mount();
    const movies = await screen.findByRole('radiogroup', { name: '4K Movies previews' });
    await act(async () => {
      fireEvent.click(within(movies).getByRole('radio', { name: 'New' }));
    });
    await waitFor(() =>
      expect(puts).toContainEqual({
        url: 'library:3',
        body: { options: { preview_thumbs: 'new' } },
      }),
    );
    const yt = screen.getByRole('radiogroup', { name: 'YouTube previews' });
    await act(async () => {
      fireEvent.click(within(yt).getByRole('radio', { name: 'Off' }));
    });
    await waitFor(() => expect(puts).toContainEqual({ url: 'settings', body: { youtube: 'off' } }));
    await act(async () => {
      fireEvent.click(screen.getByRole('radio', { name: /Nights only/ }));
      fireEvent.click(screen.getByRole('radio', { name: /In SoulSync’s folder/ }));
    });
    await waitFor(() => expect(puts).toContainEqual({ url: 'settings', body: { mode: 'night' } }));
    expect(puts).toContainEqual({ url: 'settings', body: { location: 'data' } });
  });

  it('sizes read plainly', () => {
    expect(gb(3.3e9)).toBe('3.1 GB');
    expect(gb(2.2e11)).toBe('205 GB');
    expect(gb(5e6)).toBe('5 MB');
  });
  it('turns song analysis off and on, saved to the server', async () => {
    mount();
    const group = await screen.findByRole('radiogroup', { name: 'Song analysis' });
    // no music block from an older server reads as on, the default
    expect(within(group).getByRole('radio', { name: /^On/ })).toHaveAttribute(
      'aria-checked',
      'true',
    );
    act(() => {
      fireEvent.click(within(group).getByRole('radio', { name: /^Off/ }));
    });
    await waitFor(() =>
      expect(puts).toContainEqual({ url: 'settings', body: { music_enabled: false } }),
    );
    act(() => {
      fireEvent.click(within(group).getByRole('radio', { name: /^On/ }));
    });
    await waitFor(() =>
      expect(puts).toContainEqual({ url: 'settings', body: { music_enabled: true } }),
    );
  });
});
