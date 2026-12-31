/** a cd, a cover with the song as a ring around it, and a snow globe */

import type { Keep, Scene, Stage } from '../scene';

import { alpha, BLACK, darker, lighter, type Rgba, WHITE } from '../color';
import { ring, SnowField } from '../decks';
import { blank, on } from '../look';
import {
  around,
  clipDisc,
  cover,
  disc,
  hoop,
  linear,
  type Pen,
  polar,
  radial,
  shade,
  slab,
  stroke,
  words,
} from '../pen';
import { wrap } from './flat';

/** the colours light breaks into on the tracks: two fans facing each other */
function rainbow(g: Pen, x: number, y: number, r: number, turn: number, k: number, shine: Rgba) {
  const c = (red: number, green: number, blue: number, a: number): Rgba => [
    red,
    green,
    blue,
    a * k,
  ];
  const fan: [number, Rgba][] = [
    [0, alpha(shine, k)],
    [0.03, c(255, 92, 138, 0.7)],
    [0.06, c(255, 210, 92, 0.7)],
    [0.09, c(98, 240, 160, 0.6)],
    [0.12, c(92, 184, 255, 0.6)],
    [0.17, c(160, 108, 255, 0)],
  ];
  // there and back from each end, then the same on the other side
  const half = [...fan, ...fan.map(([at, p]): [number, Rgba] => [0.5 - at, p]).reverse()];
  const all = [...half, ...half.slice(1).map(([at, p]): [number, Rgba] => [at + 0.5, p])];
  disc(g, x, y, r, around(g, x, y, ((turn - 40) * Math.PI) / 180, all));
}

/** the cover printed on it, or a burned one with the title in marker. its colours move with your pointer */
export const discStage: Stage = {
  deck: true,
  paint(g, w, h, scene, clock, keep) {
    const { look, lean } = scene;
    const r = Math.min(w, h) / 2 - 6;
    const x = w / 2;
    const y = h / 2;
    const c = look.part('disc', '#D7DBE2');
    const burned = 'pen' in look.skin.parts;
    shade(g, x, y, r, 0.5, 1.05);
    disc(
      g,
      x,
      y,
      r,
      linear(g, x - r, y - r, x + r, y + r, [
        [0, lighter(c, 0.35)],
        [0.5, c],
        [1, darker(c, 0.18)],
      ]),
    );
    g.save();
    g.translate(x, y);
    g.rotate((clock.turned * 150 * Math.PI) / 180);
    if (burned) marker(g, r, scene, keep);
    else {
      const wide = r * 0.955;
      clipDisc(g, 0, 0, wide);
      cover(g, scene.art, -wide, -wide, wide * 2, wide * 2, blank(look));
    }
    g.restore();
    rainbow(
      g,
      x,
      y,
      r * 0.956,
      lean.x * 70 + lean.y * 30,
      burned ? 0.5 : 0.34,
      look.part('shine', '#FFFFFF'),
    );
    hoop(g, x, y, r * 0.995, 1.2, alpha(WHITE, 0.45));
    disc(g, x, y, r * 0.3, alpha(c, 0.92));
    hoop(g, x, y, r * 0.3, 1, alpha(WHITE, 0.35));
    hoop(g, x, y, r * 0.21, r * 0.02, darker(c, 0.12));
    disc(g, x, y, r * 0.115, look.ground);
    hoop(g, x, y, r * 0.115, 1.2, alpha(BLACK, 0.35));
  },
};

function marker(g: Pen, r: number, scene: Scene, keep: Keep) {
  const pen = scene.look.part('pen', '#16251C');
  const style = { color: pen, font: 'hand', align: 'center' as const };
  const size = r * 0.12;
  const lines = wrap(g, scene.title, r * 1.32, size, 'hand', 700, 2, keep);
  for (const [i, line] of lines.entries())
    words(g, line, 0, -r * 0.68 + i * size * 1.14, { ...style, size });
  words(g, scene.artist, 0, r * 0.62, {
    ...style,
    color: alpha(pen, 0.8),
    size: r * 0.09,
    weight: 400,
    wide: r * 1.2,
  });
}

const RING = 0.395;

/** what you hear as rays, the song as a ring. drag the ring to go somewhere */
export const orbitStage: Stage = {
  deck: true,
  hears: true,
  paint(g, w, h, scene, clock, keep) {
    const { look } = scene;
    const side = Math.min(w, h);
    const x = w / 2;
    const y = h / 2;
    const inner = side * (RING + 0.026);
    const room = side * (0.5 - RING - 0.03);
    const n = 96;
    for (let i = 0; i < n; i++) {
      // bass at the top on both sides, treble at the bottom
      const half = i < n / 2 ? i : n - 1 - i;
      const band = Math.min(
        clock.bands.length - 1,
        Math.floor((half * 2 * clock.bands.length) / n),
      );
      const v = clock.bands[band] * clock.pace;
      const a = -Math.PI / 2 + ((i + 0.5) * 2 * Math.PI) / n;
      const [x0, y0] = polar(x, y, inner, a);
      const [x1, y1] = polar(x, y, inner + room * (0.06 + 0.94 * v), a);
      stroke(g, x0, y0, x1, y1, side * 0.0085, alpha(look.accent, 0.3 + 0.7 * v), 'round');
    }
    const r = side * RING;
    const wide = side * 0.014;
    hoop(g, x, y, r, wide, look.faint);
    if (scene.at > 0) {
      g.beginPath();
      g.arc(x, y, r, -Math.PI / 2, ring.angle(scene.at));
      g.lineWidth = wide;
      g.lineCap = 'round';
      g.strokeStyle = `rgba(${look.accent.join(', ')})`;
      g.stroke();
      g.lineCap = 'butt';
    }
    const [kx, ky] = polar(x, y, r, ring.angle(scene.at));
    const grown = keep.ease('knob', scene.held ? 1 : 0, clock, 16, !scene.live);
    disc(g, kx, ky, side * 0.045 * grown, alpha(look.accent, 0.3));
    disc(g, kx, ky, side * 0.021, look.ink);
    const c = side * 0.33;
    shade(g, x, y + side * 0.008, c, 0.4, 1.1);
    g.save();
    clipDisc(g, x, y, c);
    cover(g, scene.art, x - c, y - c, c * 2, c * 2, blank(look));
    g.restore();
    return grown !== (scene.held ? 1 : 0);
  },
  grab(x, y, w, h, _scene, _keep, at) {
    const side = Math.min(w, h);
    const dx = x - w / 2;
    const dy = y - h / 2;
    if (Math.abs(Math.hypot(dx, dy) - side * RING) > Math.max(12, side * 0.035)) return null;
    let last = at;
    return {
      kind: 'ring',
      move(mx, my) {
        last = ring.drag(last, ring.progress(mx - w / 2, my - h / 2));
        return last;
      },
    };
  },
};

function base(g: Pen, w: number, h: number, wood: Rgba) {
  const top = h * 0.78;
  g.beginPath();
  g.ellipse(w * 0.5, h * 0.977, w * 0.38, h * 0.0225, 0, 0, Math.PI * 2);
  g.fillStyle = 'rgba(0, 0, 0, 0.35)';
  g.fill();
  g.beginPath();
  g.moveTo(w * 0.25, top);
  g.lineTo(w * 0.75, top);
  g.lineTo(w * 0.84, h * 0.985);
  g.lineTo(w * 0.16, h * 0.985);
  g.closePath();
  g.fillStyle = linear(g, w * 0.16, 0, w * 0.84, 0, [
    [0, darker(wood, 0.3)],
    [0.33, lighter(wood, 0.18)],
    [0.66, wood],
    [1, darker(wood, 0.4)],
  ]);
  g.fill();
  slab(g, w * 0.17, h * 0.955, w * 0.66, h * 0.012, 2, [201, 162, 74, 1]);
}

function snowOf(keep: Keep): SnowField {
  return (keep.things.snow ??= new SnowField()) as SnowField;
}

const GLOBE = 0.9;
const globeRoom = (w: number, h: number) => {
  const wide = Math.min(w, h * GLOBE);
  const tall = wide / GLOBE;
  return { wide, tall, x: (w - wide) / 2, y: (h - tall) / 2 };
};

/** the cover in a snow globe. your pointer stirs it */
export const globeStage: Stage = {
  alive: true,
  paint(g, w, h, scene, clock, keep) {
    const { look } = scene;
    const room = globeRoom(w, h);
    const { wide, tall } = room;
    const snow = snowOf(keep);
    if (scene.live) snow.step(clock.dt, ((clock.left.at + clock.right.at) / 2) * clock.pace);
    const wood = look.part('base', '#4A2F1C');
    const x = wide / 2;
    const r = wide * 0.46;
    const y = r;
    g.save();
    g.translate(room.x, room.y);
    keep.layer(g, 'base', look.key, wide, tall, (own) => base(own, wide, tall, wood));
    g.save();
    clipDisc(g, x, y, r * 0.97);
    cover(g, scene.art, x - r, y - r, r * 2, r * 2, blank(look));
    g.restore();
    disc(
      g,
      x,
      y,
      r * 0.97,
      radial(g, x, y, r * 0.97, [
        [0, alpha(BLACK, 0)],
        [0.62, alpha(BLACK, 0)],
        [0.9, alpha(BLACK, 0.2)],
        [1, alpha(BLACK, 0.52)],
      ]),
    );
    const white = look.part('snow', '#FFFFFF');
    for (let i = 0; i < snow.count; i++)
      disc(
        g,
        x + snow.x[i] * r * 0.95,
        y + snow.y[i] * r * 0.95,
        r * 0.0105 * snow.size[i],
        alpha(white, Math.min(1, 0.55 + 0.3 * snow.size[i])),
      );
    hoop(g, x, y, r * 0.975, 1.6, alpha(WHITE, 0.34));
    const lx = x - r * 0.42;
    const ly = y - r * 0.5;
    disc(
      g,
      lx,
      ly,
      r * 0.4,
      radial(g, lx, ly, r * 0.4, [
        [0, alpha(WHITE, 0.46)],
        [1, alpha(WHITE, 0)],
      ]),
    );
    g.beginPath();
    g.arc(x, y, r * 0.86, (20 * Math.PI) / 180, (76 * Math.PI) / 180);
    g.lineWidth = r * 0.028;
    g.lineCap = 'round';
    g.strokeStyle = 'rgba(255, 255, 255, 0.26)';
    g.stroke();
    g.lineCap = 'butt';
    words(g, scene.title, wide / 2, tall - wide * 0.09, {
      size: wide * 0.05,
      color: on(wood, [243, 223, 168, 1]),
      font: 'script',
      align: 'center',
      wide: wide * 0.52,
    });
    g.restore();
  },
  brush(dx, dy, w, keep) {
    snowOf(keep).stir((dx / w) * 1.6, (dy / w) * 1.6);
  },
};
