/**
 * the performance pass: the caches must rebuild exactly when what they
 * hold changes (a resize, a new scene, the holiday, the hour), and the
 * pacer must hold a steady 30 and step the density down only when a
 * device can't keep up.
 */
import { afterEach, describe, expect, it, vi } from 'vitest';

import plan from '../../../../../static/screensaver/journey.json';
import { SceneRenderer } from './engine';
import {
  DENSITY_STEPS,
  FramePacer,
  FrameStats,
  PACE_WINDOW_MS,
  percentile,
  REPROBE_MS,
} from './frame-stats';
import { clearGlowSprites, glowSprite, glowSpriteSize, hexAlpha, Journey } from './journey';
import { SCENE_HEIGHT, type SceneDef } from './scenes';

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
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

/** a stand-in OffscreenCanvas whose bitmaps record being closed */
function stubOffscreen() {
  const bitmaps: { closed: boolean; close: () => void }[] = [];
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
  return bitmaps;
}

/**
 * a display refreshing at hz, and a page whose drawn frame keeps the
 * main thread busy frameMs (workMs of it script): callbacks land on
 * vsync ticks, a drawn frame holds the next one back until it's done,
 * a skipped one costs nothing. returns the gaps between drawn frames.
 */
function sim(
  p: FramePacer,
  o: {
    hz: number;
    frameMs: number | ((i: number) => number);
    workMs: number;
    from: number;
    ms: number;
  },
) {
  const v = 1000 / o.hz;
  const gaps: number[] = [];
  let t = Math.ceil(o.from / v) * v;
  let last = 0;
  let i = 0;
  while (t < o.from + o.ms) {
    if (p.shouldDraw(t)) {
      if (last) gaps.push(t - last);
      last = t;
      p.drew(o.workMs);
      const busy = typeof o.frameMs === 'number' ? o.frameMs : o.frameMs(i);
      i++;
      t += Math.max(1, Math.ceil(busy / v)) * v;
    } else t += v;
  }
  return { gaps, end: t };
}

describe('frame pacer', () => {
  const fresh = (steps: number[] = []) => {
    const p = new FramePacer((d) => steps.push(d));
    p.reset(0);
    return p;
  };

  for (const hz of [60, 50, 75, 25, 24]) {
    it(`keeps every vsync and the density at ${hz} hz while frames fit`, () => {
      const steps: number[] = [];
      const p = fresh(steps);
      const v = 1000 / hz;
      const { gaps } = sim(p, { hz, frameMs: v * 0.7, workMs: v * 0.3, from: 0, ms: 6000 });
      expect(p.vsync).toBeCloseTo(v, 0);
      expect(p.divisor).toBe(1);
      expect(steps).toEqual([]);
      expect(percentile(gaps, 0.5)).toBeCloseTo(v, 0);
    });
  }

  for (const hz of [60, 50, 75, 120]) {
    it(`settles on an even half rate at ${hz} hz when frames run past a vsync, density kept`, () => {
      const steps: number[] = [];
      const p = fresh(steps);
      const v = 1000 / hz;
      sim(p, { hz, frameMs: v * 1.3, workMs: v * 0.5, from: 0, ms: 3 * PACE_WINDOW_MS });
      expect(p.divisor).toBe(2);
      const { gaps } = sim(p, { hz, frameMs: v * 1.3, workMs: v * 0.5, from: 7000, ms: 4000 });
      expect(new Set(gaps.map((g) => Math.round(g)))).toEqual(new Set([Math.round(2 * v)]));
      expect(steps).toEqual([]);
    });
  }

  for (const hz of [24, 25]) {
    it(`never halves a ${hz} hz display, and keeps its density on missed vsyncs`, () => {
      const steps: number[] = [];
      const p = fresh(steps);
      const v = 1000 / hz;
      sim(p, { hz, frameMs: v * 1.3, workMs: v * 0.3, from: 0, ms: 4 * PACE_WINDOW_MS });
      expect(p.divisor).toBe(1);
      expect(steps).toEqual([]);
    });
  }

  it('steps the density down one rung per window when the half rate slips on raster', () => {
    const steps: number[] = [];
    const p = fresh(steps);
    sim(p, { hz: 60, frameMs: 40, workMs: 8, from: 0, ms: PACE_WINDOW_MS + 300 });
    expect(p.divisor).toBe(2);
    sim(p, { hz: 60, frameMs: 40, workMs: 8, from: 3000, ms: 10 * PACE_WINDOW_MS });
    expect(steps).toEqual(DENSITY_STEPS.slice(1));
    expect(p.density).toBe(DENSITY_STEPS[DENSITY_STEPS.length - 1]);
  });

  it('keeps the density when the script itself is what makes the half rate slip', () => {
    const steps: number[] = [];
    const p = fresh(steps);
    sim(p, { hz: 60, frameMs: 45, workMs: 42, from: 0, ms: 4 * PACE_WINDOW_MS });
    expect(p.divisor).toBe(2);
    expect(steps).toEqual([]);
  });

  it('shrugs off a gc-like stall outside the draw', () => {
    const steps: number[] = [];
    const p = fresh(steps);
    const frameMs = (i: number) => (i % 12 === 5 ? 220 : 20);
    sim(p, { hz: 60, frameMs, workMs: 6, from: 0, ms: 6 * PACE_WINDOW_MS });
    expect(p.divisor).toBe(2);
    expect(steps).toEqual([]);
  });

  it('tries the full rate again once frames turn light, and keeps it if it holds', () => {
    const p = fresh();
    sim(p, { hz: 60, frameMs: 25, workMs: 6, from: 0, ms: 3 * PACE_WINDOW_MS });
    expect(p.divisor).toBe(2);
    sim(p, { hz: 60, frameMs: 10, workMs: 4, from: 6000, ms: REPROBE_MS + 3 * PACE_WINDOW_MS });
    expect(p.divisor).toBe(1);
  });

  it('goes back to the half rate when the re-probe misses', () => {
    const p = fresh();
    const seen: number[] = [];
    let t = 0;
    while (t < REPROBE_MS + 5 * PACE_WINDOW_MS) {
      t = sim(p, { hz: 60, frameMs: 25, workMs: 6, from: t, ms: 500 }).end;
      seen.push(p.divisor);
    }
    const first = seen.indexOf(2);
    const probe = seen.indexOf(1, first);
    expect(first).toBeGreaterThanOrEqual(0);
    // one full-rate window, no sooner than the re-probe interval
    expect(probe * 500).toBeGreaterThanOrEqual(REPROBE_MS);
    expect(seen.indexOf(2, probe)).toBeGreaterThan(probe);
    expect(seen[seen.length - 1]).toBe(2);
  });

  it('starts over at the full rate on a resume', () => {
    const p = fresh();
    sim(p, { hz: 60, frameMs: 25, workMs: 6, from: 0, ms: 3 * PACE_WINDOW_MS });
    expect(p.divisor).toBe(2);
    p.reset(10_000);
    expect(p.divisor).toBe(1);
    // the first callbacks after a reset only time the vsync
    expect(p.shouldDraw(10_000)).toBe(false);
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
    stubOffscreen();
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

  it('keeps live gradients where there is no OffscreenCanvas', () => {
    mockOffscreen();
    const { ctx, calls } = recorder();
    new Journey(ctx, new Map(), 1).glow(0, 0, 10, '#ff000080');
    expect(glowSprite('#ff0000', 16)).toBeNull();
    expect(calls.some((c) => c.op === 'createRadialGradient')).toBe(true);
    expect(calls.some((c) => c.op === 'drawImage')).toBe(false);
  });

  it('falls back to a live gradient for a colour it cannot split', () => {
    stubOffscreen();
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

  const sized = (dpr: number) => {
    const { r, canvas } = make();
    Object.defineProperty(canvas, 'clientWidth', { value: 960 });
    Object.defineProperty(canvas, 'clientHeight', { value: 540 });
    vi.spyOn(window, 'devicePixelRatio', 'get').mockReturnValue(dpr);
    r.resize();
    return { r, canvas };
  };

  it('steps the canvas density down when the pacer gives up a rung', () => {
    const { r, canvas } = sized(2);
    expect(canvas.width).toBe(960 * 1.5);
    r.pacer.reset(0);
    sim(r.pacer, { hz: 60, frameMs: 40, workMs: 8, from: 0, ms: 2 * PACE_WINDOW_MS + 500 });
    expect(r.pacer.density).toBe(1.25);
    expect(canvas.width).toBe(960 * 1.25);
    expect(canvas.height).toBe(Math.round(540 * 1.25));
  });

  it('tells the pacer the whole script share of a frame, step and draw together', () => {
    const { r } = make();
    r.setScene(scene('#000'), new Map());
    let now = 0;
    vi.spyOn(performance, 'now').mockImplementation(() => now);
    let tick: FrameRequestCallback = () => undefined;
    vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => {
      tick = cb;
      return 1;
    });
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    const internals = r as unknown as { step: (dt: number) => void; draw: () => void };
    const step = internals.step.bind(r);
    internals.step = (dt) => {
      now += 30; // a stall inside step: the script's, not the raster's
      step(dt);
    };
    internals.draw = () => {
      now += 5;
    };
    const drew = vi.spyOn(r.pacer, 'drew');
    r.start();
    for (let i = 1; i <= 8; i++) tick(i * (1000 / 60));
    expect(drew).toHaveBeenCalled();
    for (const [ms] of drew.mock.calls) expect(ms).toBe(35);
    r.stop();
  });

  it('leaves a screen at or under the new density alone', () => {
    const { r, canvas } = sized(1);
    expect(canvas.width).toBe(960);
    const resize = vi.spyOn(r, 'resize');
    r.pacer.reset(0);
    sim(r.pacer, { hz: 60, frameMs: 40, workMs: 8, from: 0, ms: 6 * PACE_WINDOW_MS });
    expect(r.pacer.density).toBe(1);
    expect(resize).not.toHaveBeenCalled();
    expect(canvas.width).toBe(960);
  });
});

it('keeps the scene height the pacer and caches assume', () => {
  expect(SCENE_HEIGHT).toBe(1080);
});

describe('bitmap release', () => {
  it('frees a glow sprite when the sprites are cleared', () => {
    const bitmaps = stubOffscreen();
    const { ctx, calls } = recorder();
    new Journey(ctx, new Map(), 1).glow(0, 0, 20, '#ffffff80');
    expect(bitmaps).toHaveLength(1);
    expect(calls.find((c) => c.op === 'drawImage')?.args[0]).toBe(bitmaps[0]);
    clearGlowSprites();
    expect(bitmaps[0].closed).toBe(true);
  });

  it('frees the old sky and caption when they rebake', () => {
    const bitmaps = stubOffscreen();
    const target = document.createElement('canvas');
    target.width = 1440;
    target.height = 810;
    const { ctx } = recorder(target);
    const world = new Journey(ctx, new Map(), 1);
    const sky = (hour: number) =>
      (world as unknown as { sky: (...a: unknown[]) => void }).sky(1920, hour, 0.28, null);
    sky(21);
    // the sky's own bitmap is the last made (its glows bake inside it)
    const first = bitmaps[bitmaps.length - 1];
    sky(21 + 10 / 3600);
    expect(first.closed).toBe(true);
    expect(bitmaps[bitmaps.length - 1].closed).toBe(false);
    world.shadowedText('Find: a kite', 48, 76, 1820);
    const caption = bitmaps[bitmaps.length - 1];
    world.shadowedText('Find: a lantern', 48, 76, 1820);
    expect(caption.closed).toBe(true);
  });

  it('stop and start let every baked bitmap go', () => {
    const bitmaps = stubOffscreen();
    mockOffscreen();
    vi.stubGlobal('requestAnimationFrame', () => 1);
    vi.stubGlobal('cancelAnimationFrame', () => undefined);
    const canvas = document.createElement('canvas');
    canvas.width = 1440;
    canvas.height = 810;
    const r = new SceneRenderer(canvas);
    const scene: SceneDef = {
      id: 'test',
      name: 'Test',
      background: '#000',
      sky: { from: '#000010', to: '#101030' },
      layers: [],
      sprites: [],
    };
    r.setScene(scene, new Map());
    const journey = (r as unknown as { journey: Journey }).journey;
    const bake = () => {
      r.renderStill();
      (journey as unknown as { sky: (...a: unknown[]) => void }).sky(1920, 21, 0.28, null);
      journey.shadowedText('Find: a kite', 48, 76, 1820);
      journey.glow(0, 0, 20, '#ffffff80');
    };
    bake();
    expect(bitmaps.length).toBeGreaterThanOrEqual(4);
    r.stop();
    expect(bitmaps.every((b) => b.closed)).toBe(true);
    bake();
    const second = bitmaps.filter((b) => !b.closed);
    expect(second.length).toBeGreaterThanOrEqual(4);
    r.start();
    expect(second.every((b) => b.closed)).toBe(true);
    r.stop();
  });
});

describe('off-screen culling', () => {
  /** the strokes a run drew, each as its polyline */
  const strokes = (calls: { op: string; args: unknown[] }[]) => {
    const out: number[][] = [];
    let pts: number[] = [];
    for (const c of calls) {
      if (c.op === 'beginPath') pts = [];
      if (c.op === 'moveTo' || c.op === 'lineTo')
        pts.push(c.args[0] as number, c.args[1] as number);
      if (c.op === 'stroke') out.push(pts);
    }
    return out;
  };
  const run = (cull: boolean, draw: (j: Journey) => void) => {
    const { ctx, calls } = recorder();
    const world = new Journey(ctx, new Map(), 1);
    world.cull = cull;
    world.time = 37.5;
    draw(world);
    return calls;
  };

  for (const x of [100 - 435 - (plan.block - plan.buffer), 1500, -2000]) {
    it(`draws exactly the bay ripples that can show (bay at ${x})`, () => {
      const w = 1920;
      const left = Math.max(0, x - 435),
        right = Math.min(w, x + plan.block - plan.buffer + 435);
      const key = (s: number[]) => s.join(',');
      const shown = (s: number[]) => {
        const xs = s.filter((_, i) => i % 2 === 0);
        // a ripple's stroke is under 3 units wide
        return Math.max(...xs) >= left - 2 && Math.min(...xs) <= right + 2;
      };
      const culled = new Set(strokes(run(true, (j) => j.bay(x, true, w))).map(key));
      const full = strokes(run(false, (j) => j.bay(x, true, w)));
      // every ripple that can show is still drawn, and culling adds nothing
      for (const s of full.filter(shown)) expect(culled.has(key(s))).toBe(true);
      const all = new Set(full.map(key));
      for (const k of culled) expect(all.has(k)).toBe(true);
      expect(culled.size).toBeLessThanOrEqual(full.length);
      // and with the bay mostly off screen, most of the work goes
      if (x < -4000) expect(culled.size).toBeLessThan(full.length / 3);
    });
  }

  it('draws exactly the fence posts and fireflies on screen', () => {
    const w = 1920;
    const pick = (calls: { op: string; args: unknown[] }[]) =>
      calls
        .filter((c) => c.op === 'fillRect' || c.op === 'drawImage')
        .map((c) => c.args.map((a) => (typeof a === 'number' ? a : 'img')).join(','));
    const onScreen = (row: string) => {
      const [x, , width] = row
        .split(',')
        .filter((v) => v !== 'img')
        .map(Number);
      return x + width >= 0 && x <= w;
    };
    const culled = pick(run(true, (j) => j.farm(1820, w, 3)));
    const full = pick(run(false, (j) => j.farm(1820, w, 3)));
    expect(full.length).toBeGreaterThan(culled.length);
    expect(culled.every((r) => full.includes(r))).toBe(true);
    expect(full.filter(onScreen).every((r) => culled.includes(r))).toBe(true);
  });
});
