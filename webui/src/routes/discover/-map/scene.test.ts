import { describe, expect, it } from 'vitest';

import type { Scene } from './scene';

import { between, fit, Grid, NameRoom, toScreen, toWorld, zoomAt } from './camera';
import {
  findDots,
  libraryScene,
  missingScene,
  nameKey,
  neighbours,
  onIsland,
  pathBetween,
  sizesBy,
} from './scene';
import { LIBRARY, MISSING } from './scene.fixture';

const near = () => libraryScene(LIBRARY, 'near');

describe('what is on the map', () => {
  it('has the same people by sound and by genre, in other places', () => {
    const [a, b] = [near(), libraryScene(LIBRARY, 'genre')];
    expect(a.dots.map((d) => d.key)).toEqual(b.dots.map((d) => d.key));
    expect([a.dots[3].x, b.dots[3].x]).toEqual([20, 40]);
    expect(a.dots[6].genre).toBeNull();
    expect(a.dots[2].guess).toBe(true);
  });

  it('moves the islands apart to make room for who is missing', () => {
    const scene = missingScene(LIBRARY, MISSING);
    // the island went from 21 to 30, and everybody on it with it
    expect(scene.dots.slice(3, 6).map((d) => d.x)).toEqual([29, 32, 30]);
    expect(scene.dots[7]).toMatchObject({ name: 'Blue Horn', role: 'new', id: null, by: [3, 4] });
    expect(neighbours(scene)[7].map((n) => n.to)).toEqual([3, 4]);
    expect(scene.total).toBe(1);
    // the library's own map is still as it was
    expect(near().dots[3].x).toBe(20);
  });
});

describe('from one artist to another', () => {
  it('goes through who really connects them', () => {
    expect(pathBetween(near(), 1, 4)).toEqual([1, 2, 3, 4]);
    expect(pathBetween(near(), 0, 0)).toEqual([0]);
  });

  it('takes two close steps over nothing, but not over one direct one', () => {
    const scene: Scene = { ...near(), links: { a: [0, 0, 1], b: [2, 1, 2], w: [1, 50, 50] } };
    expect(pathBetween(scene, 0, 2)).toEqual([0, 1, 2]);
    expect(
      pathBetween({ ...scene, links: { a: [0, 0, 1], b: [2, 1, 2], w: [9, 9, 9] } }, 0, 2),
    ).toEqual([0, 2]);
  });

  it('says when there is no way', () => {
    expect(pathBetween(near(), 0, 6)).toBeNull();
  });
});

describe('finding somebody', () => {
  it('has the names that start like that first', () => {
    const names = (words: string) => findDots(near(), words).map((i) => near().dots[i].name);
    expect(names('iron')).toEqual(['Iron Anvil', 'Iron Bell', 'Crown of Iron']);
    expect(names('ZOE')).toEqual(['Zoé Blue']);
    expect(names('  ')).toEqual([]);
    expect(names('nobody')).toEqual([]);
  });

  it('folds a name the way everybody types it', () => {
    expect(nameKey('  Björk  Guðmundsdóttir')).toBe('bjork guðmundsdottir');
  });

  it('lists an island by who is known best', () => {
    expect(onIsland(near(), 0)).toEqual([0, 1, 2]);
    expect(onIsland(missingScene(LIBRARY, MISSING), 1)).toEqual([3, 4, 5]);
  });
});

describe('sizes', () => {
  it('go by how much you have of them', () => {
    const sizes = sizesBy(near(), 'shelf');
    expect(sizes[1]).toBe(Math.max(...sizes));
    expect(sizes[0]).toBeLessThan(sizes[3]);
  });

  it('go by who ties groups together', () => {
    const sizes = sizesBy(near(), 'bridges');
    expect(sizes[2]).toBe(sizes[3]);
    expect(sizes[2]).toBeGreaterThan(sizes[0]);
  });

  it('stay as they are otherwise', () => {
    expect(sizesBy(near(), 'known')).toEqual(LIBRARY.artists.size);
  });
});

describe('looking around', () => {
  const room = { width: 1000, height: 600, left: 0, right: 200, top: 0, bottom: 0 };

  it('centres in the part that is seen', () => {
    const cam = fit([{ x: 5, y: 5, r: 10 }], room);
    expect(toScreen(cam, room, 5, 5)).toEqual({ x: 400, y: 300 });
    expect(cam.k * 20).toBeLessThanOrEqual(600);
  });

  it('keeps what is under the pointer there while zooming', () => {
    const cam = { x: 3, y: 4, k: 10 };
    const at = { x: 120, y: 500 };
    const under = toWorld(cam, room, at.x, at.y);
    const closer = zoomAt(cam, room, at, 3, [1, 100]);
    expect(closer.k).toBe(30);
    expect(toScreen(closer, room, under.x, under.y).x).toBeCloseTo(at.x);
    expect(toScreen(closer, room, under.x, under.y).y).toBeCloseTo(at.y);
    expect(zoomAt(cam, room, at, 1000, [1, 100]).k).toBe(100);
  });

  it('flies straight to where it is going', () => {
    const [from, to] = [
      { x: 0, y: 0, k: 1 },
      { x: 10, y: 0, k: 50 },
    ];
    expect(between(from, to, 0)).toMatchObject({ x: 0, k: 1 });
    expect(between(from, to, 1)).toEqual(to);
    const half = between(from, to, 0.5);
    expect(half.x).toBeGreaterThan(0);
    expect(half.x).toBeLessThan(10);
    // zooming in never swings past the target
    let last = Infinity;
    for (let t = 0; t <= 1; t += 0.05) {
      const cam = between(from, to, t);
      const off = Math.abs(10 - cam.x);
      expect(off).toBeLessThanOrEqual(last);
      last = off;
    }
  });

  it('survives an empty map', () => {
    expect(fit([], room)).toEqual({ x: 0, y: 0, k: 1 });
  });
});

describe('who is under the pointer', () => {
  it('is the closest, and only within reach', () => {
    const grid = new Grid([0, 3, -40], [0, 0, 7], [1, 1, 0.5]);
    expect(grid.at(0.5, 0, 0.1)).toBe(0);
    expect(grid.at(1.4, 0, 0.7)).toBe(0);
    expect(grid.at(1.7, 0, 0.7)).toBe(1);
    expect(grid.at(1.5, 5, 0.7)).toBe(-1);
    expect(grid.at(-40.2, 7, 0)).toBe(2);
    expect(grid.at(0.5, 0, 0.1, (i) => i !== 0)).toBe(-1);
  });
});

describe('names', () => {
  it('never lie on each other', () => {
    const room = new NameRoom();
    expect(room.take(0, 0, 300, 20)).toBe(true);
    expect(room.take(250, 10, 400, 30)).toBe(false);
    expect(room.take(250, 21, 400, 40)).toBe(true);
    expect(room.take(-500, -90, -400, -70)).toBe(true);
    expect(room.take(-410, -80, -300, -60)).toBe(false);
  });
});
