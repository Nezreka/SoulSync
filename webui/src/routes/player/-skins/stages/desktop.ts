/** the 1995 desktop in the skin list: a small drawing of the window with the cover in it */

import type { Stage } from '../scene';

import { css, type Rgba } from '../color';
import { oldLook } from '../desktop/look';
import { blank } from '../look';
import { cover, linear } from '../pen';

/** 48 dots wide, 56 high */
export const desktopStage: Stage = {
  paint(g, w, h, scene) {
    const o = oldLook(scene.look);
    const u = Math.min(w / 48, h / 56);
    const x0 = (w - u * 48) / 2;
    const y0 = (h - u * 56) / 2;
    const fill = (x: number, y: number, bw: number, bh: number, c: string | CanvasGradient) => {
      g.fillStyle = c;
      g.fillRect(x0 + x * u, y0 + y * u, bw * u, bh * u);
    };
    const box = (x: number, y: number, bw: number, bh: number, c: Rgba, inward = false) => {
      fill(x, y, bw, bh, css(inward ? o.shade : o.light));
      fill(x + 1, y + 1, bw - 1, bh - 1, css(inward ? o.light : o.dark));
      fill(x + 1, y + 1, bw - 2, bh - 2, css(c));
    };
    box(0, 0, 48, 56, o.face);
    fill(
      2,
      2,
      44,
      6,
      linear(g, x0 + 2 * u, 0, x0 + 46 * u, 0, [
        [0, o.title],
        [1, o.titleEnd],
      ]),
    );
    for (let i = 0; i < 3; i++) box(28 + i * 6, 2, 5, 5, o.face);
    box(4, 10, 25, 25, o.glass, true);
    cover(g, scene.art, x0 + 5 * u, y0 + 11 * u, 23 * u, 23 * u, blank(scene.look));
    // the switches beside the picture
    for (let i = 0; i < 4; i++) {
      box(32, 12 + i * 6, 4, 4, o.paper, true);
      fill(37, 13 + i * 6, 6 + (i % 2) * 2, 1.6, css(o.soft));
    }
    box(4, 37, 40, 9, o.paper, true);
    for (let i = 0; i < 19; i++) {
      const v = scene.wave.length ? scene.wave[Math.floor((i * scene.wave.length) / 19)] : 0.6;
      const high = Math.min(6, Math.max(1, v * 6));
      fill(5.5 + i * 2, 45 - high, 1.5, high, css(i < 8 ? o.played : o.ahead));
    }
    for (let i = 0; i < 4; i++) box(4 + i * 10 + (i === 3 ? 1 : 0), 48, 9, 6, o.face);
  },
};
