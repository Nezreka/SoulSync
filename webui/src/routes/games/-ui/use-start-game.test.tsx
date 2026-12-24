import { QueryClientProvider } from '@tanstack/react-query';
import {
  createMemoryHistory,
  createRootRoute,
  createRoute,
  createRouter,
  RouterProvider,
} from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createTestQueryClient } from '@/test/query-client';

import * as gamesApi from '../-games.api';
import { useStartGame } from './use-start-game';

type Started = Awaited<ReturnType<typeof gamesApi.startGameSession>>;

function List() {
  const { play, starting, label } = useStartGame();
  return [1, 2].map((id) => (
    <button key={id} type="button" disabled={starting} onClick={() => play(id)}>
      {label(`Play ${id}`, id)}
    </button>
  ));
}

/** a page with two games, and a start that answers when it's told to */
async function setup() {
  let answer!: (res: Started) => void;
  let refuse!: (err: Error) => void;
  const start = vi.spyOn(gamesApi, 'startGameSession').mockImplementation(
    () =>
      new Promise((resolve, reject) => {
        answer = resolve;
        refuse = reject;
      }),
  );
  const root = createRootRoute();
  const page = (path: string, component: () => React.ReactNode) =>
    createRoute({ getParentRoute: () => root, path, component });
  const router = createRouter({
    routeTree: root.addChildren([
      page('/games', List),
      page('/music', () => 'music'),
      page('/games/play/$sessionId', () => 'the game'),
    ]),
    history: createMemoryHistory({ initialEntries: ['/games'] }),
  });
  render(
    <QueryClientProvider client={createTestQueryClient()}>
      <RouterProvider router={router as never} />
    </QueryClientProvider>,
  );
  fireEvent.click(await screen.findByRole('button', { name: 'Play 1' }));
  await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
  const ready = (resumed_from = 'instant_resume') =>
    answer({ session: { id: 's' }, toast: 'Right where you left off.', resumed_from } as Started);
  return { router, start, ready, refuse: (err: Error) => refuse(err) };
}

describe('Play on a page that lists games', () => {
  const toast = vi.fn();
  beforeEach(() => vi.stubGlobal('showToast', toast));
  afterEach(() => {
    cleanup();
    toast.mockReset();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('opens the game, and only its own button says it is starting', async () => {
    const { router, start, ready } = await setup();
    expect(await screen.findByRole('button', { name: 'Starting…' })).toBeDisabled();
    expect(screen.getByRole('button', { name: 'Play 2' })).toBeDisabled();
    const more = start.mock.lastCall?.[1];
    act(() => more?.onAway?.(true));
    expect(screen.getByRole('button', { name: 'Waiting for SoulSync…' })).toBeVisible();
    ready();
    expect(await screen.findByText('the game')).toBeVisible();
    expect(router.state.location.pathname).toBe('/games/play/s');
    expect(toast).toHaveBeenCalledWith('Right where you left off.', 'info');
  });

  // a PS3 game takes minutes: the page came back with the game, wherever you were
  it.each([
    ['instant_resume', 1],
    ['running', 0], // somebody plays it on another screen
  ])("whoever went somewhere else isn't pulled back (%s)", async (from, parked) => {
    const park = vi.spyOn(gamesApi, 'parkGameSession').mockRejectedValue(new Error('gone'));
    const { router, ready } = await setup();
    await act(() => router.navigate({ to: '/music' as never }));
    ready(from);
    await act(() => new Promise((resolve) => setTimeout(resolve, 50)));
    expect(router.state.location.pathname).toBe('/music');
    expect(toast).not.toHaveBeenCalled();
    expect(park.mock.calls).toEqual(Array(parked).fill(['s', { leftEarly: true }]));
  });

  it('a refusal is told, and the button is back', async () => {
    const { router, refuse } = await setup();
    refuse(new Error('Core not installed'));
    expect(await screen.findByRole('button', { name: 'Play 1' })).toBeEnabled();
    expect(toast).toHaveBeenCalledWith('Core not installed', 'error');
    expect(router.state.location.pathname).toBe('/games');
  });
});
