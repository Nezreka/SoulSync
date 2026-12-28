/** the colours of a desktop: what the skin says, and the light and the dark
 *  edges that follow from them */

import { darker, lighter, mix, type Rgba, WHITE } from '../color';
import { type Look, on } from '../look';

export interface OldLook {
  face: Rgba;
  title: Rgba;
  titleEnd: Rgba;
  titleWords: Rgba;
  paper: Rgba;
  ink: Rgba;
  paperInk: Rgba;
  soft: Rgba;
  glass: Rgba;
  lamp: Rgba;
  played: Rgba;
  ahead: Rgba;
  light: Rgba;
  near: Rgba;
  shade: Rgba;
  dark: Rgba;
}

export function oldLook(look: Look): OldLook {
  const part = (name: string, otherwise: string) => look.part(name, otherwise);
  const face = part('face', '#C4C7CB');
  const title = part('title', '#1B2A86');
  const titleEnd = part('title2', look.skin.parts.title ?? '#1B2A86');
  const paper = part('paper', '#FFFFFF');
  const wanted = part('ink', '#0E0E12');
  const ink = on(face, wanted);
  return {
    face,
    title,
    titleEnd,
    titleWords: on(mix(title, titleEnd, 0.4), WHITE),
    paper,
    ink,
    paperInk: on(paper, wanted),
    soft: mix(ink, face, 0.42),
    glass: part('glass', '#040A05'),
    lamp: part('lamp', '#22E83C'),
    played: part('played', '#1414C8'),
    ahead: part('ahead', '#2CC9D2'),
    light: lighter(face, 0.82),
    near: lighter(face, 0.3),
    shade: darker(face, 0.36),
    dark: darker(face, 0.86),
  };
}

const triple = (c: Rgba) => `${Math.round(c[0])}, ${Math.round(c[1])}, ${Math.round(c[2])}`;

/** as the css reads it (desktop.module.css) */
export function oldStyle(o: OldLook) {
  return {
    '--o-face': triple(o.face),
    '--o-title': triple(o.title),
    '--o-title-end': triple(o.titleEnd),
    '--o-title-words': triple(o.titleWords),
    '--o-paper': triple(o.paper),
    '--o-ink': triple(o.ink),
    '--o-paper-ink': triple(o.paperInk),
    '--o-soft': triple(o.soft),
    '--o-glass': triple(o.glass),
    '--o-lamp': triple(o.lamp),
    '--o-light': triple(o.light),
    '--o-near': triple(o.near),
    '--o-shade': triple(o.shade),
    '--o-dark': triple(o.dark),
  };
}

/** 0xRRGGBB, as the moving pictures count */
export const plainNumber = (c: Rgba) =>
  (Math.round(c[0]) << 16) | (Math.round(c[1]) << 8) | Math.round(c[2]);

/** the size of one dot of the old screen, in whole dots of this one, so every
 *  edge is sharp. ``wide`` and ``high`` in css pixels, ``sharp``: how many
 *  real ones are in one */
export function dotSize(wide: number, high: number, sharp: number): number {
  const w = wide * sharp;
  const h = high * sharp;
  if (h > w) return Math.max(1, Math.floor(w / 336)) / sharp;
  const fits = Math.floor(Math.min(w / 620, h / 300));
  const good = Math.round(Math.min(w / 900, h / 520));
  // on a phone a dot of ours is several of its own: never smaller than a css pixel
  return Math.max(1, Math.min(fits, Math.max(good, Math.floor(sharp)))) / sharp;
}
