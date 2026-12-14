import { existsSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import { district, Journey } from './journey';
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
  const world = new Journey(context as unknown as CanvasRenderingContext2D, new Map(), 12);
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
