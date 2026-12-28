/** a knob to turn: with a finger or the mouse, the wheel, or the arrow keys */

import { type KeyboardEvent, type PointerEvent, useEffect, useRef, useState } from 'react';

/** from seven o'clock round to five, in degrees from three o'clock */
export const FROM = 135;
export const SWEEP = 270;

const TURN = Math.PI * 2;
/** pixels of a pull from one end to the other */
const PULL = 170;
/** the nearest it can be to the middle without being there */
const CATCH = 0.02;
const clamp = (v: number) => Math.max(0, Math.min(1, v));

export interface Knob {
  label: string;
  /** 0 to 1 */
  value: number;
  /** what it's at, in words */
  says: (value: number) => string;
  /** it stays put in the middle a little */
  middle?: boolean;
  /** where a click takes it, for one that can be off */
  onClick?: () => void;
  onTurn: (value: number) => void;
  onDone?: () => void;
}

/** puts a listener on that may keep the page from scrolling; react's can't */
export function useWheel(
  ref: { current: HTMLElement | null },
  turn: (by: number, e: WheelEvent) => void,
) {
  const now = useRef(turn);
  useEffect(() => void (now.current = turn));
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const on = (e: WheelEvent) => {
      if (e.ctrlKey || !e.deltaY) return; // ctrl is the browser's zoom
      e.preventDefault();
      now.current(-Math.sign(e.deltaY), e);
    };
    el.addEventListener('wheel', on, { passive: false });
    return () => el.removeEventListener('wheel', on);
  }, [ref]);
}

export function useKnob<T extends HTMLElement>(k: Knob) {
  const ref = useRef<T>(null);
  const [held, setHeld] = useState(false);
  const drag = useRef<{
    id: number;
    x: number;
    y: number;
    /** where it is, not caught by the middle */
    at: number;
    /** it goes round with the finger, or up and down with it */
    round: { x: number; y: number } | null;
    moved: boolean;
  } | null>(null);
  const to = (v: number) => {
    const at = clamp(v);
    k.onTurn(k.middle && Math.abs(at - 0.5) < CATCH ? 0.5 : at);
  };
  const step = (by: number) => {
    k.onTurn(clamp(Math.round((k.value + by) * 1000) / 1000));
    k.onDone?.();
  };
  useWheel(ref, (by) => step(by / 40));

  const end = (e: PointerEvent, clicked: boolean) => {
    const d = drag.current;
    if (!d || d.id !== e.pointerId) return;
    drag.current = null;
    setHeld(false);
    if (clicked && !d.moved) k.onClick?.();
    k.onDone?.();
  };
  const keys: Record<string, number> = {
    ArrowUp: 0.05,
    ArrowRight: 0.05,
    ArrowDown: -0.05,
    ArrowLeft: -0.05,
    PageUp: 0.2,
    PageDown: -0.2,
    Home: -1,
    End: 1,
  };
  return {
    ref,
    held,
    props: {
      ref,
      role: 'slider',
      tabIndex: 0,
      'data-nav': true,
      // the player skips with these otherwise
      'data-own-arrows': 'sideways',
      'aria-label': k.label,
      'aria-valuemin': 0,
      'aria-valuemax': 100,
      'aria-valuenow': Math.round(k.value * 100),
      'aria-valuetext': k.says(k.value),
      onPointerDown: (e: PointerEvent<T>) => {
        if (e.button) return;
        e.preventDefault(); // no text gets picked on the way
        e.currentTarget.focus({ preventScroll: true });
        e.currentTarget.setPointerCapture?.(e.pointerId);
        const box = e.currentTarget.getBoundingClientRect();
        const c = { x: box.left + box.width / 2, y: box.top + box.height / 2 };
        const far = Math.hypot(e.clientX - c.x, e.clientY - c.y);
        // a small one can't be taken round
        const round = box.width > 72 && far > box.width * 0.24 ? c : null;
        drag.current = {
          id: e.pointerId,
          x: e.clientX,
          y: e.clientY,
          at: k.value,
          round,
          moved: false,
        };
        setHeld(true);
      },
      onPointerMove: (e: PointerEvent<T>) => {
        const d = drag.current;
        if (!d || d.id !== e.pointerId) return;
        if (!d.moved && Math.hypot(e.clientX - d.x, e.clientY - d.y) < 3) return;
        d.moved = true;
        if (d.round) {
          const { x, y } = d.round;
          let by = Math.atan2(e.clientY - y, e.clientX - x) - Math.atan2(d.y - y, d.x - x);
          if (by > Math.PI) by -= TURN;
          if (by < -Math.PI) by += TURN;
          d.at = clamp(d.at + (by / TURN) * (360 / SWEEP));
        } else d.at = clamp(d.at + (e.clientX - d.x - (e.clientY - d.y)) / PULL);
        d.x = e.clientX;
        d.y = e.clientY;
        to(d.at);
      },
      onPointerUp: (e: PointerEvent<T>) => end(e, true),
      onPointerCancel: (e: PointerEvent<T>) => end(e, false),
      onKeyDown: (e: KeyboardEvent<T>) => {
        if (e.altKey || e.ctrlKey || e.metaKey) return;
        if (e.key === 'Enter' && k.onClick) k.onClick();
        else if (keys[e.key]) step(keys[e.key]);
        else return;
        // the arrows are the player's too
        e.preventDefault();
        e.stopPropagation();
      },
    } as const,
  };
}
