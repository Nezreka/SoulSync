import { describe, expect, it } from 'vitest';

import { BS_FLEET, NEW_DRAFT, placeAt, type Draft } from '@/routes/chat/-chat.battleship';

/**
 * after a ship was placed, the "place your …" prompt still named that same
 * ship until the next click: _bsPlaceAt pointed draft.next at the ship it
 * was placing, not at the next one still to place. the React page lays out
 * fleets now (chat.js's _bsPlaceAt left with its page code); its placeAt
 * keeps the same rule.
 */
function placer() {
  let draft: Draft = NEW_DRAFT;
  return {
    place: (i: number) => {
      draft = placeAt(draft, i).draft;
    },
    draft: () => draft,
  };
}

describe('laying out a battleship fleet', () => {
  it('the fleet is the five ships these checks lay out', () => {
    expect(BS_FLEET.map((s) => [s.id, s.len])).toEqual([
      ['1', 5],
      ['2', 4],
      ['3', 3],
      ['4', 3],
      ['5', 2],
    ]);
  });

  it('the prompt moves to the next ship as each one lands', () => {
    const p = placer();
    p.place(0);
    expect(p.draft().board.slice(0, 5)).toBe('11111');
    expect(p.draft().next).toBe(1);
    p.place(10);
    expect(p.draft().next).toBe(2);
  });

  it('a full fleet has nothing left to name', () => {
    const p = placer();
    for (const i of [0, 10, 20, 30, 40]) p.place(i);
    expect(p.draft().next).toBe(5);
  });
});
