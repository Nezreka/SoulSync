import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { stubCtx, type StubCtx } from '@/lib/visualizer/test-ctx';

import { paintBack } from './back';
import { paintCard } from './card';
import { OURS } from './color';
import { lookOf } from './look';
import { Clock, Keep, type Scene } from './scene';
import { SHELF } from './shelf';
import { DRAWN, drawable } from './stages';

let own: StubCtx;
beforeEach(() => {
  own = stubCtx();
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(own.ctx as never);
});
afterEach(() => vi.restoreAllMocks());

const wave = Array.from({ length: 240 }, (_, i) => Math.abs(Math.sin(i / 9)));
const scene = (over: Partial<Scene>): Scene => ({
  look: lookOf(SHELF[0], OURS),
  title: 'We Disappear',
  artist: 'Jon Hopkins',
  art: null,
  playing: true,
  at: 0.4,
  off: false,
  held: false,
  duration: 274,
  wave,
  live: true,
  lean: { x: 0.2, y: -0.3 },
  ...over,
});
const MOMENTS: [string, Partial<Scene>][] = [
  ['in the middle', {}],
  ['at the start', { at: 0 }],
  ['at the end', { at: 1 }],
  ['with nothing known about the song', { wave: [], duration: 0, title: '', artist: '', at: 0 }],
  ['with a hand on it', { held: true, off: true }],
  ['standing still', { live: false, playing: false }],
  ['with a cover', { art: Object.assign(new Image(), { width: 600, height: 400 }) }],
];
const skins = SHELF.filter(drawable);

describe.each(skins.map((s) => [s.name, s] as const))('%s', (_name, skin) => {
  it.each(MOMENTS)('is drawn %s', (_when, over) => {
    const { ctx, calls, bad } = stubCtx();
    const one = scene({ ...over, look: lookOf(skin, OURS) });
    const clock = new Clock();
    const keep = new Keep();
    const stage = DRAWN[skin.stage];
    for (const [w, h] of [
      [420, 420],
      [90, 90],
    ])
      for (let i = 0; i < 3; i++) {
        clock.step(one.playing, 0.016, null, 0.6);
        if (stage.hears) clock.listen(null);
        stage.paint(ctx, w, h, one, clock, keep);
      }
    paintBack(ctx, 1440, 900, one.look, clock.turned);
    paintCard(ctx, 150, 190, 2, { ...one, live: false });
    expect(calls.length).toBeGreaterThan(0);
    // a number that isn't one draws nothing, and nobody sees why
    expect([...bad, ...own.bad]).toEqual([]);
  });

  it('can only be put to a place inside the song', () => {
    const stage = DRAWN[skin.stage];
    if (!stage.grab) return;
    const { ctx } = stubCtx();
    const one = scene({ look: lookOf(skin, OURS) });
    const keep = new Keep();
    stage.paint(ctx, 400, 400, one, new Clock(), keep);
    const held = [];
    for (let x = 10; x < 400; x += 20)
      for (let y = 10; y < 400; y += 20) {
        const handle = stage.grab(x, y, 400, 400, one, keep, one.at);
        if (handle) held.push(handle);
      }
    expect(held.length).toBeGreaterThan(0);
    for (const handle of held)
      for (const [x, y] of [
        [0, 0],
        [200, 200],
        [400, 10],
        [390, 390],
        [-90, 700],
      ]) {
        const at = handle.move(x, y);
        if (at !== null) expect(at >= 0 && at <= 1).toBe(true);
      }
  });
});

it('stops asking for pictures once the motor has run down', () => {
  const clock = new Clock();
  for (let i = 0; i < 60; i++) clock.step(true, 0.016, null, 0.8);
  expect(clock.pace).toBeGreaterThan(0.5);
  expect(clock.atRest).toBe(false);
  for (let i = 0; i < 600; i++) clock.step(false, 0.016, null, 0.8);
  expect(clock.atRest).toBe(true);
});
