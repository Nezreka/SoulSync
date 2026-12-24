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

describe('a game that stopped because the server did', () => {
  afterEach(() => {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  const starting = () =>
    HttpResponse.json(
      { error: 'SoulSync is starting' },
      { status: 503, headers: { 'Retry-After': '2' } },
    );
  const answers = (...all: Array<() => Response>) => {
    vi.useFakeTimers();
    const fetches = vi.fn(async () => (all.length > 1 ? all.shift()! : all[0])());
    vi.stubGlobal('fetch', fetches);
    return fetches;
  };
  const gone = () => {
    throw new TypeError('Failed to fetch');
  };

  const proxy = (status: number) => () => new Response('<html>Bad Gateway</html>', { status });
  const started = () => HttpResponse.json({ session: { id: 'b' } });

  it('starts again once the server is back, with one press', async () => {
    const fetches = answers(gone, proxy(502), starting, started);
    const got = startGameSession({ game_id: 1 }, { again: true });
    await vi.advanceTimersByTimeAsync(6100);
    expect((await got).session.id).toBe('b');
    expect(fetches).toHaveBeenCalledTimes(4);
  });

  it("a proxy that doesn't wait as long as the start takes isn't its end", async () => {
    answers(proxy(504), started);
    const got = startGameSession({ game_id: 1 });
    await vi.advanceTimersByTimeAsync(2100);
    expect((await got).session.id).toBe('b');
  });

  it('a server that never comes back, or says no, is no server to wait for', async () => {
    const failed = vi.fn();
    answers(gone);
    void startGameSession({ game_id: 1 }, { again: true }).catch(failed);
    await vi.advanceTimersByTimeAsync(55_000);
    expect(failed).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(failed).toHaveBeenCalledTimes(1);

    const refused = answers(() =>
      HttpResponse.json({ error: 'no', code: 'host_failed' }, { status: 503 }),
    );
    await expect(startGameSession({ game_id: 1 }, { again: true })).rejects.toThrow('no');
    // and a first start says so at once
    answers(gone);
    await expect(startGameSession({ game_id: 1 })).rejects.toThrow();
    expect(refused).toHaveBeenCalledTimes(1);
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
