/** a canvas as sharp as the screen, as big as its place, painted for every picture of the clock */

import { type RefObject, useEffect, useRef } from 'react';

import { useRack } from './parts';

type Paint = (g: CanvasRenderingContext2D, w: number, h: number, dt: number) => void;

export function useSharp(paint: Paint): RefObject<HTMLCanvasElement | null> {
  const ref = useRef<HTMLCanvasElement>(null);
  const now = useRef(paint);
  now.current = paint;
  const { motor } = useRack();
  const again = useRef<() => void>(() => undefined);
  useEffect(() => {
    const el = ref.current;
    const g = el?.getContext('2d');
    if (!el || !g) return;
    let [w, h] = [0, 0];
    const one = (dt: number) => {
      if (w && h) now.current(g, w, h, dt);
    };
    const size = () => {
      const sharp = Math.min(3, window.devicePixelRatio || 1);
      [w, h] = [el.clientWidth, el.clientHeight];
      el.width = Math.max(1, Math.round(w * sharp));
      el.height = Math.max(1, Math.round(h * sharp));
      g.setTransform(sharp, 0, 0, sharp, 0, 0);
      one(0);
    };
    const seen = new ResizeObserver(size);
    seen.observe(el);
    size();
    again.current = () => one(0);
    const stop = motor.add(one);
    return () => {
      seen.disconnect();
      stop();
    };
  }, [motor]);
  // something else than the time changed
  useEffect(() => again.current());
  return ref;
}
