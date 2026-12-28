/** the colours of the hi-fi stack, and how it's put together in the room there is */

import { alpha, BLACK, css, darker, lighter, mix, type Rgba, WHITE } from '../color';
import { family, type Look, on } from '../look';

export interface RackLook {
  metal: Rgba;
  wood: Rgba;
  key: Rgba;
  /** what's printed on the metal, and on the keys */
  ink: Rgba;
  keyInk: Rgba;
  /** what's lit on the glass and the lamps */
  glow: Rgba;
  warn: Rgba;
  glass: Rgba;
  /** the two meters */
  face: Rgba;
  mark: Rgba;
  needle: Rgba;
}

export function rackLook(look: Look): RackLook {
  const metal = look.part('metal', '#C9CCD1');
  const key = look.part('key', '#D9DCE0');
  const face = look.part('face', '#F4E6BE');
  const glass: Rgba = [5, 8, 10, 1];
  return {
    metal,
    key,
    face,
    glass,
    wood: look.part('wood', '#5A3820'),
    ink: on(metal, look.part('print', '#2B2E34')),
    keyInk: on(key, look.part('print', '#2B2E34')),
    glow: on(glass, look.part('glow', '#5CF0D2')),
    warn: on(glass, look.part('warn', '#FF7A4D')),
    mark: on(face, look.part('mark', '#2A1F16')),
    needle: look.part('needle', '#C9301E'),
  };
}

const triple = (c: Rgba) => `${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])}`;

/** as the css reads it (rack.module.css) */
export function rackStyle(r: RackLook): Record<string, string> {
  return {
    '--r-black': triple(BLACK),
    '--r-white': triple(WHITE),
    '--r-metal': triple(r.metal),
    '--r-metal-light': triple(lighter(r.metal, 0.22)),
    '--r-metal-dark': triple(darker(r.metal, 0.13)),
    '--r-screw': triple(darker(r.metal, 0.35)),
    '--r-wood': triple(r.wood),
    '--r-wood-light': triple(lighter(r.wood, 0.16)),
    '--r-wood-dark': triple(darker(r.wood, 0.4)),
    '--r-key': triple(r.key),
    '--r-key-light': triple(lighter(r.key, 0.5)),
    '--r-key-shade': triple(darker(r.key, 0.18)),
    '--r-key-dark': triple(darker(r.key, 0.4)),
    '--r-shine': triple(lighter(r.key, 0.68)),
    '--r-turned': triple(darker(r.key, 0.12)),
    '--r-ink': triple(r.ink),
    '--r-key-ink': triple(r.keyInk),
    // lit on metal it needs a little of the print's colour to be seen
    '--r-tick': triple(mix(r.glow, r.ink, 0.15)),
    '--r-tick-over': triple(mix(r.warn, r.ink, 0.1)),
    '--r-glow': triple(r.glow),
    '--r-warn': triple(r.warn),
    '--r-lamp-out': triple(darker(r.glow, 0.75)),
    '--r-glass': triple(r.glass),
    '--r-needle': triple(r.needle),
    '--r-font': family('sans'),
    '--shadow-a60': css(alpha(BLACK, 0.6)),
  };
}

/** the queue and the words are the player's own, on this glass */
export function sheetStyle(r: RackLook): Record<string, string> {
  return {
    '--sk-ink': triple(mix(r.glow, WHITE, 0.55)),
    '--sk-ground': triple(r.glass),
    '--sk-accent': triple(r.glow),
    '--sk-bright': triple(r.glow),
    '--sk-on-ink': triple(r.glass),
    '--sk-raise': triple(mix(r.glass, r.glow, 0.1)),
  };
}

/** how its three devices stand */
export interface RackShape {
  /** a tower for a phone held upright, a broad stack for a big screen, and two
   *  columns where it's low */
  kind: 'tower' | 'stack' | 'pair';
  w: number;
  h: number;
  /** one of its own measures in css pixels. a tower is about 400 of them wide */
  u: number;
  /** the window of the disc */
  disc: number;
  /** the volume, and the smaller knobs */
  big: number;
  small: number;
  /** one dot of the display */
  dot: number;
  /** the display's room in dots, across and down */
  cols: number;
  rows: number;
}

const least = (v: number, lo: number, hi: number) => Math.min(hi, Math.max(lo, v));
/** the deck, the equalizer and the amplifier, one over the other */
export const SHARES = { tower: [27, 31, 42], stack: [29, 28, 43], pair: [50, 50, 100] } as const;
/** in its own measures: the wood at the sides, the plates' edges, the rows of keys */
export const WOOD = 9;
export const PAD = { tower: 8, stack: 14, pair: 8 } as const;
export const KEYS = { tower: 38, stack: 42, pair: 34 } as const;
export const LOW = 30;

export function rackShape(w: number, h: number, sharp: number): RackShape {
  const kind = h >= w ? 'tower' : h >= 600 ? 'stack' : 'pair';
  let [wide, high] = [w, h];
  if (kind === 'tower') {
    high = Math.min(h, w * 2.2);
    wide = Math.min(w, high / 1.45, 640);
  } else if (kind === 'stack') {
    high = Math.min(h * 0.97, 1240);
    wide = Math.min(w * 0.96, high * 1.36);
  }
  const u =
    kind === 'tower'
      ? least(wide / 400, 0.78, 1.5)
      : kind === 'stack'
        ? least(high / 760, 0.8, 1.65)
        : least(high / 380, 0.72, 1.4);
  const [deck, , amp] = SHARES[kind];
  const pad = 2 * PAD[kind] * u;
  /** a plate between its edges */
  const inside = (kind === 'pair' ? w / 2 : wide) - 2 * (WOOD + 14) * u;
  const tall = (high * deck) / 100 - pad;
  const glass = tall - (KEYS[kind] + 8) * u;
  const disc = kind === 'stack' ? tall : glass;
  // whole dots of the screen, or a line of letters shimmers as it runs
  const [across, down] = kind === 'stack' ? [230, 66] : [88, 72];
  const room = { w: inside - disc - 25 * u, h: glass - 12 * u };
  const dot = Math.max(1, Math.floor(Math.min(room.h / down, room.w / across) * sharp + 0.02));
  const over = (high * amp) / 100 - pad - (LOW + 8) * u;
  const big = kind === 'stack' ? 172 * u : Math.min(over * 0.5, inside * 0.36, 132 * u);
  const small =
    kind === 'stack'
      ? 60 * u
      : Math.min(((inside - big - 10 * u) / 3) * 0.66, (big - 30 * u) / 2, 46 * u);
  return {
    kind,
    w: Math.round(wide),
    h: Math.round(high),
    u,
    disc: Math.floor(disc),
    big: Math.round(big),
    small: Math.round(small),
    dot: dot / sharp,
    cols: Math.floor((room.w * sharp) / dot),
    rows: Math.floor((room.h * sharp) / dot),
  };
}
