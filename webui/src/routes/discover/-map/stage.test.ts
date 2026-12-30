import { afterEach, beforeEach, describe, expect, it, type Mock, vi } from 'vitest';

import type { StageEvents } from './stage';

import { toScreen } from './camera';
import { libraryScene } from './scene';
import { LIBRARY } from './scene.fixture';
import { Stage } from './stage';

const ROOM = { width: 1000, height: 600, left: 0, right: 0, top: 0, bottom: 0 };
const LOOK = {
  ink: '255, 255, 255',
  accent: '0, 200, 0',
  gold: '200, 200, 0',
  ground: '#000',
  light: false,
  font: 'x',
};
const scene = () => libraryScene(structuredClone(LIBRARY), 'near');

let written: string[] = [];
let stage: Stage;
let canvas: HTMLCanvasElement;
let events: { [K in keyof StageEvents]: Mock<StageEvents[K]> };

/** where somebody stands on the canvas right now */
const spot = (i: number) => {
  const { x, y } = scene().dots[i];
  const at = toScreen((stage as unknown as { cam: never }).cam, ROOM, x, y);
  return { clientX: at.x, clientY: at.y };
};
const zoom = () => (stage as unknown as { cam: { k: number } }).cam.k;
const point = (type: string, at: object, more: object = {}) =>
  canvas.dispatchEvent(
    new PointerEvent(type, { pointerId: 1, pointerType: 'mouse', bubbles: true, ...at, ...more }),
  );

beforeEach(() => {
  vi.useFakeTimers({
    toFake: [
      'setTimeout',
      'clearTimeout',
      'performance',
      'requestAnimationFrame',
      'cancelAnimationFrame',
    ],
  });
  written = [];
  const paper = new Proxy(
    {},
    {
      get: (_, name) =>
        name === 'measureText'
          ? (text: string) => ({ width: text.length * 50 })
          : (...args: unknown[]) => void (name === 'fillText' && written.push(String(args[0]))),
      set: () => true,
    },
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(paper as never);
  canvas = document.createElement('canvas');
  events = { onHover: vi.fn(), onPick: vi.fn(), onMenu: vi.fn(), onWant: vi.fn() };
  stage = new Stage(
    canvas,
    events,
    { island: (s, g) => ({ title: s.islands[g].genre ?? '', under: '' }) },
    (u) => u,
  );
  stage.setLook(LOOK);
  stage.setRoom(ROOM);
  stage.setScene(scene());
  vi.advanceTimersByTime(1500);
});

afterEach(() => {
  stage.stop();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('a mouse', () => {
  it('points at who is there, and leaves them', () => {
    point('pointermove', spot(3));
    expect(events.onHover).toHaveBeenLastCalledWith(3, expect.any(Number), expect.any(Number));
    expect(canvas.style.cursor).toBe('pointer');
    point('pointermove', { clientX: 1, clientY: 1 });
    expect(events.onHover).toHaveBeenLastCalledWith(-1, 1, 1);
  });

  it('zooms at the pointer, within limits', () => {
    const at = spot(3);
    const was = zoom();
    const wheel = (deltaY: number) =>
      canvas.dispatchEvent(new WheelEvent('wheel', { deltaY, cancelable: true, ...at }));
    wheel(-400);
    expect(zoom()).toBeGreaterThan(was * 1.5);
    // who was under the pointer still is
    expect(spot(3).clientX).toBeCloseTo(at.clientX, 3);
    for (let i = 0; i < 60; i++) wheel(-900);
    const most = zoom();
    wheel(-900);
    expect(zoom()).toBe(most);
  });

  it('opens the menu with the right button, on somebody', () => {
    canvas.dispatchEvent(new MouseEvent('contextmenu', { ...spot(1), cancelable: true }));
    expect(events.onMenu).toHaveBeenCalledWith(1, expect.any(Number), expect.any(Number));
    canvas.dispatchEvent(new MouseEvent('contextmenu', { clientX: 1, clientY: 1 }));
    expect(events.onMenu).toHaveBeenCalledOnce();
  });
});

describe('fingers', () => {
  const finger = { pointerType: 'touch' };

  it('hold still for the menu, and nobody is picked after it', () => {
    point('pointerdown', spot(0), finger);
    vi.advanceTimersByTime(500);
    expect(events.onMenu).toHaveBeenCalledWith(0, expect.any(Number), expect.any(Number));
    point('pointerup', spot(0), finger);
    expect(events.onPick).not.toHaveBeenCalled();
  });

  it('drag the map without opening it', () => {
    const at = spot(0);
    point('pointerdown', at, finger);
    point('pointermove', { clientX: at.clientX + 30, clientY: at.clientY }, finger);
    vi.advanceTimersByTime(700);
    point('pointerup', { clientX: at.clientX + 30, clientY: at.clientY }, finger);
    expect(events.onMenu).not.toHaveBeenCalled();
    expect(events.onPick).not.toHaveBeenCalled();
    expect(spot(0).clientX).toBeCloseTo(at.clientX + 30, 3);
  });

  it('pinch to get closer, and letting go of one is no tap', () => {
    const was = zoom();
    point('pointerdown', { clientX: 400, clientY: 300 }, finger);
    point('pointerdown', { clientX: 600, clientY: 300 }, { ...finger, pointerId: 2 });
    point('pointermove', { clientX: 300, clientY: 300 }, finger);
    point('pointermove', { clientX: 700, clientY: 300 }, { ...finger, pointerId: 2 });
    expect(zoom() / was).toBeCloseTo(2, 1);
    point('pointerup', { clientX: 300, clientY: 300 }, finger);
    point('pointerup', { clientX: 700, clientY: 300 }, { ...finger, pointerId: 2 });
    expect(events.onPick).not.toHaveBeenCalled();
  });
});

describe('what is drawn', () => {
  it('has the names of the groups, and of whoever is picked close up', () => {
    expect(written).toEqual(expect.arrayContaining(['Metal', 'Jazz']));
    stage.setFocus({ selected: 5 });
    stage.flyToDot(5);
    vi.advanceTimersByTime(1000);
    expect(written).toContain('Zoé Blue');
  });

  it('asks for the pictures of who is seen, once it stands still, and not of who has none', () => {
    events.onWant.mockClear();
    const known = scene();
    known.dots[3].pic = null;
    stage.setScene(known);
    stage.flyToIsland(1);
    vi.advanceTimersByTime(500);
    expect(events.onWant).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1500);
    const wanted = events.onWant.mock.lastCall?.[0] as number[];
    expect(wanted).toEqual(expect.arrayContaining([4, 5]));
    expect(wanted).not.toContain(3);
  });

  it('stops for good', () => {
    stage.stop();
    written = [];
    stage.fitAll();
    point('pointerdown', spot(0));
    point('pointerup', spot(0));
    vi.advanceTimersByTime(1000);
    expect(written).toEqual([]);
    expect(events.onPick).not.toHaveBeenCalled();
  });
});
