import { afterEach, describe, expect, it, vi } from 'vitest';

import { findMissing, itemLine } from './missing-songs';
import {
  followedItems,
  followHref,
  followProblem,
  type FollowedSong,
  type PlaylistFollow,
} from './playlist-follows';

const FOLLOW: PlaylistFollow = {
  id: 4,
  name: 'Live Wire',
  mode: 'stream',
  origin: 'https://them.example',
  origin_fingerprint: null,
  claimed: false,
  playlist_id: null,
  state: 'ok',
  track_count: 3,
  last_synced_at: null,
  created_at: 1,
};
const song = (id: string | null, title: string): FollowedSong => ({
  id,
  title,
  artist: 'Band',
  album: '',
  duration_ms: 0,
});

afterEach(() => vi.unstubAllGlobals());

describe('a playlist that plays from another server', () => {
  it('queues each song by the id it has there, without the ones it cannot play', () => {
    const items = followedItems(FOLLOW, [song('11', 'A'), song(null, 'B'), song('13', 'C')]);
    expect(items.map((x) => [x.title, x.id, x.missing])).toEqual([
      ['A', 'followed:4:11', true],
      ['C', 'followed:4:13', true],
    ]);
  });

  it('plays that song from there, and asks nobody else for it', async () => {
    const asked: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: Request | string) => {
        asked.push(new URL(typeof input === 'string' ? input : input.url, 'http://x').pathname);
        return new Response(
          JSON.stringify({
            success: true,
            url: '/api/playlist-follows/4/songs/13/sound',
            mime: 'audio/flac',
            duration: 200,
            loudness: null,
            from: 'https://them.example',
          }),
          { status: 200, headers: { 'content-type': 'application/json' } },
        );
      }),
    );
    const [item] = followedItems(FOLLOW, [song('13', 'C')]);
    const playable = await findMissing(item);
    expect(asked).toEqual(['/api/playlist-follows/4/songs/13']);
    expect(playable).toMatchObject({ duration: 200, via: 'online', service: 'them.example' });
    expect(playable.url).toContain('/api/playlist-follows/4/songs/13/sound');
    expect(itemLine(item)).toBe('Band · From a shared playlist');
  });

  it('a copy opens as the playlist it is here', () => {
    expect(followHref(FOLLOW)).toBe('/player/music/shared/4');
    expect(followHref({ ...FOLLOW, mode: 'mirror', playlist_id: 9 })).toBe(
      '/player/music/playlist/9',
    );
  });

  it('only says something when something is wrong', () => {
    expect(followProblem('ok')).toBeNull();
    expect(followProblem('gone')).toBe('This link has ended');
  });
});
