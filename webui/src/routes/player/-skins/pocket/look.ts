/** the colours and the measures of the pocket player */

import { darker, lighter, luminance, mix, type Rgba, WHITE } from '../color';
import { family, type Look, on } from '../look';

export interface PocketLook {
  /** the glass of two colours and few dots. false: the colour one */
  dots: boolean;
  body: Rgba;
  bodyEnd: Rgba;
  wheel: Rgba;
  key: Rgba;
  signs: Rgba;
  /** words on the case itself */
  words: Rgba;
  frame: Rgba;
  paper: Rgba;
  ink: Rgba;
  soft: Rgba;
  bar: Rgba;
  barInk: Rgba;
  /** what the moving pictures and the bricks are painted with */
  main: Rgba;
  accent: Rgba;
  font: string;
}

export function pocketLook(look: Look): PocketLook {
  const { skin } = look;
  const part = (name: string, otherwise: string) => look.part(name, otherwise);
  const dots = skin.font === 'mono';
  const body = part('body', '#F4F5F7');
  const wheel = part('wheel', '#E9EAEC');
  const signs = part('signs', '#7C8088');
  const paper = part('paper', '#FFFFFF');
  const ink = on(paper, part('ink', '#111317'));
  const bar = dots ? ink : part('bar', '#2F7FE0');
  return {
    dots,
    body,
    bodyEnd: part('body2', skin.parts.body ?? '#D9DCE1'),
    wheel,
    key: part('key', '#D5D7DB'),
    signs: on(wheel, signs),
    words: on(body, signs),
    frame: part('frame', '#1B1D21'),
    paper,
    ink,
    soft: dots ? ink : mix(ink, paper, 0.42),
    bar,
    barInk: dots ? paper : luminance(bar) < 0.36 ? WHITE : on(bar, WHITE),
    main: part('', '$main+0.15'),
    accent: part('', '$accent+0.15'),
    font: family('sans'),
  };
}

const triple = (c: Rgba) => `${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])}`;

/** as the css reads it (pocket.module.css) */
export function pocketStyle(p: PocketLook): Record<string, string> {
  return {
    '--p-body-top': triple(lighter(p.body, 0.18)),
    '--p-body': triple(p.body),
    '--p-body-end': triple(p.bodyEnd),
    '--p-groove': triple(darker(p.body, 0.28)),
    '--p-rim': triple(lighter(p.body, 0.5)),
    '--p-slot': triple(darker(p.body, 0.32)),
    '--p-words': triple(p.words),
    '--p-wheel': triple(p.wheel),
    '--p-wheel-dark': triple(darker(p.wheel, 0.05)),
    '--p-wheel-light': triple(lighter(p.wheel, 0.22)),
    '--p-hub-light': triple(lighter(p.wheel, 0.5)),
    '--p-hub-dark': triple(darker(p.wheel, 0.2)),
    '--p-key': triple(p.key),
    '--p-key-light': triple(lighter(p.key, 0.3)),
    '--p-key-dark': triple(darker(p.key, 0.07)),
    '--p-key-in': triple(darker(p.key, 0.16)),
    '--p-signs': triple(p.signs),
    '--p-frame': triple(p.frame),
    '--p-paper': triple(p.paper),
    '--p-paper-end': triple(p.dots ? p.paper : mix(p.paper, p.ink, 0.06)),
    '--p-head': triple(p.dots ? p.paper : mix(p.paper, p.ink, 0.1)),
    '--p-line': triple(p.dots ? p.ink : mix(p.paper, p.ink, 0.22)),
    '--p-ink': triple(p.ink),
    '--p-soft': triple(p.soft),
    '--p-bar': triple(p.bar),
    '--p-bar-light': triple(p.dots ? p.bar : lighter(p.bar, 0.25)),
    '--p-bar-ink': triple(p.barInk),
    '--p-font': p.font,
    // orange shows when it's on, like they all had it
    '--p-on': '240, 122, 30',
    '--p-knob': '244, 245, 246',
    '--p-knob-end': '180, 184, 190',
    '--p-full': '70, 179, 74',
    '--p-low': '224, 64, 47',
  };
}

export interface PocketShape {
  /** upright: the glass over the wheel. else beside it */
  tall: boolean;
  /** one of its own measures in css pixels: 430 of them are as wide as it is on a big screen */
  u: number;
  x: number;
  y: number;
  w: number;
  h: number;
  wheel: number;
  /** the glass inside its frame */
  glass: { w: number; h: number };
  /** the room between the glass, the wheel and the lower edge */
  gap: number;
}

/** the strip with the name and the hold switch, and the frame around the glass */
export const EDGE = 42;
export const FRAME = 5;

/** where everything goes in ``w`` x ``h`` css pixels. ``sharp``: how many real
 *  dots of the screen are in one, and everything starts on a whole one of those */
export function shapeOf(w: number, h: number, sharp = 1): PocketShape {
  const snap = (v: number) => Math.round(v * sharp) / sharp;
  // on a big screen it's a big one, or you'd need its glasses
  const u = snap(Math.max(1, Math.min(1.7, h / 960)));
  const gapW = w - 20;
  const gapH = h - 20;
  if (h >= w || h >= 540) {
    const wide = snap(Math.min(gapW, 430 * u, gapH * 0.62));
    const high = snap(Math.min(gapH, wide * 2.12));
    const wheel = snap(Math.min(wide * 0.78, high * 0.43));
    const gap = snap((high - wheel) * 0.047);
    return {
      tall: true,
      u,
      x: snap((w - wide) / 2),
      y: snap((h - high) / 2),
      w: wide,
      h: high,
      wheel,
      gap,
      glass: {
        w: wide - (32 + 2 * FRAME) * u,
        h: high - wheel - 2 * gap - (EDGE + 2 * FRAME) * u,
      },
    };
  }
  const high = snap(Math.min(gapH, 430 * u));
  const wide = snap(Math.min(gapW, high * 2.1));
  const wheel = snap(Math.min(high * 0.86, wide * 0.42));
  return {
    tall: false,
    u,
    x: snap((w - wide) / 2),
    y: snap((h - high) / 2),
    w: wide,
    h: high,
    wheel,
    gap: 18 * u,
    glass: {
      w: wide - wheel - (52 + 2 * FRAME) * u,
      h: high - (EDGE + 14 + 2 * FRAME) * u,
    },
  };
}

export interface Measures {
  /** one of the glass' own in css pixels: a dot of it, or a measure like the case has */
  g: number;
  /** the glass in those */
  w: number;
  h: number;
  row: number;
  head: number;
  /** lines that fit under the head */
  fits: number;
}

/** few and big dots, 128 in a line: that's how they were. ``sharp``: how many
 *  real dots of the screen are in a css pixel, and one of ours is always whole */
export function measure(
  { glass, u }: Pick<PocketShape, 'glass' | 'u'>,
  dots: boolean,
  sharp: number,
): Measures {
  const g = dots ? Math.max(1, Math.floor((glass.w * sharp) / 128)) / sharp : u;
  const w = dots ? Math.floor(glass.w / g) : glass.w / g;
  const h = dots ? Math.floor(glass.h / g) : glass.h / g;
  const row = dots ? 16 : 30;
  const head = dots ? 17 : 28;
  return { g, w, h, row, head, fits: Math.max(1, Math.floor((h - head) / row)) };
}
