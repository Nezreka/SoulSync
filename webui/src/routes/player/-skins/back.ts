/** what's behind a skin, drawn small and stretched: soft lights need no sharp pixels */

import type { Look } from './look';

import { alpha, css } from './color';
import { linear, type Pen, radial } from './pen';

/** how solid the first colour is over a cover: enough for words anywhere on it */
export function veil(look: Look): [number, number, number] {
  const { dim } = look.skin.back;
  return [Math.min(1, dim + 0.08), Math.min(1, dim + 0.16), Math.max(dim, 0.9)];
}

/** flat, fade and glow: the backgrounds that are only colours */
export function paintBack(g: Pen, w: number, h: number, look: Look, turned: number) {
  const first = look.back[0];
  g.fillStyle = css(first);
  g.fillRect(0, 0, w, h);
  if (look.skin.back.kind === 'fade') {
    const n = look.back.length - 1;
    g.fillStyle = linear(
      g,
      0,
      0,
      0,
      h,
      n
        ? look.back.map((c, i) => [i / n, c] as const)
        : [
            [0, first],
            [1, first],
          ],
    );
    g.fillRect(0, 0, w, h);
  }
  if (look.skin.back.kind !== 'glow') return;
  const lights = look.back.length > 1 ? look.back.slice(1) : [first];
  const t = turned * 0.06;
  for (const [i, c] of lights.entries()) {
    const a = t * (1 + i * 0.35) + i * 2.4;
    const x = w * (0.5 + 0.42 * Math.cos(a));
    const y = h * (0.3 + 0.22 * i + 0.1 * Math.sin(a * 1.3));
    const r = Math.max(w, h) * (0.5 - i * 0.06);
    g.fillStyle = radial(g, x, y, r, [
      [0, alpha(c, c[3] * 0.62)],
      [1, alpha(c, 0)],
    ]);
    g.fillRect(0, 0, w, h);
  }
  // the buttons keep a calm ground
  g.fillStyle = linear(g, 0, 0, 0, h, [
    [0.55, alpha(first, 0)],
    [1, alpha(first, 0.72)],
  ]);
  g.fillRect(0, 0, w, h);
}
