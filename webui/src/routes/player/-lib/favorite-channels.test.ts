import { describe, expect, it } from 'vitest';

import { favoriteChannelCards, type FavoritesNow } from './favorite-channels';

const base = 1_800_000_000;
const answer: FavoritesNow = {
  base_s: String(base),
  channels: [
    {
      id: 'genre-comedy',
      number: 7,
      name: 'Comedy',
      art: ['/c.jpg'],
      programs: [
        [-600, 1200, 'movie', '12', 12, 'Airplane!', '', '/a.jpg', 0],
        [1200, 3000, 'movie', '13', 13, 'Next', '', null, 0],
      ],
      now: 0,
    },
    { id: 'gone-quiet', number: 9, name: 'Quiet', programs: [], now: -1 },
    {
      id: 'kids',
      number: 2,
      name: 'Kids',
      art: ['/k.jpg'],
      programs: [[0, 600, 'episode', '5', null, 'Bluey', 'S1E1', null, 0]],
      now: 0,
    },
  ],
};

describe('favorite channels row', () => {
  it('is a card for each favorite airing now, in the server order', () => {
    const cards = favoriteChannelCards(answer, base * 1000 + 300_000);
    expect(cards.map((c) => c.key)).toEqual(['fav-ch:genre-comedy', 'fav-ch:kids']);
    expect(cards[0]).toMatchObject({
      title: 'Airplane!',
      subtitle: 'CH 7 · Comedy',
      art: '/a.jpg',
      badge: 'LIVE',
      shape: 'wide',
      href: '/player/guide?filter=favorites',
    });
    expect(cards[0].progress).toBeCloseTo(900 / 1800);
    // no program art: the channel's own
    expect(cards[1].art).toBe('/k.jpg');
  });

  it('is no cards with no favorites, while building, or before an answer', () => {
    expect(favoriteChannelCards({ base_s: String(base), channels: [] }, 0)).toEqual([]);
    expect(favoriteChannelCards({ building: true, channels: [] }, 0)).toEqual([]);
    expect(favoriteChannelCards(undefined, 0)).toEqual([]);
  });
});
