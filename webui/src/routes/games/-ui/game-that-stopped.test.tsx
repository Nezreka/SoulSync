import { createMemoryHistory } from '@tanstack/react-router';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import type { GamesSession } from '../-games.types';

import * as gamesApi from '../-games.api';

// the player's own frame asks for a dozen things that have nothing to do with this
vi.mock('@/routes/player/-ui/shell', async () => {
  const { Outlet } = await import('@tanstack/react-router');
  return { PlayerShell: () => <Outlet /> };
});

const WHY = 'The game host stopped (exit 139): it crashed.';

function session(id: string, more: Partial<GamesSession> = {}): GamesSession {
  return {
    id,
    game_id: 5,
    game_name: 'Star Fox (USA)',
    system_code: 'snes',
    system_name: 'Super Nintendo',
    core_id: 'bsnes',
    core_version_hash: 'abc',
    host_profile_id: 1,
    host_client_kind: 'desktop',
    state: 'playing',
    handoff_state: 'HOST_DRIVING',
    handoff_epoch: 1,
    driver_profile_id: 1,
    preflight_profile_id: null,
    active_disc_index: 0,
    disc_count: 1,
    run_ahead_active: 0,
    cpu_cost_pct: 0,
    gpu_encode_pct: 0,
    bitrate_kbps: 18000,
    slots: { '1': { profile_id: 1, client_kind: 'desktop', local: true, connected_at: '' } },
    viewers: [],
    viewer_count: 0,
    telemetry: {},
    max_players: 1,
    coop_available: false,
    encode: null,
    hls_url: '',
    insurance_checkpoints: [],
    boxart_url: null,
    started_at: '2026-12-23T10:00:00Z',
    stopped: null,
    ...more,
  };
}

function open(at: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [at] });
  const router = createAppRouter({ history, queryClient });
  render(<AppRouterProvider router={router} queryClient={queryClient} />);
  return history;
}

/** the game host is up for "again", and gone for every other session */
function mockGames(me = 1) {
  vi.spyOn(gamesApi, 'fetchGamesSetup').mockResolvedValue({
    ready: true,
    missing: [],
    configured: { igdb: true, screenscraper: true },
  } as unknown as Awaited<ReturnType<typeof gamesApi.fetchGamesSetup>>);
  vi.spyOn(gamesApi, 'fetchProfileNames').mockResolvedValue(new Map([[1, 'Kids']]));
  vi.spyOn(gamesApi, 'fetchGameChat').mockResolvedValue({ messages: [], quick_actions: [] });
  vi.spyOn(gamesApi, 'fetchGameWebRtcConfig').mockImplementation(
    () => new Promise(() => undefined), // never past "Starting the game…"
  );
  vi.spyOn(gamesApi, 'fetchGameSession').mockImplementation(async (id) => ({
    current_profile_id: me,
    session: id === 'again' ? session('again') : session(id, { state: 'ended', stopped: WHY }),
    quick_actions: [],
  }));
  return vi.spyOn(gamesApi, 'startGameSession').mockResolvedValue({
    session: session('again'),
    resumed_from: 'instant_resume',
    toast: null,
    encode: {},
    ice_servers: [],
  } as unknown as Awaited<ReturnType<typeof gamesApi.startGameSession>>);
}

describe('a game that stopped by itself', () => {
  beforeEach(() => {
    window.SoulSyncWebShellBridge = createShellBridge();
    vi.stubGlobal('getCurrentProfileContext', () => ({ profileId: 1, isAdmin: true }));
    server.use(http.all('*/api/*', () => HttpResponse.json({})));
    Element.prototype.scrollTo = () => undefined; // jsdom has none
  });
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  // the page said "Session ended." and left
  it('the page stays, says why, and starts it again', async () => {
    const start = mockGames();
    const history = open('/games/play/old');
    expect(await screen.findByText('The game stopped', {}, { timeout: 5000 })).toBeVisible();
    expect(screen.getByText(WHY)).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull();
    expect(screen.getByRole('button', { name: 'Ask for help' })).toBeDisabled();
    fireEvent.click(screen.getByRole('button', { name: 'Start it again' }));
    await waitFor(() => expect(history.location.pathname).toBe('/games/play/again'));
    expect(start).toHaveBeenCalledWith(
      { game_id: 5, client_kind: 'desktop', instant_resume: true },
      expect.objectContaining({ again: true }),
    );
    await waitFor(() => expect(screen.queryByText('The game stopped')).toBeNull());
  });

  it("somebody else's game isn't yours to start again", async () => {
    mockGames(2);
    open('/games/play/old');
    expect(await screen.findByText('The game stopped', {}, { timeout: 5000 })).toBeVisible();
    expect(screen.queryByRole('button', { name: 'Start it again' })).toBeNull();
  });

  it('the same in the player', async () => {
    const start = mockGames();
    const history = open('/player/games/play/5?session=old');
    expect(await screen.findByText('The game stopped', {}, { timeout: 5000 })).toBeVisible();
    expect(screen.getByText(WHY)).toBeVisible();
    // nothing for a game that isn't there
    for (const name of ['Pause', 'Save #1', 'Ask for help (Handoff)']) {
      expect(screen.queryByRole('button', { name })).toBeNull();
    }
    expect(start).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'Start it again' }));
    await waitFor(() => expect(start).toHaveBeenCalledTimes(1));
    expect(start.mock.lastCall?.[1]).toMatchObject({ again: true });
    await waitFor(() => expect(screen.queryByText('The game stopped')).toBeNull());
    expect(await screen.findByRole('button', { name: 'Save #1' })).toBeVisible();
    // reloading the page doesn't open the one that's over
    expect(history.location.search).toBe('');
  });

  it('a press before the server is back says it is waiting for it', async () => {
    mockGames().mockImplementation((_body, more) => {
      more?.onAway?.(true);
      return new Promise(() => undefined);
    });
    open('/player/games/play/5?session=old');
    fireEvent.click(
      await screen.findByRole('button', { name: 'Start it again' }, { timeout: 5000 }),
    );
    expect(await screen.findByText('Waiting for SoulSync to come back…')).toBeVisible();
  });

  it('with nobody there it says so, and offers no settings to open', async () => {
    mockGames().mockRestore();
    server.use(http.post('*/api/games/sessions/start', () => HttpResponse.error()));
    open('/player/games/play/5');
    expect(await screen.findByText("Can't reach SoulSync.", {}, { timeout: 5000 })).toBeVisible();
    expect(screen.getByText("The game couldn't start")).toBeVisible();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeVisible();
    expect(screen.queryByRole('link', { name: /BIOS Settings/ })).toBeNull();
  });

  it("a game that didn't start says why and can be tried again", async () => {
    mockGames().mockRestore();
    let tries = 0;
    server.use(
      http.post('*/api/games/sessions/start', () => {
        tries++;
        if (tries === 1) {
          const error = "The game host didn't start within 60 s.";
          return HttpResponse.json({ error, code: 'host_failed' }, { status: 503 });
        }
        return HttpResponse.json({ session: session('again'), toast: null }, { status: 201 });
      }),
    );
    open('/player/games/play/5');
    expect(await screen.findByText("The game couldn't start", {}, { timeout: 5000 })).toBeVisible();
    expect(screen.getByText(/didn't start within 60 s/)).toBeVisible();
    expect(screen.getByRole('link', { name: /BIOS Settings/ })).toBeVisible();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    expect(await screen.findByRole('heading', { name: 'Star Fox (USA)' })).toBeVisible();
    expect(tries).toBe(2);
  });
});
