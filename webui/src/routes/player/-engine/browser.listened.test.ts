/**
 * a song heard in the /player app goes into listening history through
 * library/log-play. played from a playlist, it says which one, so a playlist
 * set to "don't count plays" keeps it out (core/playback/record_play).
 */

import { afterEach, describe, expect, it, vi } from 'vitest';

const post = vi.hoisted(() =>
  vi.fn((..._args: unknown[]) => ({ json: async () => ({ play_id: 7 }) })),
);
vi.mock('@/app/api-client', () => ({ apiClient: { post } }));

import { browserDeps } from './browser';

afterEach(() => post.mockClear());

describe('listened', () => {
  it('sends the playlist the song was started from', async () => {
    const id = await browserDeps().listened?.(
      { type: 'track', id: '42', title: 'Geyser', subtitle: 'Mitski', playlistId: 5 },
      180,
    );
    expect(id).toBe(7);
    expect(post.mock.calls[0][0]).toBe('library/log-play');
    expect((post.mock.calls[0][1] as { json: Record<string, unknown> }).json).toMatchObject({
      context: { type: 'playlist', id: 5 },
      duration_ms: 180000,
    });
  });

  it('or the mix', async () => {
    await browserDeps().listened?.(
      { type: 'track', id: '42', title: 'Geyser', mixKey: 'on-repeat' },
      180,
    );
    expect((post.mock.calls[0][1] as { json: Record<string, unknown> }).json).toMatchObject({
      context: { type: 'mix', id: 'on-repeat' },
    });
  });

  it('a song from anywhere else sends no playlist', async () => {
    await browserDeps().listened?.({ type: 'track', id: '42', title: 'Geyser' }, null);
    expect((post.mock.calls[0][1] as { json: Record<string, unknown> }).json).not.toHaveProperty(
      'context',
    );
  });
});
