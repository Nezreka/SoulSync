import type { HolidayId } from './holidays';
import type { Journey } from './journey';

import atlas from '../../../../../static/screensaver/festive.json';
import plan from '../../../../../static/screensaver/journey.json';
const towns = {
  christmas: 'town0',
  halloween: 'town1',
  thanksgiving: 'town2',
  fireworks: 'town3',
} as const;
const outskirts = {
  christmas: 'more',
  halloween: 'more1',
  thanksgiving: 'more2',
  fireworks: 'more3',
} as const;
const motors = {
  fleet: 'cars',
  commuters: 'commuters',
  workday: 'workday',
  locals: 'locals',
} as const;
export function paintings(h: HolidayId | null) {
  if (!h) return [];
  return [
    towns[h],
    outskirts[h],
    ...(h === 'christmas'
      ? [
          'coast',
          'winter',
          'snowpasture',
          'tunnel',
          'cove',
          ...Object.keys(approaches).map((name) => 'snow' + name),
          ...Object.values(motors),
        ]
      : []),
  ].map((id) => 'fest-' + id + '.png');
}
export function winterCar(j: Journey, sheet: string, index: number) {
  if (j.holiday !== 'christmas' || !Object.hasOwn(motors, sheet)) return;
  const id = motors[sheet as keyof typeof motors];
  const img = j.art.get('fest-' + id + '.png');
  if (img) return { img, rect: atlas.frames[id][index], lights: id + index };
}
// Cache the four small additive halos. No pixel reads or gradients per bulb per frame.
const halos: HTMLCanvasElement[] = [];
function halo(color: number) {
  if (halos[color]) return halos[color];
  const tile = document.createElement('canvas');
  tile.width = tile.height = 40;
  const ctx = tile.getContext('2d')!;
  const tint = ['#ffba5a', '#ff342d', '#53beff', '#43ffad'][color];
  const g = ctx.createRadialGradient(20, 20, 0, 20, 20, 20);
  g.addColorStop(0, '#fffceb');
  g.addColorStop(0.14, tint);
  g.addColorStop(0.45, tint + '55');
  g.addColorStop(1, tint + '00');
  ctx.fillStyle = g;
  ctx.fillRect(0, 0, 40, 40);
  halos[color] = tile;
  return tile;
}
export function sparkle(
  j: Journey,
  id: string,
  x: number,
  y: number,
  w: number,
  h: number,
  rect: number[],
) {
  const bulbs = atlas.lights[id as keyof typeof atlas.lights];
  if (!bulbs) return;
  const c = j.c,
    base = c.globalAlpha;
  c.save();
  c.globalCompositeOperation = 'lighter';
  const size = Math.min(28, Math.max(10, w * 0.028));
  for (const [u, v, color] of bulbs) {
    const px = x + (w * u) / rect[2],
      py = y + (h * v) / rect[3];
    const group = Math.floor(u / 195) + id.length;
    const phase = j.time * (1.2 + (group % 4) * 0.36) + group;
    const pulse =
      0.5 + 0.5 * Math.cos(phase - (group % 3 === 0 ? u * 0.036 : group % 3 === 1 ? 0 : u * 2.73));
    const flare = Math.pow(0.5 + 0.5 * Math.sin(j.time * 1.57 + u * 29), 40);
    c.globalAlpha = base * (0.18 + 0.55 * pulse + 0.25 * flare);
    c.drawImage(halo(color), px - size / 2, py - size / 2, size, size);
    if (flare > 0.52 && u % 5 === 0) {
      c.globalAlpha = base * flare * 0.74;
      const r = size * 0.31 * flare;
      j.box(px - 0.45, py - r, 0.9, 2 * r, '#fff4cd');
      j.box(px - r * 0.75, py - 0.45, r * 1.5, 0.9, '#fff4cd');
    }
  }
  c.restore();
}
export function painting(j: Journey, name: string, center: number, bottom: number, width: number) {
  if (!j.holiday) return false;
  const town = towns[j.holiday];
  const id = Object.hasOwn(atlas.frames[town], name)
    ? town
    : Object.hasOwn(atlas.frames.more, name)
      ? outskirts[j.holiday]
      : Object.hasOwn(atlas.frames.winter, name)
        ? 'winter'
        : 'coast';
  if (id !== town && id !== outskirts[j.holiday] && j.holiday !== 'christmas') return false;
  const img = j.art.get('fest-' + id + '.png');
  const rect = (atlas.frames[id] as Record<string, number[]>)[name];
  if (!img || !rect) return false;
  const [sx, sy, sw, sh] = rect;
  // Restore the compressed vertical scale of the Halloween neighbourhood sheet.
  const h = ((width * sh) / sw) * (id === 'more1' && name !== 'corner' ? 1.52 : 1),
    left = center - width / 2,
    top = bottom - h;
  // The blimp gondola and the jet tail share the same band of the source.
  if (name === 'plane' || name === 'blimp') {
    const c = j.c;
    c.save();
    c.beginPath();
    c.rect(left, top, width, h);
    if (name === 'plane') c.rect(left, top, width * 0.71, h * 0.21);
    else c.rect(left + width * 0.79, top + h * 0.84, width * 0.21, h * 0.16);
    c.clip('evenodd');
    c.drawImage(img, sx, sy, sw, sh, left, top, width, h);
    c.restore();
  } else j.c.drawImage(img, sx, sy, sw, sh, left, top, width, h);
  j.illuminated(name, img, rect, left, top, width, h);
  // Chimney caps differ between seasonal paintings.
  const winter = j.holiday === 'christmas';
  const pot =
    name === 'homes'
      ? winter
        ? [0.205, 0.235]
        : [0.286, 0.1]
      : name === 'barn'
        ? winter
          ? [0.845, 0.23]
          : [0.84, 0.35]
        : name === 'porches'
          ? [0.105, 0.05]
          : name === 'estate'
            ? [0.48, 0.4]
            : name === 'orchard'
              ? [0.7, 0.05]
              : null;
  if (pot) j.chimney(left + width * pot[0], top + h * pot[1], name.charCodeAt(0), width / 1440);
  const key = id + name;
  const rooms = atlas.rooms[key as keyof typeof atlas.rooms];
  if (rooms) {
    j.c.save();
    j.c.translate(left - (sx * width) / sw, top - (sy * h) / sh);
    j.c.scale(width / sw, h / sh);
    j.windows(img, key, rooms, key.charCodeAt(4) * 37 + name.charCodeAt(0) * 13 + j.seed, 1);
    j.c.restore();
  }
  if (j.holiday === 'christmas') sparkle(j, id + name, left, top, width, h, rect);
  if (name === 'palace') marquee(j, town, left, top, width / sw);
  return true;
}

// Each winter approach shares its non-seasonal world anchors. Source rectangles
// exclude the transparent gutters, including the headroom over the docks.
const approaches = {
  terraces: [
    [0, 0, 2172, 378],
    [0, 386, 2172, 338],
  ],
  greenways: [
    [0, 0, 2172, 346],
    [0, 354, 2172, 360],
  ],
  waysides: [
    [0, 0, 1076, 358],
    [1090, 0, 1082, 358],
    [0, 366, 1080, 352],
    [1089, 366, 1083, 352],
  ],
  landings: [
    [0, 161, 766, 282],
    [770, 193, 766, 250],
    [0, 620, 766, 278],
    [770, 632, 766, 267],
  ],
};
type Approach = keyof typeof approaches;

export function snowScene(
  j: Journey,
  name: string,
  rect: number[],
  x: number,
  bottom: number,
  width: number,
) {
  if (j.holiday !== 'christmas' || !Object.hasOwn(approaches, name)) return false;
  const img = j.art.get('fest-snow' + name + '.png');
  if (!img) return false;
  const key = name as Approach;
  const index = plan[key].indexOf(rect);
  const frame = approaches[key][index];
  if (!frame) return false;
  const [sx, sy, sw, sh] = frame;
  const scale = width / sw;
  const c = j.c;
  c.save();
  c.translate(x - width / 2, bottom - sh * scale);
  c.scale(scale, scale);
  c.drawImage(img, sx, sy, sw, sh, 0, 0, sw, sh);
  j.illuminated(name, img, frame, 0, 0, sw, sh);
  // Individual circuits run along the actual ropes in the art.
  const strings = circuits[key + index];
  if (strings) {
    c.globalCompositeOperation = 'lighter';
    for (const [left, top, right, end, sag, count] of strings) {
      for (let i = 0; i < count; i++) {
        const p = i / (count - 1);
        const u = left + (right - left) * p,
          v = top + (end - top) * p + sag * 4 * p * (1 - p);
        const pulse = 0.5 + 0.5 * Math.cos(j.time * 2.2 - i * 0.65 + left);
        c.globalAlpha = 0.18 + 0.64 * pulse * pulse;
        c.drawImage(halo(i % 5 === 0 ? 1 : 0), u - 12, v - 12, 24, 24);
      }
    }
  }
  c.restore();
  return true;
}
const circuits: Record<string, number[][]> = {
  waysides0: [
    [706, 171, 840, 170, 5, 10],
    [233, 219, 353, 219, 7, 8],
  ],
  waysides1: [
    [104, 167, 316, 171, 42, 8],
    [727, 169, 978, 155, 42, 10],
  ],
  waysides2: [
    [188, 189, 374, 169, 4, 11],
    [382, 169, 667, 188, -8, 15],
  ],
  waysides3: [
    [212, 209, 295, 202, 12, 5],
    [305, 205, 423, 206, 14, 7],
    [434, 207, 573, 208, 17, 8],
  ],
  landings1: [
    [57, 176, 173, 182, 14, 8],
    [176, 183, 317, 200, 8, 8],
    [322, 201, 419, 204, 10, 6],
    [424, 203, 524, 199, 9, 7],
    [529, 199, 615, 188, 9, 5],
  ],
};

// Coordinates are the printed insert in each painting, inside the illuminated
// frame. Rebuild both lines together, even without a Continue Watching title.
export function marquee(
  j: Journey,
  id: keyof typeof atlas.marquee,
  left: number,
  top: number,
  scale: number,
) {
  // Preserve the original printed header, rails, bulbs and default film.
  if (id === 'palace') {
    const art = j.art.get('palace.png');
    if (!art || !j.title.trim()) return;
    const c = j.c;
    c.save();
    c.translate(left, top);
    c.scale(scale, scale);
    c.drawImage(art, 810, 458, 13, 26, 846, 458, 218, 26);
    c.textBaseline = 'alphabetic';
    j.label(j.title.trim().toUpperCase(), 955, 480, 24, 211, '#3d1c21');
    c.restore();
    return;
  }
  const [x, y, width, height] = atlas.marquee[id];
  const c = j.c;
  c.save();
  c.translate(left + (x + width / 2) * scale, top + y * scale);
  c.scale(scale, scale);
  const half = width / 2;
  j.box(-half, 0, width, height, j.wash(0, height, '#ffe6b4', '#fff9e4', '#ffedc9'));
  c.textBaseline = 'alphabetic';
  j.label('NOW PLAYING', 0, height * 0.285, height * 0.264, width * 0.68, '#643821');
  j.label(
    (j.title.trim() || 'Midnight Vinyl').toUpperCase(),
    0,
    height * 0.88,
    height * 0.56,
    width * 0.96,
    '#35151e',
  );
  c.restore();
}
