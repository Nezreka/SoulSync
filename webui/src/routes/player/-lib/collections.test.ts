import { describe, expect, it } from 'vitest';

import type { StudioCollection } from '../-player.api';
import type { CatalogMovie } from '../-player.types';

import { COLLECTION_GROUPS, HOME_COLLECTIONS, studioCollectionCards } from './collections';

const movie = (id: number) => ({ id }) as CatalogMovie;
const shelf = (id: number, members: number[], patch: Partial<StudioCollection> = {}) =>
  ({ id, name: `Shelf ${id}`, media_type: 'movie', members, ...patch }) as StudioCollection;

describe('studioCollectionCards', () => {
  it("keeps the server's order and drops a shelf with nothing visible", () => {
    const cards = studioCollectionCards(
      [
        shelf(3, [1, 2], { pinned: true, group: 'chart' }),
        shelf(1, [9]),
        shelf(2, [2, 9], { group: 'franchise' }),
      ],
      [movie(1), movie(2)],
      [],
    );
    expect(cards.map((c) => [c.key, c.subtitle, c.group, c.pinned])).toEqual([
      ['studio-col:3', '2 titles', 'chart', true],
      ['studio-col:2', '1 title', 'franchise', false],
    ]);
    expect(cards[0].href).toBe('/player/collections/3');
    expect(cards[0].badge).toBe('Pinned');
  });

  it('serves a generated poster through the player route', () => {
    const [card] = studioCollectionCards(
      [shelf(5, [1], { poster: '/api/video/collections/5/poster?v=abc' })],
      [movie(1)],
      [],
    );
    expect(card.art).toContain('/api/player/collections/5/poster?v=abc');
  });

  it('home shows a row, not all 400', () => {
    expect(HOME_COLLECTIONS).toBeLessThan(50);
    expect(COLLECTION_GROUPS.map((g) => g.id)).toEqual(
      expect.arrayContaining(['franchise', 'chart', 'studio', 'network', 'people', 'other']),
    );
  });
});
