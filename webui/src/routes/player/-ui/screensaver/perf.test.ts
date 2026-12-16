/**
 * the performance pass: the caches must rebuild exactly when what they
 * hold changes (a resize, a new scene, the holiday, the hour), and the
 * pacer must hold a steady 30 and step the density down only when a
 * device can't keep up.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import { SceneRenderer } from './engine';
import { DENSITY_STEPS, FramePacer, FrameStats, PACE_WINDOW_MS, percentile } from './frame-stats';
import { clearGlowSprites, glowSprite, glowSpriteSize, hexAlpha, Journey } from './journey';
import { SCENE_HEIGHT, type SceneDef } from './scenes';

afterEach(() => {
  vi.restoreAllMocks();
  clearGlowSprites();
});

/** a 2d context that records what it's asked to do */
function recorder(canvas?: HTMLCanvasElement) {
  const calls: { op: string; args: unknown[] }[] = [];
  const state = {
    canvas,
    globalAlpha: 1,
    fillStyle: '' as unknown,
    font: '400 31px system-ui',
    textAlign: 'start',
    textBaseline: 'alphabetic',
    shadowColor: '',
    shadowBlur: 0,
    shadowOffsetX: 0,
  };
  const log =
    (op: string, ret?: unknown) =>
    (...args: unknown[]) => {
      calls.push({ op, args });
      return ret;
    };
  const ctx = new Proxy(state as Record<string, unknown>, {
    get(o, k: string) {
      if (k in o) return o[k];
      if (k === 'createLinearGradient' || k === 'createRadialGradient')
        return log(k, { addColorStop: () => undefined });
      if (k === 'getTransform') return () => ({ a: 0.75, b: 0, c: 0, d: 0.75, e: 0, f: 0 });
      if (k === 'measureText') return () => ({ width: 200 });
      return log(k);
    },
    set(o, k: string, v) {
      if (k === 'globalAlpha') calls.push({ op: 'alpha', args: [v] });
      if (k === 'shadowBlur') calls.push({ op: 'shadowBlur', args: [v] });
      o[k] = v;
      return true;
    },
  });
  return { ctx: ctx as unknown as CanvasRenderingContext2D, calls };
}

/** every canvas the code makes for itself gets a recording context */
function mockOffscreen() {
  const made: ReturnType<typeof recorder>[] = [];
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(
    function (this: HTMLCanvasElement) {
      const r = recorder(this);
      made.push(r);
      return r.ctx as never;
    },
  );
  return made;
}

describe('frame pacer', () => {
  const run = (p: FramePacer, from: number, gap: number, ms: number) => {
    let drawn = 0;
    for (let t = from; t < from + ms; t += gap) if (p.shouldDraw(t)) drawn++;
    return drawn;
  };

  it('keeps the full rate on a device that nearly holds 60', () => {
    const p = new FramePacer();
    p.reset(1);
    run(p, 1, 20, 3 * PACE_WINDOW_MS);
    expect(p.divisor).toBe(1);
  });

  it('keeps the full rate on a device that holds 60', () => {
    const p = new FramePacer();
    p.reset(1);
    expect(run(p, 1, 1000 / 60, 3 * PACE_WINDOW_MS)).toBeGreaterThan(300);
    expect(p.divisor).toBe(1);
    expect(p.density).toBe(DENSITY_STEPS[0]);
  });

  it('drops to an even 30 when frames miss the 60 budget, skipping early callbacks', () => {
    const p = new FramePacer();
    p.reset(1);
    run(p, 1, 30, PACE_WINDOW_MS + 100);
    expect(p.divisor).toBe(2);
    expect(p.density).toBe(DENSITY_STEPS[0]);
    const t = 10_000;
    expect(p.shouldDraw(t)).toBe(true);
    // the next vsync is too early at the half rate; the one after draws
    expect(p.shouldDraw(t + 1000 / 60)).toBe(false);
    expect(p.shouldDraw(t + 2000 / 60)).toBe(true);
  });

  it('keeps the density when the script itself is what makes 30 slip', () => {
    const steps: number[] = [];
    const p = new FramePacer((d) => steps.push(d));
    p.reset(1);
    run(p, 1, 30, PACE_WINDOW_MS + 100);
    for (let t = 3000; t < 3000 + 3 * PACE_WINDOW_MS; t += 50) if (p.shouldDraw(t)) p.drew(45);
    expect(p.divisor).toBe(2);
    expect(steps).toEqual([]);
  });

  it('steps the density down one rung per window when even 30 slips, never past the floor', () => {
    const steps: number[] = [];
    const p = new FramePacer((d) => steps.push(d));
    p.reset(1);
    run(p, 1, 30, PACE_WINDOW_MS + 100);
    expect(p.divisor).toBe(2);
    run(p, 3000, 50, PACE_WINDOW_MS + 100);
    expect(steps).toEqual([DENSITY_STEPS[1]]);
    run(p, 6000, 50, 10 * PACE_WINDOW_MS);
    expect(steps).toEqual(DENSITY_STEPS.slice(1));
    expect(p.density).toBe(DENSITY_STEPS[DENSITY_STEPS.length - 1]);
  });

  it('holds the density while a steady 30 keeps up', () => {
    const steps: number[] = [];
    const p = new FramePacer((d) => steps.push(d));
    p.reset(1);
    run(p, 1, 30, PACE_WINDOW_MS + 100);
    run(p, 3000, 1000 / 60, 5 * PACE_WINDOW_MS);
    expect(p.divisor).toBe(2);
    expect(steps).toEqual([]);
  });
});

describe('frame stats readout', () => {
  it('splits a frame by section and reports frame times', () => {
    let now = 0;
    const s = new FrameStats(240, () => now);
    for (let f = 0; f < 4; f++) {
      now = f * 20;
      s.begin();
      now += 3;
      s.mark('sky');
      now += 5;
      s.mark('road');
      now += 1;
      s.end();
    }
    expect(percentile(s.frames, 0.5)).toBe(20);
    expect(percentile(s.draws, 0.5)).toBe(9);
    const text = s.report();
    expect(text).toContain('50 fps');
    expect(text.indexOf('road')).toBeLessThan(text.indexOf('sky'));
    expect(text).toMatch(/5\.00\s+road/);
    // the split starts over after each report
    expect(s.sections.size).toBe(0);
  });
});

describe('glow sprites', () => {
  it('reads a hex colour alpha and buckets the sprite size', () => {
    expect(hexAlpha('#ffaa00')).toBe(1);
    expect(hexAlpha('#ffaa0080')).toBeCloseTo(128 / 255);
    expect(hexAlpha('rgba(1,2,3,0.5)')).toBeNaN();
    expect(glowSpriteSize(3)).toBe(16);
    expect(glowSpriteSize(40)).toBe(128);
    expect(glowSpriteSize(5000)).toBe(512);
  });

  it('draws a glow as one sprite blit with its alpha on globalAlpha, and reuses the sprite', () => {
    mockOffscreen();
    const { ctx, calls } = recorder();
    const world = new Journey(ctx, new Map(), 1);
    ctx.globalAlpha = 0.5;
    world.glow(100, 200, 40, '#ffd5868b');
    world.glow(10, 20, 40, '#ffd58622');
    const draws = calls.filter((c) => c.op === 'drawImage');
    expect(draws).toHaveLength(2);
    expect(draws[0].args[0]).toBe(draws[1].args[0]);
    expect(draws[0].args.slice(1)).toEqual([60, 160, 80, 80]);
    const alphas = calls.filter((c) => c.op === 'alpha').map((c) => c.args[0] as number);
    expect(alphas[1]).toBeCloseTo(0.5 * (0x8b / 255));
    expect(ctx.globalAlpha).toBe(0.5);
    expect(calls.some((c) => c.op === 'createRadialGradient')).toBe(false);
    expect(glowSprite('#ffd586', 128)).toBe(draws[0].args[0]);
    expect(glowSprite('#ffd586', 16)).not.toBe(draws[0].args[0]);
  });

  it('falls back to a live gradient for a colour it cannot split', () => {
    mockOffscreen();
    const { ctx, calls } = recorder();
    new Journey(ctx, new Map(), 1).glow(0, 0, 10, 'rgba(255,0,0,0.5)');
    expect(calls.some((c) => c.op === 'createRadialGradient')).toBe(true);
  });
});

describe('city sky cache', () => {
  const setup = () => {
    const made = mockOffscreen();
    const target = document.createElement('canvas');
    target.width = 1440;
    target.height = 810;
    const { ctx, calls } = recorder(target);
    const world = new Journey(ctx, new Map(), 1);
    const painted = vi.spyOn(world, 'paintSky');
    const sky = (w: number, hour: number, h: 'halloween' | null = null) =>
      (world as unknown as { sky: (...a: unknown[]) => void }).sky(w, hour, 0.28, h);
    return { world, target, calls, painted, sky, made };
  };

  it('paints once and blits while nothing it holds changes', () => {
    const { calls, painted, sky } = setup();
    sky(1920, 21);
    sky(1920, 21 + 1 / 3600);
    sky(1920, 21 + 2 / 3600);
    expect(painted).toHaveBeenCalledTimes(1);
    expect(calls.filter((c) => c.op === 'drawImage')).toHaveLength(3);
    // the cached paint saw the hour on its 5 s step, not the live one
    expect(painted.mock.calls[0][1]).toBe(21);
  });

  it('repaints on a resize, a holiday change and the next 5 s step', () => {
    const { target, painted, sky } = setup();
    sky(1920, 21);
    target.width = 1200;
    sky(1920, 21);
    expect(painted).toHaveBeenCalledTimes(2);
    sky(1920, 21, 'halloween');
    expect(painted).toHaveBeenCalledTimes(3);
    sky(1920, 21 + 6 / 3600, 'halloween');
    expect(painted).toHaveBeenCalledTimes(4);
    sky(2400, 21 + 6 / 3600, 'halloween');
    expect(painted).toHaveBeenCalledTimes(5);
  });

  it('paints live when the context is a stand-in with no canvas', () => {
    const { ctx, calls } = recorder();
    const world = new Journey(ctx, new Map(), 1);
    const painted = vi.spyOn(world, 'paintSky');
    for (let i = 0; i < 3; i++)
      (world as unknown as { sky: (...a: unknown[]) => void }).sky(1920, 21, 0.28, null);
    expect(painted).toHaveBeenCalledTimes(3);
    expect(calls.some((c) => c.op === 'drawImage')).toBe(false);
  });
});

describe('find caption shadow', () => {
  it('blurs each caption once into a sprite and never sets a live shadowBlur', () => {
    const made = mockOffscreen();
    const target = document.createElement('canvas');
    const { ctx, calls } = recorder(target);
    const world = new Journey(ctx, new Map(), 1);
    world.shadowedText('Find: a kite', 48, 76, 1820);
    world.shadowedText('Find: a kite', 48, 76, 1820);
    expect(made.filter((m) => m.calls.some((c) => c.op === 'fillText'))).toHaveLength(1);
    world.shadowedText('Find: a lantern', 48, 76, 1820);
    expect(made.filter((m) => m.calls.some((c) => c.op === 'fillText'))).toHaveLength(2);
    expect(calls.filter((c) => c.op === 'fillText')).toHaveLength(3);
    expect(calls.some((c) => c.op === 'shadowBlur')).toBe(false);
    // the sprite holds the blur at the same 6 device pixels
    expect(made[made.length - 1].calls.some((c) => c.op === 'fillText')).toBe(true);
  });
});

describe('ovals', () => {
  it('fill as a rounded rect with the half-axes as corners', () => {
    const { ctx, calls } = recorder();
    new Journey(ctx, new Map(), 1).oval(10, 20, 6, 2, '#fff');
    const rr = calls.find((c) => c.op === 'roundRect');
    expect(rr?.args).toEqual([4, 18, 12, 4, [{ x: 6, y: 2 }]]);
    expect(calls.some((c) => c.op === 'ellipse')).toBe(false);
  });
});

describe('renderer caches', () => {
  const scene = (background: string): SceneDef => ({
    id: 'test',
    name: 'Test',
    background,
    sky: { from: '#000010', to: '#101030' },
    clock: true,
    layers: [],
    sprites: [],
  });
  const make = () => {
    const made = mockOffscreen();
    const canvas = document.createElement('canvas');
    canvas.width = 1440;
    canvas.height = 810;
    const r = new SceneRenderer(canvas);
    const skyPaints = () =>
      made.reduce(
        (n, m) =>
          n +
          m.calls.filter((c) => c.op === 'createLinearGradient' && m.ctx.canvas !== canvas).length,
        0,
      );
    return { r, canvas, skyPaints };
  };

  it('paints the backdrop once, and again on a resize or a new scene', () => {
    const { r, canvas, skyPaints } = make();
    r.setScene(scene('#000'), new Map());
    r.renderStill();
    r.renderStill();
    expect(skyPaints()).toBe(1);
    canvas.width = 1200;
    r.renderStill();
    expect(skyPaints()).toBe(2);
    r.setScene(scene('#111'), new Map());
    r.renderStill();
    expect(skyPaints()).toBe(3);
  });

  it('formats the clock once a minute, not every frame', () => {
    const { r } = make();
    const fmt = vi.spyOn(Date.prototype, 'toLocaleTimeString');
    r.setScene(scene('#000'), new Map());
    for (let i = 0; i < 5; i++) r.renderStill();
    expect(fmt).toHaveBeenCalledTimes(1);
  });

  it('steps the canvas density down when the pacer gives up a rung', () => {
    const { r, canvas } = make();
    Object.defineProperty(canvas, 'clientWidth', { value: 960 });
    Object.defineProperty(canvas, 'clientHeight', { value: 540 });
    vi.spyOn(window, 'devicePixelRatio', 'get').mockReturnValue(2);
    r.resize();
    expect(canvas.width).toBe(960 * 1.5);
    const p = r.pacer;
    p.reset(1);
    for (let t = 1; t < 2100; t += 30) p.shouldDraw(t);
    for (let t = 3000; t < 5100; t += 50) p.shouldDraw(t);
    expect(canvas.width).toBe(960 * 1.25);
    expect(canvas.height).toBe(Math.round(540 * 1.25));
  });
});

it('keeps the scene height the pacer and caches assume', () => {
  expect(SCENE_HEIGHT).toBe(1080);
});

it('bakes sprites into ImageBitmaps where OffscreenCanvas exists, and frees them', () => {
  const bitmaps: { close: () => void; closed: boolean }[] = [];
  vi.stubGlobal(
    'OffscreenCanvas',
    class {
      constructor(
        public width: number,
        public height: number,
      ) {}
      getContext() {
        return recorder().ctx;
      }
      transferToImageBitmap() {
        const b = {
          closed: false,
          close() {
            b.closed = true;
          },
        };
        bitmaps.push(b);
        return b;
      }
    },
  );
  try {
    const { ctx, calls } = recorder();
    new Journey(ctx, new Map(), 1).glow(0, 0, 20, '#ffffff80');
    expect(bitmaps).toHaveLength(1);
    expect(calls.find((c) => c.op === 'drawImage')?.args[0]).toBe(bitmaps[0]);
    clearGlowSprites();
    expect(bitmaps[0].closed).toBe(true);
  } finally {
    vi.unstubAllGlobals();
  }
});

describe('off-screen culling', () => {
  const counting = () => {
    const { ctx, calls } = recorder();
    return { world: new Journey(ctx, new Map(), 1), calls };
  };

  it('skips bay ripples outside the bay clip and keeps the ones inside it', () => {
    const { world, calls } = counting();
    // the bay ends 100 units into the screen: only the ripples there can show
    const x = 100 - 435 - (plan.block - plan.buffer);
    world.bay(x, true, 1920);
    const strokes = calls.filter((c) => c.op === 'stroke').length;
    expect(strokes).toBeGreaterThan(0);
    expect(strokes).toBeLessThan(80);
    const { world: open, calls: all } = counting();
    open.bay(0, true, 1920);
    expect(all.filter((c) => c.op === 'stroke').length).toBeGreaterThan(200);
  });

  it('draws only the fence posts on screen', () => {
    const { world, calls } = counting();
    world.farm(1820, 1920, 3);
    const posts = calls.filter(
      (c) => c.op === 'fillRect' && c.args[1] === 894 && c.args[2] === 8 && c.args[3] === 56,
    );
    expect(posts.map((c) => c.args[0])).toEqual([1820, 1910]);
  });
});
