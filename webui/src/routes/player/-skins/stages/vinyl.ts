/**
 * a turntable. the grooves are the song's own loudness, and the needle is
 * over what plays. lift the arm and the music stops, put it down and it goes
 * on there.
 */

import type { Scene, Stage } from '../scene';

import { alpha, BLACK, darker, lighter, luminance, type Rgba, WHITE } from '../color';
import { vinyl } from '../decks';
import { blank } from '../look';
import { around, clipDisc, cover, disc, hoop, linear, type Pen, shade, slab, stroke } from '../pen';

/** where things are on a deck ``side`` wide */
function deck(side: number) {
  const r = side * 0.42;
  const x = side * 0.44;
  const y = side * 0.55;
  return { x, y, r, px: x + vinyl.PIVOT_X * r, py: y + vinyl.PIVOT_Y * r };
}
type Deck = ReturnType<typeof deck>;

function record(g: Pen, side: number, scene: Scene) {
  const { look, wave } = scene;
  const d = deck(side);
  const wax = look.part('record', '#0C0C0E');
  const plate = look.part('plate', '#3A2616');
  // a groove is a line of light: white on dark wax, dark on bright
  const shine = luminance(wax) > 0.35 ? BLACK : WHITE;
  slab(
    g,
    0.5,
    0.5,
    side - 1,
    side - 1,
    side * 0.05,
    linear(g, 0, 0, side, side, [
      [0, lighter(plate, 0.1)],
      [0.5, plate],
      [1, darker(plate, 0.25)],
    ]),
    { wide: 1, paint: alpha(WHITE, 0.1) },
  );
  // on a white deck a deep shadow looks like dirt
  if (look.light) shade(g, d.x, d.y, d.r * 1.02, 0.34, 1.05);
  else shade(g, d.x, d.y, d.r * 1.03, 0.55);
  disc(g, d.x, d.y, d.r * 1.03, [26, 26, 28, 1]);
  disc(g, d.x, d.y, d.r, wax);
  grooves(g, d, wave, shine);
  // the light stays where the lamp is while the record turns under it
  const none = alpha(shine, 0);
  const some = alpha(shine, 0.17);
  disc(
    g,
    d.x,
    d.y,
    d.r * vinyl.OUTER,
    around(g, d.x, d.y, (-32 * Math.PI) / 180, [
      [0, some],
      [0.07, none],
      [0.43, none],
      [0.5, some],
      [0.57, none],
      [0.93, none],
      [1, some],
    ]),
  );
  hoop(g, d.x, d.y, d.r * 0.995, 1.2, alpha(shine, 0.22));
}

/** a ring per moment of the song, brighter where it's loud. a quiet bridge is a dark band, as on a real record */
function grooves(g: Pen, d: Deck, wave: readonly number[], shine: Rgba) {
  const rings = 84;
  const wide = (d.r * (vinyl.OUTER - vinyl.INNER)) / rings;
  for (let i = 0; i < rings; i++) {
    const p = i / (rings - 1);
    const loud = wave.length
      ? wave[Math.floor(p * (wave.length - 1))]
      : 0.35 + (0.2 * ((i * 7) % 5)) / 5;
    hoop(g, d.x, d.y, vinyl.radius(p) * d.r, wide * 0.6, alpha(shine, 0.03 + 0.17 * loud));
  }
}

function label(g: Pen, d: Deck, scene: Scene, turn: number) {
  const r = d.r * 0.36;
  g.save();
  g.translate(d.x, d.y);
  g.rotate(turn);
  g.save();
  clipDisc(g, 0, 0, r);
  cover(g, scene.art, -r, -r, r * 2, r * 2, blank(scene.look));
  g.restore();
  hoop(g, 0, 0, r, 1, alpha(BLACK, 0.35));
  disc(g, 0, 0, r * 0.104, alpha(BLACK, 0.55));
  disc(
    g,
    0,
    0,
    r * 0.072,
    linear(g, -r * 0.07, -r * 0.07, r * 0.07, r * 0.07, [
      [0, [241, 241, 241, 1]],
      [1, [142, 142, 146, 1]],
    ]),
  );
  g.restore();
}

/** the arm, seen from above. lifted, it's nearer to the lamp: its shadow moves away */
function arm(g: Pen, d: Deck, angle: number, lift: number, metal: Rgba) {
  const { r, px, py } = d;
  disc(g, px + r * 0.02, py + r * 0.03, r * 0.17, alpha(BLACK, 0.35));
  disc(
    g,
    px,
    py,
    r * 0.16,
    linear(g, px - r * 0.16, py - r * 0.16, px + r * 0.16, py + r * 0.16, [
      [0, darker(metal, 0.1)],
      [1, darker(metal, 0.62)],
    ]),
  );
  const long = vinyl.ARM * r;
  g.save();
  g.translate(px + r * (0.02 + 0.05 * lift), py + r * (0.03 + 0.08 * lift));
  g.rotate(angle);
  shape(g, r, long, alpha(BLACK, 0.3), null);
  g.restore();
  g.save();
  g.translate(px, py);
  g.rotate(angle);
  const tube = linear(g, 0, -r * 0.025, 0, r * 0.025, [
    [0, lighter(metal, 0.4)],
    [0.5, metal],
    [1, darker(metal, 0.35)],
  ]);
  shape(g, r, long, tube, metal);
  g.restore();
  disc(
    g,
    px,
    py,
    r * 0.085,
    linear(g, px - r * 0.08, py - r * 0.08, px + r * 0.08, py + r * 0.08, [
      [0, lighter(metal, 0.5)],
      [1, darker(metal, 0.3)],
    ]),
  );
}

function shape(g: Pen, r: number, long: number, tube: CanvasGradient | Rgba, metal: Rgba | null) {
  stroke(g, -r * 0.27, 0, long * 0.9, 0, r * 0.045, tube, 'round');
  // the weight behind the pivot, the head in front
  slab(g, -r * 0.3, -r * 0.075, r * 0.16, r * 0.15, r * 0.03, tube);
  g.save();
  g.translate(long * 0.9, 0);
  g.rotate((-14 * Math.PI) / 180);
  const head = metal
    ? linear(g, 0, -r * 0.06, 0, r * 0.06, [
        [0, darker(metal, 0.55)],
        [1, darker(metal, 0.78)],
      ])
    : tube;
  slab(g, -long * 0.015, -r * 0.052, long * 0.145, r * 0.104, r * 0.02, head);
  stroke(g, long * 0.03, -r * 0.05, long * 0.05, -r * 0.13, r * 0.016, tube, 'round');
  g.restore();
}

export const vinylStage: Stage = {
  deck: true,
  paint(g, w, h, scene, clock, keep) {
    const side = Math.min(w, h);
    const off = scene.off || (!scene.playing && scene.live && !scene.held);
    const to = off ? vinyl.rest() : vinyl.angle(scene.at);
    const angle = keep.ease('arm', to, clock, 5.5, !scene.live || (scene.held && !scene.off));
    const lift = keep.ease('lift', scene.held ? 1 : 0, clock, 14, !scene.live);
    g.save();
    g.translate((w - side) / 2, (h - side) / 2);
    keep.layer(
      g,
      'record',
      `${scene.look.key}|${scene.wave.length}|${scene.title}`,
      side,
      side,
      (own) => record(own, side, scene),
    );
    const d = deck(side);
    label(g, d, scene, clock.turned * 2 * Math.PI * vinyl.TURNS_PER_SECOND);
    // where the needle runs now
    if (!off) hoop(g, d.x, d.y, vinyl.radius(scene.at) * d.r, 1.2, alpha(scene.look.accent, 0.55));
    arm(g, d, angle, lift, scene.look.part('arm', '#D9D4CB'));
    g.restore();
    return angle !== to || lift !== (scene.held ? 1 : 0);
  },
  grab(x, y, w, h, scene, keep) {
    const side = Math.min(w, h);
    const d = deck(side);
    const at = (px: number, py: number): [number, number] => [
      px - (w - side) / 2,
      py - (h - side) / 2,
    ];
    const [ax, ay] = at(x, y);
    const angle = keep.numbers.arm ?? vinyl.rest();
    const dx = ax - d.px;
    const dy = ay - d.py;
    const along = dx * Math.cos(angle) + dy * Math.sin(angle);
    const beside = Math.abs(-dx * Math.sin(angle) + dy * Math.cos(angle));
    const reach = Math.max(12, side * 0.035);
    if (along < -reach || along > vinyl.ARM * d.r + reach || beside > reach) return null;
    return {
      kind: 'arm',
      move: (mx, my) => {
        const [bx, by] = at(mx, my);
        return vinyl.at((bx - d.x) / d.r, (by - d.y) / d.r);
      },
    };
  },
};
