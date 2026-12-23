import { describe, expect, it } from 'vitest';

import { matchParts } from './-library-v2.songs';

/** The songs view's helpers (#1906). */

describe('matchParts', () => {
  it('marks the hit, ignoring case', () => {
    expect(matchParts('You Proof', 'proof')).toEqual([
      { text: 'You ', hit: false },
      { text: 'Proof', hit: true },
    ]);
  });

  it('ignores accents the way the search does', () => {
    expect(matchParts('Sánd in My Boots', 'sand')).toEqual([
      { text: 'Sánd', hit: true },
      { text: ' in My Boots', hit: false },
    ]);
  });

  it('marks every hit', () => {
    expect(
      matchParts('La La Land', 'la')
        .filter((p) => p.hit)
        .map((p) => p.text),
    ).toEqual(['La', 'La', 'La']);
  });

  it('no query, or no hit, marks nothing', () => {
    expect(matchParts('Neon', '')).toEqual([{ text: 'Neon', hit: false }]);
    expect(matchParts('Neon', 'zz')).toEqual([{ text: 'Neon', hit: false }]);
  });
});
