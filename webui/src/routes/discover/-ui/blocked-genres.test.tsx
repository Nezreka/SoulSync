import { QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';

import { BlockedGenres } from './blocked-genres';

let blocked: string[] = [];
const calls: string[] = [];

beforeEach(() => {
  blocked = ['Country'];
  calls.length = 0;
  window.showToast = vi.fn();
  server.use(
    http.get('/api/discover/genre-blocks', () =>
      HttpResponse.json({
        success: true,
        genres: blocked,
        suggestions: ['Metal', 'Country', 'Jazz'],
      }),
    ),
    http.post('/api/discover/genre-blocks', async ({ request }) => {
      const { genre } = (await request.json()) as { genre: string };
      calls.push(`add:${genre}`);
      blocked = [genre, ...blocked];
      return HttpResponse.json({ success: true, genres: blocked });
    }),
    http.delete('/api/discover/genre-blocks', ({ request }) => {
      const genre = new URL(request.url).searchParams.get('genre') ?? '';
      calls.push(`remove:${genre}`);
      blocked = blocked.filter((g) => g !== genre);
      return HttpResponse.json({ success: true, removed: true, genres: blocked });
    }),
  );
});
afterEach(cleanup);

function mount() {
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <BlockedGenres />
    </QueryClientProvider>,
  );
}

describe('blocked genres', () => {
  it('lists the blocks and offers the library genres not blocked yet', async () => {
    mount();
    await waitFor(() => expect(screen.getByText('Country')).toBeInTheDocument());
    const pick = screen.getByRole('group', { name: 'Genres to pick from' });
    expect(within(pick).queryByText('Country')).toBeNull();
    expect(within(pick).getByText('Metal')).toBeInTheDocument();
  });

  it('blocks a picked or typed genre, and unblocks', async () => {
    mount();
    const pick = await screen.findByRole('group', { name: 'Genres to pick from' });
    await act(async () => {
      fireEvent.click(within(pick).getByText('Metal'));
    });
    await waitFor(() => expect(calls).toContain('add:Metal'));
    const input = screen.getByLabelText('Genre to block');
    fireEvent.change(input, { target: { value: '  Polka ' } });
    await act(async () => {
      fireEvent.submit(input.closest('form')!);
    });
    await waitFor(() => expect(calls).toContain('add:Polka'));
    await act(async () => {
      fireEvent.click(await screen.findByRole('button', { name: 'Unblock Country' }));
    });
    await waitFor(() => expect(calls).toContain('remove:Country'));
    expect(window.showToast).toHaveBeenCalledWith('Country can be recommended again', 'success');
  });
});
