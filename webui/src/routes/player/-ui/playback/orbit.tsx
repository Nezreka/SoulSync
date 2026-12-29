/**
 * the picture of an endless song: the whole of it as a ring, a bar for how
 * loud each moment is, and an arc for every place it can jump. a dot goes round
 * with the sound, the arc it takes next glows, and the one it just took flashes.
 * it stands where the cover stands, so a visual behind it (milkdrop too) stays.
 */

import { useEffect, useRef, useSyncExternalStore } from 'react';

import type { EndlessNow, Jump } from '../../-engine/endless';

import s from './orbit.module.css';
import { getEngine } from './use-player';

const KEY = 'ss-player:orbit';
let shown: boolean | null = null;
const listeners = new Set<() => void>();

const read = () => {
  try {
    return localStorage.getItem(KEY) !== '0';
  } catch {
    return true;
  }
};

export function setOrbit(on: boolean) {
  shown = on;
  try {
    localStorage.setItem(KEY, on ? '1' : '0');
  } catch {
    /* private window: it lasts the visit */
  }
  listeners.forEach((l) => l());
}

/** does endless show its ring in place of the cover, on this screen */
export const useOrbit = () =>
  useSyncExternalStore(
    (l) => {
      listeners.add(l);
      return () => listeners.delete(l);
    },
    () => (shown ??= read()),
    () => true,
  );

/** how long a jump is seen after it, in seconds */
const FLASH = 1.6;
/** the ring, as a share of half the square */
const RING = 0.8;
const BARS = 180;
const ROUND = Math.PI * 2;

/** a moment of the song on the ring: it starts at the top and goes clockwise */
export const angleAt = (t: number, length: number) =>
  length > 0 ? (Math.min(Math.max(t / length, 0), 1) - 0.25) * ROUND : -ROUND / 4;

/** the loudness all the way round, as many bars as fit */
export function bars(wave: readonly number[], n = BARS): number[] {
  if (!wave.length) return Array.from({ length: n }, () => 0.35);
  return Array.from({ length: n }, (_, i) => {
    const from = Math.floor((i / n) * wave.length);
    const to = Math.max(from + 1, Math.floor(((i + 1) / n) * wave.length));
    return Math.max(...wave.slice(from, to));
  });
}

interface Inks {
  text: string;
  accent: string;
}

/** what never moves: every way it could go */
function arcs(jumps: readonly Jump[], length: number, c: number, r: number): Path2D {
  const path = new Path2D();
  for (const jump of jumps) arc(path, jump, length, c, r);
  return path;
}

function arc(path: Path2D, [at, to]: Jump, length: number, c: number, r: number) {
  const a = angleAt(at, length);
  const b = angleAt(to, length);
  path.moveTo(c + Math.cos(a) * r, c + Math.sin(a) * r);
  path.quadraticCurveTo(c, c, c + Math.cos(b) * r, c + Math.sin(b) * r);
}

export function drawOrbit(
  ctx: CanvasRenderingContext2D,
  size: number,
  now: EndlessNow,
  around: readonly number[],
  ways: Path2D,
  ink: Inks,
  still: boolean,
) {
  const c = size / 2;
  const r = c * RING;
  const one = (jump: Jump, alpha: number, width: number) => {
    const path = new Path2D();
    arc(path, jump, now.length, c, r * 0.985);
    ctx.globalAlpha = alpha;
    ctx.lineWidth = width;
    ctx.stroke(path);
  };
  ctx.clearRect(0, 0, size, size);
  ctx.lineCap = 'round';
  const here = angleAt(now.at, now.length);

  ctx.strokeStyle = ink.accent;
  // a few arcs are drawn stronger than hundreds
  ctx.globalAlpha = Math.min(0.5, Math.max(0.14, 2.6 / Math.sqrt(now.jumps.length + 1)));
  ctx.lineWidth = Math.max(1, size / 420);
  ctx.stroke(ways);
  // where it goes next, brighter the nearer it is
  if (now.next) {
    const left = Math.max(0, now.next[0] - now.at);
    one(now.next, still ? 0.7 : 0.35 + 0.5 * Math.exp(-left / 4), size / 200);
  }
  if (now.last && !still && now.since < FLASH)
    one(now.last, 1 - now.since / FLASH, (size / 110) * (1 - now.since / FLASH) + 1);

  // the song itself
  const wide = (r * ROUND) / around.length;
  ctx.lineWidth = Math.max(1, wide * 0.55);
  ctx.strokeStyle = ink.text;
  for (const [i, loud] of around.entries()) {
    const a = ((i + 0.5) / around.length - 0.25) * ROUND;
    // a wake behind the dot
    const behind = (((here - a) % ROUND) + ROUND) % ROUND;
    ctx.globalAlpha = 0.3 + 0.65 * Math.exp(-behind * 3.2);
    const out = r + 2 + loud * (c - r - 6);
    ctx.beginPath();
    ctx.moveTo(c + Math.cos(a) * (r + 2), c + Math.sin(a) * (r + 2));
    ctx.lineTo(c + Math.cos(a) * out, c + Math.sin(a) * out);
    ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.fillStyle = ink.text;
  ctx.beginPath();
  ctx.arc(c + Math.cos(here) * r, c + Math.sin(here) * r, Math.max(4, size / 70), 0, ROUND);
  ctx.fill();
}

export function Orbit({ wave, still }: { wave: readonly number[]; still: boolean }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext('2d');
    if (!canvas || !ctx) return;
    const engine = getEngine();
    const around = bars(wave);
    let size = 0;
    let jumps: readonly Jump[] | null = null;
    let ways: Path2D | null = null;
    let ink: Inks = { text: '', accent: '' };
    let frame = 0;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const draw = () => {
      const now = engine.endlessNow();
      const wants = canvas.clientWidth;
      if (now && wants) {
        const scale = Math.min(window.devicePixelRatio || 1, 2);
        if (size !== wants || jumps !== now.jumps) {
          size = wants;
          jumps = now.jumps;
          canvas.width = canvas.height = Math.round(size * scale);
          ctx.setTransform(scale, 0, 0, scale, 0, 0);
          ways = arcs(now.jumps, now.length, size / 2, (size / 2) * RING * 0.985);
          const style = getComputedStyle(canvas);
          ink = { text: style.color, accent: style.caretColor };
        }
        drawOrbit(ctx, size, now, around, ways!, ink, still);
      }
      // less motion: a clock's hand, not a sweep
      if (still) timer = setTimeout(draw, 1000);
      else frame = requestAnimationFrame(draw);
    };
    draw();
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(timer);
    };
  }, [wave, still]);
  return (
    <canvas
      ref={ref}
      className={s.orbit}
      role="img"
      aria-label="The song and every place it can jump"
    />
  );
}
