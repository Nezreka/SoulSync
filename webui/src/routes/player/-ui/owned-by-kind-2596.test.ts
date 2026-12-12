import { describe, expect, it } from 'vitest';

import type { CatalogMovie, CatalogShow } from '../-player.types';

import { extraCard, ownedByTmdb, ownedId } from './detail';

// tmdb numbers movies and shows apart: movie 1399 and show 1399 are two titles
const movie = { id: 5, tmdb_id: 1399, title: 'A Movie' } as unknown as CatalogMovie;
const show = { id: 9, tmdb_id: 42, title: 'A Show', episodes: [] } as unknown as CatalogShow;

describe('#2596: what you own is matched by kind and tmdb id', () => {
  const owned = ownedByTmdb([movie, show]);

  it('a show with an owned movie’s number is not in your library', () => {
    const card = extraCard({ kind: 'show', tmdb_id: 1399, title: 'Unowned Show' }, owned);
    expect(card.have).toBeUndefined();
    expect(card.muted).toBe('Not in your library');
    expect(card.href).toBe('/player/title/show/1399');
  });

  it('the titles you do own still open their page', () => {
    expect(extraCard({ kind: 'movie', tmdb_id: 1399, title: 'A Movie' }, owned).href).toBe(
      '/player/movies/5',
    );
    expect(ownedId(owned, { kind: 'show', tmdb_id: 42 })).toBe(9);
    expect(ownedId(owned, { kind: 'movie', tmdb_id: 42 })).toBeUndefined();
  });
});
