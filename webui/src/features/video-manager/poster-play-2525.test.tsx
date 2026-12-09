/**
 * #2525: the manager's Library grid gets the same Play / Resume as Discover
 * and Search. owned titles only, once the server says this profile can play
 * them, one request for the whole grid, and the button opens the player
 * instead of the details page.
 */

import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { resetPlayable } from '@/features/video-library/play-in-player';

import type { TitleRow } from './types';

import { PosterGrid } from './manager-views';

function row(over: Partial<TitleRow>): TitleRow {
  return {
    id: 1,
    kind: 'movie',
    title: 'Heat',
    year: 1995,
    owned: true,
    has_poster: false,
    ...over,
  } as unknown as TitleRow;
}

function grid(rows: TitleRow[], selecting = false) {
  return render(
    <PosterGrid
      rows={rows}
      side="movies"
      selected={new Set()}
      selecting={selecting}
      loading={false}
      onToggle={() => {}}
      onEdit={() => {}}
    />,
  );
}

beforeEach(() => resetPlayable());
afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
  delete (window as unknown as { VideoPlay?: unknown }).VideoPlay;
});

describe('the library grid plays in the player', () => {
  it('shows Play and Resume for what can play, one request for the grid', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      json: async () => ({
        success: true,
        movies: [1, 2],
        shows: [],
        resume: { movies: [2], shows: [] },
      }),
    }));
    vi.stubGlobal('fetch', fetchMock);
    grid([
      row({ id: 1, title: 'Heat' }),
      row({ id: 2, title: 'Alien' }),
      row({ id: 3, title: 'Kept out' }),
      row({ id: 4, title: 'Wanted', owned: false }),
    ]);
    expect(await screen.findByRole('button', { name: 'Play Heat in the player' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'Resume Alien in the player' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: /Kept out in the player/ })).toBeNull();
    expect(screen.queryByRole('button', { name: /Wanted in the player/ })).toBeNull();
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const body = JSON.parse(
      (fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body as string,
    );
    expect(body).toEqual({ movies: [1, 2, 3], shows: [] }); // the wanted one is never asked about
  });

  it('opens the player, not the details page', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ success: true, movies: [1], shows: [], resume: {} }),
      })),
    );
    const go = vi.fn();
    (window as unknown as { VideoPlay: unknown }).VideoPlay = { go };
    grid([row({ id: 1 })]);
    const btn = await screen.findByRole('button', { name: 'Play Heat in the player' });
    await act(async () => {
      fireEvent.click(btn);
    });
    expect(go).toHaveBeenCalledWith('/player/movies/1?play=1');
  });

  it('a show plays from the show page, and nothing shows while picking', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({
        ok: true,
        json: async () => ({ success: true, movies: [], shows: [9], resume: {} }),
      })),
    );
    const go = vi.fn();
    (window as unknown as { VideoPlay: unknown }).VideoPlay = { go };
    const { rerender } = grid([row({ id: 9, kind: 'show', title: 'Dark' })]);
    fireEvent.click(await screen.findByRole('button', { name: 'Play Dark in the player' }));
    expect(go).toHaveBeenCalledWith('/player/tv/9?play=1');
    rerender(
      <PosterGrid
        rows={[row({ id: 9, kind: 'show', title: 'Dark' })]}
        side="shows"
        selected={new Set()}
        selecting
        loading={false}
        onToggle={() => {}}
        onEdit={() => {}}
      />,
    );
    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'Play Dark in the player' })).toBeNull(),
    );
  });
});
