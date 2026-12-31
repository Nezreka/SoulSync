/** a skin as a small still picture, with the cover of the song that plays */

import { paintBack, veil } from './back';
import { alpha, BLACK, css } from './color';
import { type Look } from './look';
import { cover, disc, linear, type Pen, slab, stroke } from './pen';
import { Clock, Keep, type Scene } from './scene';
import { WHOLE } from './skin';
import { DRAWN } from './stages';

/** the seek bar in the skin's shape */
export function paintSeek(g: Pen, w: number, h: number, scene: Scene) {
  const { look, at } = scene;
  const wave = scene.wave.length ? scene.wave : null;
  const loud = (i: number, n: number) => (wave ? wave[Math.floor((i * wave.length) / n)] : 0.4);
  if (look.skin.seek === 'line') {
    stroke(g, 1, h / 2, w - 1, h / 2, 2, look.faint, 'round');
    stroke(g, 1, h / 2, w * at, h / 2, 2, look.accent, 'round');
    disc(g, w * at, h / 2, 3.2, look.ink);
  } else if (look.skin.seek === 'dots') {
    const n = 22;
    for (let i = 0; i < n; i++)
      disc(
        g,
        ((i + 0.5) * w) / n,
        h / 2,
        (w / n) * (0.15 + 0.24 * loud(i, n)),
        i / n < at ? look.accent : look.faint,
      );
  } else if (look.skin.seek === 'ticks') {
    const n = 30;
    for (let i = 0; i <= n; i++) {
      const tall = h * (i % 10 === 0 ? 0.6 : i % 5 === 0 ? 0.42 : 0.26);
      const x = 0.5 + ((w - 1) * i) / n;
      stroke(g, x, h * 0.85 - tall, x, h * 0.85, 1, i / n <= at ? look.accent : look.faint);
    }
    stroke(g, w * at, h * 0.08, w * at, h * 0.92, 1.6, look.ink, 'round');
  } else {
    const n = 30;
    const slot = w / n;
    for (let i = 0; i < n; i++) {
      const tall = Math.max(2, loud(i, n) * h * 0.85);
      slab(
        g,
        i * slot + slot * 0.2,
        (h - tall) / 2,
        slot * 0.6,
        tall,
        slot * 0.3,
        i / n < at ? look.accent : look.faint,
      );
    }
  }
}

/** the cover out of focus: drawn tiny, then big again */
function soft(g: Pen, w: number, h: number, art: HTMLImageElement, look: Look) {
  const small = document.createElement('canvas');
  small.width = 7;
  small.height = 9;
  const own = small.getContext('2d');
  if (!own) return;
  cover(own, art, 0, 0, 7, 9, { from: look.ground, to: look.ground });
  g.imageSmoothingEnabled = true;
  g.imageSmoothingQuality = 'high';
  g.drawImage(small, 1, 1, 5, 7, 0, 0, w, h);
}

function behind(g: Pen, w: number, h: number, scene: Scene) {
  const { look, art } = scene;
  const { kind } = look.skin.back;
  paintBack(g, w, h, look, 0);
  if (kind === 'blur' || kind === 'cover') {
    if (art && kind === 'blur') soft(g, w, h, art, look);
    else if (art) cover(g, art, 0, 0, w, h, { from: look.ground, to: look.ground });
    const [top, middle, bottom] = veil(look);
    g.fillStyle = linear(g, 0, 0, 0, h, [
      [0, alpha(look.back[0], top)],
      [0.45, alpha(look.back[0], middle)],
      [1, alpha(look.back[0], bottom)],
    ]);
    g.fillRect(0, 0, w, h);
  }
  if (look.skin.stage !== 'poster') return;
  const tall = h * 0.78;
  cover(g, art, 0, 0, w, tall, { from: look.ground, to: look.ground });
  g.fillStyle = linear(g, 0, tall * 0.5, 0, tall, [
    [0, alpha(look.ground, 0)],
    [1, look.ground],
  ]);
  g.fillRect(0, tall * 0.5, w, tall);
}

/** everything on one canvas: the background, the stage and the seek bar. a
 *  skin that is the whole player has its own on it */
export function paintCard(g: Pen, w: number, h: number, scale: number, scene: Scene) {
  const still = new Clock();
  const keep = new Keep();
  keep.scale = scale;
  still.left.at = 0.42;
  still.right.at = 0.36;
  g.clearRect(0, 0, w, h);
  behind(g, w, h, scene);
  const pad = w * 0.09;
  const { stage } = scene.look.skin;
  const whole = WHOLE.has(stage);
  const bar = whole ? 0 : h * 0.13;
  g.save();
  g.translate(pad, pad);
  DRAWN[stage]?.paint(g, w - pad * 2, h - pad * (whole ? 2 : 2.4) - bar, scene, still, keep);
  g.restore();
  if (!whole) {
    g.save();
    g.translate(pad, h - pad * 0.8 - bar);
    paintSeek(g, w - pad * 2, bar, scene);
    g.restore();
  }
  g.strokeStyle = css(alpha(scene.look.light ? BLACK : scene.look.ink, 0.1));
  g.lineWidth = 1;
  g.strokeRect(0.5, 0.5, w - 1, h - 1);
}
