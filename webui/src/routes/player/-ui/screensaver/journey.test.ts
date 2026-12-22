import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it } from 'vitest';

import festive from '../../../../../static/screensaver/festive.json';
import plan from '../../../../../static/screensaver/journey.json';
import {
  encounter,
  festivalTime,
  greenway,
  gullFacing,
  herd,
  sidewalkMotion,
  streetCast,
} from './city-life';
import { winterSnowStrength } from './city-seasons';
import { expeditionAt } from './expeditions';
import {
  beaconSweep,
  expressAt,
  skyPass,
  streetFind,
  streetLamp,
  district,
  Journey,
  vehicle,
  trafficGroup,
  trailerLength,
  routeVehicle,
  facadeRoomLife,
  windowTrack,
  lampPower,
  breeze,
  solarHour,
} from './journey';
import { retired } from './retired-scenes.fixture';
import { BUILTIN_SCENES, playbackImages, playbackScene } from './scenes';
import { streetSecret } from './street-secrets';

it('keeps the wooded slope grounded on both sides of both crossings', () => {
  expect(plan.art).toContain('headland.png');
  expect(plan.art).toContain('inlet.png');
  const context = new Proxy(
    { createLinearGradient: () => ({ addColorStop() {} }) },
    { get: (o, k) => Reflect.get(o, k) ?? (() => undefined) },
  );
  const world = new Journey(context as unknown as CanvasRenderingContext2D, new Map(), 1);
  const banks: number[][] = [];
  world.stamp = (name, left, bottom, width) => {
    if (name === 'headland') banks.push([left, bottom, width]);
    return true;
  };
  for (const beacon of [true, false]) {
    world.bay(1920 + 899, beacon, 1920);
    world.bay(-(plan.block - plan.buffer) - 899, beacon, 1920);
  }
  expect(banks).toHaveLength(4);
  for (const [left, bottom, width] of banks) {
    expect(plan.coastOverlap).toBeGreaterThanOrEqual(-left);
    expect(left + width).toBeGreaterThan(365);
    // The opaque bank ends 13 source pixels above the PNG bottom.
    expect(bottom - (13 * width) / 2172).toBeGreaterThanOrEqual(947);
  }
});
it('keeps the dance grounded during the whole musical phrase', () => {
  const poses: number[][] = [];
  const c = new Proxy(
    {
      createLinearGradient: () => ({ addColorStop() {} }),
      createRadialGradient: () => ({ addColorStop() {} }),
      translate: (x: number, y: number) => poses.push([x, y]),
    },
    { get: (o, k) => Reflect.get(o, k) ?? (() => undefined) },
  );
  const world = new Journey(c as unknown as CanvasRenderingContext2D, new Map(), 0);
  for (let frame = 0; frame < 96; frame++) {
    poses.length = 0;
    for (const id of [0, 5]) greenway(world, 0, 1920, id, frame / 8);
    expect(
      poses
        .slice(1)
        .filter(([x]) => x > 1100 && x < 1270)
        .map(([, y]) => y),
    ).toEqual([956, 956, 956]);
  }
});
it('shares a festival palette across districts and varies the next lap', () => {
  const start = festivalTime(0, 124, 1920, 5);
  const finish = festivalTime(5, 934, 1920, 5);
  const next = festivalTime(6, 1204, 1920, 5);
  expect(start.palette).toBe(finish.palette);
  expect(next.palette).not.toBe(start.palette);
  expect(next.age).toBeCloseTo(start.age);
  expect(finish.age).toBeCloseTo(2 / 3);
});
it('spaces four sky visitors across the lap and reserves the dragon for the railway', () => {
  const seen = new Set<number>();
  for (let t = 0; t < (plan.block * plan.route.length) / plan.speed; t++) {
    const pass = skyPass(t);
    if (!pass.visible) continue;
    seen.add(pass.id);
    if (pass.id === 3) expect(district(Math.floor((t * plan.speed) / plan.block))).toBe('highway');
  }
  expect(seen.size).toBe(plan.skyTraffic.length);
});

it('clears the viaduct before dispatching the next express', () => {
  const { interval, speed } = plan.railway;
  expect(expressAt(0).nose - expressAt(1).nose).toBe(speed);
  expect(expressAt(interval).coaches).not.toBe(expressAt(0).coaches);
  for (const next of [interval - 1, 2 * interval - 1]) {
    const last = expressAt(next - 0.01);
    expect(last.nose + 380 + 384 * last.coaches).toBeLessThan(0);
    expect(expressAt(next).nose).toBe(plan.block - plan.buffer);
  }
});

it('leaves rooms steady between switches and limits dips to isolated lamps', () => {
  for (let key = 0; key < 30; key++) {
    const phases = Array.from({ length: 140 }, (_, t) => facadeRoomLife(t, key, 0, 10).light);
    expect(phases).toContain(1);
    expect(phases).toContain(0);
    expect(phases.filter((v) => v > 0 && v < 1).length).toBeLessThan(7);
  }
  const lamps = Array.from({ length: 470 }, (_, i) => lampPower(i / 10, 5, 0));
  expect(Math.min(...lamps)).toBeGreaterThan(0.3);
  expect(Math.min(...lamps)).toBeLessThan(0.5);
  expect(lamps.filter((v) => v < 1).length).toBeLessThan(10);
});
it('varies spacing while leaving room even for consecutive trucks', () => {
  for (const lane of plan.lanes) {
    const positions = Array.from({ length: 120 }, (_, i) =>
      trafficGroup(i - 60, lane, 53, 341),
    ).flat();
    const gaps = positions.slice(1).map((x, i) => x - positions[i]);
    expect(Math.min(...gaps)).toBeGreaterThan(
      (lane.width *
        (plan.sizes.locals[9] + trailerLength + Math.max(...Object.values(plan.sizes).flat()))) /
        2,
    );
    expect(Math.max(...gaps)).toBeGreaterThan(lane.spacing * 1.6);
  }
});
it('tracks daylight across a UTC date boundary and adjusts leaf motion', () => {
  const forecast = {
    mode: 'clear' as const,
    temperature: '57°F',
    condition: 'Clear',
    offset: -28800,
    days: [{ date: '2026-12-13', rise: 7.5, set: 16.5 }],
  };
  expect(solarHour(new Date('2026-12-13T15:30Z'), forecast)).toBe(6);
  expect(solarHour(new Date('2026-12-14T00:30Z'), forecast)).toBe(18);
  expect(breeze('snow').count).toBe(0);
  expect(breeze('wind').drift).toBeGreaterThan(breeze(null).drift);
});

it('places all twelve street encounters inside their own section and clear of lamps', () => {
  const seen = new Set<number>();
  for (let i = 0; i < 18; i++)
    for (const transition of [false, true])
      for (let seed = 0; seed < 60; seed++) {
        const { id, offset, width } = streetCast(i, transition, seed);
        seen.add(id);
        const boundary = plan.block - plan.buffer;
        expect(offset - width / 2).toBeGreaterThan(transition ? boundary : 0);
        expect(offset + width / 2).toBeLessThan(transition ? plan.block : boundary);
        const pole = Math.round((offset - 22) / 360);
        if (streetLamp(i * 18 + pole))
          expect(Math.abs(offset - pole * 360 - 22)).toBeGreaterThan(width / 2 + 10);
      }
  expect(seen.size).toBe(plan.neighbors.length);
});
it('keeps every cow variant through pickup, hover and landing', () => {
  const variants = new Set<number[]>();
  for (let seed = 0; seed < 100 && variants.size < 6; seed++) {
    if (encounter(3, seed) >= 0.68) continue;
    const frame = (age: number) => {
      const x = 960 - (70 + age) * plan.speed;
      let selected = false;
      let baseline = 0;
      const cows: { sheet: string; rect: number[]; width: number; feet: number }[] = [];
      const c = new Proxy(
        {
          translate: (u: number, v: number) => {
            selected = Math.abs(u - x - 2470) < 0.01;
            baseline = v;
          },
          createLinearGradient: () => ({ addColorStop() {} }),
          createRadialGradient: () => ({ addColorStop() {} }),
        },
        { get: (o, k) => Reflect.get(o, k) ?? (() => undefined) },
      );
      const world = new Journey(c as unknown as CanvasRenderingContext2D, new Map(), seed);
      world.cutout = (sheet, rect, _u, v, width) => {
        if (selected) cows.push({ sheet, rect, width, feet: baseline + v });
      };
      herd(world, x, 1920, 3, age + 583);
      expect(cows).toHaveLength(1);
      return cows[0];
    };
    const ground = frame(-7);
    variants.add(ground.rect);
    for (const age of [-5.8, -3, 0, 3, 5.8, 6, 7]) {
      const cow = frame(age);
      expect(cow.rect).toBe(ground.rect);
      expect(cow.sheet).toBe(ground.sheet);
      expect(cow.width).toBe(ground.width);
      if (age === 0) expect(cow.feet).toBeCloseTo(ground.feet - 184);
      if (age >= 6) expect(cow.feet).toBeCloseTo(ground.feet);
    }
  }
  expect(variants.size).toBe(6);
});
it('keeps the city sprite rectangles inside the shipped sheets and every clue drawable', () => {
  for (const name of [
    'county',
    'keepsakes',
    'waysides',
    'promenade',
    'neighbors',
    'lamps',
    'greenways',
    'cameos',
    'landings',
    'terraces',
  ] as const) {
    expect(plan.art).toContain(name + '.png');
    const png = readFileSync(resolve('static/screensaver', name + '.png'));
    for (const [x, y, width, height] of plan[name]) {
      expect(x + width).toBeLessThanOrEqual(png.readUInt32BE(16));
      expect(y + height).toBeLessThanOrEqual(png.readUInt32BE(20));
    }
  }
  expect(plan.find.city).toHaveLength(plan.curioSizes.length);
  expect(plan.find.city).toHaveLength(plan.curios.length + plan.keepsakes.length - 3 + 8);
});

it('keeps rural lamps sparse and aligns the curved heads across district boundaries', () => {
  const poles = plan.block / 360;
  expect(streetLamp(poles)?.kind).toBe(1);
  expect(streetLamp(poles * 3 + 1)).toBeNull();
  expect(streetLamp(poles * 3 + 3)?.kind).toBe(1);
  expect(streetLamp(poles * 4)?.bulb).toBeGreaterThan(4 * plan.block + 100);
  expect(streetLamp(poles * 5 - 2)?.kind).toBe(0);
  expect(streetLamp(-1)).toBeNull();
  expect(streetLamp(-2)?.kind).toBe(0);
});

it('visits both shores and wraps after the last district', () => {
  expect(district(-1)).toBe('cruise');
  expect(district(plan.route.length)).toBe('downtown');
  expect((plan.block - plan.buffer) / plan.speed).toBe(120);
  expect(plan.buffer / plan.speed).toBe(60);
  expect(new Set(plan.transitions).size).toBe(plan.route.length);
  expect((plan.block * plan.route.length) / plan.speed).toBe(1080);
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
    new Map(['curios.png', 'relics.png'].map((name) => [name, {} as HTMLImageElement])),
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

it.each(['sea', 'voyage'] as const)(
  'links every %s region across the loop and uses its own finds',
  (world) => {
    const route = plan.expeditions[world];
    expect(route.length).toBeGreaterThanOrEqual(6);
    expect(new Set(route.map((r) => r.landmark)).size).toBe(route.length);
    const files = playbackImages(playbackScene(retired.find((sc) => sc.id === world)!));
    expect(files).toContain('relics.png');
    expect(files).not.toContain('curios.png');
    expect(files).not.toContain(world === 'sea' ? 'cosmos.png' : 'thalassa.png');
    expect(plan.find[world].length).toBe(plan.relics.length / 2);
    for (let i = 0; i <= route.length; i++) {
      const t = i * plan.expeditions.seconds;
      const before = expeditionAt(world, t - 0.001);
      const now = expeditionAt(world, t);
      expect(before.next).toBe(now.region);
      expect(now.previous).toBe(before.region);
      expect(now.region).toBe(route[i % route.length]);
      for (const id of now.region.visitors)
        expect((world === 'sea' ? plan.pelagic : plan.odyssey)[id]).toHaveLength(4);
    }
  },
);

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

it('turns continuously at 30 degrees per second, including across lap boundaries', () => {
  for (let t = 239; t < 314; t += 0.25) {
    const a = beaconSweep(t),
      b = beaconSweep(t + 0.25);
    expect(a.depth * b.depth + (a.dx * b.dx) / 540 ** 2).toBeCloseTo(Math.cos(Math.PI / 24), 8);
    expect(beaconSweep(t + 12).dx).toBeCloseTo(a.dx);
  }
});
it('lights one stationary silhouette every three passes on the near side only', () => {
  for (const seed of [0, 12, 56, 101]) {
    const passes = new Set<number>();
    for (let n = 0; n < 720; n++) {
      const t = 240 + n / 20;
      const point = beaconSweep(t, seed);
      if (!point.opacity) continue;
      expect(point.depth).toBeGreaterThan(0);
      expect(point.targetX).toBe(beaconSweep(t + 0.1, seed).targetX);
      passes.add(Math.floor(n / 240));
    }
    expect(passes.size).toBe(1);
  }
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

it('gives every district and holiday a distinct pair of local vehicles', () => {
  for (const holiday of ['christmas', 'halloween', 'thanksgiving', 'fireworks'] as const) {
    const seen = new Set<number>(),
      special = new Set<number>();
    for (const lane of plan.lanes)
      for (let i = -520; i < 520; i++) {
        const car = routeVehicle(i, lane, 4, holiday);
        if (car.sheet === 'locals') seen.add(car.index);
        if (car.sheet === 'parade') special.add(car.index);
      }
    expect(seen.size).toBe(12);
    const start = ['christmas', 'halloween', 'thanksgiving', 'fireworks'].indexOf(holiday) * 2;
    expect(special).toEqual(new Set([start, start + 1]));
  }
});

it('holds a unique model across both lanes until each driver clears the screen', () => {
  const context = new Proxy(
    {},
    {
      get: (_, key) =>
        key === 'createRadialGradient' || key === 'createLinearGradient'
          ? () => ({ addColorStop() {} })
          : () => {},
    },
  ) as CanvasRenderingContext2D;
  const sheets = ['locals', 'fleet', 'workday', 'commuters', 'visitors', 'parade'];
  const j = new Journey(context, new Map(sheets.map((name) => [name + '.png', new Image()])), 4);
  for (let t = 0; t < 1200; t += 0.5) {
    j.traffic(1920, t);
    const cars = Array.from(j['drivers'].values());
    const models = cars.map(({ sheet, index }) =>
      sheet === 'locals' && index === 0 ? 'fleet1' : sheet + index,
    );
    expect(models.length).toBeGreaterThan(3);
    expect(new Set(models).size).toBe(models.length);
  }
});
it('loads the repainted streets only for the selected holiday', () => {
  const city = BUILTIN_SCENES.find((s) => s.id === 'city')!;
  for (const [i, h] of (
    ['christmas', 'halloween', 'thanksgiving', 'fireworks'] as const
  ).entries()) {
    const files = playbackImages(city, h).filter((f) => f.startsWith('fest-'));
    expect(files).toContain('fest-town' + i + '.png');
    expect(files).toContain('fest-more' + (i || '') + '.png');
    expect(files.includes('fest-cars.png')).toBe(i === 0);
    for (const file of files) expect(existsSync(resolve('static/screensaver', file))).toBe(true);
  }
  expect(playbackImages(city).some((f) => f.startsWith('fest-'))).toBe(false);
});

it('keeps the sky clear for holiday flyovers without replaying the prior district', () => {
  const duration = plan.block / plan.speed;
  for (let lap = 0; lap < 3; lap++) {
    const start = (4 + lap * (plan.route.length + 1)) * duration;
    for (let dt = 0; dt < duration; dt += 2)
      expect(skyPass(start + dt, 'christmas').visible).toBe(false);
    expect(skyPass(start + duration + 15, 'christmas')).toEqual(skyPass(4 * duration + 15));
  }
});
it('matches the two interior pasture edges while fading only the outer banks', () => {
  const calls: number[][] = [];
  const scales: number[] = [];
  const ctx = {
    save() {},
    restore() {},
    translate() {},
    scale(x: number) {
      scales.push(x);
    },
    drawImage(_img: unknown, ...args: number[]) {
      calls.push(args);
    },
  } as unknown as CanvasRenderingContext2D;
  const world = new Journey(ctx, new Map(), 2);
  const meadow = Object.assign(new Image(), { width: 2172, height: 724 });
  world['meadowEdges'].set(meadow, document.createElement('canvas'));
  world['meadow'](meadow, 0, 4320);
  const [left, , middle, right] = calls;
  expect(scales).toEqual([-1]);
  expect(left[0] + left[2]).toBeCloseTo(middle[0] + middle[2]);
  expect(middle[0]).toBeCloseTo(right[0]);
  expect(left[0]).toBeGreaterThan(middle[0]);
  expect(right[2]).toBeLessThan(middle[2]);
});

it('moves the far quay more slowly than the bridge over five seconds', () => {
  const positions: number[] = [];
  const c = {
    save() {},
    restore() {},
    beginPath() {},
    rect() {},
    clip() {},
    scale() {},
    drawImage() {},
    ellipse() {},
    fill() {},
    translate(x: number) {
      positions.push(x);
    },
  } as unknown as CanvasRenderingContext2D;
  const world = new Journey(c, new Map([['quay.png', new Image()]]), 4);
  const at = (edge: number) => {
    positions.length = 0;
    world['waterfront'](edge, 1920);
    return positions.find((x) => x > 700 && x < 1100)!;
  };
  expect(at(3120) - at(3120 - 5 * plan.speed)).toBeCloseTo(5 * plan.speed * 0.28);
});
it('rolls optional street props once per site, away from the route boundaries', () => {
  const kinds = new Set<string>();
  for (const [i, zone] of [...plan.route, 'holiday'].entries()) {
    for (const approach of [false, true]) {
      let count = 0;
      for (let seed = 0; seed < 64; seed++) {
        const item = streetSecret(zone, i, seed, approach, 'christmas');
        expect(item).toEqual(streetSecret(zone, i, seed, approach, 'christmas'));
        if (!item) continue;
        count++;
        kinds.add(item.kind);
        expect(item.offset).toBeGreaterThan(approach ? plan.block - plan.buffer : 0);
        expect(item.offset).toBeLessThan(approach ? plan.block : plan.block - plan.buffer);
      }
      expect(count).toBeGreaterThan(0);
      expect(count).toBeLessThan(64);
    }
  }
  expect(kinds.size).toBe(6);
});

it('rotates residents at each stop on subsequent laps', () => {
  for (let i = 0; i < plan.route.length; i++)
    for (const transition of [false, true]) {
      const cast = [0, 1, 2].map(
        (lap) => streetCast(i + lap * plan.route.length, transition, 9).id,
      );
      expect(new Set(cast).size).toBe(3);
    }
});

it('keeps the downtown lamppost outside the theater sign on every lap', () => {
  for (const lap of [-1, 0, 1]) {
    const origin = lap * plan.block * plan.route.length;
    const lamp = streetLamp(origin / 360 + 3)!;
    expect(lamp.bulb - origin).toBeGreaterThan(1150);
    expect(lamp.bulb - origin).toBeLessThan(1320);
  }
});

it('keeps both clues apart and uses every curio before repeating', () => {
  for (const width of [480, 1280, 1920, 2560]) {
    const seen = new Set<number>();
    for (let n = 0; n < plan.find.city.length / 2; n++) {
      const t = plan.findPeriod * n + plan.findStart + 4;
      const a = streetFind(width, t, 5);
      const b = streetFind(width, t, 5, null, true);
      expect(a.visible && b.visible).toBe(true);
      expect(b.x - a.x).toBeGreaterThan(90);
      seen.add(a.id);
      seen.add(b.id);
    }
    expect(seen.size).toBe(plan.find.city.length);
  }
});

it('faces pedestrians along their screen travel on both legs of a sidewalk', () => {
  for (const extent of [112, 210, 415]) {
    for (const pace of [plan.speed + 8, plan.speed + 18]) {
      for (const phase of [extent / 2, extent * 1.5]) {
        const a = sidewalkMotion(0, phase, extent, pace);
        const b = sidewalkMotion(0.1, phase, extent, pace);
        expect(Math.sign(b.offset - a.offset - plan.speed * 0.1)).toBe(a.facing);
      }
    }
  }
});

it('turns the harbor gulls as soon as the camera overtakes them', () => {
  for (let n = 0; n < 64; n++) {
    const angle = (n * Math.PI) / 32;
    const x = (t: number) => 490 * Math.sin(angle + t * 0.14) - t * plan.speed;
    expect(gullFacing(angle)).toBe(Math.sign(x(0.01) - x(-0.01)));
  }
});

it('staggers ten room lights through a full web cycle and the TV loop seam', () => {
  for (const key of [0, 2383, 41134]) {
    const lights = (t: number, frame?: number) =>
      Array.from({ length: 10 }, (_, i) => facadeRoomLife(t, key, i, 10, frame).light);
    let previous = lights(0);
    const changes = previous.map(() => 0);
    for (let tick = 1; tick <= 1400; tick++) {
      const next = lights(tick / 10);
      expect(next.filter((v, i) => v !== previous[i]).length).toBeLessThanOrEqual(1);
      next.forEach((v, i) => {
        if (v > 0.5 !== previous[i] > 0.5) changes[i]++;
      });
      previous = next;
    }
    expect(changes).toEqual(Array(10).fill(2));
    for (let frame = 0; frame < 8; frame++) {
      const a = lights(0, frame);
      const b = lights(0, (frame + 1) % 8);
      expect(a.filter((v, i) => v !== b[i])).toHaveLength(1);
    }
  }
});

it('never switches a bank of windows on a TV frame, including the rewind', () => {
  for (let count = 1; count <= 96; count++) {
    const lights = (frame: number) =>
      Array.from({ length: count }, (_, i) => facadeRoomLife(0, 73, i, count, frame).light);
    for (let n = 0; n < 8; n++) {
      const next = lights((n + 1) % 8);
      expect(lights(n).filter((v, i) => v !== next[i]).length).toBeLessThanOrEqual(1);
    }
  }
});

it('separates neighboring facades on the same street, including the TV loop seam', () => {
  for (const street of [
    ['palace', 'shops'],
    ['palace', 'corner'],
    ['homes', 'estate', 'porches'],
    ['barn', 'estate', 'orchard'],
  ]) {
    const lights = (t: number, frame?: number) =>
      street.flatMap((name, j) => {
        const track = windowTrack(name, street[0] === 'barn' ? j : j * 1440);
        return Array.from(
          { length: 10 },
          (_, i) => facadeRoomLife(t, 75 + j, i, 10, frame, track).light,
        );
      });
    let prev = lights(0, 7);
    for (let n = 0; n < 8; n++) {
      const next = lights(0, n);
      expect(next.filter((v, i) => v !== prev[i])).toHaveLength(1);
      prev = next;
    }
    prev = lights(0);
    for (let n = 1; n <= 1400; n++) {
      const next = lights(n / 10);
      expect(next.filter((v, i) => v !== prev[i]).length).toBeLessThanOrEqual(1);
      prev = next;
    }
  }
});

it('keeps a continuous snowfall through the full Christmas lap', () => {
  for (const width of [1280, 1920, 2560]) {
    let last = 1;
    for (let x = 0; x <= plan.block * 3.5; x += 36) {
      const strength = winterSnowStrength(x, width);
      expect(strength).toBeGreaterThanOrEqual(0.43);
      expect(strength).toBeLessThanOrEqual(last);
      expect(strength).toBe(winterSnowStrength(-x, width));
      last = strength;
    }
    expect(last).toBe(0.43);
  }
});

it('schedules the painted rooms across every holiday street, including the TV rewind', () => {
  for (let n = 0; n < 4; n++) {
    const town = 'town' + n;
    const more = 'more' + (n || '');
    for (const street of [
      [town + 'palace', more + 'corner'],
      [town + 'palace', town + 'shops'],
      [town + 'homes', more + 'estate', more + 'porches'],
    ]) {
      const state = (frame: number) =>
        street.flatMap((key) => {
          const panes = festive.rooms[key as keyof typeof festive.rooms];
          const track = windowTrack(key, 0);
          return panes.map(
            (_, i) => facadeRoomLife(0, key.length, i, panes.length, frame, track).light,
          );
        });
      let previous = state(7);
      for (let frame = 0; frame < 8; frame++) {
        const next = state(frame);
        expect(next.filter((v, i) => v !== previous[i]).length).toBeLessThanOrEqual(1);
        previous = next;
      }
    }
  }
});
