import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { stubCtx } from '@/lib/visualizer/test-ctx';

import type { PlayerState } from '../../../-engine/engine';

import { OURS } from '../../../-skins/color';
import { lookOf } from '../../../-skins/look';
import { Keep, type Scene } from '../../../-skins/scene';
import { findSkin } from '../../../-skins/shelf';
import { DRAWN } from '../../../-skins/stages';
import { SkinStage } from './skin-stage';

const engine = vi.hoisted(() => ({
  toggle: vi.fn(),
  pause: vi.fn(),
  resume: vi.fn(),
  seek: vi.fn(),
  levels: () => null,
  analyser: () => null,
}));
vi.mock('../use-player', () => ({ getEngine: () => engine }));

const SIZE = 400;
beforeEach(() => {
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      disconnect() {}
    },
  );
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(stubCtx().ctx as never);
  vi.spyOn(HTMLCanvasElement.prototype, 'getBoundingClientRect').mockReturnValue({
    left: 0,
    top: 0,
    width: SIZE,
    height: SIZE,
  } as DOMRect);
  HTMLCanvasElement.prototype.setPointerCapture = vi.fn();
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

const show = (id: string, status: 'playing' | 'paused' = 'playing') => {
  const onHold = vi.fn();
  const look = lookOf(findSkin(id), OURS);
  const state = {
    status,
    position: 60,
    duration: 200,
    item: { title: 'We Disappear' },
  } as unknown as PlayerState;
  render(
    <SkinStage
      state={state}
      look={look}
      art={null}
      artist="Jon Hopkins"
      wave={[]}
      still={false}
      onHold={onHold}
    />,
  );
  const canvas = screen.getByRole('img');
  /** the first spot with something to hold, or the first without */
  const spot = (kind: string | null) => {
    const scene = { look, at: 0.3, off: false, duration: 200 } as Scene;
    for (let y = 6; y < SIZE; y += 6)
      for (let x = 6; x < SIZE; x += 6) {
        const got = DRAWN[look.skin.stage].grab?.(x, y, SIZE, SIZE, scene, new Keep(), 0.3);
        if ((got?.kind ?? null) === kind) return { clientX: x, clientY: y };
      }
    throw new Error(`nothing to ${kind}`);
  };
  return { canvas, onHold, spot };
};
const down = (el: HTMLElement, at: object) =>
  fireEvent.pointerDown(el, { ...at, button: 0, pointerId: 1 });
const move = (el: HTMLElement, at: object) => fireEvent.pointerMove(el, { ...at, pointerId: 1 });
const up = (el: HTMLElement, at: object) =>
  fireEvent.pointerUp(el, { ...at, button: 0, pointerId: 1 });

describe('the turntable', () => {
  it('plays and pauses at a click beside the arm', () => {
    const { canvas, spot } = show('turntable');
    const at = spot(null);
    down(canvas, at);
    up(canvas, at);
    expect(engine.toggle).toHaveBeenCalledTimes(1);
    expect(engine.seek).not.toHaveBeenCalled();
  });

  it('stops while the arm is up, and goes on where it comes down', () => {
    const { canvas, spot, onHold } = show('turntable');
    down(canvas, spot('arm'));
    expect(engine.pause).toHaveBeenCalledTimes(1);
    const onTheRecord = { clientX: 240, clientY: 250 };
    move(canvas, onTheRecord);
    const heldAt = onHold.mock.calls.at(-1)![0] as number;
    up(canvas, onTheRecord);
    expect(heldAt).toBeGreaterThan(0);
    expect(engine.seek).toHaveBeenCalledWith(heldAt);
    expect(engine.resume).toHaveBeenCalledTimes(1);
    expect(onHold).toHaveBeenLastCalledWith(null);
  });

  it('plays on when the system takes the pointer away', () => {
    const { canvas, spot } = show('turntable');
    down(canvas, spot('arm'));
    fireEvent.pointerCancel(canvas, { pointerId: 1 });
    expect(engine.seek).not.toHaveBeenCalled();
    expect(engine.resume).toHaveBeenCalledTimes(1);
  });

  it('starts when a resting arm is touched', () => {
    const { canvas, spot } = show('turntable', 'paused');
    const at = spot('arm');
    down(canvas, at);
    up(canvas, at);
    expect(engine.resume).toHaveBeenCalledTimes(1);
    expect(engine.seek).not.toHaveBeenCalled();
  });
});

it('does nothing at the other mouse buttons', () => {
  const { canvas } = show('turntable');
  fireEvent.pointerDown(canvas, { clientX: 5, clientY: 5, button: 2, pointerId: 1 });
  fireEvent.pointerUp(canvas, { clientX: 5, clientY: 5, button: 2, pointerId: 1 });
  expect(engine.toggle).not.toHaveBeenCalled();
});
