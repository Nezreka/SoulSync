/**
 * mark watched and mark unwatched from the More menu, at every level: a
 * film, an episode, a season, a show, an audiobook, a podcast episode or a
 * whole podcast, a youtube video, a home video. the label goes the way the
 * card's check or the page's badge says; when that isn't known both are
 * offered. a card with its own mark (continue watching) keeps only its own.
 */

import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const posted: { path: string; json: unknown }[] = [];

vi.mock('@/app/api-client', () => ({
  refusalText: async (_e: unknown, fallback: string) => fallback,
  readJson: async (p: { json: () => Promise<unknown> }) => p.json(),
  apiClient: {
    get: () => ({ json: async () => ({}) }),
    post: (path: string, opts: { json: unknown }) => {
      posted.push({ path, json: opts?.json });
      return { json: async () => ({ success: true, progress: {} }) };
    },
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

afterEach(async () => {
  const { closeContextMenu } = await import('./context-menu');
  act(() => closeContextMenu());
  posted.length = 0;
});

describe('watchedFor', () => {
  it('marks what each level is, the way its check reads', async () => {
    const { watchedFor } = await import('./context-menu');
    const base = { x: 0, y: 0, title: 't' };
    expect(watchedFor({ ...base, kind: 'movie', id: '7', watched: true })).toEqual({
      type: 'movie',
      ids: ['7'],
      state: true,
    });
    // no check and no row: plex may hold it watched, so both
    expect(watchedFor({ ...base, kind: 'movie', id: '7' })?.state).toBeNull();
    expect(watchedFor({ ...base, kind: 'episode', id: '3' }, { finished: true })?.state).toBe(true);
    expect(watchedFor({ ...base, kind: 'show', id: '2', watched: null })).toEqual({
      type: 'show',
      ids: ['2'],
      state: null,
    });
    // a season card's id is its show's: only a season page names its own
    expect(watchedFor({ ...base, kind: 'season', id: '2' })).toBeNull();
    expect(
      watchedFor({
        ...base,
        kind: 'season',
        id: '9',
        watchedItems: { type: 'season', ids: ['9'] },
      }),
    ).toEqual({ type: 'season', ids: ['9'], state: null });
    // the player is the only one that keeps these: no row is unwatched
    expect(watchedFor({ ...base, kind: 'audiobook', id: 'B0' })?.state).toBe(false);
    expect(watchedFor({ ...base, kind: 'youtube', id: 'yt' })?.type).toBe('youtube');
    expect(
      watchedFor({
        ...base,
        kind: 'podcast',
        id: 'guid-1',
        info: { type: 'podcast_episode', id: '4:guid-1' },
      }),
    ).toEqual({ type: 'podcast_episode', ids: ['guid-1'], state: false });
    expect(
      watchedFor({ ...base, kind: 'other', id: '41', info: { type: 'home', id: '41' } }),
    ).toEqual({ type: 'home', ids: ['41'], state: false });
    // a podcast's own card has nothing to mark; not owned: nothing
    expect(watchedFor({ ...base, kind: 'podcast', id: '4', info: null })).toBeNull();
    expect(watchedFor({ ...base, kind: 'movie', id: '7', owned: false })).toBeNull();
  });
});

async function open(target: Record<string, unknown>) {
  const { ContextMenuHost, openContextMenu } = await import('./context-menu');
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={client}>
      <ContextMenuHost />
    </QueryClientProvider>,
  );
  act(() =>
    openContextMenu({ x: 10, y: 10, title: 'Thing', ...target } as Parameters<
      typeof openContextMenu
    >[0]),
  );
  return within(screen.getByRole('menu'));
}

const labels = (m: ReturnType<typeof within>) =>
  m
    .getAllByRole('menuitem')
    .map((b: HTMLElement) => b.textContent ?? '')
    .filter((t: string) => /^Mark /.test(t));

describe('the More menu', () => {
  it('a watched film offers mark unwatched, and it goes to the server', async () => {
    const m = await open({ kind: 'movie', id: '7', page: true, watched: true });
    expect(labels(m)).toEqual(['Mark unwatched']);
    fireEvent.click(m.getByRole('menuitem', { name: 'Mark unwatched' }));
    await waitFor(() =>
      expect(posted).toContainEqual({
        path: 'player/watched',
        json: { item_type: 'movie', item_id: '7', item_ids: ['7'], watched: false },
      }),
    );
  });

  it('a show part watched offers both, for all of it', async () => {
    const m = await open({ kind: 'show', id: '2', page: true, watched: null });
    expect(labels(m)).toEqual(['Mark all watched', 'Mark all unwatched']);
  });

  it('a season page marks the season by its own id', async () => {
    const m = await open({
      kind: 'season',
      id: '9',
      page: true,
      watched: false,
      watchedItems: { type: 'season', ids: ['9'] },
    });
    fireEvent.click(m.getByRole('menuitem', { name: 'Mark all watched' }));
    await waitFor(() =>
      expect(posted).toContainEqual({
        path: 'player/watched',
        json: { item_type: 'season', item_id: '9', item_ids: ['9'], watched: true },
      }),
    );
  });

  it('a whole podcast marks every episode', async () => {
    const m = await open({
      kind: 'podcast',
      id: '4',
      page: true,
      info: null,
      watched: null,
      watchedItems: { type: 'podcast_episode', ids: ['a', 'b'] },
    });
    fireEvent.click(m.getByRole('menuitem', { name: 'Mark all unwatched' }));
    await waitFor(() =>
      expect(posted).toContainEqual({
        path: 'player/watched',
        json: { item_type: 'podcast_episode', item_id: 'a', item_ids: ['a', 'b'], watched: false },
      }),
    );
  });

  it('a continue card keeps its own mark only', async () => {
    const m = await open({
      kind: 'movie',
      id: '7',
      watched: false,
      extraActions: [{ label: 'Mark as finished', onSelect: vi.fn() }],
    });
    expect(labels(m)).toEqual(['Mark as finished']);
  });
});
