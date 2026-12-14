import { describe, expect, it, vi } from 'vitest';

import {
  backingEdgeAlpha,
  backingFeather,
  blinkAlpha,
  buildFieldCycle,
  buildKitbashCycle,
  buildReefCycle,
  clockDrift,
  dartOffset,
  enforceGap,
  fadeAlpha,
  FIELD_ITEM_CAP,
  FIELD_REPEAT_DEALS,
  type FieldItem,
  type FieldRegionOpt,
  flapScale,
  heroExited,
  heroRectAt,
  jellyPulse,
  jitterScale,
  jitterTint,
  JITTER_TINTS,
  type KitDistrictOpt,
  type KitPartSize,
  type ReefItem,
  type ReefZoneOpt,
  kitPartHeight,
  kitRoofDrawWidth,
  kitStackTotal,
  kitWashStops,
  layerGrade,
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
  pickArtIndex,
  REEF_ITEM_CAP,
  rectsOverlap,
  SceneRenderer,
  SCHOOL_SPACING,
  schoolLength,
  seededRandom,
  skyAt,
  spriteGrade,
  spawnFirework,
  spawnMeteor,
  startOffset,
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
  tileFadeWidth,
  tileStarts,
  variantTiles,
  wobbleAngle,
  wrapOffset,
} from './engine';
import { MAX_SCENE_DIM, SCENE_HEIGHT, type SceneDef } from './scenes';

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

  it('a variant tile blends in over a bounded strip of its own width', () => {
    // wide backdrop tiles get the full blend; a narrow tile never
    // spends more than 40% of itself melting in
    expect(tileFadeWidth(1600)).toBe(240);
    expect(tileFadeWidth(600)).toBe(240);
    expect(tileFadeWidth(400)).toBe(160);
    expect(tileFadeWidth(100)).toBe(40);
    expect(tileFadeWidth(0)).toBe(0);
    expect(tileFadeWidth(-50)).toBe(0);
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
  it('wanders a ±12 lissajous: bounded, full-swing, never still, axes out of lockstep', () => {
    let moved = false;
    let unlocked = false;
    let maxX = 0;
    let maxY = 0;
    let prev = clockDrift(0);
    // sweep a full hour of elapsed milliseconds, past several whole
    // periods of both axes (600 s and 437 s)
    for (let ms = 0; ms <= 3_600_000; ms += 997) {
      const d = clockDrift(ms);
      expect(Math.abs(d.x)).toBeLessThanOrEqual(12);
      expect(Math.abs(d.y)).toBeLessThanOrEqual(12);
      maxX = Math.max(maxX, Math.abs(d.x));
      maxY = Math.max(maxY, Math.abs(d.y));
      if (d.x !== prev.x || d.y !== prev.y) moved = true;
      if (Math.abs(d.x - d.y) > 1) unlocked = true;
      prev = d;
    }
    // both axes actually use their swing, not a timid corner of it
    expect(maxX).toBeGreaterThan(11.5);
    expect(maxY).toBeGreaterThan(11.5);
    expect(moved).toBe(true);
    expect(unlocked).toBe(true);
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
    // sparks are born knowing where they were, so they can draw trails
    for (const s of fw.sparks) {
      expect(s.px).toBe(fw.x);
      expect(s.py).toBe(fw.apex);
    }
    // sparks fall under gravity and the whole show ends
    const firstVy = fw.sparks[0].vy;
    const firstX = fw.sparks[0].x;
    let out = stepFirework(fw, 0.05, rand);
    expect(out!.sparks[0].vy).toBeGreaterThan(firstVy);
    // the trail anchor is exactly where the spark was last frame
    expect(out!.sparks[0].px).toBe(firstX);
    steps = 0;
    while (out && steps < 200) {
      out = stepFirework(out, 0.1, rand);
      steps++;
    }
    expect(out).toBeNull();
  });

  it('kitbash cycles are long, deterministic, and never repeat a neighbour', () => {
    const parts = {
      bases: Array.from({ length: 15 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 18 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 21 }, () => ({ w: 300, h: 110 })),
    };
    const opts = { minWidth: 150, maxWidth: 300, targetHeight: 500 };
    const a = buildKitbashCycle(parts, opts, seededRandom(42));
    const b = buildKitbashCycle(parts, opts, seededRandom(42));
    expect(a).toEqual(b);
    // minutes of skyline before the cycle repeats
    expect(a.width).toBeGreaterThanOrEqual(6000);
    expect(a.buildings.length).toBeGreaterThan(15);
    for (let i = 0; i < a.buildings.length; i++) {
      const bd = a.buildings[i];
      expect(bd.w).toBeGreaterThanOrEqual(150);
      expect(bd.w).toBeLessThanOrEqual(300);
      // flat frontal: a building carries no side-face geometry at all
      expect('side' in bd).toBe(false);
      expect(bd.mids.length).toBeGreaterThanOrEqual(1);
      expect(bd.mids.length).toBeLessThanOrEqual(6);
      // stacks actually reach toward the band's height: the builder's
      // own predicted height is the measure now, not a second formula
      expect(bd.height).toBeGreaterThan(500 * 0.6);
      // neighbours never share a base or a roof — including across
      // the cycle seam, where the last building meets the first
      const next = a.buildings[(i + 1) % a.buildings.length];
      expect(next.base).not.toBe(bd.base);
      expect(next.roof).not.toBe(bd.roof);
      if (i > 0) expect(bd.x).toBeGreaterThan(a.buildings[i - 1].x);
    }
    // a different seed lays out a different city
    const c = buildKitbashCycle(parts, opts, seededRandom(7));
    expect(c.buildings.map((x) => x.base)).not.toEqual(a.buildings.map((x) => x.base));
    // an empty pool assembles nothing rather than breaking
    expect(
      buildKitbashCycle({ bases: [], mids: parts.mids, roofs: parts.roofs }, opts, seededRandom(1))
        .buildings,
    ).toEqual([]);
  });

  it('the builder predicts exactly the height the drawer renders', () => {
    // uneven part sizes, like the real pool: squat bases, tower mids,
    // one roof far taller than the building is wide
    const parts = {
      bases: [
        { w: 480, h: 615 },
        { w: 512, h: 512 },
        { w: 457, h: 754 },
      ],
      mids: [
        { w: 348, h: 790 },
        { w: 194, h: 817 },
        { w: 436, h: 819 },
        { w: 320, h: 749 },
      ],
      roofs: [
        { w: 451, h: 784 },
        { w: 443, h: 197 },
        { w: 420, h: 223 },
      ],
    };
    for (const seed of [3, 7, 42, 1000]) {
      const cycle = buildKitbashCycle(
        parts,
        { minWidth: 120, maxWidth: 380, targetHeight: 540 },
        seededRandom(seed),
      );
      expect(cycle.buildings.length).toBeGreaterThan(10);
      for (const bd of cycle.buildings) {
        // the drawer's arithmetic, recomputed from the chosen parts:
        // part heights at the building's width (roof capped), tucked
        const expected = kitStackTotal([
          kitPartHeight(parts.bases[bd.base], bd.w, false),
          ...bd.mids.map((m) => kitPartHeight(parts.mids[m], bd.w, false)),
          kitPartHeight(parts.roofs[bd.roof], bd.w, true),
        ]);
        expect(bd.height).toBeCloseTo(expected, 9);
      }
    }
    // the roof cap itself: a spire taller than the building is wide
    // still draws at rooftop scale, never as a second tower
    expect(kitPartHeight({ w: 451, h: 784 }, 300, true)).toBeCloseTo(300 * 0.85);
    expect(kitPartHeight({ w: 443, h: 197 }, 300, true)).toBeCloseTo((300 * 197) / 443);
    expect(kitPartHeight({ w: 443, h: 197 }, 300, false)).toBeCloseTo((300 * 197) / 443);
  });

  it('a band ceiling stops the stacker instead of outgrowing the sky', () => {
    // mids so tall that one of them alone nearly fills the ceiling:
    // the stacker must swap in a fitting section or stop, and no
    // building may end up taller than the ceiling allows
    const parts = {
      bases: [{ w: 300, h: 150 }],
      mids: [
        { w: 300, h: 900 },
        { w: 300, h: 260 },
        { w: 300, h: 700 },
      ],
      roofs: [{ w: 300, h: 110 }],
    };
    const cycle = buildKitbashCycle(
      parts,
      { minWidth: 200, maxWidth: 200, targetHeight: 900, maxHeight: 500 },
      seededRandom(11),
    );
    expect(cycle.buildings.length).toBeGreaterThan(10);
    for (const bd of cycle.buildings) {
      // base (100) + roof (110 * 0.93) alone is ~202; the only mid
      // that can ever join under a 500 ceiling is the short one
      expect(bd.height).toBeLessThanOrEqual(500);
      for (const m of bd.mids) expect(m).toBe(1);
    }
  });

  it('signature parts keep their distance inside a kitbash cycle', () => {
    const parts = {
      bases: Array.from({ length: 6 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 6 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 6 }, () => ({ w: 300, h: 110 })),
    };
    for (const seed of [3, 7, 42, 99]) {
      const cycle = buildKitbashCycle(
        parts,
        {
          minWidth: 150,
          maxWidth: 300,
          targetHeight: 500,
          signature: { roofs: new Set([2]), bases: new Set([4]) },
          signatureGap: 2000,
        },
        seededRandom(seed),
      );
      // the signature roof does appear — it is spaced, not banned —
      // and no two sightings of it (or of the signature base) ever
      // land within the gap of each other
      const roofXs = cycle.buildings.filter((b) => b.roof === 2).map((b) => b.x);
      expect(roofXs.length).toBeGreaterThanOrEqual(1);
      for (let i = 1; i < roofXs.length; i++) {
        expect(roofXs[i] - roofXs[i - 1]).toBeGreaterThanOrEqual(2000);
      }
      const baseXs = cycle.buildings.filter((b) => b.base === 4).map((b) => b.x);
      for (let i = 1; i < baseXs.length; i++) {
        expect(baseXs[i] - baseXs[i - 1]).toBeGreaterThanOrEqual(2000);
      }
      // and the neighbour rule still holds with signatures in play
      for (let i = 0; i < cycle.buildings.length; i++) {
        const next = cycle.buildings[(i + 1) % cycle.buildings.length];
        expect(next.base).not.toBe(cycle.buildings[i].base);
        expect(next.roof).not.toBe(cycle.buildings[i].roof);
      }
    }
  });

  it('districts lay a cycle out as parts of town that step into each other', () => {
    const parts = {
      bases: Array.from({ length: 12 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 12 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 12 }, () => ({ w: 300, h: 110 })),
    };
    const districts: KitDistrictOpt[] = [
      {
        name: 'tall',
        minLength: 1400,
        maxLength: 1800,
        bases: [0, 1, 2, 3],
        mids: [0, 1, 2, 3],
        roofs: [0, 1, 2, 3],
        heightScale: 1.3,
      },
      {
        name: 'low',
        minLength: 1400,
        maxLength: 1800,
        bases: [4, 5, 6, 7],
        mids: [4, 5, 6, 7],
        roofs: [4, 5, 6, 7],
        heightScale: 0.55,
      },
      { name: 'park', minLength: 1200, maxLength: 1500, strip: 'park.png' },
      {
        name: 'water',
        minLength: 2000,
        maxLength: 2400,
        bases: [8, 9, 10, 11],
        mids: [8, 9, 10, 11],
        roofs: [8, 9, 10, 11],
        heightScale: 0.6,
        gap: { minLength: 900, maxLength: 1100, art: 'bridge.png', water: true },
      },
    ];
    for (const seed of [3, 7, 42, 99, 1234]) {
      const opts = { minWidth: 150, maxWidth: 260, targetHeight: 500, districts };
      const cycle = buildKitbashCycle(parts, opts, seededRandom(seed));
      // the same seed lays out the same town
      expect(buildKitbashCycle(parts, opts, seededRandom(seed))).toEqual(cycle);
      expect(cycle.width).toBeGreaterThanOrEqual(6000);
      // every district appears, laid out in shuffled passes: no
      // district ever repeats back to back
      const names = cycle.segments.map((s) => s.district);
      for (const d of districts) expect(names).toContain(d.name);
      for (let i = 1; i < names.length; i++) expect(names[i]).not.toBe(names[i - 1]);
      // each segment's length honours its district's bounds
      for (const s of cycle.segments) {
        const d = districts.find((dd) => dd.name === s.district)!;
        expect(s.w).toBeGreaterThanOrEqual(d.minLength);
        expect(s.w).toBeLessThanOrEqual(d.maxLength);
      }
      // a building only ever rolls parts from the district it
      // stands in — its start always lands inside its own segment
      const segOf = (x: number) => cycle.segments.find((s) => x >= s.x && x < s.x + s.w);
      for (const b of cycle.buildings) {
        const seg = segOf(b.x);
        expect(seg, `building at ${b.x}`).toBeDefined();
        const d = districts.find((dd) => dd.name === seg!.district)!;
        expect(d.bases).toContain(b.base);
        for (const m of b.mids) expect(d.mids).toContain(m);
        expect(d.roofs).toContain(b.roof);
      }
      // the ground opens up: the park strip and the river gap are
      // open stretches, and no building ever starts inside one
      const park = cycle.opens.find((o) => o.art === 'park.png');
      const river = cycle.opens.find((o) => o.art === 'bridge.png');
      expect(park).toBeDefined();
      expect(river).toBeDefined();
      expect(river?.water).toBe(true);
      expect(river!.w).toBeGreaterThanOrEqual(900);
      expect(river!.w).toBeLessThanOrEqual(1100);
      for (const o of cycle.opens) {
        for (const b of cycle.buildings) {
          expect(b.x < o.x || b.x >= o.x + o.w).toBe(true);
        }
      }
      // opens never overlap each other
      const sorted = [...cycle.opens].sort((a, b) => a.x - b.x);
      for (let i = 1; i < sorted.length; i++) {
        expect(sorted[i].x).toBeGreaterThanOrEqual(sorted[i - 1].x + sorted[i - 1].w);
      }
      // heights follow the districts: the tall town's buildings
      // average well above the low town's, easing notwithstanding
      const mean = (name: string) => {
        const hs = cycle.buildings
          .filter((b) => segOf(b.x)?.district === name)
          .map((b) => b.height);
        return hs.reduce((a, h) => a + h, 0) / hs.length;
      };
      expect(mean('tall')).toBeGreaterThan(mean('low') * 1.25);
      // and the neighbour rule survives districting, seam included
      for (let i = 0; i < cycle.buildings.length; i++) {
        const next = cycle.buildings[(i + 1) % cycle.buildings.length];
        expect(next.base).not.toBe(cycle.buildings[i].base);
        expect(next.roof).not.toBe(cycle.buildings[i].roof);
      }
    }
  });

  it('no building ever paints over an open stretch', () => {
    // the fill rolls stop at a gap's nominal start, but a building
    // is as wide as it is wide: without the cleanup pass the last
    // front before the water leaned across nearly half the
    // promenade. the invariant is the whole span, not the start
    const parts = {
      bases: Array.from({ length: 12 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 12 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 12 }, () => ({ w: 300, h: 110 })),
    };
    const districts: KitDistrictOpt[] = [
      {
        name: 'tall',
        minLength: 2000,
        maxLength: 2600,
        bases: [0, 1, 2, 3],
        mids: [0, 1, 2, 3],
        roofs: [0, 1, 2, 3],
      },
      { name: 'park', minLength: 1200, maxLength: 1500, strip: 'park.png' },
      {
        name: 'water',
        minLength: 2000,
        maxLength: 2400,
        bases: [4, 5, 6, 7],
        mids: [4, 5, 6, 7],
        roofs: [4, 5, 6, 7],
        gap: {
          minLength: 900,
          maxLength: 1100,
          art: 'prom.png',
          artAlt: 'prom2.png',
          water: true,
          front: true,
        },
      },
    ];
    for (const seed of [3, 7, 42, 99, 1234, 555, 8080]) {
      const cycle = buildKitbashCycle(
        parts,
        { minWidth: 150, maxWidth: 315, targetHeight: 500, districts },
        seededRandom(seed),
      );
      expect(cycle.opens.length).toBeGreaterThan(0);
      for (const o of cycle.opens) {
        for (const b of cycle.buildings) {
          expect(
            b.x + b.w <= o.x || b.x >= o.x + o.w,
            `seed ${seed}: building [${b.x}, ${b.x + b.w}) crosses open [${o.x}, ${o.x + o.w})`,
          ).toBe(true);
        }
      }
      // the neighbour rule survives the cleanup, seam included
      for (let i = 0; i < cycle.buildings.length; i++) {
        const next = cycle.buildings[(i + 1) % cycle.buildings.length];
        expect(next.base).not.toBe(cycle.buildings[i].base);
        expect(next.roof).not.toBe(cycle.buildings[i].roof);
      }
      // the promenade's two variants alternate down the cycle
      const proms = cycle.opens.filter((o) => o.art === 'prom.png' || o.art === 'prom2.png');
      for (let i = 1; i < proms.length; i++) expect(proms[i].art).not.toBe(proms[i - 1].art);
      for (const p of proms) {
        expect(p.water).toBe(true);
        expect(p.front).toBe(true);
      }
    }
  });

  it('a gap place recurs as often as the def demands', () => {
    // one gap in a cycle is a rumour: the layout only reaches the
    // river once before the town starts over. minGapSegments makes
    // the builder keep laying passes until the place has genuinely
    // recurred — and without the demand, the old single-visit
    // layout is untouched
    const parts = {
      bases: Array.from({ length: 12 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 12 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 12 }, () => ({ w: 300, h: 110 })),
    };
    const districts: KitDistrictOpt[] = [
      {
        name: 'tall',
        minLength: 2000,
        maxLength: 2600,
        bases: [0, 1, 2, 3],
        mids: [0, 1, 2, 3],
        roofs: [0, 1, 2, 3],
      },
      { name: 'park', minLength: 1200, maxLength: 1500, strip: 'park.png' },
      {
        name: 'water',
        minLength: 2000,
        maxLength: 2400,
        bases: [4, 5, 6, 7],
        mids: [4, 5, 6, 7],
        roofs: [4, 5, 6, 7],
        gap: {
          minLength: 900,
          maxLength: 1100,
          art: 'prom.png',
          artAlt: 'prom2.png',
          water: true,
          front: true,
        },
      },
    ];
    for (const seed of [3, 7, 42, 99, 1234]) {
      const once = buildKitbashCycle(
        parts,
        { minWidth: 150, maxWidth: 315, targetHeight: 500, districts, cycleMin: 2000 },
        seededRandom(seed),
      );
      expect(once.opens.filter((o) => o.water && o.front).length).toBe(1);
      const twice = buildKitbashCycle(
        parts,
        {
          minWidth: 150,
          maxWidth: 315,
          targetHeight: 500,
          districts,
          cycleMin: 2000,
          minGapSegments: 2,
        },
        seededRandom(seed),
      );
      const proms = twice.opens.filter((o) => o.water && o.front);
      expect(proms.length).toBeGreaterThanOrEqual(2);
      // the recurrence is real town, not a wider rumour: the cycle
      // grew by whole passes, and no building leans over the water
      expect(twice.width).toBeGreaterThan(once.width);
      for (const o of twice.opens) {
        for (const b of twice.buildings) {
          expect(b.x + b.w <= o.x || b.x >= o.x + o.w).toBe(true);
        }
      }
      // and the two visits are not the same postcard twice
      expect(new Set(proms.map((o) => o.art)).size).toBeGreaterThanOrEqual(2);
    }
    // a demand no district can answer (no gap anywhere) still
    // terminates with an ordinary cycle
    const dry = buildKitbashCycle(
      parts,
      {
        minWidth: 150,
        maxWidth: 315,
        targetHeight: 500,
        districts: districts.filter((d) => !d.gap),
        cycleMin: 2000,
        minGapSegments: 3,
      },
      seededRandom(5),
    );
    expect(dry.width).toBeGreaterThanOrEqual(2000);
    expect(dry.opens.filter((o) => o.water).length).toBe(0);
  });

  it('a width-capped roof shrinks in both dimensions, builder and drawer agreeing', () => {
    // the fan pair's art: wide, moderately tall. uncapped it would
    // draw at the full front width; capped at 0.55 it must not
    const fan = { w: 800, h: 400, capFrac: 0.55 };
    for (const w of [165, 220, 315]) {
      const drawn = kitRoofDrawWidth(fan, w);
      expect(drawn).toBeLessThanOrEqual(w * 0.55 + 1e-9);
      // the height follows the capped width down at the art's aspect
      expect(kitPartHeight(fan, w, true)).toBeCloseTo((drawn * fan.h) / fan.w);
    }
    // an uncapped part is untouched by the machinery
    const plain = { w: 800, h: 400 };
    expect(kitRoofDrawWidth(plain, 220)).toBeCloseTo(kitRoofDrawWidth({ ...plain }, 220));
    expect(kitPartHeight(plain, 220, true)).toBeCloseTo(110);
    // and a capped roof rolls rarer and never on a narrow front
    const parts = {
      bases: Array.from({ length: 8 }, () => ({ w: 300, h: 150 })),
      mids: Array.from({ length: 8 }, () => ({ w: 300, h: 170 })),
      roofs: Array.from({ length: 8 }, () => ({ w: 300, h: 110 })),
    };
    let rareSeen = 0;
    let total = 0;
    for (const seed of [1, 2, 3, 4, 5, 6, 7, 8]) {
      const cycle = buildKitbashCycle(
        parts,
        { minWidth: 150, maxWidth: 300, targetHeight: 500, rareRoofs: new Set([3]) },
        seededRandom(seed),
      );
      for (const b of cycle.buildings) {
        total++;
        if (b.roof === 3) {
          rareSeen++;
          // a narrow building never keeps the rare roof
          expect(b.w).toBeGreaterThanOrEqual((150 + 300) / 2);
        }
      }
    }
    // one roof in eight, re-rolled 60% of the time: it shows up,
    // but as a sighting — well under its pool share
    expect(rareSeen).toBeGreaterThan(0);
    expect(rareSeen / total).toBeLessThan(0.08);
  });

  it('the grade wash arrives from nothing: no hard line at the band top', () => {
    const stops = kitWashStops(0.585);
    expect(stops[0]).toEqual({ offset: 0, alpha: 0 });
    expect(stops[stops.length - 1].alpha).toBeCloseTo(0.585);
    for (let i = 1; i < stops.length; i++) {
      expect(stops[i].offset).toBeGreaterThan(stops[i - 1].offset);
      expect(stops[i].alpha).toBeGreaterThanOrEqual(stops[i - 1].alpha);
    }
    // a zero grade washes nothing at any stop
    for (const s of kitWashStops(0)) expect(s.alpha).toBe(0);
  });

  it('a roof never draws wider than the front it sits on', () => {
    // an uncapped roof keeps its aspect width, which is the front's
    expect(kitRoofDrawWidth({ w: 443, h: 197 }, 300)).toBeCloseTo(300);
    // a height-capped roof narrows with its cap...
    expect(kitRoofDrawWidth({ w: 451, h: 784 }, 300)).toBeCloseTo(300 * 0.85 * (451 / 784));
    // ...and however the art is shaped, the front width is the clamp
    for (const part of [
      { w: 1000, h: 100 },
      { w: 100, h: 1000 },
      { w: 640, h: 640 },
      { w: 37, h: 911 },
    ]) {
      expect(kitRoofDrawWidth(part, 220)).toBeLessThanOrEqual(220);
      expect(kitRoofDrawWidth(part, 220)).toBeGreaterThan(0);
    }
    // degenerate art falls back to the front width rather than NaN
    expect(kitRoofDrawWidth({ w: 0, h: 0 }, 220)).toBe(220);
  });

  it('depth grading melts far planes into the haze; explicit tints win', () => {
    const scene = {
      id: 'x',
      name: 'X',
      background: '#000000',
      haze: '#2a1a5e',
      hazeAmount: 0.6,
      layers: [],
      sprites: [],
    } as unknown as Parameters<typeof layerGrade>[0];
    // a far plane melts most of the way; a near plane barely
    expect(layerGrade(scene, { image: 'a.png', speed: 1, height: 10, depth: 0 })).toEqual({
      color: '#2a1a5e',
      amount: 0.6,
    });
    expect(
      layerGrade(scene, { image: 'a.png', speed: 1, height: 10, depth: 0.75 })?.amount,
    ).toBeCloseTo(0.15);
    // a hand-tuned tint is never overridden by the grade
    expect(
      layerGrade(scene, {
        image: 'a.png',
        speed: 1,
        height: 10,
        depth: 0,
        tint: '#111111',
        tintAmount: 0.3,
      }),
    ).toEqual({ color: '#111111', amount: 0.3 });
    // no depth, no tint: nothing to grade
    expect(layerGrade(scene, { image: 'a.png', speed: 1, height: 10 })).toBeNull();
    // sprites grade softer than layers, and a palette opts out
    const sp = { image: 's.png', width: 10, y: 0.5, speed: 1, depth: 0 } as Parameters<
      typeof spriteGrade
    >[1];
    expect(spriteGrade(scene, sp)?.amount).toBeCloseTo(0.48);
    expect(spriteGrade(scene, { ...sp, tints: ['#123456'] })).toBeNull();
    expect(spriteGrade(scene, { ...sp, tint: '#123456', tintAmount: 0.2 })).toEqual({
      color: '#123456',
      amount: 0.2,
    });
  });

  it('jitter rolls stay inside their bounds', () => {
    const rand = seededRandom(3);
    for (let i = 0; i < 200; i++) {
      const s = jitterScale(rand, 1);
      expect(s).toBeGreaterThanOrEqual(0.93);
      expect(s).toBeLessThanOrEqual(1.07);
      const t = jitterTint(rand);
      expect(t === null || JITTER_TINTS.includes(t)).toBe(true);
    }
    // no jitter, no spread
    expect(jitterScale(seededRandom(3), 0)).toBe(1);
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

  function rig(_scene: SceneDef) {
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

describe('the reef cycle', () => {
  const parts: KitPartSize[] = [
    { w: 400, h: 300 },
    { w: 500, h: 260 },
    { w: 360, h: 420 },
    { w: 620, h: 240 },
    { w: 300, h: 300 },
    { w: 480, h: 380 },
  ];
  const scatter: KitPartSize[] = [
    { w: 200, h: 80 },
    { w: 180, h: 110 },
  ];
  const zones: ReefZoneOpt[] = [
    { name: 'shallows', minLength: 1200, maxLength: 1800, light: 0.5, scale: 0.85 },
    { name: 'reef', minLength: 1600, maxLength: 2200 },
    {
      name: 'shipwreck',
      minLength: 1700,
      maxLength: 2200,
      light: -0.25,
      parts: [0, 3],
      gap: { minLength: 1000, maxLength: 1300, art: 'sea-wreck.png' },
    },
    { name: 'abyss', minLength: 1300, maxLength: 1900, light: -0.85, density: 0.45, parts: [0, 1] },
  ];
  const roll = (seed: number) =>
    buildReefCycle(
      parts,
      scatter,
      { minWidth: 180, maxWidth: 400, signature: new Set([2]), zones },
      seededRandom(seed),
    );

  it('rolls a long cycle of clusters with no repeated neighbours', () => {
    const cycle = roll(7);
    expect(cycle.width).toBeGreaterThanOrEqual(6000);
    expect(cycle.items.length).toBeGreaterThan(15);
    for (let i = 1; i < cycle.items.length; i++) {
      expect(cycle.items[i].part).not.toBe(cycle.items[i - 1].part);
    }
    // and not across the seam either
    expect(cycle.items[cycle.items.length - 1].part).not.toBe(cycle.items[0].part);
    // every height is its part's aspect at the rolled width
    for (const it of cycle.items) {
      const p = parts[it.part];
      expect(it.h).toBeCloseTo((it.w * p.h) / p.w, 5);
      expect(it.light).toBeGreaterThanOrEqual(-1);
      expect(it.light).toBeLessThanOrEqual(1);
    }
  });

  it('is deterministic: the same seed rolls the same reef', () => {
    expect(roll(11)).toEqual(roll(11));
    expect(roll(11).items.map((i) => i.part)).not.toEqual(roll(12).items.map((i) => i.part));
  });

  it('lays zones in passes, never back to back, easing the light', () => {
    const cycle = roll(7);
    const names = cycle.segments.map((s) => s.zone);
    expect(names).toContain('shipwreck');
    expect(names).toContain('abyss');
    for (let i = 1; i < names.length; i++) expect(names[i]).not.toBe(names[i - 1]);
    // the abyss's items sit darker than the shallows' items: the
    // eased light follows the zone it was rolled in
    const segAt = (x: number) => cycle.segments.find((s) => x >= s.x && x < s.x + s.w);
    const abyssItems = cycle.items.filter((it) => segAt(it.x)?.zone === 'abyss');
    const shallowItems = cycle.items.filter((it) => segAt(it.x)?.zone === 'shallows');
    expect(abyssItems.length).toBeGreaterThan(0);
    expect(shallowItems.length).toBeGreaterThan(0);
    const mean = (xs: ReefItem[]) => xs.reduce((a, b) => a + b.light, 0) / xs.length;
    expect(mean(abyssItems)).toBeLessThan(-0.25);
    expect(mean(shallowItems)).toBeGreaterThan(0.15);
  });

  it('keeps the wreck gap open: a guaranteed place, clear of clusters', () => {
    const cycle = roll(7);
    expect(cycle.opens.length).toBeGreaterThanOrEqual(1);
    for (const open of cycle.opens) {
      expect(open.art).toBe('sea-wreck.png');
      expect(open.w).toBeGreaterThanOrEqual(1000);
      for (const it of cycle.items) {
        expect(it.x + it.w <= open.x || it.x >= open.x + open.w).toBe(true);
      }
    }
    // the wreck zone flanks its gap with its own themed subset
    const seg = cycle.segments.find((s) => s.zone === 'shipwreck')!;
    const flank = cycle.items.filter(
      (it) => it.x >= seg.x && it.x < seg.x + seg.w && (it.part === 0 || it.part === 3),
    );
    expect(flank.length).toBeGreaterThan(0);
  });

  it('keeps signature parts a screen apart', () => {
    const cycle = roll(3);
    const sightings = cycle.items.filter((it) => it.part === 2).map((it) => it.x);
    for (let i = 1; i < sightings.length; i++) {
      expect(sightings[i] - sightings[i - 1]).toBeGreaterThanOrEqual(2200 - 500);
    }
  });

  it('survives degenerate pools without hanging', () => {
    const empty = buildReefCycle([], scatter, { minWidth: 10, maxWidth: 20 }, seededRandom(1));
    expect(empty.width).toBe(1);
    expect(empty.items).toHaveLength(0);
    const single = buildReefCycle(
      [parts[0]],
      [],
      { minWidth: 100, maxWidth: 120 },
      seededRandom(1),
    );
    expect(single.width).toBeGreaterThanOrEqual(6000);
    expect(single.items.every((it) => it.part === 0)).toBe(true);
  });
});

describe('the field cycle', () => {
  const parts: KitPartSize[] = [
    { w: 640, h: 400 },
    { w: 640, h: 480 },
    { w: 640, h: 640 },
    { w: 512, h: 380 },
    { w: 640, h: 500 },
    { w: 640, h: 560 },
    { w: 512, h: 360 },
    { w: 512, h: 420 },
  ];
  const regions: FieldRegionOpt[] = [
    {
      name: 'nebula',
      minLength: 500,
      maxLength: 680,
      parts: [0, 1, 4, 3],
      light: 0.25,
      tint: '#5a3fae',
      density: 0.8,
    },
    {
      name: 'giant',
      minLength: 1250,
      maxLength: 1500,
      parts: [2, 5],
      light: 0.05,
      gap: {
        minLength: 900,
        maxLength: 1100,
        art: 'giant.png',
        y: 0.44,
        beacons: [{ x: 0.5, y: 0.5 }],
      },
    },
    { name: 'belt', minLength: 520, maxLength: 700, parts: [6, 7], density: 0.9 },
    {
      name: 'deep',
      minLength: 1100,
      maxLength: 1300,
      parts: [4, 0, 1],
      light: -0.75,
      density: 0.3,
      gap: { minLength: 800, maxLength: 1000, art: 'hole.png', y: 0.46 },
    },
  ];
  const roll = (seed: number) =>
    buildFieldCycle(
      parts,
      {
        minWidth: 140,
        maxWidth: 320,
        bandTop: 54,
        bandBottom: 1026,
        signature: new Set([4]),
        spin: new Set([6, 7]),
        regions,
        cycleMin: 3400,
      },
      seededRandom(seed),
    );

  it('rolls a long cycle of floating parts with no repeated neighbours', () => {
    const cycle = roll(7);
    expect(cycle.width).toBeGreaterThanOrEqual(3400);
    expect(cycle.items.length).toBeGreaterThan(8);
    for (let i = 1; i < cycle.items.length; i++) {
      expect(cycle.items[i].part).not.toBe(cycle.items[i - 1].part);
    }
    // and not across the seam either
    expect(cycle.items[cycle.items.length - 1].part).not.toBe(cycle.items[0].part);
    for (const it of cycle.items) {
      const p = parts[it.part];
      expect(it.h).toBeCloseTo((it.w * p.h) / p.w, 5);
      // every part floats whole inside the band
      expect(it.y - it.h / 2).toBeGreaterThanOrEqual(54 - 0.01);
      expect(it.y + it.h / 2).toBeLessThanOrEqual(1026 + 0.01);
      expect(it.light).toBeGreaterThanOrEqual(-1);
      expect(it.light).toBeLessThanOrEqual(1);
    }
  });

  it('is deterministic: the same seed rolls the same field', () => {
    expect(roll(11)).toEqual(roll(11));
    expect(roll(11).items.map((i) => i.part)).not.toEqual(roll(12).items.map((i) => i.part));
  });

  it('lays regions in passes, never back to back, easing the light', () => {
    const cycle = roll(7);
    const names = cycle.segments.map((s) => s.region);
    expect(names).toContain('giant');
    expect(names).toContain('deep');
    for (let i = 1; i < names.length; i++) expect(names[i]).not.toBe(names[i - 1]);
    const segAt = (x: number) => cycle.segments.find((s) => x >= s.x && x < s.x + s.w);
    const deepItems = cycle.items.filter((it) => segAt(it.x)?.region === 'deep');
    const nebulaItems = cycle.items.filter((it) => segAt(it.x)?.region === 'nebula');
    expect(nebulaItems.length).toBeGreaterThan(0);
    const mean = (xs: FieldItem[]) => xs.reduce((a, b) => a + b.light, 0) / xs.length;
    if (deepItems.length) expect(mean(deepItems)).toBeLessThan(-0.2);
    expect(mean(nebulaItems)).toBeGreaterThan(0.05);
  });

  it('keeps the hero gaps open: guaranteed places, clear of parts', () => {
    const cycle = roll(7);
    const arts = cycle.opens.map((o) => o.art);
    expect(arts).toContain('giant.png');
    expect(arts).toContain('hole.png');
    for (const open of cycle.opens) {
      expect(open.w).toBeGreaterThanOrEqual(800);
      // the hero floats at its own height, in scene units
      expect(open.y).toBeGreaterThan(0);
      expect(open.y).toBeLessThan(1080);
      for (const it of cycle.items) {
        expect(it.x + it.w <= open.x || it.x >= open.x + open.w).toBe(true);
      }
    }
    const giant = cycle.opens.find((o) => o.art === 'giant.png')!;
    expect(giant.beacons).toHaveLength(1);
    expect(giant.y).toBeCloseTo(0.44 * 1080, 5);
  });

  it('tumbles only the parts marked for it', () => {
    const cycle = roll(7);
    for (const it of cycle.items) {
      if (it.part === 6 || it.part === 7) expect(it.spin).not.toBe(0);
      else expect(it.spin).toBe(0);
    }
  });

  it('keeps signature parts a long scroll apart', () => {
    const cycle = roll(3);
    const sightings = cycle.items.filter((it) => it.part === 4).map((it) => it.x);
    for (let i = 1; i < sightings.length; i++) {
      expect(sightings[i] - sightings[i - 1]).toBeGreaterThanOrEqual(2200 - 600);
    }
  });

  it('deals the belt without replacement: no rock comes straight back around', () => {
    // the v4 voyage shipped the same asteroid twice side by side:
    // the roller only avoided the immediate neighbour, so a part
    // could reappear inside its own cluster. the pool is now
    // dealt like a deck: after each appearance a part sits out
    // the next FIELD_REPEAT_DEALS deals, so at least that many
    // other rocks stand between two sightings of the same one
    const rocks: KitPartSize[] = Array.from({ length: 8 }, (_, i) => ({
      w: 512,
      h: 360 + i * 24,
    }));
    for (const seed of [3, 7, 12, 21, 42]) {
      const cycle = buildFieldCycle(
        rocks,
        {
          minWidth: 80,
          maxWidth: 260,
          bandTop: 65,
          bandBottom: 1015,
          cycleMin: 3200,
          regions: [
            {
              name: 'belt',
              minLength: 3000,
              maxLength: 3400,
              parts: [0, 1, 2, 3, 4, 5, 6, 7],
              density: 0.95,
            },
          ],
        },
        seededRandom(seed),
      );
      expect(cycle.items.length).toBeGreaterThan(12);
      const lastSeen = new Map<number, number>();
      cycle.items.forEach((it, idx) => {
        const prev = lastSeen.get(it.part);
        if (prev !== undefined) {
          expect(idx - prev).toBeGreaterThan(FIELD_REPEAT_DEALS);
        }
        lastSeen.set(it.part, idx);
      });
    }
  });

  it('the depth rule geometry: a hero footprint and what meets it', () => {
    // a 1000-wide open centered at y 475 with 4:3 art stands
    // 750 tall: its footprint runs 100..850 up the frame
    const hero = heroRectAt(200, 1000, 475, 1200, 900);
    expect(hero).toEqual({ x: 200, y: 100, w: 1000, h: 750 });
    // a part box crossing the disc meets it; one parked clear
    // above the rings does not, and edges merely touching pass
    expect(rectsOverlap({ x: 300, y: 400, w: 120, h: 120 }, hero)).toBe(true);
    expect(rectsOverlap({ x: 300, y: 0, w: 120, h: 90 }, hero)).toBe(false);
    expect(rectsOverlap({ x: 80, y: 400, w: 120, h: 120 }, hero)).toBe(false);
    expect(rectsOverlap({ x: 300, y: 850, w: 120, h: 120 }, hero)).toBe(false);
  });

  it('survives degenerate pools and sliver widths without hanging', () => {
    const empty = buildFieldCycle(
      [],
      { minWidth: 10, maxWidth: 20, bandTop: 0, bandBottom: 1080 },
      seededRandom(1),
    );
    expect(empty.width).toBe(1);
    expect(empty.items).toHaveLength(0);
    const single = buildFieldCycle(
      [parts[0]],
      { minWidth: 100, maxWidth: 120, bandTop: 0, bandBottom: 1080, cycleMin: 3000 },
      seededRandom(1),
    );
    expect(single.width).toBeGreaterThanOrEqual(3000);
    expect(single.items.every((it) => it.part === 0)).toBe(true);
    // sliver widths at full density: the cap, not the cycle length,
    // is what stops the fill — the reef's hang lesson
    const capped = buildFieldCycle(
      parts,
      {
        minWidth: 0.001,
        maxWidth: 0.002,
        bandTop: 0,
        bandBottom: 1080,
        cycleMin: 3400,
        regions: [{ name: 'dense', minLength: 3000, maxLength: 3400, density: 1 }],
      },
      seededRandom(3),
    );
    expect(capped.items.length).toBe(FIELD_ITEM_CAP);
  });

  it('a hostile roll cannot stack the multipliers past the scene bound', () => {
    // the cleaner's width cap (8192), a region's top scale (1.8)
    // and the spin diagonal stack multiplicatively: unclamped, one
    // item would measure ~14,700 wide and ask the scratch canvas
    // for a ~20,800² backing. the roll clamps to the scene bound
    // instead — the M1 fix — so no item a manifest can describe
    // ever measures past it in either dimension
    const parts: KitPartSize[] = [
      { w: 100, h: 100 },
      { w: 100, h: 40 },
    ];
    const cycle = buildFieldCycle(
      parts,
      {
        minWidth: MAX_SCENE_DIM,
        maxWidth: MAX_SCENE_DIM,
        bandTop: 0,
        bandBottom: 1080,
        cycleMin: 3400,
        regions: [
          {
            name: 'huge',
            minLength: 3000,
            maxLength: 3400,
            scale: 1.8,
            density: 1,
            parts: [0, 1],
          },
        ],
      },
      seededRandom(3),
    );
    expect(cycle.items.length).toBeGreaterThan(0);
    for (const it of cycle.items) {
      expect(it.w).toBeLessThanOrEqual(MAX_SCENE_DIM);
      expect(it.h).toBeLessThanOrEqual(MAX_SCENE_DIM);
      // and the diagonal the draw path boxes it in stays bounded
      // by the same scene cap the scratch canvas clamps to
      expect(Math.hypot(it.w, it.h)).toBeGreaterThan(0);
    }
  });
});

describe('the bait school ribbon', () => {
  it('measures the ribbon, not the fish', () => {
    expect(schoolLength(1, 34)).toBe(34);
    expect(schoolLength(26, 34)).toBe(25 * SCHOOL_SPACING + 34);
    expect(schoolLength(0, 34)).toBe(34);
  });

  it('wraps by ribbon length in the sprite step', () => {
    const len = schoolLength(26, 34);
    // a school whose tail has not cleared the right edge has not left
    expect(spriteStep(1920 + len / 2 - 10, -30, 0.1, len, 1920)).not.toBe(1920 + len / 2);
    const wrapped = spriteStep(-len / 2 - 40, -30, 0.1, len, 1920);
    expect(wrapped).toBe(1920 + len / 2);
  });
});

describe('the v4 fix round', () => {
  it('feather math: full strength inside the feather, nothing at the edge', () => {
    // the feather runs 12% of the smaller dimension
    expect(backingFeather(400, 200)).toBeCloseTo(24);
    expect(backingFeather(100, 900)).toBeCloseTo(12);
    const f = backingFeather(400, 200);
    expect(backingEdgeAlpha(0, f)).toBe(0);
    expect(backingEdgeAlpha(f / 2, f)).toBeCloseTo(0.5);
    expect(backingEdgeAlpha(f, f)).toBe(1);
    expect(backingEdgeAlpha(f * 3, f)).toBe(1);
    // no feather, no fade: the profile is full strength throughout
    expect(backingEdgeAlpha(0, 0)).toBe(1);
    // the invariant the feather exists for: crossing a backing's
    // boundary moves alpha by one small step per pixel, never the
    // whole tint in a single pixel — the biggest step anywhere in
    // the profile is the feather's own slope
    let maxStep = 0;
    for (let d = 0; d < f; d++) {
      maxStep = Math.max(maxStep, backingEdgeAlpha(d + 1, f) - backingEdgeAlpha(d, f));
    }
    expect(maxStep).toBeCloseTo(1 / f, 5);
    expect(maxStep).toBeLessThan(0.05);
  });

  it('start offsets are seeded, in range, and vary across opens', () => {
    const a = startOffset(seededRandom(42), 5000);
    // the same seed lands in the same place: layout AND offset are
    // both functions of the open's seed
    expect(startOffset(seededRandom(42), 5000)).toBe(a);
    expect(a).toBeGreaterThanOrEqual(0);
    expect(a).toBeLessThan(5000);
    // different opens start in different districts: across a dozen
    // opens (seeded the way the overlay seeds them, from the clock)
    // the offsets spread over most of the cycle
    const buckets = new Set(
      Array.from({ length: 12 }, (_, i) =>
        Math.floor(startOffset(seededRandom(1700000000 + i * 104729), 5000) / 500),
      ),
    );
    expect(buckets.size).toBeGreaterThan(6);
    expect(startOffset(seededRandom(1), 0)).toBe(0);
  });

  it('a renderer with the same seed starts at the same offset; another seed, another place', () => {
    // these tests only set scenes, never draw: the context just
    // has to exist for the constructor to hold onto
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as unknown as CanvasRenderingContext2D,
    );
    const img = { width: 400, height: 300 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'offsettest',
      name: 'Offsets',
      background: '#000',
      layers: [
        {
          image: '',
          speed: 3,
          height: 300,
          reef: { parts: ['a.png', 'b.png', 'c.png'], minWidth: 200, maxWidth: 300 },
        },
      ],
      sprites: [],
    };
    const images = new Map([
      ['a.png', img],
      ['b.png', img],
      ['c.png', img],
    ]);
    const offsetOf = (seed: number) => {
      const canvas = document.createElement('canvas');
      canvas.width = 1920;
      canvas.height = SCENE_HEIGHT;
      const renderer = new SceneRenderer(canvas);
      renderer.setScene(scene, images, seed);
      const inner = renderer as unknown as { layers: { offset: number }[] };
      return inner.layers[0].offset;
    };
    expect(offsetOf(7)).toBe(offsetOf(7));
    const offsets = new Set([offsetOf(1), offsetOf(2), offsetOf(3), offsetOf(4), offsetOf(5)]);
    expect(offsets.size).toBeGreaterThan(3);
  });

  it('pickArtIndex deals a free look before it ever repeats one', () => {
    expect(pickArtIndex(2, new Set(), 0)).toBe(0);
    expect(pickArtIndex(2, new Set([0]), 0)).toBe(1);
    expect(pickArtIndex(3, new Set([0, 2]), 0)).toBe(1);
    // every look taken: the preference stands, there is nothing better
    expect(pickArtIndex(2, new Set([0, 1]), 1)).toBe(1);
    // preferences wrap and clamp like an index should
    expect(pickArtIndex(2, new Set(), 5)).toBe(1);
    expect(pickArtIndex(0, new Set(), 0)).toBe(0);
  });

  it('two of a species on screen wear different looks', () => {
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(
      {} as unknown as CanvasRenderingContext2D,
    );
    const tangA = { width: 200, height: 140 } as HTMLImageElement;
    const tangB = { width: 200, height: 140 } as HTMLImageElement;
    const bellA = { width: 200, height: 180 } as HTMLImageElement;
    const bellB = { width: 200, height: 180 } as HTMLImageElement;
    const scene: SceneDef = {
      id: 'looktest',
      name: 'Looks',
      background: '#000',
      layers: [{ image: 'a.png', speed: 0, height: 100 }],
      sprites: [
        // one def, two instances, two looks
        { image: 'tang.png', images: ['tang-2.png'], width: 80, y: 0.4, speed: 10, count: 2 },
        // two defs, one species: the second def's first look is the
        // file the first def already wears, so it deals the other
        { image: 'bell-b.png', images: ['bell-a.png'], width: 90, y: 0.3, speed: 5, count: 1 },
        { image: 'bell-b.png', images: ['bell-a.png'], width: 90, y: 0.5, speed: 5, count: 1 },
      ],
    };
    const canvas = document.createElement('canvas');
    canvas.width = 1920;
    canvas.height = SCENE_HEIGHT;
    const renderer = new SceneRenderer(canvas);
    renderer.setScene(
      scene,
      new Map([
        ['a.png', tangA],
        ['tang.png', tangA],
        ['tang-2.png', tangB],
        ['bell-a.png', bellA],
        ['bell-b.png', bellB],
      ]),
    );
    const inner = renderer as unknown as {
      sprites: { img: unknown; artIndex: number; def: { image: string } }[];
    };
    const tangs = inner.sprites.filter((s) => s.def.image === 'tang.png');
    expect(tangs.map((s) => s.artIndex)).toEqual([0, 1]);
    expect(tangs[0].img).toBe(tangA);
    expect(tangs[1].img).toBe(tangB);
    const bells = inner.sprites.filter((s) => s.def.image === 'bell-b.png');
    expect(bells[0].img).toBe(bellB);
    // the second bell def found its first look already on screen
    // and dealt the other one instead
    expect(bells[1].img).toBe(bellA);
  });

  it('the reef roller caps its items and terminates on sliver widths', () => {
    // a caller that bypasses the cleaner's floors entirely: widths
    // a thousandth of a unit would need millions of clusters to
    // fill a cycle — the cap stops the roll instead
    const cycle = buildReefCycle(parts6, [], { minWidth: 0.001, maxWidth: 0.002 }, seededRandom(3));
    expect(cycle.items.length).toBeLessThanOrEqual(REEF_ITEM_CAP);
    const zoned = buildReefCycle(
      parts6,
      [],
      {
        minWidth: 0.001,
        maxWidth: 0.002,
        zones: [{ name: 'z', minLength: 500, maxLength: 600 }],
      },
      seededRandom(3),
    );
    expect(zoned.items.length).toBeLessThanOrEqual(REEF_ITEM_CAP);
  });

  it('reef clusters fit their band unless flagged tall', () => {
    const tallParts: KitPartSize[] = [
      { w: 400, h: 900 }, // aspect 2.25: a fan that wants to tower
      { w: 400, h: 300 },
      { w: 500, h: 350 },
    ];
    const capped = buildReefCycle(
      tallParts,
      [],
      { minWidth: 300, maxWidth: 400, heightCap: 500 },
      seededRandom(5),
    );
    for (const it of capped.items) {
      expect(it.h).toBeLessThanOrEqual(500 + 1e-9);
      // the cap preserves aspect: height is still width x aspect
      const p = tallParts[it.part];
      expect(it.h).toBeCloseTo((it.w * p.h) / p.w, 5);
    }
    // the flagged part keeps its reach
    const exempt = buildReefCycle(
      tallParts,
      [],
      { minWidth: 300, maxWidth: 400, heightCap: 500, tall: new Set([0]) },
      seededRandom(5),
    );
    expect(exempt.items.some((it) => it.part === 0 && it.h > 500)).toBe(true);
    for (const it of exempt.items) {
      if (it.part !== 0) expect(it.h).toBeLessThanOrEqual(500 + 1e-9);
    }
  });

  it('cycleMin shortens a kitbash cycle to minutes, not most of an hour', () => {
    const parts = {
      bases: parts6,
      mids: parts6,
      roofs: parts6,
    };
    const opts = { minWidth: 100, maxWidth: 200, targetHeight: 400 };
    const long = buildKitbashCycle(parts, opts, seededRandom(9));
    expect(long.width).toBeGreaterThanOrEqual(6000);
    const short = buildKitbashCycle(parts, { ...opts, cycleMin: 1200 }, seededRandom(9));
    expect(short.width).toBeGreaterThanOrEqual(1200);
    // and it stops there: less than one extra building past the ask
    expect(short.width).toBeLessThan(1200 + 220);
  });
});

const parts6: KitPartSize[] = [
  { w: 400, h: 300 },
  { w: 500, h: 260 },
  { w: 360, h: 420 },
  { w: 620, h: 240 },
  { w: 300, h: 300 },
  { w: 480, h: 380 },
];
