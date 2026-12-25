/** a PC or PS5 can be played before the rest of Games is set up, and with no games in the library */
import { createMemoryHistory } from '@tanstack/react-router';
import { cleanup, render, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import * as remoteApi from '@/features/settings/tabs/remote-bridge.api';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import * as gamesApi from '../-games.api';

vi.mock('@/routes/player/-ui/shell', async () => {
  const { Outlet } = await import('@tanstack/react-router');
  return { PlayerShell: () => <Outlet /> };
});

const wait = { timeout: 5000 };

function open(at: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [at] });
  const router = createAppRouter({ history, queryClient });
  render(<AppRouterProvider router={router} queryClient={queryClient} />);
}

/** nothing of Games is set up; `ready` says whether the accounts are at least */
function serve({ ready = false, paired = true } = {}) {
  vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue({
    ready,
    missing: ['IGDB client secret'],
    configured: { igdb: ready, screenscraper: ready },
    dat: { available: true, systems: [] },
    folders: { library_folder: null },
  } as unknown as Awaited<ReturnType<typeof gamesApi.fetchGamesSetup>>);
  vi.spyOn(gamesApi, 'fetchGameSession').mockRejectedValue(new Error('gone'));
  vi.spyOn(remoteApi, 'fetchHostStates').mockResolvedValue({ states: {} });
  vi.spyOn(remoteApi, 'fetchPlayHosts').mockResolvedValue({
    hosts: paired
      ? [{ id: 'pc-1', kind: 'moonlight', name: 'Gaming PC', model: 'PC', can_play: true }]
      : [],
    can_manage: true,
    hevc: true,
  });
  server.use(
    http.get('*/api/games/player/catalog', () =>
      HttpResponse.json({
        ready,
        missing: [],
        profile_id: 1,
        games: [],
        systems: [],
        continue_playing: [],
        live_sessions: [],
        readiness: {},
      }),
    ),
    http.all('*/api/*', () => HttpResponse.json({})),
  );
}

describe('a paired PC or PS5 without the rest of Games', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal('getCurrentProfileContext', () => ({ profileId: 1, isAdmin: true }));
    Element.prototype.scrollTo = () => undefined; // jsdom has none
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('shows under what is left to set up', async () => {
    serve();
    open('/games');
    expect(await screen.findByText('Gaming PC', {}, wait)).toBeVisible();
    expect(screen.getByRole('heading', { name: 'Finish setting up Games' })).toBeVisible();
  });

  it('its stream opens, a game of the library still waits for the setup', async () => {
    serve();
    open('/games/play/remote-abc');
    expect(await screen.findByText('Session not found', {}, wait)).toBeVisible(); // the play page
    expect(screen.queryByText('Finish setting up Games')).toBeNull();
    cleanup();
    open('/games/play/abc');
    expect(await screen.findByText('Finish setting up Games', {}, wait)).toBeVisible();
  });

  it.each([
    [false, 'Games setup isn’t finished yet'],
    [true, 'No verified games in your library yet'],
  ])('shows in the player with no games (accounts there: %s)', async (ready, words) => {
    serve({ ready });
    open('/player/games');
    expect(await screen.findByText('Gaming PC', {}, wait)).toBeVisible();
    expect(screen.getByText(words)).toBeVisible();
  });

  it('nothing paired, nothing shown', async () => {
    serve({ paired: false });
    open('/player/games');
    expect(await screen.findByText('Games setup isn’t finished yet', {}, wait)).toBeVisible();
    expect(screen.queryByText('Remote play')).toBeNull();
  });
});
