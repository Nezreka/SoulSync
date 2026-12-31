/** the hi-fi stack in the skin list: a small drawing of it, the cover is its disc */

import type { Stage } from '../scene';

import { BLACK, darker, lighter, type Rgba, WHITE } from '../color';
import { alpha } from '../color';
import { blank } from '../look';
import { cover, clipDisc, disc, linear, slab, stroke } from '../pen';
import { rackLook } from '../rack/look';

/** 48 wide, 66 high */
export const rackStage: Stage = {
  paint(g, w, h, scene) {
    const r = rackLook(scene.look);
    const u = Math.min(w / 48, h / 66);
    const x0 = (w - u * 48) / 2;
    const y0 = (h - u * 66) / 2;
    const box = (x: number, y: number, bw: number, bh: number, c: Rgba | CanvasGradient) =>
      slab(g, x0 + x * u, y0 + y * u, bw * u, bh * u, 0, c);
    const line = (x: number, y: number, x1: number, y1: number, wide: number, c: Rgba) =>
      stroke(g, x0 + x * u, y0 + y * u, x0 + x1 * u, y0 + y1 * u, wide * u, c);
    const round = (x: number, y: number, rad: number, c: Rgba) =>
      disc(g, x0 + x * u, y0 + y * u, rad * u, c);
    box(0, 0, 48, 66, r.wood);
    for (const [y, high] of [
      [0, 21.8],
      [22.4, 19],
      [42, 24],
    ])
      box(
        2,
        y,
        44,
        high,
        linear(g, 0, y0 + y * u, 0, y0 + (y + high) * u, [
          [0, lighter(r.metal, 0.25)],
          [0.5, r.metal],
          [1, darker(r.metal, 0.18)],
        ]),
      );
    // the deck
    box(4.5, 2.5, 14, 14, r.glass);
    const [cx, cy, rad] = [x0 + 11.5 * u, y0 + 9.5 * u, 6.5 * u];
    g.save();
    clipDisc(g, cx, cy, rad);
    cover(g, scene.art, cx - rad, cy - rad, rad * 2, rad * 2, blank(scene.look));
    g.restore();
    round(11.5, 9.5, 1.4, r.metal);
    box(20.5, 2.5, 23, 14, r.glass);
    for (let i = 0; i < 4; i++) box(33 + i * 2.4, 4.5, 1.6, 3, r.glow);
    box(22.5, 9.6, 15, 1.3, r.glow);
    box(22.5, 13.4, 19, 1, alpha(r.glow, 0.25));
    box(22.5, 13.4, 19 * Math.max(0.35, scene.at), 1, r.glow);
    for (let i = 0; i < 6; i++) box(4.5 + i * 6.6, 18, 6, 2.4, r.key);
    // the ten sliders, eight at this size
    [29, 28, 30, 33, 34, 32, 29, 27].forEach((y, i) => {
      const x = 6 + i * 5;
      box(x, 24.5, 0.9, 14.5, BLACK);
      box(x - 1.2, y, 3.3, 2, r.key);
      box(x + 2.5, 39 - (i % 3) * 2.6 - 4, 1, 4 + (i % 3) * 2.6, alpha(r.glow, 0.9));
    });
    // the amplifier
    for (const x of [4.5, 25]) {
      box(x, 44.5, 18.5, 10, r.face);
      line(x + 9.25, 54.5, x + (x < 10 ? 5.6 : 7), 46.4, 0.45, r.needle);
    }
    for (let i = 0; i < 3; i++) {
      round(8 + i * 6.5, 60.4, 2.1, darker(r.key, 0.3));
      round(8 + i * 6.5, 60.2, 1.8, r.key);
    }
    round(36, 60.2, 4.9, darker(r.key, 0.35));
    round(36, 60, 4.5, r.key);
    round(36, 60, 4.5, alpha(WHITE, 0.12));
    line(36, 60, 33.6, 57, 0.7, r.needle);
  },
};
