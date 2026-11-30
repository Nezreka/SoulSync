import { describe, expect, it } from 'vitest';

import { isSelfCredit, onceByTmdb } from './rails';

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
});
