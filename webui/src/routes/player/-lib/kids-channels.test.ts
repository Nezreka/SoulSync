import { describe, expect, it } from 'vitest';

import { type Channel, matchesFilter } from './channels';

const ch = (over: Partial<Channel>): Channel => ({
  id: 'x',
  name: 'x',
  kind: 'live',
  blurb: '',
  pool: [],
  ...over,
});
const kids = (c: Channel) => matchesFilter(c, 'kids', new Set());

describe('the Kids tab', () => {
  it('keeps the kids channels and kids-only rules', () => {
    expect(kids(ch({ kind: 'kids', name: 'Cartoons' }))).toBe(true);
    expect(kids(ch({ kind: 'rule', blurb: 'kids · shows' }))).toBe(true);
  });

  it('shows live stations made for kids', () => {
    for (const name of [
      'Nickelodeon East HD',
      'NICK JR',
      'Disney Channel',
      'Disney Junior',
      'Disney XD',
      'Cartoon Network',
      'Boomerang',
      'PBS Kids',
      'Nicktoons',
    ])
      expect(kids(ch({ name })), name).toBe(true);
  });

  it('shows a live station its lineup files under kids', () => {
    expect(kids(ch({ name: 'WXYZ Toons', groups: ['Kids & Family'] }))).toBe(true);
    expect(kids(ch({ name: 'Hallmark', groups: ['Family'] }))).toBe(false);
  });

  it('leaves out grown-up blocks and look-alikes', () => {
    for (const name of ['Nick at Nite', 'Adult Swim', 'Disney+', 'ESPN', 'HBO'])
      expect(kids(ch({ name })), name).toBe(false);
  });

  it('counts a library network channel for a kids network', () => {
    expect(kids(ch({ kind: 'network', name: 'Nickelodeon' }))).toBe(true);
    expect(kids(ch({ kind: 'network', name: 'HBO' }))).toBe(false);
    // TMDB's Kids genre is; Animation has grown-up cartoons too
    expect(kids(ch({ kind: 'genre', name: 'Kids' }))).toBe(true);
    expect(kids(ch({ kind: 'genre', name: 'Animation' }))).toBe(false);
  });
});
