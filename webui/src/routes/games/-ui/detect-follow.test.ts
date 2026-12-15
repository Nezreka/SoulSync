import { HTTPError } from 'ky';
import { describe, expect, it, vi } from 'vitest';

const client = vi.hoisted(() => ({ post: vi.fn(), get: vi.fn() }));
vi.mock('@/app/api-client', () => ({
  apiClient: client,
  readJson: (p: Promise<unknown>) => p,
}));

import { detectGamesCollection } from '../-games.api';

const DONE = { available: true, folders: [], collection: { id: 7 } };

describe('a collection look runs on the server and is followed (#2770 #2771)', () => {
  it('a look already running (409) is followed, not started again', async () => {
    client.post
      .mockReset()
      .mockRejectedValue(
        new HTTPError(new Response(null, { status: 409 }), new Request('http://x/'), {} as never),
      );
    client.get.mockReset().mockResolvedValueOnce({ looking: true }).mockResolvedValueOnce(DONE);
    expect(await detectGamesCollection(7, { pollMs: 1 })).toEqual(DONE);
    expect(client.post).toHaveBeenCalledTimes(1);
    expect(client.get).toHaveBeenCalledTimes(2);
  });

  it('a slow look (202) is polled to the end; other errors surface', async () => {
    client.post.mockReset().mockResolvedValue({ looking: true });
    client.get.mockReset().mockResolvedValue(DONE);
    expect(await detectGamesCollection(7, { pollMs: 1 })).toEqual(DONE);
    client.post.mockReset().mockRejectedValue(new Error('nope'));
    await expect(detectGamesCollection(7, { pollMs: 1 })).rejects.toThrow('nope');
  });
});
