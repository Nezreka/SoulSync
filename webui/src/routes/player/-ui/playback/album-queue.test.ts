import { QueryClient } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const server = vi.hoisted(() => ({ missing: true, albums: [] as unknown[], asked: 0 }));
vi.mock('@/app/api-client', () => ({
  apiClient: {
    get: (url: string) => ({
      json: async () => {
        if (url.startsWith('library/v2/albums/'))
          return { album: server.albums[Math.min(server.asked++, server.albums.length - 1)] };
        return { success: true, settings: { play_missing_songs: server.missing } };
      },
    }),
  },
}));
vi.mock('@/platform/shell/my-permissions', async (orig) => ({
  ...(await orig<typeof import('@/platform/shell/my-permissions')>()),
  permOn: () => true,
  usePermOn: () => true,
}));

import { fetchAlbumQueue } from './album-queue';

const album = (tracks: unknown[], status: string) => ({
  id: 5,
  title: 'Blue',
  image_url: null,
  primary_artist: { id: 1, name: 'Joni' },
  tracklist_sync: { status },
  tracks,
});
const carey = { id: 3, title: 'Carey', track_number: 1, is_missing: true };

beforeEach(() => {
  vi.useFakeTimers();
  server.missing = true;
  server.asked = 0;
});

async function queue() {
  const got = fetchAlbumQueue(new QueryClient(), 5);
  await vi.advanceTimersByTimeAsync(20_000);
  return (await got).items.map((x) => x.title);
}

describe("an album's play button away from its page (#2994)", () => {
  it('waits for the track list of an album nobody has a song of', async () => {
    server.albums = [album([], 'pending'), album([], 'pending'), album([carey], 'ready')];
    expect(await queue()).toEqual(['Carey']);
    expect(server.asked).toBe(3);
  });

  it('gives up when no track list comes', async () => {
    server.albums = [album([], 'pending')];
    expect(await queue()).toEqual([]);
    expect(server.asked).toBeLessThan(20);
  });

  it('asks once for a profile that only plays its library', async () => {
    server.missing = false;
    server.albums = [album([], 'pending')];
    expect(await queue()).toEqual([]);
    expect(server.asked).toBe(1);
  });
});
