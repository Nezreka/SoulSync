import { describe, expect, it } from 'vitest';

import { watchlistCard } from './watchlist';

describe('a watchlist title you do not own (#2845)', () => {
  it('draws from what was saved with it and opens its title page', () => {
    const card = watchlistCard(
      {
        item_type: 'show',
        item_id: 'tmdb:1399',
        meta: { title: 'Game of Thrones', subtitle: '2011' },
        added_at: 1,
      },
      new Map(),
      new Map(),
    );
    expect(card).toMatchObject({
      title: 'Game of Thrones',
      subtitle: '2011 · Not in your library',
      href: '/player/title/show/1399',
      shape: 'poster',
    });
  });

  it('still needs the catalog for a library title', () => {
    expect(
      watchlistCard({ item_type: 'movie', item_id: '7', added_at: 1 }, new Map(), new Map()),
    ).toBeNull();
  });
});
