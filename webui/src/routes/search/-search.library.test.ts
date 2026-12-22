import { afterEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import type { LibrarySong } from '../library/-library-v2.songs';
import type { LibraryAlbumHit } from './-search.library';

import {
  playLibraryAlbum,
  playLibrarySong,
  withoutOwnedAlbums,
  withoutOwnedTracks,
} from './-search.library';

const mine = (over: Partial<LibraryAlbumHit> = {}): LibraryAlbumHit => ({
  id: 5,
  title: 'OK Computer',
  album_type: 'album',
  year: 1997,
  artist_id: 2,
  artist_name: 'Radiohead',
  track_count: 12,
  tracks_present: 12,
  ...over,
});

const song = (over: Partial<LibrarySong> = {}): LibrarySong => ({
  id: 9,
  track_id: 9,
  file_ids: [1],
  title: 'Creep',
  artist_name: 'Radiohead',
  artist_id: 2,
  album_id: 6,
  album_title: 'Pablo Honey',
  duration: 238_000,
  format: 'FLAC',
  file_path: '/m/creep.flac',
  play_count: 3,
  copies: 1,
  ...over,
});

const names = (rows: { name?: string }[]) => rows.map((row) => row.name);

describe("a source's albums next to your own", () => {
  const theirs = {
    id: 'a',
    name: 'OK Computer',
    artist: 'Radiohead',
    album_type: 'album',
    release_date: '1997-05-21',
    total_tracks: 12,
  };

  it('drops the one you have whole', () => {
    const other = { ...theirs, id: 'b', name: 'Kid A', release_date: '2000' };
    expect(names(withoutOwnedAlbums([theirs, other], [mine()]))).toEqual(['Kid A']);
  });

  it('keeps an album with tracks missing: its card is the way to the rest', () => {
    expect(withoutOwnedAlbums([theirs], [mine({ tracks_present: 11 })])).toHaveLength(1);
    // the catalogue may not know how long the album is; the source does
    const unsure = mine({ track_count: 0, tracks_present: 3 });
    expect(withoutOwnedAlbums([theirs], [unsure])).toHaveLength(1);
  });

  it('keeps the other albums of the same name', () => {
    const blue = { ...theirs, id: 'w1', name: 'Weezer', artist: 'Weezer', release_date: '1994' };
    const green = { ...blue, id: 'w2', release_date: '2001' };
    const own = mine({ title: 'Weezer', artist_name: 'Weezer', year: 1994 });
    expect(withoutOwnedAlbums([blue, green], [own]).map((a) => a.id)).toEqual(['w2']);
  });

  it('without a year, only a name listed once is sure to be yours', () => {
    const bare = { ...theirs, release_date: undefined };
    expect(withoutOwnedAlbums([bare], [mine()])).toEqual([]);
    expect(withoutOwnedAlbums([bare, { ...bare, id: 'z' }], [mine()])).toHaveLength(2);
  });

  it('keeps a single that shares the album’s name, and another artist’s album', () => {
    expect(withoutOwnedAlbums([{ ...theirs, album_type: 'single' }], [mine()])).toHaveLength(1);
    expect(withoutOwnedAlbums([{ ...theirs, artist: 'Easy Star' }], [mine()])).toHaveLength(1);
  });
});

describe("a source's tracks next to your own", () => {
  const theirs = { id: 't', name: 'Creep', artist: 'Radiohead', album: 'Pablo Honey' };

  it('drops the same song on the same album only', () => {
    const live = { ...theirs, id: 'l', album: 'My Iron Lung' };
    expect(withoutOwnedTracks([theirs, live], [song()]).map((t) => t.id)).toEqual(['l']);
  });

  it('reads past accents and a featured guest', () => {
    const row = { id: 'j', name: 'Jóga', artist: 'Björk feat. Someone', album: 'Homogenic' };
    const own = song({ title: 'Joga', artist_name: 'Bjork', album_title: 'Homogenic' });
    expect(withoutOwnedTracks([row], [own])).toEqual([]);
  });
});

describe('playing your own', () => {
  afterEach(() => {
    delete window.playTrackList;
    delete window.showToast;
  });

  it('a song plays from its file', () => {
    window.playTrackList = vi.fn();
    playLibrarySong(song());
    const [tracks, from] = vi.mocked(window.playTrackList).mock.calls[0];
    expect(tracks).toMatchObject([
      { title: 'Creep', file_path: '/m/creep.flac', is_library: true, lib2_track_id: 9 },
    ]);
    expect(from).toBe('Pablo Honey');
  });

  it('an album plays the tracks that are here, in order', async () => {
    const track = (id: number, title: string, path: string | null) => ({
      id,
      title,
      track_number: id,
      disc_number: 1,
      artists: [{ id: 2, name: 'Radiohead', role: 'primary' }],
      file: path ? { path, file_state: 'active' } : null,
    });
    server.use(
      http.get('/api/library/v2/albums/5', () =>
        HttpResponse.json({
          success: true,
          album: {
            id: 5,
            title: 'OK Computer',
            tracks: [
              track(2, 'Paranoid Android', '/m/2.flac'),
              track(3, 'Subterranean Homesick Alien', null),
              track(1, 'Airbag', '/m/1.flac'),
            ],
          },
        }),
      ),
    );
    window.playTrackList = vi.fn();
    await playLibraryAlbum(mine());
    const [tracks, from] = vi.mocked(window.playTrackList).mock.calls[0];
    expect((tracks as { title: string }[]).map((t) => t.title)).toEqual([
      'Airbag',
      'Paranoid Android',
    ]);
    expect(from).toBe('OK Computer');
  });

  it('says so when the album can’t be read', async () => {
    server.use(
      http.get('/api/library/v2/albums/5', () =>
        HttpResponse.json({ error: 'x' }, { status: 500 }),
      ),
    );
    window.showToast = vi.fn();
    await playLibraryAlbum(mine());
    expect(window.showToast).toHaveBeenCalledWith('Could not play OK Computer', 'error');
  });
});
