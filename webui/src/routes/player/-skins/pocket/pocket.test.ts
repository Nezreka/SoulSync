import { afterEach, describe, expect, it, vi } from 'vitest';

import { OURS } from '../color';
import { OldSound } from '../desktop/sound';
import { lookOf } from '../look';
import { findSkin, SHELF } from '../shelf';
import { Bricks } from './bricks';
import { keep, readKept } from './keep';
import { measure, pocketLook, pocketStyle, shapeOf } from './look';
import { does } from './remote';
import { opened, pageOf, settled, slid, turned } from './way';
import { gearOf, INNER, ROUND, Wheel } from './wheel';

const at = (angle: number, r = 0.7) => [Math.cos(angle) * r * 100, Math.sin(angle) * r * 100];
/** a thumb that goes ``by`` around it, in small moves */
function turn(wheel: Wheel, from: number, by: number, ms = 1000) {
  const n = 60;
  let steps = 0;
  for (let i = 1; i <= n; i++) {
    const [x, y] = at(from + (by * i) / n);
    steps += wheel.move(x, y, (ms * i) / n);
  }
  return steps;
}

describe('the wheel', () => {
  it('has four keys on its ring and one in the middle', () => {
    const wheel = new Wheel();
    const pressed = (x: number, y: number) => (wheel.down(x, y, 100) ? wheel.up() : null);
    expect(pressed(0, 0)).toBe('pick');
    expect(pressed(INNER * 99, 0)).toBe('pick');
    expect(pressed(0, -70)).toBe('menu');
    expect(pressed(70, 10)).toBe('next');
    expect(pressed(-70, 10)).toBe('previous');
    expect(pressed(5, 70)).toBe('play');
    // a wide thumb a little over the edge, and one well beside it
    expect(pressed(108, 0)).toBe('next');
    expect(pressed(130, 0)).toBeNull();
  });

  it('counts steps both ways, and a turn is no press', () => {
    const wheel = new Wheel();
    for (const [way, size] of [
      [1, 1],
      [-1, 0.5],
    ]) {
      const [x, y] = at(-1.6);
      wheel.down(x, y, 100);
      expect(
        Math.abs(turn(wheel, -1.6, way * size * 2 * Math.PI) - way * size * ROUND),
      ).toBeLessThan(1.1);
      expect(wheel.up()).toBeNull();
    }
  });

  it('a press that rolls a little is still a press', () => {
    const wheel = new Wheel();
    wheel.down(0, -70, 100);
    expect(turn(wheel, -Math.PI / 2, 0.12)).toBe(0);
    expect(wheel.rolls).toBe(false);
    expect(wheel.up()).toBe('menu');
    wheel.down(0, -70, 100);
    turn(wheel, -Math.PI / 2, 0.2);
    // not a step yet, but this thumb isn't holding the key
    expect(wheel.rolls).toBe(true);
  });

  it('goes faster through a long list, and never through a short one', () => {
    const fast = new Wheel();
    const [x, y] = at(0);
    fast.down(x, y, 100);
    turn(fast, 0, 4 * Math.PI, 700);
    expect(fast.gear(2000)).toBe(8);
    expect(fast.gear(60)).toBe(2);
    expect(fast.gear(9)).toBe(1);
    const slow = new Wheel();
    slow.down(x, y, 100);
    turn(slow, 0, Math.PI, 3000);
    expect(slow.gear(2000)).toBe(1);
    expect([1, 12, 30, 80].map((n) => gearOf(n, 5000))).toEqual([1, 2, 4, 8]);
    expect(gearOf(80, 10)).toBe(1);
  });
});

describe('the way through the lists', () => {
  const page = pageOf('artists', 'Artists');
  it('the line moves over the glass, and only at its edge the list does', () => {
    let p = turned(page, 5, 6, 20);
    expect([p.at, p.top]).toEqual([5, 0]);
    p = turned(p, 1, 6, 20);
    expect([p.at, p.top]).toEqual([6, 1]);
    p = turned(p, -3, 6, 20);
    expect([p.at, p.top]).toEqual([3, 1]);
    p = turned(p, 500, 6, 20);
    expect([p.at, p.top]).toEqual([19, 14]);
    p = turned(p, -500, 6, 20);
    expect([p.at, p.top]).toEqual([0, 0]);
    expect(turned(page, 1, 6, 0)).toBe(page);
  });

  it('a finger pushes the list, and the line stays on the glass', () => {
    const p = slid(page, 4, 6, 20);
    expect([p.at, p.top]).toEqual([4, 4]);
    expect(slid(p, 100, 6, 20).top).toBe(14);
    expect(slid(page, 3, 6, 4).top).toBe(0);
  });

  it('is on a line that is there when the list got shorter or the glass bigger', () => {
    const far = turned(page, 19, 6, 20);
    expect(settled(far, 6, 3)).toMatchObject({ at: 2, top: 0 });
    expect(settled(far, 40, 20)).toMatchObject({ at: 19, top: 0 });
    expect(settled(page, 6, 20)).toBe(page);
  });

  it('a page is in the way once', () => {
    const root = pageOf('root', 'SoulSync');
    const way = opened(opened([root], page), pageOf('album:1', 'One'));
    expect(way.map((p) => p.id)).toEqual(['root', 'artists', 'album:1']);
    expect(opened(way, pageOf('artists', 'Artists')).map((p) => p.id)).toEqual(['root', 'artists']);
  });
});

describe('from a keyboard', () => {
  it('leaves ten seconds back and on to the usual player on the song page', () => {
    expect(does('ArrowLeft', 'song')).toBeNull();
    expect(does('ArrowUp', 'song')).toEqual({ steps: 1 });
    expect(does('ArrowRight', 'seek')).toEqual({ steps: 1 });
    expect(does('ArrowDown', 'list')).toEqual({ steps: 1 });
    expect(does('ArrowLeft', 'list')).toEqual({ key: 'menu' });
    expect(does('x', 'list')).toBeNull();
  });
});

describe('bricks', () => {
  const sound = new OldSound(24, 128);
  it('is served, breaks bricks and is lost when nobody plays', () => {
    const game = new Bricks(128, 110, 7);
    game.step(sound, 0.016);
    expect(game.state).toBe('ready');
    // it lies on the bat until it's served, wherever that goes
    game.turn(-4);
    game.step(sound, 0.016);
    expect(game.x).toBe(game.bat);
    game.press();
    for (let i = 0; i < 4000 && game.state !== 'over'; i++) {
      if (game.state === 'ready') game.press();
      game.step(sound, 0.016);
    }
    expect(game.state).toBe('over');
    expect(game.lives).toBe(0);
    expect(game.score).toBeGreaterThan(0);
    game.press();
    expect([game.state, game.score, game.lives]).toEqual(['ready', 0, 3]);
  });

  it('a bat that follows the ball clears the wall', () => {
    const game = new Bricks(144, 120, 3);
    for (let i = 0; i < 20_000 && game.level === 1; i++) {
      if (game.state === 'ready') game.press();
      game.turn((game.x - game.bat) / (144 * 0.045));
      game.step(sound, 0.016);
    }
    expect(game.level).toBe(2);
    expect(game.score).toBe((10 + 20 + 30 + 40 + 50) * 8);
    expect(game.bat).toBeGreaterThanOrEqual(144 * 0.1);
  });
});

describe('what it keeps', () => {
  afterEach(() => {
    localStorage.clear();
    vi.restoreAllMocks();
  });
  it('the clicker and the best game, whatever was in there', () => {
    expect(readKept()).toEqual({ clicks: false, best: 0 });
    keep({ clicks: true, best: 230 });
    expect(readKept()).toEqual({ clicks: true, best: 230 });
    for (const odd of ['{', 'null', '[1]', '{"clicks":"yes","best":-4}']) {
      localStorage.setItem('ss-player:pocket', odd);
      expect(readKept(), odd).toEqual({ clicks: false, best: 0 });
    }
  });
});

describe('its measures', () => {
  it('fits every window, upright or on its side', () => {
    for (const [w, h] of [
      [1920, 1080],
      [3840, 2160],
      [1280, 600],
      [1024, 500],
      [844, 390],
      [667, 320],
      [390, 750],
      [320, 480],
      [768, 1024],
    ])
      for (const sharp of [1, 1.25, 2, 3]) {
        const s = shapeOf(w, h, sharp);
        const name = `${w}x${h}@${sharp}`;
        expect(s.x, name).toBeGreaterThanOrEqual(0);
        expect(s.x + s.w, name).toBeLessThanOrEqual(w);
        expect(s.y + s.h, name).toBeLessThanOrEqual(h);
        const under = s.tall ? s.wheel + 2 * s.gap : 0;
        expect(s.glass.h + under + 52 * s.u, name).toBeLessThanOrEqual(s.h + 0.01);
        for (const dots of [true, false]) {
          const m = measure(s, dots, sharp);
          expect(m.fits, `${name} ${dots}`).toBeGreaterThanOrEqual(dots ? 3 : 4);
          expect(m.w * m.g, name).toBeLessThanOrEqual(s.glass.w + 0.01);
          // one of its dots is a whole number of the screen's, or its letters blur
          if (dots) expect(Math.abs(m.g * sharp - Math.round(m.g * sharp))).toBeLessThan(1e-6);
        }
      }
    expect(shapeOf(844, 390).tall).toBe(false);
    expect(shapeOf(390, 750).tall).toBe(true);
  });

  it('every one on the shelf can be read', () => {
    const all = SHELF.filter((x) => x.stage === 'pocket');
    expect(all.length).toBeGreaterThanOrEqual(5);
    for (const skin of all) {
      const p = pocketLook(lookOf(skin, OURS));
      expect(p.dots, skin.id).toBe(skin.font === 'mono');
      for (const [name, value] of Object.entries(pocketStyle(p)))
        if (name !== '--p-font') expect(value, `${skin.id} ${name}`).toMatch(/^\d+, \d+, \d+$/);
    }
    expect(pocketLook(lookOf(findSkin('pocket-2001'), OURS)).dots).toBe(true);
  });
});
