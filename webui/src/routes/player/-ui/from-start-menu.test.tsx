/**
 * "Play from beginning" in a card's More menu: there for something partway
 * through (its progress line, or its saved place), not otherwise, and it
 * plays the card's own way with the next play started from the top.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { ContextMenuTarget } from './context-menu';

const saved = vi.hoisted(() => ({ rows: {} as Record<string, unknown> }));
const fromStart = vi.hoisted(() => vi.fn((_m: unknown, run: () => unknown) => run()));

vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  apiClient: {
    get: () => ({ json: async () => ({}) }),
    post: (url: string) => ({
      json: async () => (url === 'player/progress/lookup' ? { progress: saved.rows } : {}),
    }),
  },
}));
vi.mock('@tanstack/react-router', () => ({
  useNavigate: () => vi.fn(),
  Link: ({ children }: { children: React.ReactNode }) => <a>{children}</a>,
}));
vi.mock('./playback/use-player', () => ({
  getEngine: () => ({ append: vi.fn() }),
  playItems: vi.fn(),
  playFromStart: fromStart,
  usePlayer: () => ({}),
}));

import {
  closeContextMenu,
  ContextMenuHost,
  offersFromStart,
  openContextMenu,
} from './context-menu';

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ContextMenuHost />
    </QueryClientProvider>,
  );
}

const card = (over: Partial<ContextMenuTarget> = {}): ContextMenuTarget => ({
  x: 10,
  y: 10,
  kind: 'episode',
  id: '41',
  title: 'Pilot',
  ...over,
});

const labels = () =>
  within(screen.getByRole('menu'))
    .getAllByRole('menuitem')
    .map((b) => b.textContent);

afterEach(() => {
  act(() => closeContextMenu());
  saved.rows = {};
  fromStart.mockClear();
});

describe('play from beginning', () => {
  it('a card partway through offers it, and plays its own way from the top', async () => {
    const onPlay = vi.fn();
    mount();
    act(() => openContextMenu(card({ onPlay, progress: 0.4 })));
    expect(labels()).toContain('Play from beginning');
    fireEvent.click(screen.getByRole('menuitem', { name: 'Play from beginning' }));
    expect(fromStart).toHaveBeenCalledTimes(1);
    const match = fromStart.mock.calls[0][0] as (i: { type: string; id: string }) => boolean;
    expect(match({ type: 'episode', id: '41' })).toBe(true);
    expect(match({ type: 'episode', id: '42' })).toBe(false);
    expect(onPlay).toHaveBeenCalledTimes(1);
  });

  it('a card with a saved place but no progress line offers it once the place is read', async () => {
    saved.rows = { '41': { position_seconds: 600, finished: false } };
    mount();
    act(() => openContextMenu(card({ onPlay: vi.fn() })));
    await waitFor(() => expect(labels()).toContain('Play from beginning'));
  });

  it('nothing saved, barely started, or finished: no item', async () => {
    mount();
    act(() => openContextMenu(card({ onPlay: vi.fn() })));
    expect(labels()).not.toContain('Play from beginning');
    expect(
      offersFromStart(card({ onPlay: vi.fn() }), { position_seconds: 9, finished: false }),
    ).toBe(false);
    expect(
      offersFromStart(card({ onPlay: vi.fn() }), { position_seconds: 900, finished: true }),
    ).toBe(false);
    // a title page's own ⋯ has Start over in its hero already
    expect(offersFromStart(card({ onPlay: vi.fn(), page: true, progress: 0.5 }), null)).toBe(false);
  });
});
