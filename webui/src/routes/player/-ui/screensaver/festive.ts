import type { HolidayId } from './holidays';
import type { Journey } from './journey';

import atlas from '../../../../../static/screensaver/festive.json';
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
    ...(h === 'christmas' ? ['coast', 'winter', ...Object.values(motors)] : []),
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
  const h = (width * sh) / sw,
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
  const key = id + name;
  const rooms = atlas.rooms[key as keyof typeof atlas.rooms];
  if (rooms) {
    j.c.save();
    j.c.translate(left - (sx * width) / sw, top - (sy * width) / sw);
    j.c.scale(width / sw, width / sw);
    j.windows(img, key, rooms, key.charCodeAt(4) * 37 + j.seed, 1);
    j.c.restore();
  }
  if (name === 'palace' && j.title) {
    const cx = left + width * 0.444,
      cy = bottom - width * (id === 'town0' ? 0.079 : 0.076);
    j.box(cx - width * 0.084, cy - 15, width * 0.168, 30, '#fff0c8');
    j.label(j.title, cx, cy + 8, 22, width * 0.16, '#28172b');
  }
  if (j.holiday === 'christmas') sparkle(j, id + name, left, top, width, h, rect);
  return true;
}
