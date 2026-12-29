/** the endless song's ring: where moments lie on it, what it draws, and when it's shown */

import { act, render, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { EndlessNow, Jump } from '../../-engine/endless';

const engine = vi.hoisted(() => ({ endlessNow: vi.fn() }));
vi.mock('./use-player', () => ({ getEngine: () => engine }));

import { angleAt, bars, drawOrbit, Orbit, setOrbit, useOrbit } from './orbit';

/** a pen that remembers its strokes */
function pen() {
  const strokes: { alpha: number; width: number; path: boolean }[] = [];
  const ctx = {
    globalAlpha: 1,
    lineWidth: 1,
    clearRect: vi.fn(),
    beginPath: vi.fn(),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    arc: vi.fn(),
    fill: vi.fn(),
    setTransform: vi.fn(),
    stroke(path?: unknown) {
      strokes.push({ alpha: this.globalAlpha, width: this.lineWidth, path: !!path });
    },
  };
  return { ctx: ctx as unknown as CanvasRenderingContext2D, strokes, fake: ctx };
}
const A: Jump = [30, 90, 0.02];
const B: Jump = [120, 60, 0.02];
const now = (more: Partial<EndlessNow> = {}): EndlessNow => ({
  length: 200,
  at: 50,
  jumps: [A, B],
  next: null,
  last: null,
  since: 0,
  ...more,
});
const INK = { text: 'white', accent: 'green' };

beforeEach(() => {
  vi.stubGlobal(
    'Path2D',
    class {
      moveTo = vi.fn();
      quadraticCurveTo = vi.fn();
    },
  );
});
afterEach(() => vi.unstubAllGlobals());

describe('the ring', () => {
  it('starts at the top and goes round once with the song', () => {
    expect(angleAt(0, 200)).toBeCloseTo(-Math.PI / 2);
    expect(angleAt(50, 200)).toBeCloseTo(0);
    expect(angleAt(200, 200)).toBeCloseTo(Math.PI * 1.5);
    expect(angleAt(500, 200)).toBeCloseTo(Math.PI * 1.5);
    expect(angleAt(5, 0)).toBeCloseTo(-Math.PI / 2);
  });

  it('keeps the loudest of what one bar covers, and has bars before the wave is there', () => {
    expect(bars([0.1, 0.9, 0.2, 0.3], 2)).toEqual([0.9, 0.3]);
    expect(bars([0.5], 3)).toEqual([0.5, 0.5, 0.5]);
    expect(new Set(bars([], 4))).toEqual(new Set([0.35]));
  });

  it('draws the way it takes next brighter as it gets there', () => {
    const far = pen();
    const near = pen();
    drawOrbit(far.ctx, 300, now({ at: 60, next: B }), [0.5], new Path2D(), INK, false);
    drawOrbit(near.ctx, 300, now({ at: 119, next: B }), [0.5], new Path2D(), INK, false);
    expect(near.strokes[1].alpha).toBeGreaterThan(far.strokes[1].alpha + 0.2);
  });

  it('flashes the jump it just made, and not for someone who wants less motion', () => {
    const just = now({ last: A, since: 0.2 });
    const flash = pen();
    drawOrbit(flash.ctx, 300, just, [0.5], new Path2D(), INK, false);
    expect(flash.strokes.filter((x) => x.path)).toHaveLength(2);
    for (const [state, still] of [
      [just, true],
      [now({ last: A, since: 5 }), false],
    ] as const) {
      const calm = pen();
      drawOrbit(calm.ctx, 300, state, [0.5], new Path2D(), INK, still);
      expect(calm.strokes.filter((x) => x.path)).toHaveLength(1);
    }
  });
});

describe('on the screen', () => {
  it('follows the engine and stops when it goes', () => {
    const { ctx, fake } = pen();
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(ctx as never);
    vi.spyOn(HTMLCanvasElement.prototype, 'clientWidth', 'get').mockReturnValue(300);
    const frames: FrameRequestCallback[] = [];
    vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f));
    const cancel = vi.fn();
    vi.stubGlobal('cancelAnimationFrame', cancel);
    engine.endlessNow.mockReturnValue(null);
    const { unmount } = render(<Orbit wave={[0.5]} still={false} />);
    expect(fake.clearRect).not.toHaveBeenCalled(); // nothing to show yet, still watching
    engine.endlessNow.mockReturnValue(now());
    act(() => frames.pop()!(0));
    expect(fake.clearRect).toHaveBeenCalledTimes(1);
    unmount();
    expect(cancel).toHaveBeenCalled();
  });

  it('is on until it is turned off, and that is remembered', () => {
    const { result } = renderHook(() => useOrbit());
    expect(result.current).toBe(true);
    act(() => setOrbit(false));
    expect(result.current).toBe(false);
    expect(localStorage.getItem('ss-player:orbit')).toBe('0');
    act(() => setOrbit(true));
  });
});
