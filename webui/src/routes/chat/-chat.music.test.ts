import { describe, expect, it } from 'vitest';

import { nowPlayingMeta, nowPlayingText, safeArt, wantedCard, wantedItems } from './-chat.music';

describe('posting music cards', () => {
  it('turns the playing track into a card, without the player prefixes', () => {
    const np = nowPlayingMeta({
      title: 'library||Hoppípolla',
      artist: 'Sigur Rós',
      album: 'Takk',
      duration: 268,
      is_library: true,
      image_url: 'file:///c/cover.jpg',
    });
    expect(np).toMatchObject({
      t: 'Hoppípolla',
      a: 'Sigur Rós',
      al: 'Takk',
      src: 'library',
      dur: 268000,
      img: '',
    });
    expect(nowPlayingText(np!)).toBe('🎵 Now Playing: Sigur Rós - Hoppípolla (Takk)');
  });

  it('reads length as ms, seconds, or the audio element, in that order', () => {
    expect(nowPlayingMeta({ title: 'a', duration_ms: 1234 })!.dur).toBe(1234);
    expect(nowPlayingMeta({ title: 'a', duration: 200000 })!.dur).toBe(200000);
    expect(nowPlayingMeta({ title: 'a' }, 3.5)!.dur).toBe(3500);
    expect(nowPlayingMeta({ title: 'a' }, Number.NaN)!.dur).toBe(0);
  });

  it('nothing playing is no card', () => {
    expect(nowPlayingMeta(null)).toBeNull();
    expect(nowPlayingMeta({ artist: 'x' })).toBeNull();
  });

  it('only shares art a receiver can load', () => {
    expect(safeArt('https://i.scdn.co/x.jpg')).toBe('https://i.scdn.co/x.jpg');
    expect(safeArt('/api/image/1')).toBe('/api/image/1');
    expect(safeArt('javascript:alert(1)')).toBe('');
    expect(safeArt('/static/x.png')).toBe('');
  });

  it('reads a search answer: albums then tracks, artist art from the artists list', () => {
    const items = wantedItems({
      metadata_source: 'deezer',
      artists: [{ name: 'Björk', id: 9, image_url: 'https://a/bjork.jpg' }],
      albums: [
        {
          id: 1,
          name: 'Homogenic',
          artist: 'Björk',
          release_date: '1997-09-22',
          images: [{ url: 'https://a/h.jpg' }],
          total_tracks: 10,
        },
      ],
      tracks: [
        {
          id: 2,
          name: 'Jóga',
          artists: [{ name: 'Björk' }],
          album: { name: 'Homogenic', id: 1 },
          duration_ms: 305000,
        },
      ],
    });
    expect(items.map((i) => [i.type, i.name])).toEqual([
      ['album', 'Homogenic'],
      ['track', 'Jóga'],
    ]);
    expect(items[0]).toMatchObject({
      year: '1997',
      image_url: 'https://a/h.jpg',
      artist_image: 'https://a/bjork.jpg',
      artist_id: '9',
      source: 'deezer',
    });
    expect(items[1]).toMatchObject({
      album: 'Homogenic',
      album_id: '1',
      duration_ms: 305000,
      artist_image: 'https://a/bjork.jpg',
    });
    expect(wantedItems(null)).toEqual([]);
  });

  it('a Wanted card carries what the server keeps, and plain words for everyone else', () => {
    const [album] = wantedItems({
      albums: [{ id: 1, name: 'Homogenic', artist: 'Björk', year: '1997', total_tracks: 10 }],
    });
    const card = wantedCard(album!);
    expect(card.text).toBe('🔍 In Search Of: [ALBUM] Björk - Homogenic (1997)');
    expect(card.want).toMatchObject({
      t: 'Homogenic',
      a: 'Björk',
      ty: 'album',
      id: '1',
      y: '1997',
      tot: 10,
      src: 'spotify',
    });
    expect(card.want).not.toHaveProperty('ar_img');
  });
});
