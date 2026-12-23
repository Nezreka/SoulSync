/** what goes where: liked songs, the pinned ones, the new ones, then your order */

import { afterEach, describe, expect, it, vi } from 'vitest';

import {
  asArranged,
  droppedBeside,
  inOwnOrder,
  isArranged,
  leads,
  pinsFirst,
  shelfOrder,
  stepped,
  tradesWith,
  withoutOrder,
  withOrder,
  type Placed,
} from './own-order';

const LIKED: Placed = { id: 1, source: 'soulsync', source_playlist_id: 'liked' };
const ids = (rows: readonly Placed[]) => rows.map((r) => r.id);
const row = (id: number, position: number | null = null, pinned = false): Placed => ({
  id,
  position,
  pinned,
});

describe('where a playlist shows', () => {
  it('liked songs leads by either name for it', () => {
    expect(leads(LIKED)).toBe(true);
    expect(leads({ id: 2, liked: true })).toBe(true);
    expect(leads({ id: 3, source: 'soulsync', liked: false })).toBe(false);
  });

  it('the pinned ones follow it in their own order, the rest stay as they came', () => {
    const rows = [row(5, 9), row(6, 1, true), LIKED, row(7, 2), row(8, 0, true)];
    expect(ids(pinsFirst(rows))).toEqual([1, 8, 6, 5, 7]);
  });

  it('your order puts new ones first, as they came, then the placed ones', () => {
    const rows = [row(5, 2), row(6), row(7, 0), row(8, 4, true), row(9), LIKED];
    expect(ids(inOwnOrder(rows))).toEqual([1, 8, 6, 9, 7, 5]);
  });

  it('a list with only pins is not arranged', () => {
    expect(isArranged([row(5), row(6, 0, true)])).toBe(false);
    expect(isArranged([row(5), row(6, 0)])).toBe(true);
    // both lists of the player's music page read through this
    expect(ids(asArranged([row(5), row(6, 0, true)]))).toEqual([6, 5]);
    expect(ids(asArranged([row(5, 1), row(6, 0)]))).toEqual([6, 5]);
  });
});

describe('moving one', () => {
  const shown = [LIKED, row(2, 0, true), row(3, 1, true), row(4), row(5), row(6)];

  it.each([
    ['before another', 6, 4, false, [6, 4, 5]],
    ['after another', 4, 6, true, [5, 6, 4]],
    ['a pinned one among the pinned', 3, 2, false, [3, 2]],
    ['where it already is', 5, 4, true, null],
    ['beside itself', 5, 5, true, null],
    ['past the pinned ones', 5, 2, false, null],
    ['past liked songs', 2, 1, false, null],
    ['one that left the list', 99, 4, false, null],
  ])('%s', (_what, id, beside, after, next) => {
    expect(droppedBeside(shown, id, beside, after)).toEqual(next);
  });

  it('one place at a time stops at the edges of its group', () => {
    expect(stepped(shown, 5, -1)).toEqual([5, 4, 6]);
    expect(stepped(shown, 5, 1)).toEqual([4, 6, 5]);
    expect(stepped(shown, 4, -1)).toBeNull();
    expect(stepped(shown, 6, 1)).toBeNull();
    expect(stepped(shown, 2, 1)).toEqual([3, 2]);
  });

  it('only the same kind trades places', () => {
    expect(tradesWith(row(4), row(5))).toBe(true);
    expect(tradesWith(row(4), row(4))).toBe(false);
    expect(tradesWith(row(4), row(2, 0, true))).toBe(false);
  });
});

describe('what the list says after a save', () => {
  it('a new order places the ones it names and no others', () => {
    expect(withOrder([row(4), row(5, 7), row(6)], [6, 4])).toEqual([
      row(4, 1),
      row(5, 7),
      row(6, 0),
    ]);
  });
  it('a reset keeps the pins where they are', () => {
    expect(withoutOrder([row(4, 3), row(5, 1, true), row(6, 0)], [4, 5])).toEqual([
      row(4, null),
      row(5, 1, true),
      row(6, 0),
    ]);
  });
});

describe('what it asks the server', () => {
  afterEach(() => vi.unstubAllGlobals());

  it('pins, saves and resets', async () => {
    const calls: unknown[] = [];
    vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
      calls.push([init?.method, url, init?.body ? JSON.parse(String(init.body)) : null]);
      return new Response(JSON.stringify({ success: true, pinned: true, position: 2 }));
    });
    expect(await shelfOrder.pin(4, true)).toEqual({ pinned: true, position: 2 });
    await shelfOrder.save([6, 4]);
    await shelfOrder.clear([6, 4]);
    expect(calls).toEqual([
      ['POST', '/api/player/playlists/4/pin', { pinned: true }],
      ['PUT', '/api/player/playlists/order', { ids: [6, 4] }],
      ['DELETE', '/api/player/playlists/order', { ids: [6, 4] }],
    ]);
  });
});
