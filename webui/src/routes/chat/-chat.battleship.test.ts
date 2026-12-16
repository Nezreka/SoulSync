import { describe, expect, it } from 'vitest';

import {
  BS_FLEET,
  EMPTY_BOARD,
  NEW_DRAFT,
  answerFor,
  cellName,
  fits,
  placeAt,
  placedCount,
  randomBoard,
  revealOwed,
} from './-chat.battleship';

describe('battleship, the local half', () => {
  it('names cells the way the bus does', () => {
    expect(cellName(0)).toBe('a1');
    expect(cellName(99)).toBe('j10');
    expect(cellName(12)).toBe('c2');
  });

  it('a ship fits only inside the sea and on open water', () => {
    const sea = EMPTY_BOARD.split('');
    expect(fits(sea, 5, true, 5)).toBe(true);
    expect(fits(sea, 6, true, 5)).toBe(false); // off the right edge
    expect(fits(sea, 60, false, 5)).toBe(false); // off the bottom
    sea[7] = '1';
    expect(fits(sea, 5, true, 5)).toBe(false);
  });

  it('places the next ship, refuses a misfit, and picks a placed ship back up', () => {
    let r = placeAt(NEW_DRAFT, 0);
    expect(r.draft.board.slice(0, 5)).toBe('11111');
    expect(r.draft.next).toBe(1); // the prompt moves on to the battleship
    r = placeAt(r.draft, 8); // the 4-long battleship from column 9 runs off the edge
    expect(r.error).toBe('It does not fit there');
    r = placeAt(r.draft, 10);
    expect(r.draft.board.slice(10, 14)).toBe('2222');
    r = placeAt(r.draft, 2); // on the carrier: pick it up
    expect(r.draft.board.includes('1')).toBe(false);
    expect(r.draft.next).toBe(0);
  });

  it('a random sea holds the whole fleet', () => {
    let seed = 7;
    const rand = () => ((seed = (seed * 16807) % 2147483647) - 1) / 2147483646;
    const b = randomBoard(rand);
    expect(placedCount(b)).toBe(BS_FLEET.length);
    expect([...b].filter((x) => x !== '.')).toHaveLength(17);
  });

  it('answers the shot just fired, truthfully', () => {
    const board = `11111${'.'.repeat(95)}`;
    const st = (shots: number[]) => ({
      commits: {},
      results: {},
      reveal: {},
      shots: { b: shots },
      pending: 'w',
    });
    expect(answerFor(st([50]), 'w', board)).toEqual({ key: 1, res: 'miss' });
    expect(answerFor(st([0]), 'w', board)).toEqual({ key: 1, res: 'hit' });
    expect(answerFor(st([0, 1, 2, 3, 4]), 'w', board)).toEqual({ key: 5, res: 'sunk' });
    // nothing owed when it's not us being shot at
    expect(answerFor({ ...st([0]), pending: 'b' }, 'w', board)).toBeNull();
  });

  it('owes the reveal once everything is down, once', () => {
    expect(
      revealOwed({ commits: {}, shots: {}, results: {}, reveal: {}, sunkAll: true }, 'w'),
    ).toBe(true);
    expect(
      revealOwed({ commits: {}, shots: {}, results: {}, reveal: { w: 1 }, sunkAll: true }, 'w'),
    ).toBe(false);
    expect(revealOwed({ commits: {}, shots: {}, results: {}, reveal: {} }, 'w')).toBe(false);
  });
});
