/**
 * #2525: ?play=1 starts the title once and comes off the url through the
 * router, so the router's own location (not just the address bar) drops it
 * and a re-render or remount never plays it again.
 */

import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router';
import { act, cleanup, render, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { playSearch, usePlayOnArrival } from './play-on-arrival';

afterEach(() => cleanup());

function setup(play: () => void, ready = true) {
  const root = createRootRoute({ component: () => <Outlet /> });
  const movie = createRoute({
    getParentRoute: () => root,
    path: '/player/movies/$movieId',
    validateSearch: (s: Record<string, unknown>) => ({
      ...playSearch(s),
      ...(s.tab ? { tab: String(s.tab) } : {}),
    }),
    component: function Page() {
      const { play: wanted } = movie.useSearch();
      usePlayOnArrival(wanted, ready ? play : undefined);
      return <div data-testid="page" />;
    },
  });
  const router = createRouter({
    routeTree: root.addChildren([movie]),
    history: createMemoryHistory({ initialEntries: ['/player/movies/7?play=1&tab=cast'] }),
  });
  render(<RouterProvider router={router} />);
  return router;
}

describe('play on arrival', () => {
  it('plays once and the router drops the flag, the rest of the url kept', async () => {
    const play = vi.fn();
    const router = setup(play);
    await waitFor(() => expect(play).toHaveBeenCalledTimes(1));
    await waitFor(() =>
      expect((router.state.location.search as Record<string, unknown>).play).toBeUndefined(),
    );
    expect((router.state.location.search as Record<string, unknown>).tab).toBe('cast');
    expect(router.history.location.search).not.toContain('play');
    // a later render of the same page doesn't play it again
    await act(async () => {
      await router.invalidate();
    });
    expect(play).toHaveBeenCalledTimes(1);
  });

  it('waits until the page can play', async () => {
    const play = vi.fn();
    const router = setup(play, false);
    await act(async () => {
      await router.load();
    });
    expect(play).not.toHaveBeenCalled();
    expect((router.state.location.search as Record<string, unknown>).play).toBe(true);
  });
});
