import { describe, expect, it, vi } from 'vitest';

import {
  blinkAlpha,
  clockDrift,
  dartOffset,
  enforceGap,
  fadeAlpha,
  flapScale,
  heroExited,
  jellyPulse,
  layerSize,
  makeDimples,
  makeMist,
  makeMotes,
  makeRain,
  makeSnow,
  meteorAlpha,
  mirrorTiles,
  mixHex,
  nextSpawnWait,
  SceneRenderer,
  seededRandom,
  skyAt,
  spawnFirework,
  spawnMeteor,
  splitRingedPlanet,
  spriteSize,
  spriteStep,
  starDim,
  stepDimples,
  stepFirework,
  stepMeteor,
  stepMist,
  stepMotes,
  stepRain,
  stepSnow,
  swimOffset,
  tentacleShape,
  tentacleSway,
  tileStarts,
  variantTiles,
  wobbleAngle,
  wrapOffset,
} from './engine';
import { SCENE_HEIGHT, type SceneDef } from './scenes';

describe('tiling', () => {
  it('keeps an offset inside one tile', () => {
    expect(wrapOffset(0, 100)).toBe(0);
    expect(wrapOffset(-30, 100)).toBe(-30);
    expect(wrapOffset(-130, 100)).toBe(-30);
    expect(wrapOffset(30, 100)).toBe(-70);
    expect(wrapOffset(-100, 100)).toBe(0);
    expect(wrapOffset(5, 0)).toBe(0);
  });

  it('covers the width with no gap and no extra tile', () => {
    const starts = tileStarts(-30, 100, 250);
    expect(starts).toEqual([-30, 70, 170]);
    // the last tile reaches past the right edge
    expect(starts[starts.length - 1] + 100).toBeGreaterThanOrEqual(250);
    expect(tileStarts(0, 300, 250)).toEqual([0]);
    expect(tileStarts(-10, 0, 250)).toEqual([0]);
  });

  it('mirror tiles alternate, anchored to the strip, not the screen', () => {
    expect(mirrorTiles(0, 100, 250)).toEqual([
      { x: 0, flip: false },
      { x: 100, flip: true },
      { x: 200, flip: false },
    ]);
    expect(mirrorTiles(-30, 100, 250)).toEqual([
      { x: -30, flip: false },
      { x: 70, flip: true },
      { x: 170, flip: false },
    ]);
    // scrolled one whole tile: the same screen slots now hold the
    // neighbouring strip tiles, so every flip inverts
    expect(mirrorTiles(-130, 100, 250)).toEqual([
      { x: -30, flip: true },
      { x: 70, flip: false },
      { x: 170, flip: true },
    ]);
    // and two tiles on, the pattern is exactly where it started
    expect(mirrorTiles(-230, 100, 250)).toEqual(mirrorTiles(-30, 100, 250));
    expect(mirrorTiles(-10, 0, 250)).toEqual([{ x: 0, flip: false }]);
  });
});

describe('sprites', () => {
  it('moves by speed over time', () => {
    expect(spriteStep(100, 50, 0.5, 40, 1000)).toBe(125);
    expect(spriteStep(100, -50, 0.5, 40, 1000)).toBe(75);
  });

  it('re-enters from the other side once fully out', () => {
    // center 1021 with width 40: its left edge is past 1000
    expect(spriteStep(990, 100, 0.5, 40, 1000)).toBe(-20);
    expect(spriteStep(10, -100, 0.5, 40, 1000)).toBe(1020);
  });

  it('does not wrap while any of it is still on screen', () => {
    expect(spriteStep(985, 10, 0.5, 40, 1000)).toBe(990);
    expect(spriteStep(15, -10, 0.5, 40, 1000)).toBe(10);
  });

  it('sizes follow the art aspect', () => {
    expect(spriteSize({ width: 200, height: 100 }, 50)).toEqual({ w: 50, h: 25 });
    expect(layerSize({ width: 200, height: 100 }, 50)).toEqual({ w: 100, h: 50 });
    expect(spriteSize({ width: 0, height: 0 }, 50)).toEqual({ w: 50, h: 50 });
  });
});

describe('the renderer', () => {
  interface Op {
    op: string;
    img?: unknown;
    x?: number;
    y?: number;
    w?: number;
    h?: number;
  }

  /** a 2d context that only remembers what it was asked to draw */
  function recordingCtx(ops: Op[]) {
    return {
      globalAlpha: 1,
      fillStyle: '',
      setTransform: () => {},
      fillRect: () => {},
      save: () => ops.push({ op: 'save' }),
      restore: () => ops.push({ op: 'restore' }),
      translate: (x: number, y: number) => ops.push({ op: 'translate', x, y }),
      scale: (x: number, y: number) => ops.push({ op: 'scale', x, y }),
      drawImage: (img: unknown, x: number, y: number, w: number, h: number) =>
        ops.push({ op: 'drawImage', img, x, y, w, h }),
    };
  }

  it('ground layers draw on the one bottom baseline, top layers at 0, tiles mirrored', () => {
    const ops: Op[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      recordingCtx(ops) as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const ground = { width: 200, height: 100 } as HTMLImageElement;
    const top = { width: 200, height: 100 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'test',
      name: 'Test',
      background: '#000',
      layers: [
        { image: 'ground.png', speed: 0, height: 300 },
        { image: 'top.png', speed: 0, height: 500, anchor: 'top' },
      ],
      sprites: [],
    };
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['ground.png', ground],
        ['top.png', top],
      ]),
    );
    renderer.renderStill();

    // the effective y of every tile of an image: a plain draw carries it,
    // a mirrored draw rides on its translate
    const drawnY = (img: unknown): number[] => {
      const ys: number[] = [];
      let translateY: number | null = null;
      let mirrored = false;
      for (const o of ops) {
        if (o.op === 'translate') translateY = o.y ?? 0;
        if (o.op === 'scale' && o.x === -1) mirrored = true;
        if (o.op === 'drawImage') {
          if (o.img === img) ys.push(mirrored ? (translateY ?? 0) + (o.y ?? 0) : (o.y ?? 0));
          // a tile's transform belongs to that tile alone
          translateY = null;
          mirrored = false;
        }
      }
      return ys;
    };
    const groundYs = drawnY(ground);
    expect(groundYs.length).toBeGreaterThan(1);
    for (const y of groundYs) expect(y).toBe(SCENE_HEIGHT - 300);
    for (const y of drawnY(top)) expect(y).toBe(0);
    // the ground strip is wide enough to need several tiles, and some of
    // them draw mirrored — that is what closes the seams
    expect(ops.some((o) => o.op === 'scale' && o.x === -1)).toBe(true);
  });

  it('cycles variant art tile by tile, and a waiting visitor stays off-stage', () => {
    const ops: Op[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      recordingCtx(ops) as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const a = { width: 200, height: 100 } as HTMLImageElement;
    const b = { width: 100, height: 100 } as HTMLImageElement;
    const turtle = { width: 100, height: 60 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'vartest',
      name: 'Var',
      background: '#000',
      layers: [{ image: 'a.png', speed: 0, height: 100, variants: ['b.png'] }],
      sprites: [
        {
          image: 'turtle.png',
          width: 100,
          y: 0.4,
          speed: 10,
          count: 1,
          layer: 0,
          spawnEveryMin: 100,
          spawnEveryMax: 200,
        },
      ],
    };
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', a],
        ['b.png', b],
        ['turtle.png', turtle],
      ]),
    );
    renderer.renderStill();
    const tiles = ops.filter((o) => o.op === 'drawImage' && (o.img === a || o.img === b));
    expect(tiles.length).toBeGreaterThanOrEqual(5);
    // the art alternates A, B, A, B... and marches right
    for (let i = 0; i < tiles.length; i++) {
      expect(tiles[i].img).toBe(i % 2 === 0 ? a : b);
      if (i > 0) expect(tiles[i].x!).toBeGreaterThan(tiles[i - 1].x!);
    }
    // the rare visitor has not spawned yet, so it draws nothing
    expect(ops.some((o) => o.op === 'drawImage' && o.img === turtle)).toBe(false);
  });

  interface Stepper {
    step: (dt: number) => void;
    sprites: { x: number; active: boolean; wait: number }[];
  }

  it('convoy cars circulate on the track for minutes, alone or over capacity', () => {
    const ops: Op[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      recordingCtx(ops) as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const img = { width: 100, height: 40 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'convoytest',
      name: 'Convoy',
      background: '#000',
      layers: [{ image: 'a.png', speed: 0, height: 100 }],
      sprites: [
        // a lane of one: no gap to enforce, so nothing used to wrap it
        { image: 'car.png', width: 100, y: 'ground', speed: 170, count: 1, minGap: 60 },
        // an over-capacity convoy: minDist 500 x 6 cars > the 2020 track
        { image: 'car.png', width: 100, y: 'ground', speed: 150, count: 6, minGap: 400 },
      ],
    };
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', img],
        ['car.png', img],
      ]),
    );
    const inner = renderer as unknown as Stepper;
    expect(inner.sprites).toHaveLength(7);
    let inBounds = true;
    let loneMin = Infinity;
    let loneMax = -Infinity;
    // six simulated minutes at twenty steps a second
    for (let i = 0; i < 7200; i++) {
      inner.step(0.05);
      for (const r of inner.sprites) {
        if (r.x < -50 || r.x >= 1970) inBounds = false;
      }
      loneMin = Math.min(loneMin, inner.sprites[0].x);
      loneMax = Math.max(loneMax, inner.sprites[0].x);
    }
    expect(inBounds).toBe(true);
    // and the lone car really circulated: it visited both ends
    expect(loneMin).toBeLessThan(60);
    expect(loneMax).toBeGreaterThan(1860);
  });

  it('a rare visitor returns on its wait, not its wait plus its crossing', () => {
    const ops: Op[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      recordingCtx(ops) as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const img = { width: 100, height: 60 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'herotest',
      name: 'Hero',
      background: '#000',
      layers: [{ image: 'a.png', speed: 0, height: 100 }],
      sprites: [
        {
          image: 'turtle.png',
          width: 100,
          y: 0.4,
          speed: 100,
          count: 1,
          spawnEveryMin: 10,
          spawnEveryMax: 10,
        },
      ],
    };
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', img],
        ['turtle.png', img],
      ]),
    );
    const inner = renderer as unknown as Stepper;
    const run = inner.sprites[0];
    const dt = 0.5;
    let t = 0;
    let spawnAt = -1;
    let exitAt = -1;
    let respawnAt = -1;
    let waitMidCrossing: number | null = null;
    let wasActive = false;
    for (let i = 0; i < 240 && respawnAt < 0; i++) {
      inner.step(dt);
      t += dt;
      if (run.active && !wasActive) {
        if (spawnAt < 0) spawnAt = t;
        else respawnAt = t;
      }
      if (!run.active && wasActive && spawnAt >= 0 && exitAt < 0) exitAt = t;
      // eleven seconds into the crossing the 10s wait has already
      // elapsed — it counts down alongside the crossing — while the
      // turtle (16s+ to cross at any rolled speed) is still on stage
      if (spawnAt >= 0 && exitAt < 0 && waitMidCrossing === null && t >= spawnAt + 11) {
        expect(run.active).toBe(true);
        waitMidCrossing = run.wait;
      }
      wasActive = run.active;
    }
    expect(spawnAt).toBeGreaterThan(0);
    expect(exitAt).toBeGreaterThan(spawnAt);
    expect(waitMidCrossing).not.toBeNull();
    expect(waitMidCrossing!).toBeLessThanOrEqual(0);
    // so the next visit follows the exit at once, not a wait later
    expect(respawnAt).toBeGreaterThan(0);
    expect(respawnAt - exitAt).toBeLessThanOrEqual(dt);
  });

  it('a visitor with two looks wears both across its visits', () => {
    const ops: Op[] = [];
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      recordingCtx(ops) as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const layer = { width: 200, height: 100 } as HTMLImageElement;
    const rockA = { width: 100, height: 80 } as HTMLImageElement;
    const rockB = { width: 120, height: 90 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'rocktest',
      name: 'Rocks',
      background: '#000',
      layers: [{ image: 'a.png', speed: 0, height: 100 }],
      sprites: [
        {
          image: 'rock.png',
          images: ['rock-2.png'],
          width: 100,
          y: 0.4,
          speed: 300,
          count: 1,
          spawnEveryMin: 1,
          spawnEveryMax: 1,
        },
      ],
    };
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', layer],
        ['rock.png', rockA],
        ['rock-2.png', rockB],
      ]),
    );
    const inner = renderer as unknown as Stepper;
    const run = inner.sprites[0];
    // walk the visitor through a dozen visits, noting the look each
    // visit wears once it is on stage
    const worn = new Set<unknown>();
    let visits = 0;
    let wasActive = false;
    for (let i = 0; i < 4000 && visits < 12; i++) {
      inner.step(0.25);
      if (run.active && !wasActive) {
        visits++;
        ops.length = 0;
        renderer.renderStill();
        const drawn = ops.find((o) => o.op === 'drawImage' && (o.img === rockA || o.img === rockB));
        if (drawn) worn.add(drawn.img);
      }
      wasActive = run.active;
    }
    expect(visits).toBe(12);
    // the second file used to be loaded but never drawn: the visitor
    // wore its first look on every single visit
    expect(worn).toEqual(new Set([rockA, rockB]));
  });
});

describe('the ringed planet split', () => {
  function stubCtx() {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      drawImage: () => {},
      beginPath: () => {},
      ellipse: () => {},
      clip: () => {},
      fill: () => {},
      fillRect: () => {},
      globalCompositeOperation: 'source-over',
      globalAlpha: 1,
      fillStyle: '',
      // the browser throws on a zero-size read; so does this
      getImageData: (_x: number, _y: number, w: number, h: number) => {
        if (!w || !h) throw new Error('IndexSizeError');
        return { data: new Uint8ClampedArray(w * h * 4) };
      },
    } as unknown as CanvasRenderingContext2D);
  }

  it('survives art that decoded to zero size', () => {
    stubCtx();
    const img = { naturalWidth: 0, width: 0, naturalHeight: 0, height: 0 } as HTMLImageElement;
    const parts = splitRingedPlanet(img);
    expect(parts.disc.width).toBe(1);
    expect(parts.ring.height).toBe(1);
    expect(parts.front.width).toBe(1);
  });

  it('splits art at its real size', () => {
    stubCtx();
    const img = {
      naturalWidth: 100,
      width: 100,
      naturalHeight: 80,
      height: 80,
    } as HTMLImageElement;
    const parts = splitRingedPlanet(img);
    expect(parts.disc.width).toBe(100);
    expect(parts.ring.height).toBe(80);
    // the ring's shadow twin ships at the same size
    expect(parts.shadow.width).toBe(100);
    expect(parts.shadow.height).toBe(80);
  });
});

describe('variant tiling', () => {
  it('cycles the art instead of mirroring it', () => {
    expect(variantTiles(0, [100, 60], 300)).toEqual([
      { x: 0, index: 0 },
      { x: 100, index: 1 },
      { x: 160, index: 0 },
      { x: 260, index: 1 },
    ]);
  });

  it('starts mid-tile when scrolled, keeping each tile its own art', () => {
    // phase 130 lands inside tile 1 (100..160), so tile 1 leads, cut off
    expect(variantTiles(130, [100, 60], 300)).toEqual([
      { x: -30, index: 1 },
      { x: 30, index: 0 },
      { x: 130, index: 1 },
      { x: 190, index: 0 },
      { x: 290, index: 1 },
    ]);
  });

  it('is periodic over the whole cycle and always covers the width', () => {
    const at = variantTiles(45, [100, 60], 300);
    expect(variantTiles(45 + 160, [100, 60], 300)).toEqual(at);
    expect(variantTiles(45 - 160, [100, 60], 300)).toEqual(at);
    const last = at[at.length - 1];
    expect(last.x + [100, 60][last.index]).toBeGreaterThanOrEqual(300);
    expect(variantTiles(10, [], 300)).toEqual([]);
  });
});

describe('convoys', () => {
  it('pushes an overlapping follower back to exactly the gap', () => {
    // track is 1000 + 100; the leader at 500, a follower 40 behind it
    const out = enforceGap([500, 460], 100, 1000, 50, 1);
    expect(out[0]).toBe(500);
    expect(out[1]).toBe(500 - 150);
  });

  it('leaves a spaced convoy where it was', () => {
    expect(enforceGap([200, 500, 800], 100, 1000, 50, 1)).toEqual([200, 500, 800]);
  });

  it('queues a whole chain in travel order', () => {
    const out = enforceGap([300, 310, 320], 100, 2000, 20, 1);
    expect(out).toEqual([80, 200, 320]);
  });

  it('works the other way for leftward traffic', () => {
    const out = enforceGap([500, 540], 100, 1000, 50, -1);
    expect(out[0]).toBe(500);
    expect(out[1]).toBe(500 + 150);
  });

  it('keeps the gap across the wrap seam', () => {
    // leader just entered at the left (-40), follower still leaving at
    // the right (1050): on the circular track they are 10 apart
    const out = enforceGap([-40, 1050], 100, 1000, 50, 1);
    const dist = (a: number, b: number) => (((a - b) % 1100) + 1100) % 1100;
    expect(dist(out[0], out[1])).toBeGreaterThanOrEqual(150);
  });

  it('does nothing for a lone sprite or no gap', () => {
    expect(enforceGap([300], 100, 1000, 50, 1)).toEqual([300]);
    expect(enforceGap([300, 310], 100, 1000, 0, 1)).toEqual([300, 310]);
  });

  it('normalizes onto the track on the paths where no gap is enforced', () => {
    // over capacity: minDist 2100 x 2 cars cannot fit a 1100 track, so
    // no spacing happens — but the cars still wrap instead of driving
    // off the edge of the world
    expect(enforceGap([5000, 5200], 100, 1000, 2000, 1)).toEqual([600, 800]);
    // a lone car, and a car that left by the left, land back on track
    expect(enforceGap([2500], 100, 1000, 50, 1)).toEqual([300]);
    expect(enforceGap([-1250], 100, 1000, 50, 1)).toEqual([950]);
  });
});

describe('rare visitors', () => {
  it('rolls the wait inside the manifest range', () => {
    expect(nextSpawnWait(() => 0, 100, 200)).toBe(100);
    expect(nextSpawnWait(() => 0.5, 100, 200)).toBe(150);
    expect(nextSpawnWait(() => 1, 100, 200)).toBe(200);
  });

  it('has left only once fully out', () => {
    expect(heroExited(1000, 100, 1000, 10)).toBe(false);
    expect(heroExited(1051, 100, 1000, 10)).toBe(true);
    expect(heroExited(0, 100, 1000, -10)).toBe(false);
    expect(heroExited(-51, 100, 1000, -10)).toBe(true);
    expect(heroExited(5000, 100, 1000, 0)).toBe(false);
  });
});

describe('shooting stars', () => {
  it('spawns in the upper sky, moving down and sideways', () => {
    const rand = seededRandom(9);
    for (let i = 0; i < 20; i++) {
      const m = spawnMeteor(rand, 1920);
      expect(m.x).toBeGreaterThanOrEqual(1920 * 0.15);
      expect(m.x).toBeLessThanOrEqual(1920 * 0.85);
      expect(m.y).toBeGreaterThanOrEqual(SCENE_HEIGHT * 0.05);
      expect(m.y).toBeLessThanOrEqual(SCENE_HEIGHT * 0.3);
      expect(m.vy).toBeGreaterThan(0);
      expect(Math.abs(m.vx)).toBeGreaterThan(0);
      expect(m.life).toBeGreaterThan(0);
    }
  });

  it('brightens then burns out over its life', () => {
    const m = spawnMeteor(() => 0.5, 1920);
    expect(meteorAlpha(m)).toBe(0);
    const mid = stepMeteor(m, m.life / 2);
    expect(mid).not.toBeNull();
    expect(meteorAlpha(mid!)).toBeCloseTo(1);
    expect(mid!.x).not.toBe(m.x);
    expect(stepMeteor(m, m.life)).toBeNull();
    expect(stepMeteor(m, m.life * 2)).toBeNull();
  });
});

describe('the sky by the hour', () => {
  const scene: SceneDef = {
    id: 'skytest',
    name: 'Sky',
    background: '#000',
    sky: { from: '#000000', to: '#101010' },
    skyDawn: { from: '#404040', to: '#505050' },
    skyDusk: { from: '#804020', to: '#906030' },
    layers: [{ image: 'a.png', speed: 0, height: 10 }],
    sprites: [],
  };

  it('holds the night palette deep in the night and at midday', () => {
    expect(skyAt(scene, 0)).toEqual(scene.sky);
    expect(skyAt(scene, 3)).toEqual(scene.sky);
    expect(skyAt(scene, 12)).toEqual(scene.sky);
    expect(skyAt(scene, 23)).toEqual(scene.sky);
  });

  it('peaks at dawn and dusk and blends between', () => {
    expect(skyAt(scene, 6.25)).toEqual(scene.skyDawn);
    expect(skyAt(scene, 18.25)).toEqual(scene.skyDusk);
    // halfway up the dawn ramp: halfway between the two palettes
    expect(skyAt(scene, 5.5)).toEqual({ from: '#202020', to: '#303030' });
  });

  it('a scene without edge palettes never changes', () => {
    const plain: SceneDef = { ...scene, skyDawn: undefined, skyDusk: undefined };
    expect(skyAt(plain, 6.25)).toEqual(plain.sky);
    expect(skyAt(plain, 18.25)).toEqual(plain.sky);
    expect(skyAt({ ...plain, sky: undefined }, 6.25)).toBeUndefined();
  });

  it('mixes hex colors at the ends and the middle', () => {
    expect(mixHex('#000000', '#ffffff', 0)).toBe('#000000');
    expect(mixHex('#000000', '#ffffff', 1)).toBe('#ffffff');
    expect(mixHex('#000000', '#ffffff', 0.5)).toBe('#808080');
  });
});

describe('the clock drift', () => {
  it('stays in a small radius and never sits still', () => {
    let moved = false;
    let prev = clockDrift(0);
    for (let t = 0; t < 3600; t += 7) {
      const d = clockDrift(t);
      expect(Math.abs(d.dx)).toBeLessThanOrEqual(11);
      expect(Math.abs(d.dy)).toBeLessThanOrEqual(6);
      expect(Math.hypot(d.dx, d.dy)).toBeLessThanOrEqual(13);
      if (d.dx !== prev.dx || d.dy !== prev.dy) moved = true;
      prev = d;
    }
    expect(moved).toBe(true);
  });
});

describe('weather particles', () => {
  it('rain falls fast, slants, and recycles at the floor', () => {
    const rand = seededRandom(3);
    const drops = makeRain(rand, 40, 1920);
    expect(drops).toHaveLength(40);
    for (const d of drops) {
      expect(d.speed).toBeGreaterThanOrEqual(1350);
      expect(d.len).toBeGreaterThanOrEqual(16);
    }
    // a falling drop moves by its speed and slants left as it falls
    const fall = [{ x: 500, y: 100, len: 20, speed: 1000 }];
    stepRain(fall, 0.1, 1920, rand);
    expect(fall[0].y).toBeCloseTo(200, 5);
    expect(fall[0].x).toBeCloseTo(500 - 1000 * 0.18 * 0.1, 5);
    // a drop pushed past the floor restarts at the top
    const drop = [{ x: 100, y: SCENE_HEIGHT + 50, len: 20, speed: 1000 }];
    stepRain(drop, 0.01, 1920, () => 0.5);
    expect(drop[0].y).toBe(-20);
    // the sea's rain recycles at its surface band, not the seabed
    const seaDrop = [{ x: 100, y: SCENE_HEIGHT * 0.5 + 30, len: 20, speed: 1000 }];
    stepRain(seaDrop, 0.01, 1920, () => 0.5, SCENE_HEIGHT * 0.5);
    expect(seaDrop[0].y).toBe(-20);
  });

  it('snow drifts down slowly and wraps to the top', () => {
    const flakes = makeSnow(seededRandom(5), 30, 1920);
    expect(flakes).toHaveLength(30);
    for (const f of flakes) {
      expect(f.speed).toBeLessThanOrEqual(120);
      expect(f.r).toBeLessThanOrEqual(3.5);
    }
    const flake = [{ x: 10, y: SCENE_HEIGHT + 2, r: 2, speed: 60, phase: 0 }];
    stepSnow(flake, 0.1, 1920, () => 0.25);
    expect(flake[0].y).toBe(-4);
    expect(flake[0].x).toBe(480);
  });

  it('dimples bloom and respawn somewhere new', () => {
    const dimples = makeDimples(() => 0.5, 4);
    expect(dimples).toHaveLength(4);
    const d = dimples[0];
    expect(d.age).toBeCloseTo(0.7);
    stepDimples(dimples, d.life, () => 0.1);
    expect(d.age).toBe(0);
    expect(d.fx).toBe(0.1);
  });

  it('precipitation all but hides the city stars; other skies keep them', () => {
    // rain and snow are cloud cover: the star field drops to a whisper
    expect(starDim('rain', 'city')).toBe(0.15);
    expect(starDim('snow', 'city')).toBe(0.15);
    // a clear or windy night, and no weather at all, leave them be
    expect(starDim('clear', 'city')).toBe(1);
    expect(starDim('wind', 'city')).toBe(1);
    expect(starDim(null, 'city')).toBe(1);
    // the voyage is above weather, and the sea has no stars to dim
    expect(starDim('rain', 'voyage')).toBe(1);
    expect(starDim('snow', 'voyage')).toBe(1);
    expect(starDim('rain', 'sea')).toBe(1);
    expect(starDim('rain', undefined)).toBe(1);
  });

  it('mist crosses and wraps around the back', () => {
    const bands = makeMist(seededRandom(7), 5, 1920);
    expect(bands).toHaveLength(5);
    const band = [{ x: 1900, y: 600, rx: 100, speed: 80 }];
    stepMist(band, 1, 1920);
    expect(band[0].x).toBe(1980); // still partly on screen, no wrap yet
    const gone = [{ x: 2100, y: 600, rx: 100, speed: 80 }];
    stepMist(gone, 1, 1920);
    expect(gone[0].x).toBe(-100); // fully out: back in from the left
  });
});

describe('the seeded layout', () => {
  it('lays out the same way every open', () => {
    const a = seededRandom(42);
    const b = seededRandom(42);
    expect([a(), a(), a()]).toEqual([b(), b(), b()]);
    const c = seededRandom(43);
    expect(c()).not.toBe(seededRandom(42)());
  });
});

describe('real animation', () => {
  it('the swim-bend is zero at the head, fullest at the tail, and bounded', () => {
    for (let p = 0; p < 20; p++) {
      const phase = p * 0.7;
      expect(swimOffset(0, phase, 6)).toBe(0);
      for (let f = 0; f <= 10; f++) {
        expect(Math.abs(swimOffset(f / 10, phase, 6))).toBeLessThanOrEqual(6);
      }
    }
    // over a phase sweep the tail reaches the full amplitude, and
    // sweeps wider than the middle of the body ever does
    let tailMax = 0;
    let midMax = 0;
    for (let q = 0; q < 40; q++) {
      tailMax = Math.max(tailMax, Math.abs(swimOffset(1, q * 0.4, 6)));
      midMax = Math.max(midMax, Math.abs(swimOffset(0.5, q * 0.4, 6)));
    }
    expect(tailMax).toBeGreaterThan(5.5);
    expect(midMax).toBeLessThanOrEqual(3);
    expect(tailMax).toBeGreaterThan(midMax);
    // and the wave travels: the same body point moves as phase advances
    expect(swimOffset(0.8, 0, 6)).not.toBeCloseTo(swimOffset(0.8, 1.3, 6), 1);
  });

  it('the jelly pulse contracts early in the cycle, then glides', () => {
    expect(jellyPulse(0).contract).toBe(0);
    expect(jellyPulse(0.275).contract).toBeCloseTo(1, 1);
    expect(jellyPulse(0.55).contract).toBe(0);
    expect(jellyPulse(0.9).contract).toBe(0);
    for (let c = 0; c < 40; c++) {
      const { contract } = jellyPulse(c / 40);
      expect(contract).toBeGreaterThanOrEqual(0);
      expect(contract).toBeLessThanOrEqual(1);
    }
    // the cycle wraps cleanly
    expect(jellyPulse(1.275).contract).toBeCloseTo(jellyPulse(0.275).contract);
  });

  it('tentacles lag the bell: shortest at the lagged contraction peak', () => {
    // the bell peaks at 0.275; with the default 0.12 lag the
    // tentacles reach their shortest at 0.275 + 0.12
    const atPeak = tentacleShape(0.275 + 0.12);
    const onGlide = tentacleShape(0.85);
    expect(atPeak.scaleY).toBeCloseTo(0.82, 2);
    expect(atPeak.scaleY).toBeLessThan(onGlide.scaleY);
    // and without the lag the same moment would read longer — the
    // lag is really in the math, not just in the comment
    expect(tentacleShape(0.275 + 0.12, 0).scaleY).toBeGreaterThan(atPeak.scaleY);
    for (let c = 0; c < 40; c++) {
      const s = tentacleShape(c / 40);
      expect(s.scaleY).toBeGreaterThanOrEqual(0.82 - 1e-9);
      expect(s.scaleY).toBeLessThanOrEqual(1.05 + 1e-9);
      expect(s.scaleX).toBeGreaterThanOrEqual(0.92 - 1e-9);
      expect(s.scaleX).toBeLessThanOrEqual(1.04 + 1e-9);
      // looser on the glide means more room to sway
      expect(s.swayAmp).toBeGreaterThanOrEqual(2.5);
      expect(s.swayAmp).toBeLessThanOrEqual(7);
    }
    expect(onGlide.swayAmp).toBeGreaterThan(atPeak.swayAmp);
  });

  it('tentacle sway anchors at the bell and frees at the tips', () => {
    expect(tentacleSway(0, 1.1, 5)).toBe(0);
    for (let f = 0; f <= 10; f++) {
      expect(Math.abs(tentacleSway(f / 10, f * 0.9, 5))).toBeLessThanOrEqual(5);
    }
  });

  it('the looming fade is gone at the edges and full mid-crossing', () => {
    expect(fadeAlpha(0)).toBe(0);
    expect(fadeAlpha(1)).toBe(0);
    expect(fadeAlpha(0.5)).toBeCloseTo(1);
    expect(fadeAlpha(-2)).toBe(0);
    expect(fadeAlpha(3)).toBe(0);
    expect(fadeAlpha(0.25)).toBeGreaterThan(fadeAlpha(0.05));
    expect(fadeAlpha(0.75)).toBeGreaterThan(fadeAlpha(0.95));
  });

  it('wobble, flap and blink stay in their bounds', () => {
    for (let i = 0; i < 30; i++) {
      expect(Math.abs(wobbleAngle(i * 37, 0.4, 0.07))).toBeLessThanOrEqual(0.07);
      const fs = flapScale(i * 0.3, 1.1, 1);
      expect(fs).toBeGreaterThanOrEqual(0.78);
      expect(fs).toBeLessThanOrEqual(1.22);
      expect([0.07, 1]).toContain(blinkAlpha(i * 0.31, 0.2));
    }
  });

  it('the dart goes out, hovers, and comes home within its range', () => {
    const period = 6.5;
    expect(dartOffset(0, period, 1)).toBeCloseTo(0);
    // mid-burst it is most of the way out
    expect(dartOffset(2.9, period, 1)).toBeGreaterThan(0.8);
    // hovering out at the range (plus its small hover wiggle)
    expect(Math.abs(dartOffset(3.6, period, 1))).toBeGreaterThan(0.9);
    expect(Math.abs(dartOffset(3.6, period, 1))).toBeLessThanOrEqual(1.05);
    // home again by the cycle's end, and the other direction mirrors
    expect(Math.abs(dartOffset(5.6, period, 1))).toBeLessThanOrEqual(0.07);
    expect(dartOffset(2.9, period, -1)).toBeLessThan(-0.8);
    for (let t = 0; t < 130; t++) {
      expect(Math.abs(dartOffset(t * 0.1, period, 1))).toBeLessThanOrEqual(1.05);
    }
  });

  it('motes drift and wrap; near motes are the big soft ones', () => {
    const rand = seededRandom(11);
    const far = makeMotes(rand, 40, 1920, SCENE_HEIGHT, false);
    const near = makeMotes(rand, 10, 1920, SCENE_HEIGHT, true);
    expect(far).toHaveLength(40);
    for (const m of far) expect(m.r).toBeLessThanOrEqual(1.9);
    for (const m of near) expect(m.r).toBeGreaterThanOrEqual(2.2);
    // a mote at the right edge wraps to the left, never leaves the field
    const edge = [{ x: 1925, y: 100, r: 1, speed: 30, phase: 0 }];
    stepMotes(edge, 0.5, 1920, SCENE_HEIGHT);
    expect(edge[0].x).toBe(-6);
    for (let i = 0; i < 200; i++) stepMotes(far, 0.25, 1920, SCENE_HEIGHT);
    for (const m of far) {
      expect(m.x).toBeGreaterThanOrEqual(-6);
      expect(m.x).toBeLessThanOrEqual(1926);
      expect(m.y).toBeGreaterThanOrEqual(-6);
      expect(m.y).toBeLessThanOrEqual(SCENE_HEIGHT + 6);
    }
  });

  it('a firework rises, bursts once, and burns out', () => {
    const rand = seededRandom(9);
    let fw = spawnFirework(rand, 1920);
    expect(fw.burst).toBe(false);
    expect(fw.y).toBe(SCENE_HEIGHT);
    let steps = 0;
    while (!fw.burst && steps < 200) {
      const next = stepFirework(fw, 0.05, rand);
      expect(next).not.toBeNull();
      fw = next!;
      steps++;
    }
    expect(fw.burst).toBe(true);
    expect(fw.sparks).toHaveLength(26);
    expect(fw.y).toBe(fw.apex);
    // sparks fall under gravity and the whole show ends
    const firstVy = fw.sparks[0].vy;
    let out = stepFirework(fw, 0.05, rand);
    expect(out!.sparks[0].vy).toBeGreaterThan(firstVy);
    steps = 0;
    while (out && steps < 200) {
      out = stepFirework(out, 0.1, rand);
      steps++;
    }
    expect(out).toBeNull();
  });
});

describe('visitors, holidays and the season', () => {
  interface Rig {
    step: (dt: number) => void;
    sprites: {
      x: number;
      active: boolean;
      wait: number;
      hoverLeft: number;
      def: { image: string };
    }[];
    snow: unknown[];
    fireworks: unknown[];
  }

  function rig(scene: SceneDef) {
    // these tests only step the renderer, never draw: the context
    // just has to exist for the constructor to hold onto
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as unknown as CanvasRenderingContext2D,
    );
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const img = { width: 100, height: 60 } as HTMLImageElement;
    const renderer = new SceneRenderer(canvas);
    return { renderer, img, inner: renderer as unknown as Rig };
  }

  const layer = { image: 'a.png', speed: 0, height: 100 };

  it('a hovering visitor pauses mid-crossing, then carries on', () => {
    const scene: SceneDef = {
      id: 'ufotest',
      name: 'Ufo',
      background: '#000',
      layers: [layer],
      sprites: [
        {
          image: 'ufo.png',
          width: 100,
          y: 0.15,
          speed: 200,
          count: 1,
          hover: 1,
          spawnEveryMin: 5,
          spawnEveryMax: 5,
        },
      ],
    };
    const { renderer, img, inner } = rig(scene);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', img],
        ['ufo.png', img],
      ]),
    );
    const run = inner.sprites[0];
    let sawHoverHold = false;
    let resumed = false;
    let lastX = run.x;
    let stillSteps = 0;
    for (let i = 0; i < 400 && !resumed; i++) {
      inner.step(0.1);
      if (!run.active) continue;
      if (run.hoverLeft > 0) {
        if (run.x === lastX) stillSteps++;
      } else if (stillSteps >= 3 && run.x !== lastX) {
        resumed = true;
      }
      if (stillSteps >= 3) sawHoverHold = true;
      lastX = run.x;
    }
    expect(sawHoverHold).toBe(true);
    expect(resumed).toBe(true);
  });

  it('the first visits stagger instead of arriving all at once', () => {
    const hero = (image: string) => ({
      image,
      width: 100,
      y: 0.4,
      speed: 40,
      count: 1,
      spawnEveryMin: 300,
      spawnEveryMax: 400,
    });
    const scene: SceneDef = {
      id: 'stagtest',
      name: 'Stagger',
      background: '#000',
      layers: [layer],
      sprites: [hero('a-hero.png'), hero('b-hero.png'), hero('c-hero.png')],
    };
    const { renderer, img, inner } = rig(scene);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', img],
        ['a-hero.png', img],
        ['b-hero.png', img],
        ['c-hero.png', img],
      ]),
    );
    const waits = inner.sprites.map((r) => r.wait);
    expect(waits[0]).toBeLessThan(29);
    expect(waits[1]).toBeGreaterThan(waits[0]);
    expect(waits[2]).toBeGreaterThan(waits[1]);
  });

  it('holiday sprites only join the cast in their season', () => {
    const scene: SceneDef = {
      id: 'seasontest',
      name: 'Season',
      background: '#000',
      layers: [layer],
      sprites: [
        { image: 'plain.png', width: 50, y: 0.5, speed: 10, count: 1 },
        {
          image: 'sleigh.png',
          width: 200,
          y: 0.2,
          speed: 90,
          count: 1,
          holiday: 'christmas',
          spawnEveryMin: 100,
          spawnEveryMax: 200,
        },
      ],
    };
    const { renderer, img, inner } = rig(scene);
    const images = new Map([
      ['a.png', img],
      ['plain.png', img],
      ['sleigh.png', img],
    ]);
    renderer.setScene(scene, images);
    expect(inner.sprites.map((r) => r.def.image)).toEqual(['plain.png']);
    renderer.setHoliday('christmas');
    renderer.setScene(scene, images);
    expect(inner.sprites.map((r) => r.def.image)).toEqual(['plain.png', 'sleigh.png']);
  });

  it('christmas snow and weather snow merge, never stack or cancel', () => {
    const scene: SceneDef = {
      id: 'city',
      name: 'City',
      background: '#000',
      layers: [layer],
      sprites: [],
    };
    const { renderer, img, inner } = rig(scene);
    renderer.setScene(scene, new Map([['a.png', img]]));
    expect(inner.snow).toHaveLength(0);
    renderer.setHoliday('christmas');
    expect(inner.snow).toHaveLength(55);
    // weather snow falls harder and takes over; rain grounds nothing
    renderer.setWeather('snow');
    expect(inner.snow).toHaveLength(90);
    renderer.setWeather('rain');
    expect(inner.snow).toHaveLength(55);
    renderer.setHoliday(null);
    expect(inner.snow).toHaveLength(0);
  });

  it('fireworks fly on their night, but rain grounds the show', () => {
    const scene: SceneDef = {
      id: 'city',
      name: 'City',
      background: '#000',
      layers: [layer],
      sprites: [],
    };
    const { renderer, img, inner } = rig(scene);
    renderer.setScene(scene, new Map([['a.png', img]]));
    renderer.setHoliday('fireworks');
    renderer.setWeather('rain');
    for (let i = 0; i < 60; i++) inner.step(0.1);
    expect(inner.fireworks).toHaveLength(0);
    renderer.setWeather(null);
    for (let i = 0; i < 60 && !inner.fireworks.length; i++) inner.step(0.1);
    expect(inner.fireworks.length).toBeGreaterThan(0);
  });
});
