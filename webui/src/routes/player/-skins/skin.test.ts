import { describe, expect, it } from 'vitest';

import { BLACK, contrast, OURS, readable, readColor, type Rgba, WHITE } from './color';
import { lookOf } from './look';
import { DEFAULT_SKIN, findSkin, idFor, SHELF } from './shelf';
import { problem, readSkin, skin, writeSkin } from './skin';

const RED = { main: { r: 200, g: 40, b: 30 }, accent: { r: 20, g: 120, b: 220 } };

describe('a skin file', () => {
  it('comes back as it went out', () => {
    for (const s of SHELF) expect(readSkin(writeSkin(s))).toEqual(s);
  });

  it('may leave out what it does not change', () => {
    expect(readSkin('{"id":"mine","name":"Mine","stage":"vinyl"}')).toEqual(
      skin({ id: 'mine', name: 'Mine', stage: 'vinyl' }),
    );
    // only the kind of background: the rest of it is as usual
    expect(readSkin('{"id":"a","name":"A","back":{"kind":"flat"}}')).toMatchObject({
      back: { kind: 'flat', colors: ['#07080E'], dim: 0.62, grain: false },
    });
  });

  it.each([
    ['nope', "That isn't a skin file."],
    ['[]', "That isn't a skin file."],
    ['{"name":"No id"}', "That isn't a skin file."],
    ['{"id":"a","name":"A","parts":{"arm":5}}', "That isn't a skin file."],
    ['{"id":"a","name":"A","back":{"colors":"#000000"}}', "That isn't a skin file."],
    ['{"id":"a","name":"A","corner":1.5}', "That isn't a skin file."],
    ['{"id":"a","name":"A","v":2}', 'It was made for a newer SoulSync.'],
    ['{"id":"a","name":"A","stage":"hologram"}', 'There\'s no stage called "hologram".'],
    ['{"id":"a","name":"A","accent":"red"}', '"red" isn\'t a colour.'],
    ['{"id":"a","name":"A","parts":{"x":"url(//evil)"}}', '"url(//evil)" isn\'t a colour.'],
    [`{"id":"a","name":"${'x'.repeat(41)}"}`, 'The name has to be 1 to 40 letters long.'],
    ['x'.repeat(20_001), 'That file is too big for a skin.'],
  ])('says what is wrong with %s', (text, words) => {
    expect(readSkin(text)).toBe(words);
  });

  it('keeps nothing it does not know', () => {
    expect(readSkin('{"id":"a","name":"A","script":"alert(1)","back":{"x":1}}')).toEqual(
      skin({ id: 'a', name: 'A' }),
    );
  });
});

describe('the shelf', () => {
  it('has nothing wrong with it, and no two under one id', () => {
    expect(SHELF.map(problem).filter(Boolean)).toEqual([]);
    expect(new Set(SHELF.map((s) => s.id)).size).toBe(SHELF.length);
    expect(DEFAULT_SKIN.id).toBe('cover');
  });

  it('finds yours first, and the usual one for an id nobody has', () => {
    const own = [skin({ id: 'mine', name: 'Mine' })];
    expect(findSkin('mine', own)).toBe(own[0]);
    expect(findSkin('gone', own)).toBe(DEFAULT_SKIN);
    expect(findSkin(null)).toBe(DEFAULT_SKIN);
  });

  it('makes ids a file may have', () => {
    expect(idFor('Late Night, 2', [])).toBe('late-night-2');
    expect(idFor('Late Night', ['late-night', 'late-night-2'])).toBe('late-night-3');
    expect(idFor('Ночь', [])).toBe('skin');
    expect(problem(skin({ id: idFor('x'.repeat(80), []), name: 'X' }))).toBeNull();
  });
});

describe('colours', () => {
  it('reads one of its own, and the cover’s with what comes after', () => {
    expect(readColor('#1B1B1F', RED)).toEqual([27, 27, 31, 1]);
    expect(readColor('$main', RED)).toEqual([200, 40, 30, 1]);
    expect(readColor('$main*0.5', RED)).toEqual([100, 20, 15, 1]);
    expect(readColor('$accent+0.5@0.25', RED)).toEqual([138, 188, 238, 0.25]);
    expect(readColor('blue', RED, [1, 2, 3, 1])).toEqual([1, 2, 3, 1]);
  });

  it('can always be read on what they are on', () => {
    const covers = [OURS, RED, white(255), white(0), white(128)];
    for (const cover of covers)
      for (const s of SHELF) {
        const look = lookOf(s, cover);
        // no colour is further from a middling teal than white is
        const most = Math.max(contrast(WHITE, look.ground), contrast(BLACK, look.ground));
        const reads = (c: Rgba, least: number, what: string) =>
          expect(contrast(c, look.ground), `${s.id} ${what}`).toBeGreaterThanOrEqual(
            Math.min(least, most) - 0.01,
          );
        reads(look.ink, 7, 'words');
        reads(look.accent, 3, 'played');
        reads(look.bright, 6, 'on');
        expect(contrast(look.onInk, look.ink), `${s.id} button`).toBeGreaterThanOrEqual(4.5);
      }
    expect(readable([0, 0, 0, 1], [0, 0, 0, 1])).not.toEqual([0, 0, 0, 1]);
  });
});

function white(v: number) {
  return { main: { r: v, g: v, b: v }, accent: { r: v, g: v, b: v } };
}
