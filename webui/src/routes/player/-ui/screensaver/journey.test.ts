import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import { beaconSweep, streetFind, district, Journey, vehicle } from './journey';
import { BUILTIN_SCENES, playbackImages, playbackScene } from './scenes';

it('visits both shores and wraps after the last district', () => {
  expect(district(-1)).toBe('cruise');
  expect(district(plan.route.length)).toBe('downtown');
  expect(plan.block / plan.speed).toBe(120);
  expect(plan.strips.filter((a) => a.asset === 'palace')).toHaveLength(1);
  for (const strip of plan.strips) expect(plan.art).toContain(strip.asset + '.png');
});
it('loads only the chosen world and keeps its audio', () => {
  for (const original of BUILTIN_SCENES) {
    const scene = playbackScene(original);
    expect(scene.audio).toBe(original.audio);
    const files = playbackImages(scene);
    expect(files.includes('palace.png')).toBe(original.id === 'city');
    for (const f of files) expect(existsSync(resolve('static/screensaver', f)), f).toBe(true);
  }
});
it('gives one clue at a time with a quiet interval between searches', () => {
  const calls: string[] = [];
  const context = new Proxy(
    { fillText: (s: string) => calls.push(s) },
    { get: (obj, key) => Reflect.get(obj, key) ?? (() => undefined) },
  );
  const world = new Journey(
    context as unknown as CanvasRenderingContext2D,
    new Map([['curios.png', {} as HTMLImageElement]]),
    12,
  );
  for (const id of ['city', 'sea', 'voyage'] as const) {
    calls.length = 0;
    for (let i = 0; i < plan.find[id].length; i++) {
      const t = i * plan.findPeriod;
      world.find(id, 1920, t);
      world.find(id, 1920, t + plan.findStart + 5);
      world.find(id, 1920, t + plan.findStart + plan.findDuration);
    }
    expect(calls).toHaveLength(plan.find[id].length);
    expect(new Set(calls).size).toBe(calls.length);
  }
});

it('deals every vehicle without changing a slot between frames', () => {
  const seen = new Set<string>();
  let specials = 0;
  for (let slot = -240; slot < 240; slot++) {
    const car = vehicle(slot, 1, 341);
    expect(vehicle(slot, 1, 341)).toEqual(car);
    expect(plan.art).toContain(car.sheet + '.png');
    expect(car.rect).toHaveLength(4);
    expect(car.scale).toBeGreaterThan(0);
    if (car.sheet === 'visitors') specials++;
    seen.add(car.sheet + car.index);
  }
  expect(seen.size).toBe(32);
  expect(specials).toBe(32);
});

it('draws the selected banner and leaves the rooftop free when offline', () => {
  const calls: unknown[] = [];
  const context = new Proxy(
    {
      createRadialGradient: () => ({ addColorStop: () => undefined }),
      createLinearGradient: () => ({ addColorStop: () => undefined }),
      drawImage: (img: unknown) => calls.push(img),
    },
    { get: (obj, key) => Reflect.get(obj, key) ?? (() => undefined) },
  );
  const world = new Journey(context as unknown as CanvasRenderingContext2D, new Map(), 1);
  world.billboard(0, 465, 0, 650);
  expect(calls).toHaveLength(0);
  const image = { width: 110, height: 180 } as HTMLImageElement;
  world.banners = [{ image, title: 'A film' }];
  world.billboard(0, 465, 2, 650);
  const landscape = { width: 340, height: 190 } as HTMLImageElement;
  world.banners.push({ image: landscape, title: 'A show' });
  world.billboard(0, 524, 1, 947);
  expect(calls).toEqual([image, landscape]);
});

it('sweeps both sides of the beacon and holds the fifth pass for two seconds', () => {
  expect(beaconSweep(241).depth).toBeGreaterThan(0);
  expect(beaconSweep(244).depth).toBeLessThan(0);
  expect(beaconSweep(270).dx).toBeCloseTo(beaconSweep(271.9).dx);
  expect(beaconSweep(272).y).toBeCloseTo(beaconSweep(270).y);
});
it('keeps a city find planted on its surface as the camera moves', () => {
  for (const w of [480, 1920, 2560]) {
    const first = streetFind(w, 18, 12),
      second = streetFind(w, 19, 12);
    expect(first.visible).toBe(true);
    expect(first.x - second.x).toBeCloseTo(plan.speed);
    expect(second.y).toBe(first.y);
    expect(second.y).toBeGreaterThan(880);
  }
});
