import { it, expect } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import { contactAt, planetAt } from './cockpit';

it('grows worlds from a point until their trailing edge clears the canopy', () => {
  for (let turn = 0; turn < plan.flight.worlds.length; turn++) {
    const start = turn * 100 - 75;
    let last = planetAt(turn, start);
    expect(last.width).toBe(0);
    expect(planetAt(turn, start + 1 / 24).width).toBeLessThan(1);
    for (let i = 1; i <= 150; i++) {
      const world = planetAt(turn, start + i);
      expect(world.width).toBeGreaterThan(last.width);
      last = world;
    }
    expect(Math.abs(last.dx) - last.width / 2).toBeGreaterThan(836 + 43);
  }
});
import { BUILTIN_SCENES, playbackImages, playbackScene } from './scenes';

it('keeps close traffic outside the central flight lane', () => {
  const seen = new Set<string>();
  for (let s = 0; s < plan.flight.order.length; s++) {
    const start = s * plan.flight.seconds;
    const first = contactAt(start),
      last = contactAt(start + plan.flight.seconds - 0.01);
    seen.add(first.ship.name);
    if (first.away) {
      expect(first.y + first.width * 0.32).toBeLessThan(0);
      expect(last.opacity).toBeLessThan(0.01);
    } else {
      expect(first.opacity).toBe(0);
      expect(Math.abs(last.x - 836) - last.width / 2).toBeGreaterThan(836);
    }
    for (let dt = 1; dt < plan.flight.seconds; dt++) {
      const current = contactAt(start + dt);
      if (current.width >= 2) expect(current.opacity).toBe(1);
      expect(current.width > contactAt(start + dt - 1).width).toBe(!first.away);
      if (!current.away) expect(Math.abs(current.x - 836)).toBeGreaterThan(current.width / 2);
    }
  }
  expect(seen.size).toBe(plan.flight.fleet.length);
});

it('only loads cockpit artwork for Voyage', () => {
  const sc = playbackScene(BUILTIN_SCENES.find((s) => s.id === 'voyage')!);
  expect(sc.layers).toHaveLength(0);
  expect(sc.sprites).toHaveLength(0);
  const files = playbackImages(sc);
  expect(files).toContain('starships.png');
  expect(files).not.toContain('fleet.png');
  for (const id of plan.flight.worlds) expect(files).toContain(id + '.png');
});
