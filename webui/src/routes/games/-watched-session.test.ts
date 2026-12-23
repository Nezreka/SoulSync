import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import { fetchWatchedSession } from './-games.api';

const stream = {
  session_id: 'remote-7',
  kind: 'chiaki',
  host_name: 'PlayStation',
  app_title: '',
  host_profile_id: 1,
  upstream_connected: true,
};

describe('the session somebody watches', () => {
  it("asks the list for a PlayStation's stream, not the player's own page", async () => {
    server.use(
      http.get('/api/games/remote/sessions', () => HttpResponse.json({ sessions: [stream] })),
      // whoever plays it, and nobody else
      http.get('/api/games/remote/sessions/:id', () =>
        HttpResponse.json({ error: 'This isn’t shared with your profile.' }, { status: 403 }),
      ),
    );
    const { session } = await fetchWatchedSession('remote-7');
    expect(session.game_name).toBe('PlayStation');
    expect(session.system_code).toBe('ps5');
    await expect(fetchWatchedSession('remote-8')).rejects.toThrow('This stream has ended.');
  });
});
