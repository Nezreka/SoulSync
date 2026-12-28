/**
 * a colour as a skin writes it: "#1B1B1F", or "$main" and "$accent" for the
 * cover's own two. after it, any of these in order: "*0.4" towards black,
 * "+0.4" towards white, "@0.6" see-through. "$main*0.35@0.8" is the cover's
 * colour, dark, a little see-through. the same sums as the app's SkinColor.kt.
 */

import type { AmbientColors } from '@/lib/visualizer';

import { isColor } from './skin';

/** red, green and blue 0 to 255, then how solid, 0 to 1 */
export type Rgba = readonly [number, number, number, number];

export const WHITE: Rgba = [255, 255, 255, 1];
export const BLACK: Rgba = [0, 0, 0, 1];

/** soulsync's own two, for a song without a cover or with one that's all grey */
export const OURS: AmbientColors = {
  main: { r: 108, g: 92, b: 231 },
  accent: { r: 34, g: 211, b: 238 },
};

/** ``k`` of the way from ``a`` to ``b``, keeping how see-through ``a`` is */
export function mix(a: Rgba, b: Rgba, k: number): Rgba {
  const part = (i: 0 | 1 | 2) => Math.round(a[i] + (b[i] - a[i]) * k);
  return [part(0), part(1), part(2), a[3]];
}

export const lighter = (c: Rgba, k: number): Rgba => mix(c, WHITE, k);
export const darker = (c: Rgba, k: number): Rgba => mix(c, BLACK, k);
export const solid = (c: Rgba): Rgba => [c[0], c[1], c[2], 1];
/** the same colour, ``a`` solid */
export const alpha = (c: Rgba, a: number): Rgba => [c[0], c[1], c[2], a];

/** ``text`` as a colour. one that isn't written right is ``otherwise`` */
export function readColor(text: string, cover: AmbientColors, otherwise: Rgba = WHITE): Rgba {
  if (!isColor(text)) return otherwise;
  const base = /^(#[0-9a-fA-F]{6}|\$main|\$accent)/.exec(text)![1];
  let c: Rgba;
  if (base === '$main') c = [cover.main.r, cover.main.g, cover.main.b, 1];
  else if (base === '$accent') c = [cover.accent.r, cover.accent.g, cover.accent.b, 1];
  else {
    const n = Number.parseInt(base.slice(1), 16);
    c = [n >> 16, (n >> 8) & 255, n & 255, 1];
  }
  for (const [, how, amount] of text.slice(base.length).matchAll(/([*+@])([\d.]+)/g)) {
    const k = Math.min(1, Math.max(0, Number(amount)));
    if (how === '*') c = mix(c, BLACK, 1 - k);
    else if (how === '+') c = mix(c, WHITE, k);
    else c = alpha(c, k);
  }
  return c;
}

/** how light it is to an eye, 0 to 1 */
export function luminance(c: Rgba): number {
  const lin = (v: number) => {
    const x = v / 255;
    return x <= 0.03928 ? x / 12.92 : ((x + 0.055) / 1.055) ** 2.4;
  };
  return 0.2126 * lin(c[0]) + 0.7152 * lin(c[1]) + 0.0722 * lin(c[2]);
}

/** 1 (the same) to 21 (black on white), the way wcag counts it */
export function contrast(a: Rgba, b: Rgba): number {
  const x = luminance(a);
  const y = luminance(b);
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

/**
 * ``ink`` if it can be read on ``ground``, else as much of black or white
 * mixed in as it takes. cover colours are anything, so no skin can promise it.
 */
export function readable(ink: Rgba, ground: Rgba, least = 4.5): Rgba {
  if (contrast(ink, ground) >= least) return ink;
  const to = contrast(WHITE, ground) >= contrast(BLACK, ground) ? WHITE : BLACK;
  for (let k = 1; k <= 10; k++) {
    const c = mix(ink, to, k / 10);
    if (contrast(c, ground) >= least) return c;
  }
  return mix(ink, to, 1);
}

/** for a canvas or a style. ``k`` makes it that much fainter still */
export function css(c: Rgba, k = 1): string {
  return `rgba(${c[0]}, ${c[1]}, ${c[2]}, ${Math.round(c[3] * k * 1000) / 1000})`;
}
