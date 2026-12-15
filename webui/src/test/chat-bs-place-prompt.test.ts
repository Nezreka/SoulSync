import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * after a ship was placed, the "place your …" prompt still named that same
 * ship until the next click: _bsPlaceAt pointed draft.next at the ship it
 * was placing, not at the next one still to place.
 */
const JS = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');

function placer() {
  // eslint-disable-next-line @typescript-eslint/no-implied-eval
  return new Function(
    `var BS_W = 10, BS_H = 10;
     var BS_FLEET = [{ id: '1', len: 5 }, { id: '2', len: 4 }, { id: '3', len: 3 }, { id: '4', len: 3 }, { id: '5', len: 2 }];
     var draft = { board: '.'.repeat(100), next: 0, horiz: true };
     function _bsDraft() { return draft; }
     function renderArcade() {}
     var showToast = function () {};
     ${extractFunction('_bsFits', JS)}
     ${extractFunction('_bsPlaceAt', JS)}
     return { place: _bsPlaceAt, draft: function () { return draft; } };`,
  )() as { place: (i: number) => void; draft: () => { board: string; next: number } };
}

describe('laying out a battleship fleet', () => {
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
