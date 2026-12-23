import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { MilkdropEngine } from './engine';

import { Milkdrop, presetTitle, type MilkdropFrame } from './milkdrop';
import { Program } from './program';

const settle = () => vi.advanceTimersByTimeAsync(0);

function fakeEngine(over: Partial<MilkdropEngine> = {}, packs: string[][] = []) {
  const loaded: [string, number][] = [];
  const heard: number[][] = [];
  const spent: number[] = [];
  const engine: MilkdropEngine & Record<string, unknown> = {
    canvas: Object.assign(document.createElement('canvas'), { width: 1280, height: 720 }),
    names: () => ['a', 'b', 'c', 'd'],
    more: () => {
      const pack = packs.shift();
      return pack ? Promise.resolve(pack) : null;
    },
    load: vi.fn(async (name: string, blend: number) => {
      loaded.push([name, blend]);
    }),
    render: vi.fn((samples: Uint8Array, s: number) => {
      heard.push([...samples]);
      spent.push(s);
    }),
    resize: vi.fn((w: number, h: number) => {
      engine.canvas.width = w;
      engine.canvas.height = h;
    }),
    lost: () => false,
    dispose: vi.fn(),
    ...over,
  };
  return { engine, loaded, heard, spent };
}

const frame = (over: Partial<MilkdropFrame> = {}): MilkdropFrame => ({
  wave: new Uint8Array(64).fill(128) as MilkdropFrame['wave'],
  waveFull: null,
  dt: 1 / 60,
  idle: false,
  onset: false,
  q: 1,
  title: 'One',
  ...over,
});

function setup(engine: MilkdropEngine | Error) {
  const create = vi.fn(async () => {
    if (engine instanceof Error) throw engine;
    return engine;
  });
  const m = new Milkdrop({ create, random: () => 0 });
  const drawn: number[] = [];
  const ctx = {
    save: () => undefined,
    restore: () => undefined,
    globalAlpha: 1,
    drawImage() {
      drawn.push(this.globalAlpha);
    },
  };
  const under = vi.fn();
  const paint = (over: Partial<MilkdropFrame> = {}, times = 1, w = 1920, h = 1080) => {
    for (let i = 0; i < times; i++)
      m.paint(ctx as unknown as CanvasRenderingContext2D, w, h, frame(over), under);
  };
  return { m, create, under, drawn, paint };
}

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers();
});
afterEach(() => vi.useRealTimers());

describe('which preset comes next', () => {
  it('goes back over what was shown, then forward again', () => {
    const p = new Program(() => 0);
    p.add(['a', 'b', 'c', 'd']);
    const shown = [p.next(), p.next(), p.next()];
    expect(new Set(shown).size).toBe(3);
    expect(p.previous()).toBe(shown[1]);
    expect(p.previous()).toBe(shown[0]);
    expect(p.previous()).toBe('');
    expect(p.next()).toBe(shown[1]);
    expect(p.current).toBe(shown[1]);
  });

  it('never repeats the one showing, and stays inside the favourites', () => {
    const p = new Program(() => 0.999);
    p.add(['a', 'b', 'c', 'd']);
    let last = '';
    for (let i = 0; i < 30; i++) {
      const name = p.next(['a', 'c', 'gone']);
      expect(['a', 'c']).toContain(name);
      expect(name).not.toBe(last);
      last = name;
    }
    // favourites none of which are here: everything
    expect(p.next(['gone'])).toBeTruthy();
  });

  it('leaves out a broken one, going back too', () => {
    const p = new Program(() => 0);
    p.add(['a', 'b']);
    p.go('a');
    p.go('b');
    p.drop('a');
    expect(p.previous()).toBe('');
    p.add(['a', 'Flexi + Martin - astral projection']);
    expect(p.count).toBe(1);
  });
});

describe('milkdrop as a visual', () => {
  it('shows what is under it until it is ready, then fades in', async () => {
    const { engine, loaded } = fakeEngine();
    const { m, under, drawn, paint } = setup(engine);
    paint();
    expect(under).toHaveBeenCalledTimes(1);
    expect(m.getState().status).toBe('loading');
    await settle();
    expect(m.getState()).toMatchObject({ status: 'on', name: 'a' });
    expect(loaded).toEqual([['a', 0]]);
    paint({}, 90);
    expect(drawn[0]).toBeLessThan(0.1);
    expect(drawn.at(-1)).toBe(1);
    const before = under.mock.calls.length;
    paint({}, 5);
    expect(under).toHaveBeenCalledTimes(before);
  });

  it('plays the newest sound, and half of it when less motion was asked for', async () => {
    const { engine, heard, spent } = fakeEngine();
    const { paint } = setup(engine);
    paint();
    await settle();
    const full = new Uint8Array(2048).fill(10);
    full.fill(228, 1024);
    paint({ waveFull: full });
    expect(new Set(heard.at(-1))).toEqual(new Set([228]));
    paint({ waveFull: full, calm: true });
    expect(new Set(heard.at(-1))).toEqual(new Set([178]));
    expect(spent.at(-1)! / spent.at(-2)!).toBeLessThan(0.5);
    // nothing playing: the 64 samples of the quiet wave, stretched
    const wave = new Uint8Array(64).map((_, i) => i * 2) as MilkdropFrame['wave'];
    paint({ wave, idle: true });
    expect(heard.at(-1)).toHaveLength(1024);
    expect(heard.at(-1)![8]).toBe(1);
    expect(heard.at(-1)!.at(-1)).toBe(126);
  });

  it('changes on the beat once the time is up, and stays put while paused', async () => {
    const { engine, loaded } = fakeEngine();
    const { m, paint } = setup(engine);
    m.setEvery(15);
    paint();
    await settle();
    paint({ dt: 0.1, idle: true }, 400);
    expect(loaded).toHaveLength(1);
    paint({ dt: 0.1 }, 152);
    expect(loaded).toHaveLength(1);
    paint({ dt: 0.1, onset: true });
    expect(loaded).toHaveLength(2);
    expect(loaded[1][1]).toBeGreaterThan(1);
    await settle();
    // no beat comes: it changes anyway a little later
    paint({ dt: 0.1 }, 190);
    expect(loaded).toHaveLength(3);
    m.setEvery(0);
    await settle();
    paint({ dt: 0.1, onset: true }, 900);
    expect(loaded).toHaveLength(3);
  });

  it('can change with each song', async () => {
    const { engine, loaded } = fakeEngine();
    const { m, paint } = setup(engine);
    m.setEvery('song');
    paint();
    await settle();
    paint({ dt: 0.1 }, 900);
    expect(loaded).toHaveLength(1);
    paint({ title: 'Two' }, 3);
    await settle();
    expect(loaded).toHaveLength(2);
  });

  it('skips a preset that breaks and gives up after a few in a row', async () => {
    const { engine, loaded } = fakeEngine();
    (engine.render as ReturnType<typeof vi.fn>).mockImplementationOnce(() => {
      throw new Error('trap');
    });
    const { m, under, paint } = setup(engine);
    paint();
    await settle();
    paint();
    // the frames until the next one is there don't count against it
    paint({}, 3);
    await settle();
    expect(m.getState().status).toBe('on');
    expect(loaded.map((l) => l[0])).toEqual(['a', 'b']);
    engine.load = () => Promise.reject(new Error('nope'));
    (engine.render as ReturnType<typeof vi.fn>).mockImplementation(() => {
      throw new Error('trap');
    });
    for (let i = 0; i < 8; i++) {
      paint();
      await settle();
    }
    expect(m.getState().status).toBe('failed');
    expect(engine.dispose).toHaveBeenCalled();
    under.mockClear();
    paint({}, 4);
    expect(under).toHaveBeenCalledTimes(4);
  });

  it('waits for the next preset however long the broken one keeps failing', async () => {
    const { engine } = fakeEngine();
    const { m, paint } = setup(engine);
    paint();
    await settle();
    let arrive: () => void = () => undefined;
    engine.load = () => new Promise<void>((r) => (arrive = r));
    const render = engine.render as ReturnType<typeof vi.fn>;
    render.mockImplementation(() => {
      throw new Error('trap');
    });
    paint({}, 30);
    expect(m.getState().status).toBe('on');
    render.mockImplementation(() => undefined);
    arrive();
    await settle();
    expect(m.getState()).toMatchObject({ status: 'on', name: 'b' });
  });

  it('stays out of the way where there is no webgl, and tries again later', async () => {
    const { m, create, under, paint } = setup(new Error('no webgl2'));
    paint();
    await settle();
    expect(m.getState().status).toBe('failed');
    paint({}, 5);
    expect(create).toHaveBeenCalledTimes(1);
    expect(under).toHaveBeenCalledTimes(6);
    await vi.advanceTimersByTimeAsync(40_000);
    paint();
    expect(create).toHaveBeenCalledTimes(2);
  });

  it('gives the graphics memory back when nobody looks, and comes back with the same one', async () => {
    const { engine, loaded } = fakeEngine();
    const { m, create, paint } = setup(engine);
    paint();
    await settle();
    m.next();
    await settle();
    expect(m.getState().name).toBe('b');
    await vi.advanceTimersByTimeAsync(40_000);
    expect(engine.dispose).toHaveBeenCalledTimes(1);
    expect(m.getState().status).toBe('off');
    paint();
    await settle();
    expect(create).toHaveBeenCalledTimes(2);
    expect(loaded.at(-1)).toEqual(['b', 0]);
  });

  it('drops an engine that arrives after it was let go', async () => {
    const { engine } = fakeEngine();
    let give: (e: MilkdropEngine) => void = () => undefined;
    const m = new Milkdrop({ create: () => new Promise((r) => (give = r)) });
    const ctx = {} as CanvasRenderingContext2D;
    m.paint(ctx, 100, 100, frame(), () => undefined);
    (m as unknown as { letGo(): void }).letGo();
    give(engine);
    await settle();
    expect(engine.dispose).toHaveBeenCalledTimes(1);
    expect(m.getState().status).toBe('off');
  });

  it('starts over when the graphics card takes it away, but not forever', async () => {
    let lost = false;
    const { engine } = fakeEngine({ lost: () => lost });
    const { m, create, paint } = setup(engine);
    for (let i = 0; i < 3; i++) {
      lost = false;
      paint();
      await settle();
      lost = true;
      paint();
    }
    expect(create).toHaveBeenCalledTimes(3);
    expect(m.getState().status).toBe('failed');
  });

  it('draws smaller on a machine that cannot keep up, and no more than sixty a second', async () => {
    const { engine } = fakeEngine();
    const { paint } = setup(engine);
    paint();
    await settle();
    paint();
    expect(engine.canvas.width).toBe(1280);
    expect(engine.canvas.height).toBe(720);
    paint({ dt: 0.08 }, 60);
    expect(engine.canvas.width).toBeLessThan(1280);
    paint({ dt: 0.08 }, 600);
    expect(engine.canvas.width).toBe(480);
    const render = engine.render as ReturnType<typeof vi.fn>;
    render.mockClear();
    paint({ dt: 1 / 144 }, 144);
    expect(render.mock.calls.length).toBeLessThanOrEqual(75);
    expect(render.mock.calls.length).toBeGreaterThan(45);
    const seconds = render.mock.calls.reduce((sum, c) => sum + (c[1] as number), 0);
    expect(seconds).toBeCloseTo(1, 1);
  });

  it('remembers favourites and can keep to them', async () => {
    const { engine } = fakeEngine({}, [['e', 'f']]);
    const { m, paint } = setup(engine);
    const told = vi.fn();
    m.subscribe(told);
    m.setOnlyFavourites(true);
    expect(m.getState().onlyFavourites).toBe(false);
    paint();
    await settle();
    m.toggleFavourite();
    m.next();
    await settle();
    m.toggleFavourite();
    m.setOnlyFavourites(true);
    expect(m.getState()).toMatchObject({ favourites: 2, onlyFavourites: true, favourite: true });
    const names = new Set<string>();
    for (let i = 0; i < 6; i++) {
      m.next();
      await settle();
      names.add(m.getState().name);
    }
    expect(names).toEqual(new Set(['a', 'b']));
    expect(told).toHaveBeenCalled();
    const again = new Milkdrop({ create: async () => engine });
    expect(again.getState()).toMatchObject({ favourites: 2, onlyFavourites: true });
    // the last favourite gone: back to all of them
    m.toggleFavourite();
    m.next();
    await settle();
    m.toggleFavourite();
    expect(m.getState().onlyFavourites).toBe(false);
  });

  it('comes back to a preset from a later pack', async () => {
    localStorage.setItem('ss-milkdrop', JSON.stringify({ last: 'f', every: 7, favourites: 'x' }));
    const { engine } = fakeEngine({}, [['e'], ['f']]);
    const { m, paint } = setup(engine);
    expect(m.getState()).toMatchObject({ every: 30, favourites: 0 });
    paint();
    await settle();
    expect(m.getState().name).toBe('f');
  });

  it('cleans up the names a little', () => {
    expect(presetTitle('_Geiss - Desert Rose 2')).toBe('Geiss - Desert Rose 2');
    expect(presetTitle('$$$ Royal - Mashup (197)')).toBe('Royal - Mashup (197)');
    expect(presetTitle('_')).toBe('_');
  });
});
