/** two big needles that move with what you hear, and a radio whose dial is the song */

import type { Scene, Stage } from '../scene';

import { clock as time } from '../../-engine/timeline';
import { alpha, BLACK, darker, lighter, type Rgba, WHITE } from '../color';
import { clamp } from '../decks';
import { type Look, on } from '../look';
import {
  disc,
  hoop,
  linear,
  type Pen,
  polar,
  radial,
  shade,
  slab,
  stroke,
  vuHand,
  vuPlate,
  words,
} from '../pen';
import { wind } from './tape';

export const metersStage: Stage = {
  paint(g, w, h, scene, clock, keep) {
    const { look } = scene;
    const stacked = h > w * 0.86;
    const tall = stacked ? Math.min(h, w * 1.24) : Math.min(h, w * 0.4);
    const face = look.part('face', '#F6EBCB');
    const colors = {
      face,
      mark: on(face, look.part('mark', '#2B2116')),
      needle: look.part('needle', '#B3261E'),
    };
    const pad = w * 0.045;
    const box = stacked
      ? { w: w - pad * 2, h: (tall - pad * 3) / 2 }
      : { w: (w - pad * 3) / 2, h: tall - pad * 2 };
    const first = { ...box, x: pad, y: pad };
    const second = stacked ? { ...first, y: pad * 2 + box.h } : { ...first, x: pad * 2 + box.w };
    g.save();
    g.translate(0, (h - tall) / 2);
    keep.layer(g, 'case', look.key, w, tall, (own) => {
      const c = look.part('case', '#2A1A10');
      slab(
        own,
        0.5,
        0.5,
        w - 1,
        tall - 1,
        w * 0.05,
        linear(own, 0, 0, 0, tall, [
          [0, lighter(c, 0.12)],
          [0.5, c],
          [1, darker(c, 0.3)],
        ]),
        { wide: 1, paint: alpha(WHITE, 0.1) },
      );
      vuPlate(own, first, colors, 'LEFT');
      vuPlate(own, second, colors, 'RIGHT');
    });
    vuHand(g, first, colors, clock.left.at);
    vuHand(g, second, colors, clock.right.at);
    g.restore();
  },
};

/** a turn of the tuning knob is this many seconds of the song */
const KNOB = 30;

function dial(w: number, h: number) {
  const tall = Math.min(h, w * 0.86);
  const top = (h - tall) / 2;
  const glass = { x: w * 0.05, y: top + tall * 0.09, w: w * 0.9, h: tall * 0.47 };
  return {
    top,
    tall,
    glass,
    from: glass.x + glass.w * 0.07,
    to: glass.x + glass.w * 0.93,
    knob: { x: w * 0.8, y: top + tall * 0.785, r: Math.min(tall * 0.155, w * 0.14) },
    eye: { x: w * 0.22, y: top + tall * 0.785 },
  };
}
type Dial = ReturnType<typeof dial>;

/** minutes where a radio has its stations, and the song's loudness as the band between them */
function scale(g: Pen, d: Dial, w: number, mark: Rgba, scene: Scene) {
  const { glass } = d;
  const top = glass.y + glass.h * 0.3;
  const base = glass.y + glass.h * 0.8;
  const seconds = scene.duration > 0 ? scene.duration : 240;
  const step = [10, 15, 30, 60, 120, 300, 600, 1800, 3600].find((v) => seconds / v <= 9) ?? 7200;
  const x = (p: number) => d.from + (d.to - d.from) * p;
  for (let s = 0; s <= seconds; s += step) {
    stroke(g, x(s / seconds), top, x(s / seconds), top + glass.h * 0.13, w * 0.005, mark);
    if (s % (step * 2) === 0)
      words(
        g,
        time(s),
        clamp(x(s / seconds), glass.x + w * 0.05, glass.x + glass.w - w * 0.05),
        glass.y + glass.h * 0.16,
        {
          size: glass.h * 0.105,
          color: mark,
          font: 'condensed',
          align: 'center',
        },
      );
    for (let i = 1; i < 5; i++) {
      const f = (s + (step * i) / 5) / seconds;
      if (f <= 1)
        stroke(g, x(f), top, x(f), top + glass.h * 0.07, w * 0.003, alpha(mark, mark[3] * 0.55));
    }
  }
  stroke(g, d.from, top, d.to, top, w * 0.004, mark);
  const bars = scene.wave.length ? scene.wave : Array.from({ length: 56 }, () => 0.3);
  const wide = (d.to - d.from) / bars.length;
  g.fillStyle = `rgba(${mark[0]}, ${mark[1]}, ${mark[2]}, ${mark[3] * 0.32})`;
  for (const [i, v] of bars.entries()) {
    const tall = glass.h * 0.26 * v;
    g.fillRect(d.from + i * wide, base - tall, wide * 0.62, tall);
  }
}

function radio(g: Pen, w: number, d: Dial, look: Look, scene: Scene) {
  const c = look.part('case', '#24150C');
  const face = look.part('face', '#F2D9A0');
  const mark = on(face, look.part('mark', '#3A2413'));
  slab(
    g,
    0.6,
    d.top + 0.6,
    w - 1.2,
    d.tall - 1.2,
    w * 0.06,
    linear(g, 0, d.top, 0, d.top + d.tall, [
      [0, lighter(c, 0.16)],
      [0.5, c],
      [1, darker(c, 0.32)],
    ]),
    { wide: 1.2, paint: alpha(lighter(c, 0.4), 0.35) },
  );
  // a lamp behind the glass
  const lit = scene.playing || !scene.live ? 1 : 0.55;
  const { glass } = d;
  slab(g, glass.x, glass.y, glass.w, glass.h, w * 0.02, darker(face, 1 - 0.92 * lit));
  slab(
    g,
    glass.x,
    glass.y,
    glass.w,
    glass.h,
    w * 0.02,
    radial(g, glass.x + glass.w / 2, glass.y + glass.h / 2, glass.w * 0.56, [
      [0, alpha(lighter(face, 0.45), lit)],
      [1, alpha(face, 0)],
    ]),
    { wide: w * 0.008, paint: alpha(BLACK, 0.5) },
  );
  scale(g, d, w, mark, scene);
}

/** the green tube old radios had: the shadow in it narrows as the sound gets louder */
function magicEye(g: Pen, d: Dial, level: number) {
  const r = d.knob.r * 0.86;
  const { x, y } = d.eye;
  disc(g, x, y, r * 1.16, [10, 10, 10, 1]);
  disc(g, x, y, r, [6, 20, 12, 1]);
  const dark = ((150 - 138 * clamp(level)) * Math.PI) / 180;
  const green: Rgba = [75, 255, 154, 1];
  g.beginPath();
  g.moveTo(x, y);
  g.arc(x, y, r * 0.92, Math.PI / 2 + dark / 2, Math.PI / 2 + 2 * Math.PI - dark / 2);
  g.closePath();
  g.fillStyle = radial(g, x, y, r, [
    [0, alpha(green, 0.95)],
    [1, alpha(green, 0.55)],
  ]);
  g.fill();
  disc(g, x, y, r * 0.34, [5, 5, 5, 1]);
  hoop(g, x, y, r, 1.4, alpha(WHITE, 0.1));
}

function knob(g: Pen, d: Dial, turn: number, c: Rgba) {
  const { x, y, r } = d.knob;
  shade(g, x, y, r, 0.5);
  const face = (from: number, to: number) =>
    linear(g, x - r, y - r, x + r, y + r, [
      [0, lighter(c, from)],
      [1, darker(c, to)],
    ]);
  disc(g, x, y, r, face(0.55, 0.2));
  for (let i = 0; i < 36; i++) {
    const a = turn + (i * Math.PI) / 18;
    const [x0, y0] = polar(x, y, r * 0.9, a);
    const [x1, y1] = polar(x, y, r * 0.99, a);
    stroke(g, x0, y0, x1, y1, r * 0.035, alpha(BLACK, 0.3));
  }
  disc(g, x, y, r * 0.8, face(0.38, 0.05));
  const a = turn - Math.PI / 2;
  const [x0, y0] = polar(x, y, r * 0.48, a);
  const [x1, y1] = polar(x, y, r * 0.72, a);
  stroke(g, x0, y0, x1, y1, r * 0.07, alpha(WHITE, 0.85), 'round');
}

/** drag along the glass or turn the knob to go somewhere. the eye closes with the loudness */
export const tunerStage: Stage = {
  paint(g, w, h, scene, clock, keep) {
    const { look } = scene;
    const d = dial(w, h);
    const { glass } = d;
    slab(g, 0, d.top + d.tall * 0.014, w, d.tall * 0.986, w * 0.06, alpha(BLACK, 0.35));
    const lit = scene.playing || !scene.live;
    const key = `${look.key}|${scene.duration}|${scene.wave.length}|${scene.title}|${lit}`;
    keep.layer(g, 'radio', key, w, h, (own) => radio(own, w, d, look, scene));
    const x = d.from + (d.to - d.from) * scene.at;
    const c = look.part('needle', '#D6402B');
    const line = (inset: number, wide: number, color: Rgba) =>
      stroke(
        g,
        x,
        glass.y + glass.h * inset,
        x,
        glass.y + glass.h * (1 - inset),
        wide,
        color,
        'round',
      );
    line(0.1, w * 0.018, alpha(c, 0.35));
    line(0.07, w * 0.006, c);
    slab(
      g,
      glass.x,
      glass.y,
      glass.w,
      glass.h,
      w * 0.02,
      linear(g, glass.x, glass.y, glass.x + glass.w, glass.y + glass.h, [
        [0, alpha(WHITE, 0.24)],
        [0.36, alpha(WHITE, 0)],
      ]),
    );
    magicEye(g, d, (clock.left.at + clock.right.at) / 2);
    knob(g, d, ((scene.at * scene.duration) / KNOB) * 2 * Math.PI, look.part('case', '#24150C'));
  },
  grab(x, y, w, h, scene, keep, at) {
    const d = dial(w, h);
    const { glass } = d;
    if (x >= glass.x && x <= glass.x + glass.w && y >= glass.y && y <= glass.y + glass.h)
      return { kind: 'dial', move: (mx) => clamp((mx - d.from) / (d.to - d.from)) };
    return wind([{ ...d.knob, r: d.knob.r * 1.15 }], x, y, scene, keep, at, [], KNOB);
  },
};
