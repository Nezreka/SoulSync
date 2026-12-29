import { beforeEach, describe, expect, it, vi } from 'vitest';

import type { LibSong } from '../-player.types';

const post = vi.hoisted(() => vi.fn());
vi.mock('@/app/api-client', () => ({
  apiClient: { post, get: vi.fn() },
  readJson: async (r: Promise<unknown>) => r,
}));

import {
  type FriendAlbum,
  friendAlbumCard,
  friendAlbumItems,
  friendSongItem,
  friendSongOf,
} from './merged-friends';
import { findMissing, forgetAllMissing, itemLine } from './missing-songs';
import { songItems } from './play-items';
import { playlistItems } from './playlists';

const ADA = { id: 3, name: 'Ada', online: true };
const SONG: LibSong = {
  id: 77,
  title: 'Going Out',
  artist_name: 'The Band',
  album_title: 'Far Album',
  album_id: 9,
  duration: 180_000,
  album_thumb_url: '/api/friends/3/api/library/v2/artwork/album/9',
  friend: ADA,
};

beforeEach(() => {
  forgetAllMissing();
  post.mockReset();
});

describe("a friend's song among yours", () => {
  it('goes in the queue as theirs, and yours as yours', () => {
    const [theirs, mine] = songItems([SONG, { ...SONG, friend: undefined }]);
    expect(theirs).toMatchObject({
      id: 'friend:3:77',
      missing: true,
      href: '/player/music/friend/3/album/9',
    });
    expect(mine).toMatchObject({ id: '77', href: '/player/music/album/9' });
    expect(mine.missing).toBeUndefined();
    expect(friendSongOf(theirs.id)).toEqual({ id: 3, song: 77 });
    expect(friendSongOf('77')).toBeNull();
    expect(itemLine(theirs)).toBe('The Band · At Ada');
  });

  it('is asked for by its number, with its name for when that one is gone', async () => {
    post.mockResolvedValue({
      json: async () => ({
        success: true,
        url: '/api/player/music/missing/f3-77',
        seconds: 180,
        service: 'Ada',
        mime: 'audio/flac',
        loudness: { gain: -3 },
      }),
    });
    const plays = await findMissing(friendSongItem(ADA, SONG));
    expect(post.mock.calls[0][1].json).toMatchObject({
      friend: { id: 3, song: 77 },
      title: 'Going Out',
      artist: 'The Band',
    });
    expect(plays).toMatchObject({
      url: '/api/player/music/missing/f3-77',
      service: 'Ada',
      clip: false,
      mime: 'audio/flac',
      loudness: { gain: -3 },
    });
  });

  it('plays from a playlist, with the online ones switched off too', () => {
    const row = { title: 'Going Out', artist: 'The Band', album: '', album_id: null };
    const rest = { duration_ms: 1000, image_url: null, track_id: null, unplayable: 'missing' };
    const songs = [
      { ...row, ...rest, friend: { id: 3, name: 'Ada', song: 77, album_id: 9 } },
      { ...row, ...rest, title: 'Nobody has it' },
    ] as Parameters<typeof playlistItems>[0]['songs'];
    expect(playlistItems({ id: 1, name: 'Mix', songs }).map((x) => x.id)).toEqual(['friend:3:77']);
  });
});

describe("a friend's album", () => {
  it('plays your copy of a song you have too', () => {
    const song = { artist_name: 'B', disc_number: 1, duration: 1000, explicit: false };
    const album: FriendAlbum = {
      friend: ADA,
      id: 9,
      title: 'Far Album',
      artist_name: 'B',
      artist_id: 5,
      year: 1999,
      image_url: null,
      songs: [
        { ...song, id: 1, title: 'One', track_number: 1, track_id: 500 },
        { ...song, id: 2, title: 'Two', track_number: 2, track_id: null },
      ],
    };
    const [one, two] = friendAlbumItems(album);
    expect([one.id, !!one.missing, two.id, two.missing]).toEqual([
      '500',
      false,
      'friend:3:2',
      true,
    ]);
  });

  it('says whose it is on its card, and when they are away', () => {
    const card = friendAlbumCard({
      id: 9,
      title: 'Far Album',
      image_url: null,
      friend: { ...ADA, online: false },
    });
    expect(card).toMatchObject({
      from: { name: 'Ada', away: true },
      play: { kind: 'friend-album', id: 9, friend: 3 },
    });
  });
});
