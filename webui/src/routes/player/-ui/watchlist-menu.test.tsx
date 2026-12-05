/**
 * a movie's or show's More menu offers Add to Watchlist or Remove from
 * Watchlist, the one that fits, never both (Boulder saw both on a film that
 * wasn't on his watchlist).
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const wl = vi.hoisted(() => ({ items: [] as { item_type: string; item_id: string }[] }));

vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  apiClient: {
    get: (url: string) => ({
      json: async () => (url === 'player/watchlist' ? { items: wl.items } : {}),
    }),
    post: () => ({ json: async () => ({}) }),
  },
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('./playback/use-player', () => ({
  getEngine: () => ({ append: vi.fn() }),
  playItems: vi.fn(),
  playFromStart: vi.fn(),
  usePlayer: () => ({}),
}));

import { closeContextMenu, ContextMenuHost, openContextMenu } from './context-menu';

function open(kind: 'movie' | 'show', id: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ContextMenuHost />
    </QueryClientProvider>,
  );
  act(() => openContextMenu({ x: 10, y: 10, kind, id, title: 'The Odyssey' }));
}

const names = () =>
  within(screen.getByRole('menu'))
    .getAllByRole('menuitem')
    .map((b) => b.textContent ?? '');

afterEach(() => {
  act(() => closeContextMenu());
  wl.items = [];
});

describe('the watchlist item in a card menu', () => {
  it('offers only Add for a film that is not on the watchlist', async () => {
    wl.items = [{ item_type: 'movie', item_id: '99' }];
    open('movie', '12');
    await waitFor(() => expect(names().some((n) => n.includes('Add to Watchlist'))).toBe(true));
    expect(names().some((n) => n.includes('Remove from Watchlist'))).toBe(false);
  });

  it('offers only Remove for a show that is on it', async () => {
    wl.items = [{ item_type: 'show', item_id: '5' }];
    open('show', '5');
    await waitFor(() =>
      expect(names().some((n) => n.includes('Remove from Watchlist'))).toBe(true),
    );
    expect(names().some((n) => n.includes('Add to Watchlist'))).toBe(false);
  });

  it('matches the kind too: a movie 5 is not the show 5', async () => {
    wl.items = [{ item_type: 'show', item_id: '5' }];
    open('movie', '5');
    await waitFor(() => expect(names().some((n) => n.includes('Add to Watchlist'))).toBe(true));
    expect(names().some((n) => n.includes('Remove from Watchlist'))).toBe(false);
  });
});
