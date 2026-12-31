import { describe, expect, it } from 'vitest';

import type { DetailSeason, LibAlbumDetail } from '../-player.types';

import { albumItems, albumSongs, channelQueue, episodeItems, guideItem } from './play-items';

const ep = (id: number, n: number, owned = true) => ({ id, episode_number: n, owned });
const seasons: DetailSeason[] = [
  { id: 2, season_number: 2, episodes: [ep(21, 1), ep(22, 2)] },
  { id: 0, season_number: 0, episodes: [ep(1, 1)] },
  { id: 1, season_number: 1, episodes: [ep(12, 2), ep(11, 1), ep(13, 3, false)] },
];

describe('play items', () => {
  it('queues a show in airing order, specials last, skipping what is not on disk', () => {
    const ids = episodeItems({ id: 5, title: 'Show' }, seasons).map((x) => x.id);
    expect(ids).toEqual(['11', '12', '21', '22', '1']);
    const fromMid = episodeItems({ id: 5, title: 'Show' }, seasons, 21).map((x) => x.id);
    expect(fromMid).toEqual(['21', '22', '1']);
    expect(episodeItems({ id: 5, title: 'Show' }, seasons, 21)[0].subtitle).toBe('Show · S2 E1');
  });

  it('turns guide programs into a channel that plays on', () => {
    const prog = (key: string, start: number) => ({
      key,
      title: key,
      seconds: 60,
      start,
      end: start + 60_000,
    });
    const programs = [
      prog('movie:1', 0),
      prog('episode:9', 60_000),
      prog('type:x', 120_000),
      prog('movie:2', 9 * 3_600_000),
    ];
    expect(guideItem(programs[0])).toMatchObject({ type: 'movie', id: '1' });
    expect(guideItem(programs[2])).toBeNull();
    expect(channelQueue(programs, programs[0]).map((x) => x.id)).toEqual(['1', '9']);
  });
});

describe('an album with songs that are not in the library (#2994)', () => {
  const file = { format: 'flac' };
  const album = {
    id: 9,
    title: 'Blue',
    image_url: null,
    primary_artist: { id: 1, name: 'Joni' },
    tracks: [
      { id: 3, title: 'Carey', track_number: 2, is_missing: true, duration: 180_000 },
      { id: 2, title: 'All I Want', track_number: 1, file },
      { id: null, title: 'My Old Man', track_number: 3, artists: ['Joni', 'A Friend'] },
      { id: null, title: '', track_number: 4 },
    ],
  } as unknown as LibAlbumDetail;

  it('plays them in their place, the ones without a name left out', () => {
    const items = albumItems(album, true);
    expect(items.map((x) => [x.title, !!x.missing])).toEqual([
      ['All I Want', false],
      ['Carey', true],
      ['My Old Man', true],
    ]);
    expect(items[0].id).toBe('2');
    // never the library's number: there is no file behind it
    expect(items[1]).toMatchObject({ subtitle: 'Joni', duration: 180, parentTitle: 'Blue' });
    expect(items[1].id).toMatch(/^missing:/);
    expect(items[2].subtitle).toBe('Joni, A Friend');
    expect(albumSongs(album, true)[1].track).toBe(album.tracks[0]);
  });

  it('leaves them out for a profile that only plays its library', () => {
    expect(albumItems(album).map((x) => x.id)).toEqual(['2']);
  });
});
