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

  type Answer = () => Response | Promise<Response>;
  /** what the server says when it's asked how it is, and to the start itself:
   *  one after the other, the last one from then on */
  const answers = (state: Answer[], start: Answer[]) => {
    vi.useFakeTimers();
    const next = (all: Answer[]) => (all.length > 1 ? all.shift()! : all[0])();
    const starts = vi.fn(async () => next(start));
    const states = vi.fn(async (request: Request) => {
      // like a browser: the call is over once it's given up on
      const gaveUp = new Promise<never>((_resolve, reject) => {
        request.signal.addEventListener('abort', () => reject(request.signal.reason));
      });
      return Promise.race([next(state), gaveUp]);
    });
    vi.stubGlobal('fetch', async (request: Request) =>
      request.url.endsWith('/startup-status') ? states(request) : starts(),
    );
    return { states, starts };
  };
  const gone = () => {
    throw new TypeError('Failed to fetch');
  };
  const off = () => new Promise<Response>(() => undefined); // nothing comes back at all
  const status = (is: string) => () => HttpResponse.json({ status: is });
  const up = status('ready');
  const proxy = (code: number) => () => new Response('<html>Bad Gateway</html>', { status: code });
  const started = () => HttpResponse.json({ session: { id: 'b' } });
  const again = (onAway?: (away: boolean) => void) =>
    startGameSession({ game_id: 1 }, { again: true, onAway });

  it('starts again once the server is back, with one press', async () => {
    const { starts } = answers([gone, proxy(502), status('starting'), up], [started]);
    const away = vi.fn();
    const got = again(away);
    await vi.advanceTimersByTimeAsync(5900);
    expect(starts).not.toHaveBeenCalled();
    expect(away.mock.calls).toEqual([[true], [true], [true]]);
    await vi.advanceTimersByTimeAsync(200);
    expect((await got).session.id).toBe('b');
    expect(starts).toHaveBeenCalledTimes(1);
    expect(away).toHaveBeenLastCalledWith(false);
  });

  it('one that goes away again during the start counts too', async () => {
    const { starts } = answers([up, gone, up], [proxy(502), started]);
    const got = again();
    await vi.advanceTimersByTimeAsync(4100);
    expect((await got).session.id).toBe('b');
    expect(starts).toHaveBeenCalledTimes(2);
  });

  // the live server's answers: no such page, or a sign-in first
  it.each([404, 401])('a server that answers the question with a %i is up', async (code) => {
    answers([() => HttpResponse.json({ error: 'locked' }, { status: code })], [started]);
    expect((await again()).session.id).toBe('b');
  });

  // a computer that's off answers nothing: every try waited for the browser to
  // give up on it, and "Still on it" stayed for over ten minutes
  it.each<[string, Answer, string]>([
    ['switched off', off, "Can't reach SoulSync."],
    ['refusing', gone, "Can't reach SoulSync."],
    ['still starting', status('starting'), 'SoulSync is still starting.'],
  ])('a minute after the press it says so: %s', async (_what, state, words) => {
    const { starts } = answers([state], [started]);
    const failed = vi.fn();
    void again().catch((err: Error) => failed(gameStartError(err)));
    await vi.advanceTimersByTimeAsync(55_000);
    expect(failed).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(12_000);
    expect(failed).toHaveBeenCalledExactlyOnceWith({ message: words, away: true });
    expect(starts).not.toHaveBeenCalled();
  });

  // a PS3 game takes three minutes, and nginx waits one
  it.each([true, false])(
    'a start is joined while the server is at it (again: %s)',
    async (more) => {
      const late = (answer: () => Response) => () =>
        new Promise<Response>((resolve) => {
          setTimeout(() => resolve(answer()), 60_000);
        });
      const { starts } = answers([up], [late(proxy(504)), late(proxy(504)), late(started)]);
      const got = startGameSession({ game_id: 1 }, { again: more });
      await vi.advanceTimersByTimeAsync(190_000);
      expect((await got).session.id).toBe('b');
      expect(starts).toHaveBeenCalledTimes(3);
    },
  );

  it('but not for ever, and not behind a proxy with nobody there', async () => {
    const failed = vi.fn();
    const slow = answers([up], [proxy(504)]);
    void startGameSession({ game_id: 1 }).catch((err: Error) => failed(err.message));
    await vi.advanceTimersByTimeAsync(595_000);
    expect(failed).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(failed).toHaveBeenLastCalledWith('The game takes too long to start.');
    expect(slow.starts.mock.calls.length).toBeGreaterThan(200);

    const nobody = answers([proxy(504)], [proxy(504)]);
    void startGameSession({ game_id: 1 }).catch((err: Error) => failed(err.message));
    await vi.advanceTimersByTimeAsync(65_000);
    expect(failed).toHaveBeenLastCalledWith("Can't reach SoulSync.");
    expect(nobody.starts).toHaveBeenCalledTimes(1);
  });

  it('a refusal, and a first start with nobody there, are told at once', async () => {
    const no = () => HttpResponse.json({ error: 'no', code: 'host_failed' }, { status: 503 });
    const refused = answers([up], [no]);
    await expect(again()).rejects.toThrow('no');
    expect(refused.starts).toHaveBeenCalledTimes(1);

    // in words for a person, not the browser's or a proxy's page
    for (const nobody of [gone, proxy(502)]) {
      answers([gone], [nobody]);
      await expect(startGameSession({ game_id: 1 })).rejects.toThrow(/^Can't reach SoulSync\.$/);
    }
    answers([up], [() => HttpResponse.json({ error: 'SoulSync is starting' }, { status: 503 })]);
    await expect(startGameSession({ game_id: 1 })).rejects.toThrow('SoulSync is starting');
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
