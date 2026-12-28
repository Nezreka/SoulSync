/**
 * a cassette, and a studio machine with two big reels. the tape is where the
 * song is, and a reel can be wound by hand.
 */

import type { Clock, Handle, Keep, Scene, Stage } from '../scene';

import { alpha, BLACK, darker, lighter, type Rgba, WHITE } from '../color';
import { clamp, reels, turned } from '../decks';
import { type Look, on } from '../look';
import {
  disc,
  hoop,
  linear,
  type Pen,
  polar,
  rounded,
  screw,
  shade,
  slab,
  stroke,
  type VuFace,
  vuHand,
  vuPlate,
  words,
} from '../pen';

/** one whole turn of a reel by hand is this much of the song, in seconds */
const WIND = 8;

interface Round {
  x: number;
  y: number;
  r: number;
}

/** turn one of ``list`` to wind the song. ``perTurn``: seconds for a whole turn */
export function wind(
  list: readonly Round[],
  x: number,
  y: number,
  scene: Scene,
  keep: Keep,
  at: number,
  names: readonly string[],
  perTurn = WIND,
): Handle | null {
  const i = list.findIndex((c) => Math.hypot(x - c.x, y - c.y) <= c.r);
  if (i < 0 || scene.duration <= 0) return null;
  const c = list[i];
  let lastX = x - c.x;
  let lastY = y - c.y;
  let place = at;
  return {
    kind: 'wind',
    move(mx, my) {
      const by = turned(lastX, lastY, mx - c.x, my - c.y);
      lastX = mx - c.x;
      lastY = my - c.y;
      if (names[i]) keep.numbers[names[i]] = (keep.numbers[names[i]] ?? 0) + by;
      place = clamp(place + ((by / (2 * Math.PI)) * perTurn) / scene.duration);
      return place;
    },
  };
}

/** two meters side by side, real left and right */
function meterPair(
  g: Pen,
  x: number,
  y: number,
  w: number,
  h: number,
  colors: VuFace,
  key: string,
  clock: Clock,
  keep: Keep,
) {
  const gap = w * 0.03;
  const wide = (w - gap) / 2;
  const left = { x: 0, y: 0, w: wide, h };
  const right = { x: wide + gap, y: 0, w: wide, h };
  g.save();
  g.translate(x, y);
  keep.layer(g, 'meters', key, w, h, (own) => {
    vuPlate(own, left, colors, 'LEFT');
    vuPlate(own, right, colors, 'RIGHT');
  });
  vuHand(g, left, colors, clock.left.at);
  vuHand(g, right, colors, clock.right.at);
  g.restore();
}

const SHELL = 1.57;

function shell(w: number) {
  const h = w / SHELL;
  return {
    w,
    h,
    label: { x: w * 0.055, y: h * 0.075, w: w * 0.89, h: h * 0.655 },
    window: { x: w * 0.235, y: h * 0.36, w: w * 0.53, h: h * 0.24 },
    left: { x: w * 0.325, y: h * 0.48 },
    right: { x: w * 0.675, y: h * 0.48 },
    hub: w * 0.047,
    full: w * 0.148,
  };
}
type Shell = ReturnType<typeof shell>;

function body(g: Pen, s: Shell, look: Look) {
  const c = look.part('shell', '#1E2024');
  const { w, h } = s;
  const r = w * 0.028;
  slab(
    g,
    0,
    0,
    w,
    h,
    r,
    linear(g, 0, 0, 0, h, [
      [0, lighter(c, 0.14)],
      [0.5, c],
      [1, darker(c, 0.22)],
    ]),
    { wide: 1.2, paint: alpha(lighter(c, 0.3), 0.5) },
  );
  g.beginPath();
  g.moveTo(w * 0.2, h);
  g.lineTo(w * 0.235, h * 0.8);
  g.lineTo(w * 0.765, h * 0.8);
  g.lineTo(w * 0.8, h);
  g.closePath();
  g.fillStyle = linear(g, 0, h * 0.8, 0, h, [
    [0, lighter(c, 0.2)],
    [1, darker(c, 0.05)],
  ]);
  g.fill();
  g.lineWidth = 1;
  g.strokeStyle = linear(g, 0, 0, 0, h, [
    [0, darker(c, 0.4)],
    [1, darker(c, 0.4)],
  ]);
  g.stroke();
  for (const x of [0.3, 0.7]) disc(g, w * x, h * 0.9, w * 0.014, alpha(BLACK, 0.65));
  for (const x of [0.41, 0.59])
    slab(g, w * x - w * 0.013, h * 0.88, w * 0.026, h * 0.045, 1, alpha(BLACK, 0.65));
  for (const [i, [x, y]] of [
    [0.03, 0.05],
    [0.97, 0.05],
    [0.03, 0.95],
    [0.97, 0.95],
  ].entries())
    screw(g, w * x, h * y, w * 0.014, lighter(c, 0.5), 0.5 + i);
  paper(g, s, look);
}

function paper(g: Pen, s: Shell, look: Look) {
  const c = look.part('label', '#E9E4D6');
  const lines = look.part('lines', '#C24B2E');
  const { w, h } = s;
  const b = s.label;
  slab(
    g,
    b.x,
    b.y,
    b.w,
    b.h,
    w * 0.018,
    linear(g, 0, b.y, 0, b.y + b.h, [
      [0, lighter(c, 0.1)],
      [0.5, c],
      [1, darker(c, 0.05)],
    ]),
  );
  // the ruled lines you write on, then the coloured bands around the window
  for (const y of [0.235, 0.325])
    stroke(g, w * 0.15, h * y, w * 0.92, h * y, 1, alpha(lines, 0.45));
  for (const [y, a] of [
    [0.42, 1],
    [0.5, 0.7],
    [0.58, 0.42],
  ])
    slab(g, b.x, h * y, b.w, h * 0.055, 0, alpha(lines, a * lines[3]));
  const side = w * 0.055;
  slab(g, w * 0.075, h * 0.115, side, side, w * 0.008, lines);
  words(g, 'A', w * 0.075 + side / 2, h * 0.115 + side * 0.54, {
    size: side * 0.8,
    color: on(lines, c),
    align: 'center',
    weight: 800,
  });
}

/** the hole a pencil fits in, with its six teeth */
function hub(g: Pen, x: number, y: number, r: number, c: Rgba, turn: number) {
  disc(g, x, y, r * 1.16, darker(c, 0.25));
  disc(g, x, y, r * 1.08, c);
  disc(g, x, y, r * 0.72, [10, 10, 11, 1]);
  for (let i = 0; i < 6; i++) {
    const a = turn + (i * Math.PI) / 3;
    const [x0, y0] = polar(x, y, r * 0.8, a);
    const [x1, y1] = polar(x, y, r * 0.46, a);
    stroke(g, x0, y0, x1, y1, r * 0.2, c);
  }
}

function glass(g: Pen, s: Shell, look: Look, spent: number, wound: number, a: number, b: number) {
  const box = s.window;
  const reel = look.part('reel', '#F1EFEA');
  const r = s.w * 0.02;
  slab(g, box.x, box.y, box.w, box.h, r, look.part('window', '#0B0C0E'));
  g.save();
  rounded(g, box.x, box.y, box.w, box.h, r);
  g.clip();
  for (const [c, wide] of [
    [s.left, spent],
    [s.right, wound],
  ] as const) {
    disc(g, c.x, c.y, wide, [59, 36, 23, 1]);
    for (let q = wide; q > s.hub * 1.25; q -= s.w * 0.007)
      hoop(g, c.x, c.y, q, s.w * 0.0022, alpha(WHITE, 0.055));
  }
  g.restore();
  hub(g, s.left.x, s.left.y, s.hub, reel, a);
  hub(g, s.right.x, s.right.y, s.hub, reel, b);
  slab(
    g,
    box.x,
    box.y,
    box.w,
    box.h,
    r,
    linear(g, box.x, box.y, box.x + box.w, box.y + box.h, [
      [0, alpha(WHITE, 0.18)],
      [0.4, alpha(WHITE, 0)],
    ]),
    { wide: 1.4, paint: alpha(BLACK, 0.45) },
  );
}

/** where the cassette lies, and whether its meters fit under it */
function tapeRoom(w: number, h: number) {
  const wide = Math.min(w, h * 1.06);
  const tall = wide / SHELL;
  const left = h - tall - wide * 0.05;
  const meters = left >= wide * 0.21 ? Math.min(wide * 0.3, left) : 0;
  const all = tall + (meters ? wide * 0.05 + meters : 0);
  return { x: (w - wide) / 2, y: (h - all) / 2, wide, tall, meters };
}

export const cassetteStage: Stage = {
  deck: true,
  paint(g, w, h, scene, clock, keep) {
    const { look, at } = scene;
    const room = tapeRoom(w, h);
    const s = shell(room.wide);
    g.save();
    g.translate(room.x, room.y);
    slab(g, s.w * 0.006, s.h * 0.02, s.w, s.h, s.w * 0.028, alpha(BLACK, 0.35));
    keep.layer(g, 'shell', look.key, s.w, s.h, (own) => body(own, s, look));
    const spent = reels.radius(1 - at, s.hub, s.full);
    const wound = reels.radius(at, s.hub, s.full);
    const tape = s.w * 0.13;
    glass(
      g,
      s,
      look,
      spent,
      wound,
      keep.turn('left', reels.speed(spent, tape), clock),
      keep.turn('right', reels.speed(wound, tape), clock, 0.4),
    );
    const label = look.part('label', '#E9E4D6');
    const pen = on(label, look.part('pen', '#24242B'));
    const line = { color: pen, font: 'hand', wide: s.w * 0.74 };
    words(g, scene.title, s.w * 0.15, s.h * 0.165, { ...line, size: s.w * 0.046 });
    words(g, scene.artist, s.w * 0.15, s.h * 0.275, {
      ...line,
      color: alpha(pen, 0.8),
      size: s.w * 0.034,
      weight: 400,
    });
    if (room.meters) {
      const colors = { face: label, mark: pen, needle: look.part('lines', '#C24B2E') };
      meterPair(g, 0, s.h + s.w * 0.05, s.w, room.meters, colors, look.key, clock, keep);
    }
    g.restore();
  },
  grab(x, y, w, h, scene, keep, at) {
    const room = tapeRoom(w, h);
    const s = shell(room.wide);
    const both = [s.left, s.right].map((c) => ({ x: c.x + room.x, y: c.y + room.y, r: s.full }));
    return wind(both, x, y, scene, keep, at, ['left', 'right']);
  },
};

function machine(g: Pen, w: number, h: number, look: Look) {
  const c = look.part('plate', '#A9ADB3');
  const r = w * 0.045;
  slab(
    g,
    0.5,
    0.5,
    w - 1,
    h - 1,
    r,
    linear(g, 0, 0, w, h, [
      [0, lighter(c, 0.18)],
      [0.5, c],
      [1, darker(c, 0.18)],
    ]),
  );
  // brushed metal
  for (let y = 0; y < h; y += h * 0.011)
    stroke(g, w * 0.012, y, w * 0.988, y, 1, alpha(WHITE, 0.025));
  rounded(g, 0.5, 0.5, w - 1, h - 1, r);
  g.lineWidth = 1;
  g.strokeStyle = 'rgba(255, 255, 255, 0.28)';
  g.stroke();
  for (const [i, [x, y]] of [
    [0.035, 0.035],
    [0.965, 0.035],
    [0.035, 0.965],
    [0.965, 0.965],
  ].entries())
    screw(g, w * x, h * y, w * 0.012, lighter(c, 0.3), i * 0.8);
}

/** the tape from reel to reel, over the rollers and past the heads */
function run(g: Pen, w: number, look: Look, a: Round, b: Round, spent: number, wound: number) {
  const tape = look.part('tape', '#4A2C1C');
  const metal = look.part('reel', '#E3E5E8');
  const y = w * 0.585;
  const from = w * 0.2;
  const to = w * 0.8;
  const line = w * 0.008;
  stroke(g, a.x - spent * 0.92, a.y + spent * 0.38, from - w * 0.018, y, line, tape);
  stroke(g, from, y + w * 0.018, to, y + w * 0.018, line, tape);
  stroke(g, b.x + wound * 0.92, b.y + wound * 0.38, to + w * 0.018, y, line, tape);
  for (const x of [from, to]) {
    disc(g, x, y, w * 0.022, darker(metal, 0.45));
    disc(g, x, y, w * 0.014, metal);
  }
  const head = { x: w * 0.36, y: w * 0.545, w: w * 0.28, h: w * 0.062 };
  slab(
    g,
    head.x,
    head.y,
    head.w,
    head.h,
    w * 0.012,
    linear(g, 0, head.y, 0, head.y + head.h, [
      [0, [58, 60, 65, 1]],
      [1, [23, 24, 26, 1]],
    ]),
  );
  for (let i = 0; i < 3; i++)
    slab(
      g,
      head.x + head.w * (0.12 + i * 0.29),
      head.y + head.h * 0.3,
      head.w * 0.18,
      head.h * 0.7,
      w * 0.004,
      darker(metal, 0.12),
    );
}

function bigReel(g: Pen, c: Round, core: number, tape: number, turn: number, look: Look) {
  const metal = look.part('reel', '#E3E5E8');
  const { x, y, r } = c;
  shade(g, x, y, r, 0.4);
  disc(g, x, y, r, alpha(darker(metal, 0.55), 0.55));
  disc(g, x, y, tape, look.part('tape', '#4A2C1C'));
  for (let q = tape; q > core; q -= r * 0.035) hoop(g, x, y, q, 1, alpha(WHITE, 0.05));
  // three arms and a rim, the tape shows between them
  g.beginPath();
  g.arc(x, y, r, 0, Math.PI * 2);
  g.closePath();
  const half = 0.8;
  // the arms are the same width all along, so the slice narrows towards the hub
  const near = half * 0.62;
  for (let i = 0; i < 3; i++) {
    const a = turn + (i * 2 * Math.PI) / 3;
    const [sx, sy] = polar(x, y, r * 0.9, a - half);
    g.moveTo(sx, sy);
    g.arc(x, y, r * 0.9, a - half, a + half);
    g.arc(x, y, core * 1.2, a + near, a - near, true);
    g.closePath();
  }
  g.fillStyle = linear(g, x - r, y - r, x + r, y + r, [
    [0, lighter(metal, 0.25)],
    [0.5, metal],
    [1, darker(metal, 0.28)],
  ]);
  g.fill('evenodd');
  hoop(g, x, y, r, r * 0.014, darker(metal, 0.35));
  disc(
    g,
    x,
    y,
    core * 0.74,
    linear(g, x - core, y - core, x + core, y + core, [
      [0, lighter(metal, 0.3)],
      [1, darker(metal, 0.35)],
    ]),
  );
  const dark: Rgba = [16, 17, 19, 1];
  disc(g, x, y, core * 0.26, dark);
  for (let i = 0; i < 3; i++) {
    const a = turn + (i * 2 * Math.PI) / 3 + 1.05;
    const [x0, y0] = polar(x, y, core * 0.26, a);
    const [x1, y1] = polar(x, y, core * 0.46, a);
    stroke(g, x0, y0, x1, y1, core * 0.12, dark, 'round');
  }
}

const reelRoom = (w: number, h: number) => {
  const wide = Math.min(w, h * 0.98);
  const tall = wide / 0.98;
  return { wide, tall, x: (w - wide) / 2, y: (h - tall) / 2 };
};

export const reelStage: Stage = {
  deck: true,
  paint(g, w, h, scene, clock, keep) {
    const { look, at } = scene;
    const room = reelRoom(w, h);
    const { wide, tall } = room;
    const r = wide * 0.23;
    const core = r * 0.34;
    const spent = reels.radius(1 - at, core, r * 0.94);
    const wound = reels.radius(at, core, r * 0.94);
    const a = { x: wide * 0.26, y: wide * 0.265, r };
    const b = { x: wide * 0.74, y: wide * 0.265, r };
    const speed = wide * 0.19;
    g.save();
    g.translate(room.x, room.y);
    slab(g, 0, tall * 0.012, wide, tall * 0.988, wide * 0.045, alpha(BLACK, 0.35));
    keep.layer(g, 'machine', look.key, wide, tall, (own) => machine(own, wide, tall, look));
    run(g, wide, look, a, b, spent, wound);
    bigReel(g, a, core, spent, keep.turn('left', reels.speed(spent, speed), clock), look);
    bigReel(g, b, core, wound, keep.turn('right', reels.speed(wound, speed), clock, 0.7), look);
    const face = look.part('face', '#F4EBCF');
    const colors = {
      face,
      mark: on(face, look.part('mark', '#26221B')),
      needle: look.part('needle', '#D6402B'),
    };
    meterPair(
      g,
      wide * 0.06,
      tall * 0.685,
      wide * 0.88,
      tall * 0.265,
      colors,
      look.key,
      clock,
      keep,
    );
    g.restore();
  },
  grab(x, y, w, h, scene, keep, at) {
    const room = reelRoom(w, h);
    const r = room.wide * 0.23;
    const both = [0.26, 0.74].map((k) => ({
      x: room.x + room.wide * k,
      y: room.y + room.wide * 0.265,
      r,
    }));
    return wind(both, x, y, scene, keep, at, ['left', 'right']);
  },
};
