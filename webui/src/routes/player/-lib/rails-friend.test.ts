import { describe, expect, it } from 'vitest';

import type { ProgressRow } from '../-player.types';

import { continueRails } from './rails';

const theirs: ProgressRow = {
  item_type: 'f3_movie',
  item_id: '42',
  kind: 'movie',
  friend: { id: 3, name: "Alex's place" },
  position_seconds: 600,
  duration_seconds: 6000,
  finished: false,
  updated_at: '2026-12-21T20:00:00Z',
  meta: {
    title: 'Their movie',
    subtitle: "at Alex's place",
    artwork: '/api/friends/3/api/video/poster/movie/42',
    href: '/player?visit=3&to=%2Fplayer%2Fmovies%2F42',
  },
};

describe('a friend’s title on your own Continue watching', () => {
  it('is a card that opens their place, never one of yours', () => {
    const own = { ...theirs, item_type: 'movie', kind: undefined, friend: undefined };
    const cards = continueRails([theirs, own]).find((r) => r.id === 'watching')!.cards;
    const card = cards.find((c) => c.key === 'f3_movie:42')!;
    expect(card.href).toBe('/player?visit=3&to=%2Fplayer%2Fmovies%2F42');
    expect(card.subtitle).toBe("at Alex's place");
    expect(card.source).toEqual({ itemType: 'f3_movie', itemId: '42' });
    expect(cards.find((c) => c.key === 'movie:42')).toBeTruthy();
  });

  it('isn’t on a music row', () => {
    const rails = continueRails([{ ...theirs, kind: 'track' }]);
    expect(rails.find((r) => r.id === 'listening')?.cards.length ?? 0).toBe(1);
    expect(rails.find((r) => r.id === 'watching')).toBeUndefined();
  });
});
