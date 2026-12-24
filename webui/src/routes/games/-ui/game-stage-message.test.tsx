import { act, cleanup, render, screen } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import { sendGameWebRtcOffer } from '../-games.api';
import { GameStageMessage, GameStartingMessage, gameStageTitle } from './game-stage-message';

afterEach(cleanup);

const SETTINGS = '/settings?media=games&tab=library&view=emulation';

describe('the game screen without a picture says why', () => {
  it('a server without the game host says so in plain words, not a black screen', () => {
    render(
      <GameStageMessage
        state="simulator"
        unavailable="no_host"
        message="This server can't run games yet: the game host (soulsync-emu-host) isn't installed."
        controller="Controller connected"
        settingsHref={SETTINGS}
      />,
    );
    expect(screen.getByRole('alert').textContent).toBe("This server can't run games yet");
    expect(screen.getByText(/isn't installed/)).toBeTruthy();
    // nothing about controllers: they aren't the problem
    expect(screen.queryByText('Controller connected')).toBeNull();
    // the way out: where an admin installs it
    expect(screen.getByRole('link', { name: 'Install the game host' }).getAttribute('href')).toBe(
      SETTINGS,
    );
  });

  it('a missing core links to where cores are downloaded', () => {
    render(
      <GameStageMessage
        state="simulator"
        unavailable="no_core"
        message="The emulator core for this system isn't downloaded."
        controller=""
        settingsHref={SETTINGS}
      />,
    );
    expect(screen.getByRole('link', { name: 'Open Games settings' }).getAttribute('href')).toBe(
      SETTINGS,
    );
  });

  it('a 3D system on a host without 3D says so, and where updates are', () => {
    render(
      <GameStageMessage
        state="simulator"
        unavailable="needs_3d"
        message="PlayStation 2 games draw in 3D, and this server's game host can't render 3D yet."
        controller="Controller connected"
        settingsHref={SETTINGS}
      />,
    );
    expect(screen.getByRole('alert').textContent).toBe('This game needs 3D rendering');
    expect(screen.getByText(/PlayStation 2 games draw in 3D/)).toBeTruthy();
    expect(screen.queryByText(/binary not present/)).toBeNull();
    expect(
      screen.getByRole('link', { name: 'Check for a game host update' }).getAttribute('href'),
    ).toBe(SETTINGS);
  });

  it('a host that failed shows its own words', () => {
    render(
      <GameStageMessage
        state="simulator"
        unavailable="host_failed"
        message="The game host stopped (exit 2): failed to load core: snes9x_libretro.dll"
        controller=""
        settingsHref={SETTINGS}
      />,
    );
    expect(screen.getByRole('alert').textContent).toBe('The game stopped');
    expect(screen.getByText(/snes9x_libretro\.dll/)).toBeTruthy();
  });

  it('while starting it says so and shows the controller line', () => {
    render(
      <GameStageMessage
        state="connecting"
        unavailable={null}
        message={null}
        controller="Xbox Controller connected"
        settingsHref={SETTINGS}
      />,
    );
    expect(screen.getByRole('status').textContent).toBe('Starting the game…');
    expect(screen.getByText('Xbox Controller connected')).toBeTruthy();
  });

  it('a stream that could not connect is told apart from a missing host', () => {
    expect(gameStageTitle('error', null)).toBe("The stream isn't connected");
  });
});

describe('a start that takes a while', () => {
  afterEach(() => vi.useRealTimers());

  it('says it is starting at once, and what takes so long only when it does', () => {
    vi.useFakeTimers();
    render(<GameStartingMessage />);
    expect(screen.getByRole('status').textContent).toBe('Starting the game…');
    expect(screen.queryByText(/Still on it/)).toBeNull();
    act(() => void vi.advanceTimersByTime(8_000));
    expect(screen.getByText(/Still on it\. A zipped game is unpacked first/)).toBeTruthy();
  });

  it('and says so when it waits for the server instead', () => {
    vi.useFakeTimers();
    render(<GameStartingMessage away />);
    act(() => void vi.advanceTimersByTime(8_000));
    expect(screen.getByText('Waiting for SoulSync to come back…')).toBeTruthy();
    expect(screen.queryByText(/Still on it/)).toBeNull();
  });
});

describe('the offer route’s 503 is an answer, not a crash', () => {
  it('carries the reason and the server’s words through', async () => {
    server.use(
      http.post('*/api/games/sessions/abc/webrtc/offer', () =>
        HttpResponse.json(
          { ok: false, simulated: true, reason: 'no_core', error: 'The core is missing.' },
          { status: 503 },
        ),
      ),
    );
    const got = await sendGameWebRtcOffer('abc', 'v=0');
    expect(got).toMatchObject({
      ok: false,
      simulated: true,
      reason: 'no_core',
      error: 'The core is missing.',
    });
  });

  it('any other failure still throws', async () => {
    server.use(
      http.post('*/api/games/sessions/abc/webrtc/offer', () =>
        HttpResponse.json({ error: 'Session not found' }, { status: 404 }),
      ),
    );
    await expect(sendGameWebRtcOffer('abc', 'v=0')).rejects.toThrow('Session not found');
  });
});
