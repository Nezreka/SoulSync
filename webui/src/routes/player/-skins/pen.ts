/** small helpers to draw with, and the shapes more than one stage has */

import { alpha, BLACK, css, darker, lighter, type Rgba, WHITE } from './color';
import { vu } from './decks';
import { family } from './look';

export type Pen = CanvasRenderingContext2D;
type Stops = readonly (readonly [number, Rgba])[];

function fill<G extends CanvasGradient>(g: G, stops: Stops): G {
  for (const [at, c] of stops) g.addColorStop(at, css(c));
  return g;
}

export const linear = (
  g: Pen,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  stops: Stops,
): CanvasGradient => fill(g.createLinearGradient(x0, y0, x1, y1), stops);

export const radial = (g: Pen, x: number, y: number, r: number, stops: Stops): CanvasGradient =>
  fill(g.createRadialGradient(x, y, 0, x, y, Math.max(0.01, r)), stops);

/** colours around a point, from ``turn`` on. an old browser without them gets the first one */
export function around(
  g: Pen,
  x: number,
  y: number,
  turn: number,
  stops: Stops,
): CanvasGradient | string {
  if (typeof g.createConicGradient !== 'function') return css(stops[0][1], 0.3);
  return fill(g.createConicGradient(turn, x, y), stops);
}

type Paint = Rgba | CanvasGradient | string;
const paint = (p: Paint) => (Array.isArray(p) ? css(p as Rgba) : (p as CanvasGradient | string));

export function disc(g: Pen, x: number, y: number, r: number, p: Paint) {
  if (r <= 0) return;
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.fillStyle = paint(p);
  g.fill();
}

export function hoop(g: Pen, x: number, y: number, r: number, wide: number, p: Paint) {
  if (r <= 0) return;
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.lineWidth = wide;
  g.strokeStyle = paint(p);
  g.stroke();
}

export function rounded(g: Pen, x: number, y: number, w: number, h: number, r: number) {
  const k = Math.max(0, Math.min(r, w / 2, h / 2));
  g.beginPath();
  g.moveTo(x + k, y);
  g.arcTo(x + w, y, x + w, y + h, k);
  g.arcTo(x + w, y + h, x, y + h, k);
  g.arcTo(x, y + h, x, y, k);
  g.arcTo(x, y, x + w, y, k);
  g.closePath();
}

export function slab(
  g: Pen,
  x: number,
  y: number,
  w: number,
  h: number,
  r: number,
  p: Paint,
  edge?: { wide: number; paint: Paint },
) {
  rounded(g, x, y, w, h, r);
  g.fillStyle = paint(p);
  g.fill();
  if (!edge) return;
  g.lineWidth = edge.wide;
  g.strokeStyle = paint(edge.paint);
  g.stroke();
}

export function stroke(
  g: Pen,
  x0: number,
  y0: number,
  x1: number,
  y1: number,
  wide: number,
  p: Paint,
  cap: CanvasLineCap = 'butt',
) {
  g.beginPath();
  g.moveTo(x0, y0);
  g.lineTo(x1, y1);
  g.lineWidth = wide;
  g.lineCap = cap;
  g.strokeStyle = paint(p);
  g.stroke();
  g.lineCap = 'butt';
}

export const polar = (x: number, y: number, r: number, a: number): [number, number] => [
  x + r * Math.cos(a),
  y + r * Math.sin(a),
];

/** a soft shadow under something round, ``reach`` times its size */
export function shade(g: Pen, x: number, y: number, radius: number, strength = 0.5, reach = 1.14) {
  const r = radius * reach;
  disc(
    g,
    x,
    y,
    r,
    radial(g, x, y, r, [
      [0, alpha(BLACK, strength)],
      [0.8, alpha(BLACK, strength)],
      [1, alpha(BLACK, 0)],
    ]),
  );
}

/** a screw head */
export function screw(g: Pen, x: number, y: number, r: number, metal: Rgba, turn: number) {
  disc(g, x, y, r, darker(metal, 0.35));
  disc(
    g,
    x,
    y,
    r * 0.86,
    linear(g, x - r, y - r, x + r, y + r, [
      [0, lighter(metal, 0.35)],
      [1, darker(metal, 0.15)],
    ]),
  );
  const [ax, ay] = polar(x, y, r * 0.7, turn);
  const [bx, by] = polar(x, y, -r * 0.7, turn);
  stroke(g, ax, ay, bx, by, r * 0.24, darker(metal, 0.6), 'round');
}

export interface Words {
  size: number;
  color: Rgba;
  /** one of the skin fonts, or a css family */
  font?: string;
  weight?: number | string;
  align?: CanvasTextAlign;
  /** cut with dots past this */
  wide?: number;
  italic?: boolean;
}

export function setFont(g: Pen, size: number, font = 'sans', weight: number | string = 700) {
  const css = font.includes(',') || font.includes("'") ? font : family(font);
  g.font = `${weight} ${size}px ${css}`;
}

/** ``text`` cut to ``wide``, with dots. what's cut is found by halving, a title can be long */
export function cut(g: Pen, text: string, wide: number): string {
  if (g.measureText(text).width <= wide) return text;
  let low = 0;
  let high = text.length;
  while (low < high) {
    const mid = (low + high + 1) >> 1;
    if (g.measureText(`${text.slice(0, mid).trimEnd()}…`).width <= wide) low = mid;
    else high = mid - 1;
  }
  return low ? `${text.slice(0, low).trimEnd()}…` : '';
}

/** words with their middle line at ``y`` */
export function words(g: Pen, text: string, x: number, y: number, w: Words) {
  setFont(g, w.size, w.font, w.weight);
  g.textAlign = w.align ?? 'left';
  g.textBaseline = 'middle';
  g.fillStyle = css(w.color);
  g.fillText(w.wide === undefined ? text : cut(g, text, w.wide), x, y);
}

/** the cover, filling a box. a song without one gets the skin's colours and a note */
export function cover(
  g: Pen,
  art: HTMLImageElement | null,
  x: number,
  y: number,
  w: number,
  h: number,
  blank: { from: Rgba; to: Rgba },
) {
  const iw = art?.naturalWidth ?? 0;
  const ih = art?.naturalHeight ?? 0;
  if (!art || !iw || !ih) {
    g.fillStyle = linear(g, x, y, x + w, y + h, [
      [0, darker(blank.from, 0.25)],
      [1, darker(blank.to, 0.45)],
    ]);
    g.fillRect(x, y, w, h);
    words(g, '♪', x + w / 2, y + h / 2, {
      size: Math.min(w, h) * 0.34,
      color: alpha(WHITE, 0.55),
      align: 'center',
    });
    return;
  }
  const k = Math.max(w / iw, h / ih);
  const sw = w / k;
  const sh = h / k;
  g.drawImage(art, (iw - sw) / 2, (ih - sh) / 2, sw, sh, x, y, w, h);
}

export function clipDisc(g: Pen, x: number, y: number, r: number) {
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.clip();
}

const VU_FROM = -Math.PI * 0.75;
const VU_SWEEP = Math.PI / 2;

export interface VuFace {
  face: Rgba;
  mark: Rgba;
  needle: Rgba;
}

interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** on a narrow face the scale is smaller, its ends stay on it */
function vuShape(b: Box) {
  const reach = Math.min(b.h * 0.8, (b.w / 2 - b.h * 0.08) / (1.16 * Math.cos(Math.PI / 4)));
  const x = b.x + b.w / 2;
  const y = b.y + b.h + b.h * 0.1 - (b.h * 0.8 - reach) * 0.4;
  return { reach, x, y, line: b.h * 0.016 };
}

/** a meter without its needle: the printed scale, its marks where a real one has them, the red end */
export function vuPlate(g: Pen, b: Box, c: VuFace, name: string) {
  const r = b.h * 0.07;
  slab(
    g,
    b.x,
    b.y,
    b.w,
    b.h,
    r,
    linear(g, 0, b.y, 0, b.y + b.h, [
      [0, lighter(c.face, 0.16)],
      [0.5, c.face],
      [1, darker(c.face, 0.14)],
    ]),
  );
  const { reach, x, y, line } = vuShape(b);
  const at = (k: number) => VU_FROM + VU_SWEEP * k;
  const arc = (from: number, to: number, wide: number, color: Rgba) => {
    g.beginPath();
    g.arc(x, y, reach, from, to);
    g.lineWidth = wide;
    g.strokeStyle = css(color);
    g.stroke();
  };
  arc(at(0), at(vu.ZERO_AT), line, c.mark);
  arc(at(vu.ZERO_AT), at(1), line * 3.2, c.needle);
  for (const db of vu.MARKS) {
    const a = at(vu.mark(db));
    const color = db >= 0 ? c.needle : c.mark;
    const [x0, y0] = polar(x, y, reach, a);
    const [x1, y1] = polar(x, y, reach * 1.07, a);
    stroke(g, x0, y0, x1, y1, line * 1.2, color);
    const [tx, ty] = polar(x, y, reach * 1.16, a);
    words(g, db > 0 ? `+${db}` : `${Math.abs(db)}`, tx, ty, {
      size: b.h * 0.075,
      color,
      font: 'condensed',
      align: 'center',
    });
  }
  words(g, 'VU', x, Math.max(b.y + b.h * 0.52, y - reach + b.h * 0.12) + b.h * 0.07, {
    size: b.h * 0.13,
    color: c.mark,
    font: 'condensed',
    align: 'center',
  });
  words(g, name, b.x + b.w * 0.05, b.y + b.h * 0.915, {
    size: b.h * 0.075,
    color: alpha(c.mark, c.mark[3] * 0.7),
    font: 'condensed',
  });
}

/** its needle at ``level``, 0 to 1, and the glass over it */
export function vuHand(g: Pen, b: Box, c: VuFace, level: number) {
  const { reach, x, y, line } = vuShape(b);
  const a = VU_FROM + VU_SWEEP * level;
  const [x0, y0] = polar(x, y, reach * 0.16, a);
  const [x1, y1] = polar(x, y, reach * 1.04, a);
  const r = b.h * 0.07;
  g.save();
  rounded(g, b.x, b.y, b.w, b.h, r);
  g.clip();
  const dx = b.w * 0.012;
  const dy = b.h * 0.02;
  stroke(g, x0 + dx, y0 + dy, x1 + dx, y1 + dy, b.h * 0.018, alpha(BLACK, 0.22), 'round');
  stroke(g, x0, y0, x1, y1, b.h * 0.014, c.needle, 'round');
  disc(g, x, y, b.h * 0.17, darker(c.mark, 0.2));
  g.restore();
  slab(
    g,
    b.x,
    b.y,
    b.w,
    b.h,
    r,
    linear(g, b.x, b.y, b.x + b.w, b.y + b.h, [
      [0, alpha(WHITE, 0.2)],
      [0.38, alpha(WHITE, 0.03)],
      [1, alpha(WHITE, 0)],
    ]),
    { wide: line * 1.4, paint: alpha(BLACK, 0.35) },
  );
}
