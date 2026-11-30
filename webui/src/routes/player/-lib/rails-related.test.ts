import { describe, expect, it } from 'vitest';

import { isSelfCredit, onceByTmdb, withWatched } from './rails';

describe('the detail page rails', () => {
  it('drop talk show and news spots, keep roles', () => {
    for (const r of ['Self', 'Himself', 'Herself - Guest', 'Self (archive footage)', 'Themselves'])
      expect(isSelfCredit(r)).toBe(true);
    for (const r of ['Neo', 'Morpheus', 'Selfridge', '', null, undefined])
      expect(isSelfCredit(r)).toBe(false);
  });

  it('show each title once and never the page itself, however many copies the library has', () => {
    // The Matrix is 603; the 4K library has its own copy of it and of Reloaded (604)
    const cards = [
      { id: 1, tmdb_id: 603 },
      { id: 2, tmdb_id: 604 },
      { id: 3, tmdb_id: 604 },
      { id: 4, tmdb_id: 603 },
      { id: 5, tmdb_id: null },
      { id: 6, tmdb_id: null },
    ];
    expect(onceByTmdb(cards, 603).map((c) => c.id)).toEqual([2, 5, 6]);
    expect(onceByTmdb(cards, null).map((c) => c.id)).toEqual([1, 2, 5, 6]);
  });

  it("check the home rows' watched titles, not every owned one", () => {
    const cards = [
      { key: 'movie:1', title: 'a', shape: 'poster' as const, have: 'In your library' },
      { key: 'movie:2', title: 'b', shape: 'poster' as const, have: 'In your library' },
      { key: 'episode:10', title: 'c', shape: 'poster' as const },
      { key: 'youtube:abc', title: 'd', shape: 'wide' as const },
      { key: 'album:5', title: 'e', shape: 'square' as const, have: 'In your library' },
    ];
    const got = withWatched(cards, { movie: ['2'], episode: ['10'], youtube: [] });
    expect(got.map((c) => c.have)).toEqual([
      undefined,
      'Watched',
      'Watched',
      undefined,
      'In your library',
    ]);
    expect(withWatched(cards, undefined)).toBe(cards);
  });
});
