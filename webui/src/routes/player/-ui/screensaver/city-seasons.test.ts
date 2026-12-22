import { it, expect } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import {
  winterPosition,
  holidayDepth,
  holidayTown,
  winterFlurries,
  workshopFlight,
  workshopTime,
  moonPhase,
  section,
} from './city-seasons';
import { holidayFor } from './holidays';
import { Journey, district, streetLamp, route } from './journey';
import { BUILTIN_SCENES, playbackImages, playbackScene, holidayStreets } from './scenes';

// US Naval Observatory, primary lunar phases in UTC.
it('tracks new, full and both quarter moons', () => {
  expect(moonPhase(Date.UTC(2026, 0, 3, 10, 3)).fraction).toBeGreaterThan(0.999);
  expect(moonPhase(Date.UTC(2026, 0, 18, 19, 52)).fraction).toBeLessThan(0.001);
  const last = moonPhase(Date.UTC(2026, 0, 10, 15, 48)),
    first = moonPhase(Date.UTC(2026, 0, 26, 4, 47));
  expect(last.waxing).toBe(false);
  expect(first.waxing).toBe(true);
  for (const phase of [first, last]) expect(Math.abs(phase.fraction - 0.5)).toBeLessThan(0.01);
});
it('runs thanksgiving the week before the fourth Thursday through the week after', () => {
  for (const [year, day] of [
    [2025, 27],
    [2026, 26],
    [2027, 25],
    [2028, 23],
    [2029, 22],
  ]) {
    for (let n = -10; n <= 10; n++) {
      const date = new Date(year, 10, day + n);
      const want = Math.abs(n) <= 7 ? 'thanksgiving' : null;
      // halloween's window ends nov 7: before that it's halloween, not nothing
      const md = (date.getMonth() + 1) * 100 + date.getDate();
      expect(holidayFor(date)).toBe(want ?? (md <= 1107 ? 'halloween' : null));
    }
  }
});
it('adds a seasonal stop and a full approach without shortening the railway or shifting later districts', () => {
  for (const h of ['christmas', 'thanksgiving', 'halloween', 'fireworks'] as const) {
    for (let lap = -1; lap <= 2; lap++) {
      const i = lap * 7;
      expect(Array.from({ length: 7 }, (_, n) => district(i + n, h))).toEqual([
        ...route.slice(0, 4),
        'holiday',
        ...route.slice(4),
      ]);
      expect(section(i + 4, h)).toBeNull();
      expect(section(i + 5, h)).toBe(lap * 6 + 4);
      expect(streetLamp(((i + 5) * plan.block) / 360, h)?.kind).toBe(2);
    }
  }
  expect((plan.block - plan.buffer) / plan.speed).toBe(120);
  expect(plan.buffer / plan.speed).toBe(60);
  expect(district(4)).toBe('highway');
});

it('keeps the large town sheets out of regular sessions', () => {
  for (const original of BUILTIN_SCENES) {
    const scene = playbackScene(original);
    for (const f of holidayStreets) {
      expect(playbackImages(scene)).not.toContain(f);
      const city = original.id === 'city';
      expect(playbackImages(scene, 'christmas').includes(f)).toBe(
        city &&
          [
            'northline.png',
            'snowbank.png',
            'snowline.png',
            'parade.png',
            'revelers.png',
            'trimmings.png',
          ].includes(f),
      );
      expect(playbackImages(scene, 'halloween').includes(f)).toBe(
        city && !['northline.png', 'snowbank.png', 'snowline.png'].includes(f),
      );
    }
  }
});

it('renders all four squares and keeps snow on both sides of the winter district', () => {
  const noop = () => {};
  const ctx = new Proxy(
    {
      globalAlpha: 1,
      createLinearGradient: () => ({ addColorStop: noop }),
      createRadialGradient: () => ({ addColorStop: noop }),
    },
    { get: (target, key) => Reflect.get(target, key) ?? noop },
  ) as unknown as CanvasRenderingContext2D;
  const j = new Journey(ctx, new Map(), 4);
  expect(plan.art).toContain('verges.png');
  const art = new Set<string>();
  j.cutout = (name) => {
    art.add(name);
  };
  for (const h of ['christmas', 'halloween', 'thanksgiving', 'fireworks'] as const) {
    art.clear();
    holidayTown(j, -1200, 1920, h, 753);
    expect(art.has('markets')).toBe(h !== 'christmas');
    expect(art.has('verges')).toBe(h !== 'christmas');
    expect(art.has('northline')).toBe(h === 'christmas');
    expect(art.has('snowbank')).toBe(h === 'christmas');
    expect(art.has('revelers')).toBe(true);
  }
  let flakes = 0;
  j.oval = () => {
    flakes++;
  };
  winterFlurries(j, 8000, 1920, 753);
  expect(flakes).toBeGreaterThan(0);
  flakes = 0;
  winterFlurries(j, -1200, 1920, 753);
  expect(flakes).toBeGreaterThan(0);
});

it('keeps the woods behind the square and the stalls closer to the camera', () => {
  for (const width of [1440, 1920, 2560]) {
    const x = width / 2 - 2160;
    const start = holidayDepth(x, width);
    expect(start.woods).toBe(start.square);
    for (const travel of [-2400, 180, 2400]) {
      const end = holidayDepth(x - travel, width);
      const trees = (start.woods - end.woods) / travel;
      const square = (start.square - end.square) / travel;
      expect(trees).toBeGreaterThan(0);
      expect(trees).toBeLessThan(square);
      expect(square).toBeLessThan(1);
    }
  }
});

it('keeps winter firs moving behind the shops and the shops behind the curb', () => {
  for (const width of [1440, 1920, 2560]) {
    for (const at of [550, 3735]) {
      for (let u = 0; u <= width; u += 180) {
        const x = u - at;
        const travel = (tree: boolean) =>
          180 + winterPosition(at, x, width, tree) - winterPosition(at, x - 180, width, tree);
        expect(travel(true)).toBeGreaterThan(0);
        expect(travel(true)).toBeLessThan(travel(false));
        expect(travel(false)).toBeLessThan(180);
      }
    }
  }
});

it('spreads flurries across the workshop view even after seeking', () => {
  const points: number[][] = [];
  const j = {
    c: { save() {}, restore() {} },
    oval(x: number, y: number) {
      points.push([x, y]);
    },
  } as unknown as Journey;
  const capture = (t: number) => {
    points.length = 0;
    winterFlurries(j, -1200, 1920, t);
    return points.slice();
  };
  const frame = capture(737);
  const cells = new Set(
    frame.map(([x, y]) => Math.floor((x + 10) / 194) + 10 * Math.floor((y + 10) / 137.5)),
  );
  expect(cells.size).toBeGreaterThan(70);
  capture(750);
  expect(capture(737)).toEqual(frame);
});

it('crosses the workshop every Christmas lap without a second ground plane', () => {
  const city = playbackScene(BUILTIN_SCENES.find((s) => s.id === 'city')!);
  const art = playbackImages(city, 'christmas');
  expect(art).not.toContain('lm-tree.png');
  for (const file of ['fest-cove.png', 'fest-tunnel.png', 'sleigh.png'])
    expect(art).toContain(file);
  for (const lap of [0, 1, 2]) {
    const at = workshopFlight.at + lap * workshopFlight.lap;
    expect(workshopTime(at)).toBe(0);
    expect(workshopTime(at - 5)).toBe(-5);
    expect(workshopTime(at + 5)).toBe(5);
  }
});
