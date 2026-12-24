import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import * as gamesApi from './-games.api';
import { gameStartError, startGameSession } from './-games.api';

async function refusal(status: number, body: object) {
  server.use(http.post('*/api/games/sessions/start', () => HttpResponse.json(body, { status })));
  try {
    await startGameSession({ game_id: 1 });
  } catch (err) {
    return gameStartError(err);
  }
  throw new Error('expected the start to be refused');
}

describe('a refused game start keeps the server’s reasons', () => {
  it('the cap lists what is running, so the page can park or end one', async () => {
    const got = await refusal(429, {
      error: 'Maximum concurrent sessions reached (2/2).',
      code: 'concurrency_limit',
      sessions: [
        {
          id: 'a',
          game_id: 1,
          game_name: 'Tomba!',
          system_code: 'psx',
          started_at: null,
          state: 'playing',
          mine: true,
          can_control: true,
        },
      ],
    });
    expect(got.code).toBe('concurrency_limit');
    expect(got.message).toContain('2/2');
    expect(got.sessions?.[0]).toMatchObject({ id: 'a', mine: true, can_control: true });
  });

  it('a missing core names it, so Install required core can show', async () => {
    const got = await refusal(409, {
      error: 'Core not installed',
      code: 'core_missing',
      core_id: 'swanstation',
    });
    expect(got).toMatchObject({ code: 'core_missing', coreId: 'swanstation' });
  });

  it('anything else is just its words', () => {
    expect(gameStartError(new Error('boom'))).toEqual({ message: 'boom' });
    expect(gameStartError('nope', 'Launch failed.')).toEqual({ message: 'Launch failed.' });
  });
});

describe('a game call gets the time the server takes', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  // the client gives up after 10 seconds unless it's told: the page said the
  // start failed, and the game came up with nobody there
  it.each<[string, number, () => Promise<unknown>]>([
    ['starting a PS3 game', 170, () => startGameSession({ game_id: 1 })],
    ['saving a state', 45, () => gamesApi.saveGameSessionState('a')],
    ['loading a state', 45, () => gamesApi.loadGameSessionState('a', 1)],
    ['ending the game', 60, () => gamesApi.endGameSession('a')],
    ['parking it', 60, () => gamesApi.parkGameSession('a')],
    ['the game host answering the page', 20, () => gamesApi.sendGameWebRtcOffer('a', 'v=0')],
    ['sending PS3 firmware', 170, () => gamesApi.uploadGamesBiosFiles([new File(['x'], 'a.pup')])],
  ])('%s, %i seconds', async (_what, seconds, call) => {
    vi.useFakeTimers();
    vi.stubGlobal(
      'fetch',
      () =>
        new Promise((resolve) => {
          setTimeout(() => resolve(HttpResponse.json({ ok: true })), seconds * 1000);
        }),
    );
    const answer = call().catch((err: unknown) => err);
    await vi.advanceTimersByTimeAsync(seconds * 1000 + 10);
    expect(await answer).toEqual({ ok: true });
  });
});
