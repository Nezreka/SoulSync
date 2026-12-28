/** the pocket player in the skin list: a small drawing of it with the cover on its glass */

import type { Stage } from '../scene';

import { alpha, BLACK, css, lighter, WHITE } from '../color';
import { blank } from '../look';
import { cover, disc, linear, slab } from '../pen';
import { pocketLook } from '../pocket/look';

/** 40 wide, 64 high */
export const pocketStage: Stage = {
  paint(g, w, h, scene) {
    const p = pocketLook(scene.look);
    const u = Math.min(w / 40, h / 64);
    const x0 = (w - u * 40) / 2;
    const y0 = (h - u * 64) / 2;
    const fill = (x: number, y: number, bw: number, bh: number, c: string) => {
      g.fillStyle = c;
      g.fillRect(x0 + x * u, y0 + y * u, bw * u, bh * u);
    };
    slab(
      g,
      x0,
      y0,
      40 * u,
      64 * u,
      4.5 * u,
      linear(g, x0, y0, x0 + 40 * u, y0 + 64 * u, [
        [0, lighter(p.body, 0.18)],
        [0.5, p.body],
        [1, p.bodyEnd],
      ]),
    );
    slab(g, x0 + 4 * u, y0 + 4 * u, 32 * u, 25 * u, 1.6 * u, p.frame);
    fill(5, 5, 30, 23, css(p.paper));
    for (let i = 0; i < 4; i++) {
      const y = 7 + i * 5;
      if (i === 1) fill(5, y - 1.4, 13.5, 4.6, css(p.bar));
      fill(6.5, y, 6 + ((i * 5) % 4), 1.7, css(i === 1 ? p.barInk : p.ink));
    }
    cover(g, scene.art, x0 + 18.5 * u, y0 + 5 * u, 16.5 * u, 23 * u, blank(scene.look));
    const cx = x0 + 20 * u;
    const cy = y0 + 46 * u;
    disc(g, cx, cy, 13.9 * u, alpha(BLACK, 0.18));
    disc(g, cx, cy, 13.5 * u, p.wheel);
    disc(g, cx, cy, 5 * u, p.key);
    disc(g, cx, cy, 5 * u, alpha(WHITE, 0.12));
  },
};
