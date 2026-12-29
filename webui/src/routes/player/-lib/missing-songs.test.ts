import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { PlayItem } from '../-engine/types';

import {
  findMissing,
  forgetAllMissing,
  forgetMissing,
  itemLine,
  missingItemId,
  playsMissingSongs,
} from './missing-songs';

const post = vi.hoisted(() => vi.fn());
const world = vi.hoisted(() => ({ search: true, visiting: false, place: null as string | null }));
vi.mock('@/app/api-client', () => ({ apiClient: { post } }));
vi.mock('@/platform/shell/my-permissions', () => ({
  permOn: (id: string) => id === 'music.search' && world.search,
  usePermOn: () => world.search,
}));
vi.mock('@/platform/share-visit', () => ({ visiting: () => world.visiting }));
vi.mock('@/platform/place', async (real) => ({
  ...(await real<typeof import('@/platform/place')>()),
  currentPlace: () => world.place,
}));

const song: PlayItem = {
  type: 'track',
  id: missingItemId('Blue', 'Joni'),
  title: 'Blue',
  subtitle: 'Joni',
  parentTitle: 'Blue',
  duration: 180,
  missing: true,
};
const answers = (body: unknown) => post.mockResolvedValueOnce({ json: async () => body });

beforeEach(() => {
  post.mockReset();
  forgetAllMissing();
  Object.assign(world, { search: true, visiting: false, place: null });
});

describe("a song that isn't in the library", () => {
  it('says which music service it plays from (#2994)', async () => {
    answers({ success: true, url: '/u', clip: false, seconds: 181, service: 'Deezer' });
    expect((await findMissing(song)).service).toBe('Deezer');
  });

  it('one a playlist keeps out of the library is asked for by its number, and says so', async () => {
    const kept = { ...song, id: 'apart:7' };
    answers({ success: true, url: '/api/player/music/missing/a7', clip: false });
    expect((await findMissing(kept)).via).toBe('disk');
    expect(post.mock.calls[0][1].json).toMatchObject({ apart: 7, title: 'Blue' });
    expect(itemLine(kept)).toBe('Joni · Kept out of your library');
  });

  it('is asked for by name and length, once', async () => {
    answers({ success: true, url: '/api/player/music/missing/s4', clip: false, seconds: 180 });
    const [first, again] = await Promise.all([findMissing(song), findMissing(song)]);
    expect(first).toEqual({
      url: '/api/player/music/missing/s4',
      duration: 180,
      via: 'online',
      clip: false,
    });
    expect(again).toBe(first);
    expect(post.mock.calls.map(([url, o]) => [url, o.json])).toEqual([
      [
        'player/music/missing',
        { title: 'Blue', artist: 'Joni', album: 'Blue', duration_ms: 180_000 },
      ],
    ]);
  });

  it('a clip is as long as the clip', async () => {
    answers({ success: true, url: '/api/player/music/missing/c7', clip: true, seconds: 30 });
    expect(await findMissing(song)).toMatchObject({ duration: 30, clip: true });
  });

  it('one nobody has is not asked for again; one that got no answer is', async () => {
    answers({ success: false, error: 'not_found' });
    await expect(findMissing(song)).rejects.toThrow("Blue isn't in your library");
    await expect(findMissing(song)).rejects.toThrow("Blue isn't in your library");
    expect(post).toHaveBeenCalledTimes(1);
    forgetAllMissing();
    post.mockRejectedValueOnce(new Error('offline'));
    await expect(findMissing(song)).rejects.toThrow('offline');
    answers({ success: true, url: '/x', clip: false });
    expect((await findMissing(song)).url).toBe('/x');
  });

  it('is looked for again once its sound did not play', async () => {
    answers({ success: true, url: '/old' });
    await findMissing(song);
    forgetMissing(song);
    answers({ success: true, url: '/new' });
    expect((await findMissing(song)).url).toBe('/new');
  });

  it('plays for a profile that may search, at home, unless it turned that off', () => {
    const settings = (on: boolean) => ({ play_missing_songs: on }) as never;
    expect(playsMissingSongs(null)).toBe(true);
    expect(playsMissingSongs(settings(false))).toBe(false);
    world.search = false;
    expect(playsMissingSongs(settings(true))).toBe(false);
    world.search = true;
    world.visiting = true;
    expect(playsMissingSongs(settings(true))).toBe(false);
    world.visiting = false;
    world.place = 'friend:3';
    expect(playsMissingSongs(settings(true))).toBe(false);
  });

  it('says where it is from under its name', () => {
    expect(itemLine(song)).toBe('Joni · Not in your library');
    expect(itemLine(song, true)).toBe('Joni · 30 s clip');
    expect(itemLine({ ...song, missing: undefined })).toBe('Joni');
  });
});
