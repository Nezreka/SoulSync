import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  Outlet,
  RouterProvider,
} from '@tanstack/react-router';
import { act, render, screen, waitFor } from '@testing-library/react';
import { useEffect } from 'react';
import { expect, it } from 'vitest';

import { useShownPath } from './use-shown-path';

it('leaves a page once, however long the next one takes to load', async () => {
  const arrivals: string[] = [];
  const page = (name: string) =>
    function Page() {
      useEffect(() => {
        arrivals.push(name);
      }, []);
      return <p>{name}</p>;
    };
  const rootRoute = createRootRoute({
    component: function Shell() {
      const shown = useShownPath();
      return (
        <main key={shown} data-shown={shown}>
          <Outlet />
        </main>
      );
    },
  });
  let loaded = () => {};
  const router = createRouter({
    routeTree: rootRoute.addChildren([
      createRoute({ getParentRoute: () => rootRoute, path: '/play/$id', component: page('game') }),
      createRoute({
        getParentRoute: () => rootRoute,
        path: '/games',
        loader: () => new Promise<void>((resolve) => (loaded = resolve)),
        component: page('games'),
      }),
    ]),
    history: createMemoryHistory({ initialEntries: ['/play/1'] }),
  });
  render(<RouterProvider router={router} />);
  await screen.findByText('game');

  act(() => router.history.push('/games'));
  await waitFor(() => expect(router.state.location.pathname).toBe('/games'));
  // still on screen, and not started over
  expect(screen.getByText('game').parentElement).toHaveAttribute('data-shown', '/play/1');
  expect(arrivals).toEqual(['game']);

  loaded();
  await screen.findByText('games');
  expect(arrivals).toEqual(['game', 'games']);

  // another page of the same kind is a page of its own
  act(() => router.history.push('/play/2'));
  await screen.findByText('game');
  act(() => router.history.push('/play/3'));
  await waitFor(() => expect(arrivals).toEqual(['game', 'games', 'game', 'game']));
});
