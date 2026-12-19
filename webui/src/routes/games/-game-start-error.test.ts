import { HttpResponse, http } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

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
