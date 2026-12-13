import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import {
  BUILTIN_SCENES,
  MAX_GLOW_POINTS,
  MAX_SPRITE_COUNT,
  MAX_STAR_COUNT,
  parseManifest,
  sceneImages,
} from './scenes';

describe('the manifest', () => {
  it('keeps scenes that parse and drops the rest', () => {
    const scenes = parseManifest({
      version: 1,
      scenes: [BUILTIN_SCENES[0], { id: 4 }, null, 'nope'],
    });
    expect(scenes.map((s) => s.id)).toEqual(['city']);
    expect(parseManifest(null)).toEqual([]);
    expect(parseManifest({ scenes: 'no' })).toEqual([]);
  });

  it('drops a bad layer or sprite instead of letting it blank the saver', () => {
    const scenes = parseManifest({
      version: 1,
      scenes: [
        {
          id: 'mixed',
          name: 'Mixed',
          background: '#000',
          layers: [null, { image: 'a.png', speed: 3, height: 100 }, { image: 'b.png' }, 'nope'],
          sprites: [null, { image: 'c.png', width: 50, y: 0.5, speed: 10, count: 2 }],
        },
        // a scene whose only layer is junk has nothing to draw: it drops
        { id: 'hollow', name: 'Hollow', background: '#000', layers: [null], sprites: [] },
      ],
    });
    expect(scenes.map((s) => s.id)).toEqual(['mixed']);
    expect(scenes[0].layers.map((l) => l.image)).toEqual(['a.png']);
    expect(scenes[0].sprites.map((sp) => sp.image)).toEqual(['c.png']);
    // and what survives is always safe to enumerate art for
    expect(sceneImages(scenes[0])).toEqual(['a.png', 'c.png']);
  });

  it('a scene with layers: [null] alone never survives parsing', () => {
    expect(
      parseManifest({
        version: 1,
        scenes: [{ id: 'x', name: 'X', background: '#000', layers: [null], sprites: [null] }],
      }),
    ).toEqual([]);
  });

  it('drops a malformed audio block but keeps the scene silent, not broken', () => {
    const base = {
      id: 'quiet',
      name: 'Quiet',
      background: '#000',
      layers: [{ image: 'a.png', speed: 1, height: 10 }],
      sprites: [],
    };
    const [noChords] = parseManifest({ version: 1, scenes: [{ ...base, audio: {} }] });
    expect(noChords.audio).toBeUndefined();
    const [badWave] = parseManifest({
      version: 1,
      scenes: [{ ...base, audio: { wave: 'bogus', volume: 0.5, chords: [[220]] } }],
    });
    expect(badWave.audio).toBeUndefined();
    // junk chords drop out; the good ones stay
    const [someJunk] = parseManifest({
      version: 1,
      scenes: [
        {
          ...base,
          audio: { wave: 'sine', volume: 0.5, chords: [[220, 330], 'nope', [], [null], [440]] },
        },
      ],
    });
    expect(someJunk.audio?.chords).toEqual([[220, 330], [440]]);
  });

  it('the builtin scenes are the three launches, each with art to load', () => {
    expect(BUILTIN_SCENES.map((s) => s.id)).toEqual(['city', 'sea', 'voyage']);
    for (const scene of BUILTIN_SCENES) {
      expect(scene.layers.length).toBeGreaterThan(0);
      expect(sceneImages(scene).length).toBeGreaterThan(0);
    }
  });

  it('the served manifest and the builtin fallback are the same scenes', () => {
    // the manifest is the source the apps and roku will read; the builtin
    // copy only covers a failed fetch. if they drift, the fallback quietly
    // becomes a different screensaver — pin them together.
    const raw = readFileSync(resolve(process.cwd(), 'static/screensaver/manifest.json'), 'utf8');
    const served = (JSON.parse(raw) as { scenes: unknown }).scenes;
    expect(served).toEqual(BUILTIN_SCENES);
    // and the served copy survives the manifest cleaner untouched
    expect(parseManifest(JSON.parse(raw))).toEqual(BUILTIN_SCENES);
  });

  it('far sea layers are faded back', () => {
    const sea = BUILTIN_SCENES[1];
    // depth: the far reef (past the new murk plane) is fainter and
    // more tinted than the near one
    expect(sea.layers[1].opacity).toBeLessThan(sea.layers[3].opacity ?? 1);
    expect(sea.layers[1].tintAmount).toBeGreaterThan(sea.layers[2].tintAmount ?? 0);
    // and far layers crawl while near ones move
    expect(sea.layers[1].speed).toBeLessThan(sea.layers[3].speed);
  });

  it('the city runs two traffic lanes that cannot overlap', () => {
    const city = BUILTIN_SCENES[0];
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    expect(cars).toHaveLength(2);
    const near = cars.find((sp) => sp.speed > 0)!;
    const far = cars.find((sp) => sp.speed < 0)!;
    // the near lane rides the street at full size; the far lane is
    // smaller, higher, fainter, and tinted back — per instance, from
    // its own muted palette, like the near lane's brighter one
    expect(near.groundOffset).toBe(2);
    expect(far.groundOffset).toBeGreaterThan(near.groundOffset ?? 0);
    expect(far.width).toBeLessThan(near.width);
    expect(far.tints?.length).toBeGreaterThanOrEqual(3);
    expect(near.tints?.length).toBeGreaterThanOrEqual(3);
    for (const lane of cars) expect(lane.minGap).toBeGreaterThan(0);
  });

  it('landmarks are rare visitors at layer depth, not tiling', () => {
    const city = BUILTIN_SCENES[0];
    const bridge = city.sprites.find((sp) => sp.image === 'city-bridge.png');
    const tower = city.sprites.find((sp) => sp.image === 'city-tower.png');
    expect(bridge?.layer).toBe(2);
    expect(tower?.layer).toBe(4);
    for (const hero of [bridge, tower]) {
      expect(hero?.spawnEveryMin).toBeGreaterThanOrEqual(120);
      expect(hero?.spawnEveryMax).toBeGreaterThan(hero?.spawnEveryMin ?? 0);
      expect(hero?.speed).toBeLessThanOrEqual(8);
    }
    // the near strip carries the lamp glow points measured off its art
    expect(city.layers[5].glow?.points).toHaveLength(12);
    // and the city has its haze band and its day-edge skies
    expect(city.fog?.[0].after).toBe(2);
    expect(city.skyDawn).toBeDefined();
    expect(city.skyDusk).toBeDefined();
  });

  it('the sea alternates its near reef and tints for depth', () => {
    const sea = BUILTIN_SCENES[1];
    expect(sea.layers[3].variants).toEqual(['sea-near-b.png']);
    expect(sea.layers[3].tint).toBeDefined();
    expect(sceneImages(sea)).toContain('sea-near-b.png');
    // the background school is depth-tinted; the near fish are not
    const school = sea.sprites.find((sp) => sp.image === 'fish-school.png');
    expect(school?.tint).toBeDefined();
    const nearFish = sea.sprites.find((sp) => sp.image === 'fish-1.png');
    expect(nearFish?.tint).toBeUndefined();
    // micro-life: bubbles on, and the turtle is a rare mid-depth visit
    expect(sea.bubbles).toBe(true);
    const turtle = sea.sprites.find((sp) => sp.image === 'sea-turtle.png');
    expect(turtle?.layer).toBe(2);
    expect(turtle?.spawnEveryMin).toBeGreaterThanOrEqual(150);
  });

  it('the voyage gets shooting stars', () => {
    expect(BUILTIN_SCENES[2].shootingStars).toBe(true);
  });

  it('the blimp stays small', () => {
    const blimp = BUILTIN_SCENES[0].sprites.find((sp) => sp.image === 'blimp.png');
    expect(blimp?.width).toBeLessThanOrEqual(220);
  });

  it('traffic is a mix of silhouettes and colors, not one repeated car', () => {
    const city = BUILTIN_SCENES[0];
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    for (const lane of cars) {
      // sedan plus the wagon and the pickup, in both lanes
      expect(lane.images).toEqual(['car-wagon.png', 'car-pickup.png']);
      expect(sceneImages(city)).toContain('car-wagon.png');
      expect(sceneImages(city)).toContain('car-pickup.png');
    }
    const near = cars.find((sp) => sp.speed > 0)!;
    // the near lane wears a per-instance palette
    expect(near.tints?.length).toBeGreaterThanOrEqual(4);
  });

  it('the city gets its cameos: a hovering ufo, a hero, a balloon', () => {
    const city = BUILTIN_SCENES[0];
    const ufo = city.sprites.find((sp) => sp.image === 'ufo.png');
    expect(ufo?.hover).toBeGreaterThan(0);
    expect(ufo?.spawnEveryMin).toBeGreaterThanOrEqual(240);
    const hero = city.sprites.find((sp) => sp.image === 'superhero.png');
    expect(hero?.speed).toBeGreaterThanOrEqual(300);
    expect(hero?.spawnEveryMin).toBeGreaterThanOrEqual(420);
    const balloon = city.sprites.find((sp) => sp.image === 'balloon.png');
    expect(balloon?.spawnEveryMin).toBeGreaterThanOrEqual(360);
    expect(balloon?.spawnEveryMax).toBeLessThanOrEqual(600);
    // and the holiday visitors only fly in their season
    const sleigh = city.sprites.find((sp) => sp.image === 'sleigh.png');
    expect(sleigh?.holiday).toBe('christmas');
    expect(sleigh?.spawnEveryMin).toBeGreaterThanOrEqual(120);
    const bats = city.sprites.filter((sp) => sp.image === 'bat.png');
    expect(bats).toHaveLength(2);
    for (const bat of bats) {
      expect(bat.holiday).toBe('halloween');
      expect(bat.flutter).toBeGreaterThan(0);
    }
  });

  it('the sea animates: bending fish, pulsing jellies, new species', () => {
    const sea = BUILTIN_SCENES[1];
    const long = sea.sprites.find((sp) => sp.image === 'fish-long.png');
    const disc = sea.sprites.find((sp) => sp.image === 'fish-disc.png');
    expect(long?.swim).toBeGreaterThan(0);
    expect(disc?.swim).toBeGreaterThan(0);
    // the old fish bend now too; the school image stays whole
    expect(sea.sprites.find((sp) => sp.image === 'fish-1.png')?.swim).toBeGreaterThan(0);
    expect(sea.sprites.find((sp) => sp.image === 'fish-school.png')?.swim).toBeUndefined();
    // jellies are two pieces now: a pulsing bell over live tentacles
    const jellies = sea.sprites.filter((sp) => sp.pulse);
    expect(jellies.map((sp) => sp.image)).toEqual([
      'jellyfish-bell.png',
      'jellyfish-2-bell.png',
      'jellyfish-hat-bell.png',
    ]);
    for (const jelly of jellies) {
      expect(jelly.underside).toBeDefined();
      expect(jelly.undersideOverlap).toBeGreaterThan(0);
      expect(jelly.undersideOverlap).toBeLessThan(0.5);
    }
    // and one of them wears the hat, in season only
    const hat = jellies.find((sp) => sp.image === 'jellyfish-hat-bell.png');
    expect(hat?.holiday).toBe('christmas');
    // the turtle paddles now
    const turtle = sea.sprites.find((sp) => sp.image === 'sea-turtle.png');
    expect(turtle?.wobble).toBeGreaterThan(0);
  });

  it('the sea has residents: clownfish at their anemone, a tang, seahorses', () => {
    const sea = BUILTIN_SCENES[1];
    expect(sea.sprites.some((sp) => sp.image === 'anemone.png')).toBe(true);
    const clowns = sea.sprites.filter((sp) => sp.image === 'clownfish.png');
    expect(clowns).toHaveLength(2);
    for (const clown of clowns) {
      expect(clown.behavior).toBe('dart');
      expect(clown.dartRange).toBeGreaterThan(0);
    }
    const tang = sea.sprites.find((sp) => sp.image === 'bluetang.png');
    expect(tang?.behavior).toBe('school');
    const horses = sea.sprites.find((sp) => sp.image === 'seahorse.png');
    expect(horses?.count).toBe(3);
    expect(horses?.wobble).toBeGreaterThan(0);
  });

  it('the deep gets its giants: a whale and a shark looming out of the murk', () => {
    const sea = BUILTIN_SCENES[1];
    const whale = sea.sprites.find((sp) => sp.image === 'whale.png');
    const shark = sea.sprites.find((sp) => sp.image === 'shark.png');
    for (const giant of [whale, shark]) {
      expect(giant?.layer).toBe(0);
      expect(giant?.fade).toBe(true);
      expect(giant?.spawnEveryMin).toBeGreaterThanOrEqual(480);
      expect(giant?.opacity).toBeLessThanOrEqual(0.5);
    }
    // the whale is a third of the screen wide and barely there
    expect(whale?.width).toBeGreaterThanOrEqual(600);
    expect(whale?.opacity).toBeLessThanOrEqual(0.35);
    expect(shark?.swim).toBeGreaterThan(0);
    // the mid-depth visitors: a flapping manta and the yellow submarine
    const manta = sea.sprites.find((sp) => sp.image === 'manta.png');
    expect(manta?.flap).toBeGreaterThan(0);
    expect(manta?.layer).toBe(2);
    const sub = sea.sprites.find((sp) => sp.image === 'submarine.png');
    expect(sub?.layer).toBe(2);
    expect(sub?.spawnEveryMin).toBeGreaterThanOrEqual(300);
  });

  it('the voyage gets company: a moonlet, a saucer, an astronaut, a satellite', () => {
    const voyage = BUILTIN_SCENES[2];
    const moonlet = voyage.sprites.find((sp) => sp.image === 'moonlet.png');
    expect(moonlet).toBeDefined();
    expect(moonlet?.speed).toBeLessThanOrEqual(3);
    const saucer = voyage.sprites.find((sp) => sp.image === 'ufo.png');
    expect(saucer?.hover).toBeGreaterThan(0);
    const astronaut = voyage.sprites.find((sp) => sp.image === 'astronaut.png');
    expect(astronaut?.spin).toBeGreaterThan(0);
    const satellite = voyage.sprites.find((sp) => sp.image === 'satellite.png');
    expect(satellite?.blink).toBe(true);
  });

  it('every scene stacks deep: many planes, far slower than near', () => {
    const city = BUILTIN_SCENES[0];
    expect(city.layers.map((l) => l.image)).toEqual([
      'mountains.png',
      'city-horizon.png',
      'city-far.png',
      'city-mid2.png',
      'city-mid.png',
      'city-near.png',
      'city-front.png',
    ]);
    // parallax stays believable: speeds strictly rise toward the viewer
    const speeds = city.layers.map((l) => l.speed);
    expect(speeds).toEqual([...speeds].sort((a, b) => a - b));
    expect(new Set(speeds).size).toBe(speeds.length);
    // the horizon band is the twinkling one; traffic rides the street
    // layer, in front of it but behind the foreground rooftops
    expect(city.layers[1].twinkle).toBe(true);
    const cars = city.sprites.filter((sp) => sp.image === 'car.png');
    for (const lane of cars) expect(lane.layer).toBe(5);

    const sea = BUILTIN_SCENES[1];
    expect(sea.layers.map((l) => l.image)).toEqual([
      'sea-murk.png',
      'sea-far.png',
      'sea-mid.png',
      'sea-near.png',
      'sea-front.png',
    ]);
    expect(sea.shimmer).toBe(true);
    expect(sea.motes).toBe(true);
    // the framing silhouettes are the darkest, slowest plane of all
    const front = sea.layers[sea.layers.length - 1];
    expect(front.speed).toBeLessThanOrEqual(0.5);

    const voyage = BUILTIN_SCENES[2];
    expect(voyage.starBand).toBe(true);
    expect(voyage.motes).toBe(true);
    // foreground asteroids drift the front, rarely, fading at the edges:
    // no layer pin, so they ride the front pass, and listed last so
    // they cross in front of the planet
    const rock = voyage.sprites.find((sp) => sp.image === 'asteroid.png');
    expect(rock?.fade).toBe(true);
    expect(rock?.layer).toBeUndefined();
    expect(voyage.sprites[voyage.sprites.length - 1]).toBe(rock);
    expect(rock?.spawnEveryMin).toBeGreaterThanOrEqual(240);
    expect(rock?.images).toEqual(['asteroid-2.png']);
  });
});

describe('the cleaning layer guards', () => {
  const base = {
    id: 'guarded',
    name: 'Guarded',
    background: '#101010',
    layers: [{ image: 'a.png', speed: 1, height: 10 }],
    sprites: [] as unknown[],
  };
  const glow = { points: [0.5], y: 0.9, radius: 40, color: '#ffdf9e', alpha: 0.2 };
  const parse = (scene: Record<string, unknown>) =>
    parseManifest({ version: 1, scenes: [{ ...base, ...scene }] })[0];

  it('drops junk colors everywhere the engine does math on them', () => {
    // a non-hex color reaches the hex helpers as NaN, and a NaN
    // gradient stop throws inside the frame loop — so no cleaned
    // scene may carry one, in any color field
    const scene = parse({
      sky: { from: 'sunset', to: '#123456' },
      skyDawn: { from: '#123456', to: 'purple' },
      skyDusk: { from: '#fff', to: '#654321' },
      fog: [{ after: 0, color: 'haze', alpha: 0.2, from: 0.5, to: 1 }],
      layers: [
        {
          image: 'a.png',
          speed: 1,
          height: 10,
          tint: 'sunset',
          tintAmount: 0.5,
          glow: { ...glow, color: '#fff' },
        },
      ],
      sprites: [
        { image: 's.png', width: 10, y: 0.5, speed: 5, count: 1, tint: 'red', tintAmount: 0.3 },
      ],
    });
    expect(scene.sky).toBeUndefined();
    expect(scene.skyDawn).toBeUndefined();
    expect(scene.skyDusk).toBeUndefined();
    expect(scene.fog).toBeUndefined();
    expect(scene.layers[0].tint).toBeUndefined();
    expect(scene.layers[0].glow).toBeUndefined();
    expect(scene.sprites[0].tint).toBeUndefined();
  });

  it('keeps valid hex colors untouched', () => {
    const scene = parse({
      sky: { from: '#0d0621', to: '#43257e' },
      skyDawn: { from: '#120b31', to: '#6d5ba6' },
      skyDusk: { from: '#170a38', to: '#8a4470' },
      fog: [{ after: 0, color: '#8a6fe0', alpha: 0.16, from: 0.58, to: 1 }],
      layers: [{ image: 'a.png', speed: 1, height: 10, tint: '#3a2470', tintAmount: 0.25, glow }],
      sprites: [
        { image: 's.png', width: 10, y: 0.5, speed: 5, count: 1, tint: '#43257e', tintAmount: 0.3 },
      ],
    });
    expect(scene.sky).toEqual({ from: '#0d0621', to: '#43257e' });
    expect(scene.skyDawn).toEqual({ from: '#120b31', to: '#6d5ba6' });
    expect(scene.skyDusk).toEqual({ from: '#170a38', to: '#8a4470' });
    expect(scene.fog?.[0].color).toBe('#8a6fe0');
    expect(scene.layers[0].tint).toBe('#3a2470');
    expect(scene.layers[0].glow?.color).toBe('#ffdf9e');
    expect(scene.sprites[0].tint).toBe('#43257e');
  });

  it('a junk backdrop falls back to black instead of dropping the scene', () => {
    expect(parse({ background: 'sunset' }).background).toBe('#000000');
    expect(parse({ background: '#abc' }).background).toBe('#abc');
    expect(parse({ background: '#150a33' }).background).toBe('#150a33');
  });

  it('caps absurd counts instead of allocating for them', () => {
    const scene = parse({
      stars: [{ count: 100000000, speed: 1, size: 2 }],
      layers: [
        {
          image: 'a.png',
          speed: 1,
          height: 10,
          glow: {
            ...glow,
            points: Array.from({ length: 1000 }, (_, i) => i / 1000),
          },
        },
      ],
      sprites: [{ image: 's.png', width: 10, y: 0.5, speed: 5, count: 100000000 }],
    });
    expect(scene.sprites[0].count).toBe(MAX_SPRITE_COUNT);
    expect(scene.stars?.[0].count).toBe(MAX_STAR_COUNT);
    expect(scene.layers[0].glow?.points).toHaveLength(MAX_GLOW_POINTS);
  });

  it('clamps a sprite layer into the scene layer range', () => {
    const sprite = { width: 10, y: 0.5, speed: 5, count: 1 };
    const scene = parse({
      layers: [
        { image: 'a.png', speed: 1, height: 10 },
        { image: 'b.png', speed: 1, height: 10 },
      ],
      sprites: [
        { ...sprite, image: 'lo.png', layer: -1 },
        { ...sprite, image: 'hi.png', layer: 99 },
        { ...sprite, image: 'ok.png', layer: 1 },
        { ...sprite, image: 'free.png' },
      ],
    });
    expect(scene.sprites.map((sp) => sp.layer)).toEqual([0, 1, 1, undefined]);
  });

  it('a visitor that cannot move is dropped, and a visitor is one of a kind', () => {
    const scene = parse({
      sprites: [
        // speed 0: it would spawn once and sit on stage forever
        {
          image: 'stuck.png',
          width: 10,
          y: 0.5,
          speed: 0,
          count: 1,
          spawnEveryMin: 10,
          spawnEveryMax: 20,
        },
        // hero-ness is per-instance: a pack would double-spawn the tower
        {
          image: 'trio.png',
          width: 10,
          y: 0.5,
          speed: 5,
          count: 3,
          spawnEveryMin: 10,
          spawnEveryMax: 20,
        },
        // a plain sprite may stand still; that is not a visitor's problem
        { image: 'still.png', width: 10, y: 0.5, speed: 0, count: 1 },
      ],
    });
    expect(scene.sprites.map((sp) => sp.image)).toEqual(['trio.png', 'still.png']);
    expect(scene.sprites[0].count).toBe(1);
  });

  it('glow never rides a variant-cycled layer', () => {
    // glow points are fractions of the base tile; the variant art
    // would put every pool of light in the wrong place
    const scene = parse({
      layers: [{ image: 'a.png', speed: 1, height: 10, variants: ['b.png'], glow }],
    });
    expect(scene.layers[0].variants).toEqual(['b.png']);
    expect(scene.layers[0].glow).toBeUndefined();
  });

  it('the v3 sprite fields round-trip, and their junk drops off', () => {
    const full = {
      image: 'jelly.png',
      width: 100,
      y: 0.4,
      speed: 5,
      count: 2,
      images: ['jelly-b.png'],
      underside: 'tent.png',
      undersides: ['tent-b.png'],
      undersideOverlap: 0.15,
      tints: ['#b84a6e', '#3f7fbf'],
      yJitter: 0.03,
      swim: 6,
      pulse: true,
      wobble: 0.07,
      flap: 1,
      spin: 0.2,
      fade: true,
      blink: true,
      hover: 4,
      flutter: 26,
      behavior: 'dart',
      dartRange: 90,
      holiday: 'christmas',
    };
    const scene = parse({ sprites: [full] });
    expect(scene.sprites[0]).toEqual(full);
    // and the scene can enumerate every piece of art the sprite needs
    expect(sceneImages(scene)).toEqual([
      'a.png',
      'jelly.png',
      'jelly-b.png',
      'tent.png',
      'tent-b.png',
    ]);

    const junk = parse({
      sprites: [
        {
          image: 's.png',
          width: 10,
          y: 0.5,
          speed: 5,
          count: 1,
          images: ['ok.png', 7, ''],
          tints: ['#b84a6e', 'rose', '#fff'],
          undersideOverlap: 7,
          hover: -3,
          behavior: 'teleport',
          pulse: 'yes',
        },
      ],
    });
    const sp = junk.sprites[0];
    expect(sp.images).toEqual(['ok.png']);
    expect(sp.tints).toEqual(['#b84a6e']);
    // an out-of-range overlap clamps into the sane band
    expect(sp.undersideOverlap).toBe(0.9);
    expect(sp.hover).toBeUndefined();
    expect(sp.behavior).toBeUndefined();
    expect(sp.pulse).toBeUndefined();
  });

  it('the depth fields round-trip: layer twinkle, scene shimmer/motes/starBand', () => {
    const scene = parseManifest({
      scenes: [
        {
          id: 'deep',
          name: 'Deep',
          background: '#000',
          shimmer: true,
          motes: true,
          starBand: true,
          layers: [{ image: 'a.png', speed: 1, height: 10, twinkle: true }],
          sprites: [],
        },
        {
          id: 'junk',
          name: 'Junk',
          background: '#000',
          shimmer: 'yes',
          motes: 1,
          layers: [{ image: 'a.png', speed: 1, height: 10, twinkle: 'yes' }],
          sprites: [],
        },
      ],
    });
    expect(scene).toHaveLength(2);
    expect(scene[0].shimmer).toBe(true);
    expect(scene[0].motes).toBe(true);
    expect(scene[0].starBand).toBe(true);
    expect(scene[0].layers[0].twinkle).toBe(true);
    expect(scene[1].shimmer).toBeUndefined();
    expect(scene[1].motes).toBeUndefined();
    expect(scene[1].layers[0].twinkle).toBeUndefined();
  });
});
