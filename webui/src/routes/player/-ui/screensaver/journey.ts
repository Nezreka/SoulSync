import type { FrameProbe } from './frame-stats';
import type { HolidayId } from './holidays';
import type { SaverWeather, LocalWeather } from './weather';

import plan from '../../../../../static/screensaver/journey.json';
import {
  banner,
  encounter,
  festival,
  greenway,
  herd,
  lookout,
  neighbors,
  sidewalkMotion,
  streak,
  watermill,
} from './city-life';
import { CityMotion } from './city-motion';
import {
  section,
  celestial,
  holidayTown,
  holidayWoods,
  winterFlurries,
  bird,
  trim,
} from './city-seasons';
import { expedition } from './expeditions';
import { marquee, painting, snowScene, sparkle, winterCar } from './festive';
import { SeasonalPaint, festiveRail } from './seasonal-paint';
import { streetSecret, drawSecret } from './street-secrets';
type Paint = string | CanvasGradient;
const ink = '#100d29',
  gold = '#ffd58e',
  ice = '#8df7ff',
  pink = '#ff579a';
const tau = Math.PI * 2;
const mod = (x: number, n: number) => ((x % n) + n) % n;
const wave = (x: number) => 0.5 + 0.5 * Math.sin(x);
const hash = (i: number) => mod(Math.sin(i * 73.41 + 97) * 19373, 1);
export const { route, block: spacing } = plan;
export const block = spacing - plan.buffer;
const skyInterval = spacing / plan.speed / 2;
export function skyPass(time: number, h: HolidayId | null = null) {
  const districtIndex = Math.floor((time * plan.speed) / spacing);
  const slot = section(districtIndex, h);
  const t = time + (((slot ?? districtIndex) - districtIndex) * spacing) / plan.speed;
  const turn = Math.floor(t / skyInterval);
  const id = [0, 2, 1, 0, 2, 1, 0, 2, 3, 1, 0, 2][mod(turn, 12)];
  const duration = [29, 24, 51, 45][id];
  const progress = (mod(t, skyInterval) - 5) / duration;
  return { id, progress, visible: slot !== null && progress >= 0 && progress <= 1 };
}
// Use district-local time so the timetable survives looping and seeking.
export function expressAt(seconds: number) {
  const { speed, interval } = plan.railway;
  const phase = mod(seconds + 1, interval);
  return {
    nose: block - phase * speed,
    coaches: mod(Math.floor((seconds + 1) / interval), 2) ? 3 : 5,
  };
}
// Map the location's daylight to the renderer's 06–18 sky palette.
export function solarHour(now: Date, report: LocalWeather | null) {
  if (report?.offset === undefined)
    return now.getHours() + now.getMinutes() / 60 + now.getSeconds() / 3600;
  const local = new Date(now.getTime() + 1000 * report.offset);
  const h = local.getUTCHours() + local.getUTCMinutes() / 60 + local.getUTCSeconds() / 3600;
  const date = local.toISOString().slice(0, 10);
  const day = report.days.find((d) => d.date === date);
  if (!day) return h;
  const { rise, set } = day;
  if (h < rise) return (h * 6) / rise;
  if (h >= set) return 18 + (6 * (h - set)) / (24 - set);
  return 6 + (12 * (h - rise)) / (set - rise);
}
const ease = (v: number) => {
  const x = Math.max(0, Math.min(1, v));
  return x * x * (3 - 2 * x);
};

// World coordinates keep every household on its own clock across frame skips.
function roomActivity(phase: number, bedtime: number, key: number) {
  const light = ease(Math.min(phase, bedtime - phase) / 0.85);
  const duration = 2.4 + hash(key + 52) * 2.2;
  const arrival = phase < bedtime / 2;
  const crossing = arrival
    ? 1 - (phase - 1.4 - hash(key + 5) * 4) / duration
    : (phase - bedtime + duration + 1.2) / duration;
  return { light, crossing, arrival };
}

// Neighbors share a clock. Allocate its four TV switch pairs across
// adjacent strips. Web towers use the spaces between street-level fades.
export function windowTrack(name: string, slot: number) {
  switch (name.replace(/^(town\d|more\d?)/, '')) {
    case 'palace':
      return { offset: 0, stride: 2 };
    case 'shops':
    case 'corner':
      return { offset: 1, stride: 2 };
    case 'towers':
      return { offset: mod(slot, spacing) === 2290 ? 3 : 2, stride: 4 };
    case 'homes':
      return { offset: 0, stride: 4 };
    case 'estate':
      return { offset: 1, stride: 2 };
    case 'porches':
    case 'orchard':
      return { offset: 2, stride: 4 };
    case 'barn':
      return { offset: 0, stride: 4 };
    default:
      return { offset: 0, stride: 1 };
  }
}

// One clock per facade. A stride coprime to the slot count keeps ranks
// unique even when the number of extra painted panes changes.
export function facadeRoomLife(
  t: number,
  key: number,
  room: number,
  count: number,
  frame?: number,
  track = { offset: 0, stride: 1 },
) {
  const slots = Math.max(10, count);
  const rank = mod(room * (count % 7 ? 7 : count - 1) + Math.floor(hash(key) * count), count);
  const guest = key + room * 71;
  if (frame !== undefined) {
    // Eight TV frames allow four complete on/off cycles. Other rooms hold
    // their state so even the last-to-first transition changes one pane.
    const pair = track.offset + rank * track.stride;
    if (pair >= 4) return { light: hash(guest + 31) < 0.73 ? 1 : 0, crossing: -1, arrival: false };
    return roomActivity(
      mod(frame - 2 * pair, 8) * plan.motion.roomStep + 1,
      5 * plan.motion.roomStep,
      guest,
    );
  }

  // Even slots admit guests, odd slots turn lights off. Jitter each event
  // within its slot to vary the pauses without allowing overlapping fades.
  const { roomMin, roomMax } = plan.motion;
  const interval = (roomMax + roomMin) / 2;
  const period = 2 * slots * interval;
  const lane = interval / 4;
  const event = (slot: number) =>
    slot * interval + track.offset * lane + (lane - 1) * hash(key + slot * 101);
  const start = event(rank * 2);
  const stop = event(mod(rank * 2 + 2 * Math.floor(slots * 0.65) + 1, 2 * slots));
  const phase = mod(t - start, period);
  return roomActivity(phase, mod(stop - start, period), guest);
}

export function lampPower(t: number, pole: number, seed: number) {
  if (mod(pole + seed, 5)) return 1;
  const elapsed = mod(t + 47 * hash(pole + seed), 47);
  return (
    1 -
    0.68 * ease(Math.min(elapsed / 0.13, (0.48 - elapsed) / 0.26)) -
    0.24 * ease(Math.min((elapsed - 0.55) / 0.1, (0.87 - elapsed) / 0.22))
  );
}

export function breeze(weather: SaverWeather | null) {
  if (weather === 'snow') return { count: 0, drift: 0, duration: 0 };
  if (weather === 'wind') return { count: 9, drift: 185, duration: 6 };
  if (weather === 'rain') return { count: 4, drift: 64, duration: 4 };
  return { count: 3, drift: 35, duration: 8 };
}
export function district(i: number, h: HolidayId | null = null) {
  const slot = section(i, h);
  return slot === null ? 'holiday' : route[mod(slot, route.length)];
}

// Street furniture and moving reflections share the actual bulb position.
// [left, top, width, height] in the 880-wide inspection plate.
const storefronts: Record<string, number[][]> = {
  palace: [
    [32, 215, 31, 29],
    [67, 215, 24, 29],
    [122, 207, 31, 24],
    [157, 207, 32, 24],
    [213, 207, 36, 24],
    [254, 207, 26, 24],
    [497, 209, 34, 31],
    [546, 209, 23, 31],
    [717, 213, 38, 29],
    [759, 213, 31, 29],
    [806, 210, 16, 32],
    [826, 210, 28, 32],
  ],
  shops: [
    [36, 233, 42, 33],
    [111, 233, 33, 33],
    [177, 233, 48, 31],
    [258, 233, 42, 31],
    [324, 221, 40, 43],
    [401, 221, 34, 43],
    [465, 236, 44, 30],
    [547, 236, 37, 30],
    [616, 230, 23, 34],
    [685, 230, 23, 34],
    [771, 231, 48, 34],
    [829, 231, 19, 34],
  ],
  corner: [
    [22, 213, 46, 45],
    [234, 213, 25, 45],
    [379, 230, 46, 30],
    [461, 230, 41, 30],
    [545, 222, 26, 39],
    [681, 222, 21, 39],
    [745, 225, 31, 37],
    [815, 225, 32, 37],
  ],
};
const extraRooms: Record<string, number[][]> = {
  palace: [
    [45, 116, 12, 25],
    [21, 157, 11, 25],
    [45, 157, 11, 25],
    [72, 157, 11, 25],
    [110, 74, 8, 20],
    [130, 74, 8, 20],
    [171, 74, 8, 20],
    [130, 111, 8, 18],
    [150, 111, 8, 18],
    [171, 111, 8, 18],
    [130, 145, 8, 17],
    [150, 145, 8, 17],
    [228, 114, 9, 18],
    [249, 114, 9, 18],
    [206, 146, 8, 18],
    [228, 146, 9, 18],
    [249, 146, 9, 18],
    [271, 146, 8, 18],
    [517, 80, 10, 23],
    [542, 80, 10, 23],
    [568, 80, 10, 23],
    [491, 121, 11, 22],
    [517, 121, 10, 22],
    [568, 121, 10, 22],
    [491, 162, 10, 22],
    [543, 162, 10, 22],
    [568, 162, 10, 22],
    [596, 118, 8, 18],
    [612, 118, 8, 18],
    [596, 151, 8, 17],
    [653, 88, 8, 15],
    [670, 88, 8, 15],
    [708, 88, 8, 15],
    [653, 118, 8, 17],
    [670, 118, 8, 17],
    [690, 118, 8, 17],
    [726, 118, 8, 17],
    [713, 158, 10, 26],
    [736, 158, 10, 26],
    [760, 158, 10, 26],
    [822, 111, 12, 25],
    [795, 155, 11, 22],
    [848, 155, 11, 22],
  ],
  shops: [
    [78, 91, 15, 30],
    [78, 146, 15, 29],
    [125, 146, 15, 29],
    [276, 105, 15, 28],
    [184, 154, 15, 28],
    [231, 154, 14, 28],
    [417, 87, 14, 26],
    [331, 142, 14, 28],
    [374, 142, 14, 28],
    [518, 109, 15, 26],
    [474, 158, 15, 25],
    [562, 158, 15, 25],
    [650, 102, 14, 26],
    [617, 152, 15, 28],
    [650, 152, 14, 28],
    [690, 152, 14, 28],
    [826, 99, 15, 28],
    [744, 150, 15, 28],
    [781, 150, 15, 28],
  ],
  corner: [
    [24, 80, 41, 29],
    [179, 76, 18, 29],
    [234, 80, 22, 29],
    [24, 139, 41, 29],
    [103, 139, 18, 29],
    [143, 139, 17, 29],
    [234, 139, 22, 29],
    [293, 60, 10, 16],
    [336, 60, 10, 16],
    [289, 156, 17, 29],
    [334, 156, 17, 29],
    [337, 215, 14, 33],
    [432, 139, 19, 28],
    [612, 76, 23, 39],
    [550, 132, 23, 34],
    [674, 132, 23, 34],
    [785, 138, 17, 25],
    [823, 81, 24, 25],
    [823, 138, 24, 25],
  ],
  homes: [
    [312, 124, 14, 24],
    [357, 124, 14, 24],
  ],
  porches: [
    [202, 181, 14, 32],
    [390, 154, 33, 9],
    [611, 222, 46, 15],
  ],
};
const entrances: Record<string, number[][]> = {
  homes: [
    [100, 183, 11, 31],
    [532, 179, 15, 36],
    [762, 180, 13, 34],
  ],
  estate: [
    [153, 177, 14, 39],
    [459, 177, 13, 39],
    [741, 177, 13, 39],
  ],
  porches: [
    [164, 187, 15, 40],
    [401, 188, 16, 38],
    [696, 175, 15, 39],
  ],
};
const garages: Record<string, number[][]> = {
  homes: [
    [574, 184, 41, 44],
    [803, 185, 45, 43],
  ],
  porches: [[760, 205, 80, 42]],
};
const facadeFeet: Record<string, number> = {
  palace: 633,
  shops: 699,
  corner: 701,
  homes: 568,
  estate: 595,
  porches: 625,
};

export function streetLamp(k: number, h: HolidayId | null = null) {
  const offset = mod(k * 360, spacing);
  const zone = district(Math.floor((k * 360) / spacing), h);
  if (offset >= block && offset % 720 !== 0) return null;
  if (zone === 'valley' && offset < block && offset % 1080) return null;
  const kind =
    zone === 'highway' && offset < block ? 2 : zone === 'neighborhood' || zone === 'valley' ? 1 : 0;
  const scale = [0.209, 0.255, 0.48][kind];
  const shift = !h && zone === 'downtown' && offset === 1080 ? 100 : 0;
  return {
    kind,
    scale,
    shift,
    bulb: k * 360 + 22 + shift + [0, 195, 245][kind] * scale,
    top: 957 - [710, 665, 809][kind] * scale,
  };
}
// Lane slots are stable in world space. Deal a different permutation
// every 16 slots, reserving occasional passes for services and visitors.
export function vehicle(slot: number, dir: number, seed: number) {
  const i = slot + mod(seed, 541) + (dir > 0 ? 0 : 73);
  const visitor = dir > 0 && mod(i, 15) === 0;
  const service = !visitor && mod(i, 6) === 1;
  const batch = Math.floor(i / 16);
  const ordinary = mod(i * (hash(batch) > 0.5 ? 5 : 11) + Math.floor(hash(batch + 37) * 16), 16);
  const sheet = visitor ? 'visitors' : service ? 'workday' : ordinary < 8 ? 'fleet' : 'commuters';
  const index = visitor
    ? mod(Math.floor(i / 15) * 3, 8)
    : service
      ? mod(Math.floor(i / 6) * 5, 8)
      : ordinary % 8;
  return { sheet, index, rect: plan[sheet][index], scale: plan.sizes[sheet][index] };
}

const localNotches: Record<number, number[][]> = {
  1: [[890, 1010, 181, 196]],
  3: [
    [1080, 1154, 184, 199],
    [664, 715, 184, 199],
  ],
  7: [[820, 1013, 845, 864]],
  9: [
    [642, 760, 846, 866],
    [1013, 1213, 846, 866],
  ],
};
// Use the slot's nominal crossing of the camera center, independent of frame
// time, suspension drift and viewport resizing. A car keeps its livery even
// while crossing the boundary between two districts.
export function routeVehicle(
  slot: number,
  lane: (typeof plan.lanes)[number],
  seed: number,
  holiday: HolidayId | null,
) {
  const dir = Math.sign(lane.speed);
  const regular = vehicle(slot, dir, seed);
  const crossing = (960 - (slot + 0.5) * lane.spacing) / lane.speed;
  const position = 960 + crossing * plan.speed;
  const mix = ease((mod(position, spacing) - block) / plan.buffer);
  const districtIndex =
    Math.floor(position / spacing) + Number(hash(slot * 17 + seed + dir * 83) < mix);
  const zone = district(districtIndex, holiday);
  const parade = zone === 'holiday' && holiday !== null;
  const interval = 3;
  const batch = Math.floor(slot / interval);
  const key = seed + dir * 103 + batch;
  // Stagger the local slots between lanes. Preserve the rare visitors.
  if (
    regular.sheet === 'visitors' ||
    mod(slot, interval) !== 1 + Math.floor(hash(key) * (interval - 1))
  )
    return regular;
  const sheet = parade ? 'parade' : 'locals';
  const row = parade
    ? ['christmas', 'halloween', 'thanksgiving', 'fireworks'].indexOf(holiday)
    : route.indexOf(zone);
  if (row < 0) return regular;
  const index = row * 2 + mod(batch + seed + Number(dir < 0), 2);
  return { sheet, index, rect: plan[sheet][index], scale: plan.sizes[sheet][index] };
}
export const trailerLength = 1.38;
// Reserve truck clearance first, then scatter the remaining space between
// four drivers. The same clearance holds across adjacent group boundaries.
export function trafficGroup(
  group: number,
  lane: (typeof plan.lanes)[number],
  seed: number,
  t: number,
) {
  const key = group * 4 + seed + Math.sign(lane.speed) * 103;
  // One tractor per viewport. Reserve half a rig, half the longest
  // coach and 28px of opposing suspension drift.
  const clearance = lane.width * 2.62;
  const slack = 4 * (lane.spacing - clearance);
  const offsets = [0, 1, 2, 3].map((i) => hash(key + i) * slack).sort((a, b) => a - b);
  return offsets.map(
    (offset, i) =>
      group * 4 * lane.spacing +
      i * clearance +
      offset +
      t * lane.speed +
      14 * Math.sin(t * 0.31 + key + i),
  );
}

export interface Banner {
  title: string;
  image: HTMLImageElement;
}

export function beaconSweep(time: number, seed = 0) {
  const turns = (time - 240) / plan.beaconPeriod;
  const pass = Math.floor(turns);
  const angle = (mod(turns, 1) - 0.5) * tau;
  const depth = Math.cos(angle);
  const dx = 540 * Math.sin(angle);
  const y = 655 + 199 * depth;
  // One encounter per three sweeps. Anchor the silhouette in the water
  // so the beam passes over it without taking it along for the ride.
  const chosen = Math.floor(hash(seed + Math.floor(pass / 3)) * 3);
  const bearing = (hash(pass + seed + 91) - 0.5) * 1.3;
  const targetX = 540 * Math.sin(bearing);
  const targetY = 655 + 199 * Math.cos(bearing);
  const opacity =
    mod(pass, 3) === chosen && depth > 0
      ? ease(1 - Math.hypot(dx - targetX, y - targetY) / 166)
      : 0;
  return { depth, dx, y, targetX, targetY, opacity };
}
export function streetFind(
  width: number,
  time: number,
  seed: number,
  h: HolidayId | null = null,
  second = false,
) {
  const turn = Math.floor(time / plan.findPeriod);
  const phase = mod(time, plan.findPeriod) - plan.findStart;
  const half = Math.floor(plan.find.city.length / 2);
  const slot = second ? half + mod(turn + Math.floor(turn / half), half) : mod(turn, half);
  const id = mod(slot + seed, plan.find.city.length);
  const travel = Math.min(plan.findDuration * plan.speed, Math.max(0, width - 120) * 0.68);
  const room = Math.max(0, width - 120 - travel);
  // Reserve a clear gap even on narrow portrait screens.
  const jitter = Math.max(0, Math.min(room * 0.36, (room - 96) / 2));
  const start =
    60 + travel + (second ? room - jitter : 0) + jitter * hash(turn + seed + (second ? 71 : 0));
  const x = start - phase * plan.speed;
  const location = mod(x + time * plan.speed, spacing);
  const zone = district(Math.floor((x + time * plan.speed) / spacing), h);
  const duration = travel / plan.speed;
  const opacity = Math.max(0, Math.min(1, phase / 2, (duration - phase) / 2));
  // Anchor small finds to the farms and railings where those surfaces exist.
  let y = 959;
  if (zone === 'valley' && id !== 1 && location > 200 && location < block - 200) y = 891;
  if (location < block && (zone === 'beacon' || zone === 'cruise') && (id === 0 || id === 2))
    y = 912;
  return { id, x, y, opacity, visible: opacity > 0 };
}
/**
 * a soft glow is a radial ramp from one colour to the same colour at
 * zero alpha, so its look is the colour's rgb times an alpha falloff.
 * the ramp is painted once per colour and size into a small sprite
 * and every glow after that is one image draw, with the colour's own
 * alpha moved onto globalAlpha (identical: the ramp's rgb is constant,
 * so its alpha is all that varies). a radial gradient per glow was
 * the frame's biggest single cost on the shield's web view.
 */
const glowSprites = new Map<string, Baked | null>();

/** a painted-once image: an ImageBitmap where the browser can make one */
export type Baked = ImageBitmap | HTMLCanvasElement;

/**
 * paint once into a w x h image for blitting many times. an
 * ImageBitmap when there's OffscreenCanvas (every browser the saver
 * runs in): drawing a <canvas> source makes the browser snapshot it
 * on every drawImage, which cost more than the glows it replaced,
 * while a bitmap is just a texture. a <canvas> otherwise (tests);
 * null with no 2d canvas at all.
 */
export function bake(
  w: number,
  h: number,
  paint: (ctx: CanvasRenderingContext2D) => void,
  bitmapOnly = false,
): Baked | null {
  w = Math.max(1, Math.ceil(w));
  h = Math.max(1, Math.ceil(h));
  if (typeof OffscreenCanvas !== 'undefined') {
    const canvas = new OffscreenCanvas(w, h);
    const ctx = canvas.getContext('2d');
    if (ctx) {
      paint(ctx as unknown as CanvasRenderingContext2D);
      return canvas.transferToImageBitmap();
    }
  }
  if (bitmapOnly || typeof document === 'undefined') return null;
  const canvas = document.createElement('canvas');
  canvas.width = w;
  canvas.height = h;
  const ctx = canvas.getContext('2d');
  if (!ctx) return null;
  paint(ctx);
  return canvas;
}

/** let a replaced bake's memory go now rather than at the next gc */
export function release(img: Baked | null | undefined) {
  if (img && 'close' in img) img.close();
}

/** the sprite's edge in pixels for a glow of radius r: the next power of two over 2r, 16..512 */
export function glowSpriteSize(r: number): number {
  let size = 16;
  while (size < 2 * r && size < 512) size *= 2;
  return size;
}

/** '#rrggbb' or '#rrggbbaa' -> its alpha (0..1); NaN for anything else */
export function hexAlpha(color: string): number {
  if (color.length === 7 && color[0] === '#') return 1;
  if (color.length !== 9 || color[0] !== '#') return NaN;
  return parseInt(color.slice(7), 16) / 255;
}

/** the shared ramp sprite for an '#rrggbb' colour, or null where there's no 2d canvas */
export function glowSprite(rgb: string, size: number): Baked | null {
  const key = rgb + size;
  const hit = glowSprites.get(key);
  if (hit !== undefined) return hit;
  const sprite = bake(
    size,
    size,
    (ctx) => {
      const h = size / 2;
      const g = ctx.createRadialGradient(h, h, 0, h, h, h);
      g.addColorStop(0, rgb);
      g.addColorStop(1, rgb + '00');
      ctx.fillStyle = g;
      ctx.fillRect(0, 0, size, size);
      // bitmaps only: a <canvas> source is snapshotted on every draw,
      // dearer than the live gradient it would replace
    },
    true,
  );
  glowSprites.set(key, sprite);
  return sprite;
}

/** a real 2d context's canvas, or null (a test's stand-in context, no dom) */
export function canvasOf(c: CanvasRenderingContext2D): HTMLCanvasElement | null {
  if (typeof HTMLCanvasElement === 'undefined') return null;
  const canvas = (c as Partial<CanvasRenderingContext2D>).canvas;
  return canvas instanceof HTMLCanvasElement ? canvas : null;
}

/** forget every glow sprite (tests) */
export function clearGlowSprites() {
  for (const s of glowSprites.values()) release(s);
  glowSprites.clear();
}

// Extract illuminated paint once per source crop, never from the live framebuffer.
// Contiguous panes share a switch. Narrow filaments get a gentler pulse.
export function lightBanks(
  source: CanvasImageSource,
  rect: number[],
  width: number,
  height: number,
) {
  const [sx, sy, sw, sh] = rect;
  const canvas = document.createElement('canvas');
  canvas.width = width;
  canvas.height = height;
  const ctx = canvas.getContext('2d', { willReadFrequently: true });
  if (!ctx?.getImageData) return [];
  ctx.drawImage(source, sx, sy, sw, sh, 0, 0, width, height);
  const data = ctx.getImageData(0, 0, width, height).data;
  const pixels = width * height;
  const bright = new Uint8Array(pixels);
  const queue = new Int32Array(pixels);
  const banks = [ctx.createImageData(width, height), ctx.createImageData(width, height)];
  for (let p = 0; p < pixels; p++) {
    const k = p * 4;
    const r = data[k],
      g = data[k + 1],
      b = data[k + 2];
    if (data[k + 3] < 120) continue;
    // Avoid timber, roofs, earth and autumn leaves.
    if (r > 171 && g > 116 && r - b > 42 && g - b > 18 && r - g < 100)
      bright[p] = Math.min(255, (r - 164) * 4, (g - 104) * 5);
    else if (b > 202 && g > 158 && b - r > 42) bright[p] = Math.min(220, (b - 198) * 6);
  }
  for (let p = 0; p < pixels; p++) {
    if (!bright[p]) continue;
    let end = 1;
    queue[0] = p;
    const channel = hash(p + sx + sy * 17) > 0.5 ? 1 : 0;
    const mask = banks[channel].data;
    const visit = (n: number) => {
      if (bright[n] && !mask[4 * n + 3]) {
        mask[4 * n + 3] = bright[n];
        queue[end++] = n;
      }
    };
    mask[4 * p + 3] = bright[p];
    for (let j = 0; j < end; j++) {
      const n = queue[j];
      bright[n] = 0;
      if (n % width) visit(n - 1);
      if (n % width < width - 1) visit(n + 1);
      if (n >= width) visit(n - width);
      if (n < pixels - width) visit(n + width);
    }
    // Dim individual rooms, never an entire connected marquee.
    const dim = end >= 3 && end < 100 && hash(p + 81) < 0.57;
    for (let j = 0; j < end; j++) {
      const k = 4 * queue[j];
      mask[k] = dim ? 18 : 255;
      mask[k + 1] = dim ? 23 : 237;
      mask[k + 2] = dim ? 46 : data[k + 2] > data[k] ? 255 : 182;
      mask[k + 3] *= dim ? 0.88 : 0.51;
    }
  }
  return banks.map((bank) => {
    if (!bank.data.some((v, i) => i % 4 === 3 && v)) return null;
    const out = document.createElement('canvas');
    out.width = width;
    out.height = height;
    out.getContext('2d')!.putImageData(bank, 0, 0);
    return out;
  });
}

// Downtown has individually mapped panes. Sampling the whole facade would switch
// individual letters on shop signs and double-light the painted windows.
const litScenery = new Set([
  'terraces',
  'waysides',
  'landings',
  'greenways',
  'parks',
  'promenade',
  'railway',
  'flotilla',
  'towers',
  'light',
  'harbor',
  'quay',
  'shore',
  'headland',
  'cove',
  'verges',
  'tunnel',
  'northline',
  'snowbank',
  'markets',
  'festive-gates',
  'warehouse',
  'snowline',
  'homes',
  'porches',
  'estate',
  'barn',
  'orchard',
]);

export class Journey {
  private lightCache = new WeakMap<CanvasImageSource, Map<string, ReturnType<typeof lightBanks>>>();

  illuminated(
    name: string,
    source: CanvasImageSource,
    rect: number[],
    x: number,
    y: number,
    w: number,
    h: number,
    offset = 0,
  ) {
    if (!litScenery.has(name) || typeof document === 'undefined' || w < 45) return;
    let crops = this.lightCache.get(source);
    if (!crops) {
      crops = new Map();
      this.lightCache.set(source, crops);
    }
    const key = rect.join(',');
    let masks = crops.get(key);
    if (!masks) {
      const scale = Math.min(1, 800 / rect[2], 430 / rect[3]);
      masks = lightBanks(
        source,
        rect,
        Math.max(1, Math.round(rect[2] * scale)),
        Math.max(1, Math.round(rect[3] * scale)),
      );
      crops.set(key, masks);
    }
    const phase = hash(rect[0] + rect[1] * 7 + name.charCodeAt(0) * 37 + offset) * 47;
    const alpha = this.c.globalAlpha;
    masks.forEach((mask, i) => {
      if (!mask) return;
      const t = this.time + phase + 19 * i;
      this.c.globalAlpha = alpha * (1 - this.daylight * 0.7) * (0.065 + 0.035 * wave(t * 1.43));
      this.c.drawImage(mask, x, y, w, h);
    });
    this.c.globalAlpha = alpha;
  }

  banners: Banner[] = [];
  /** the ?ssfps=1 readout's section marks; null (the default) costs nothing */
  probe: FrameProbe | null = null;
  /**
   * skip work that can't reach the screen. always on; the tests turn it
   * off to prove the skipped work drew nothing visible
   */
  cull = true;
  /**
   * vertical washes by their stops: a gradient's coordinates are read
   * in the user space current when it fills, so one gradient serves
   * every translate and scale it is drawn under. built once, not per
   * frame. bounded: a wash whose stops move each frame (the moon's)
   * would otherwise grow it forever.
   */
  private washes = new Map<string, CanvasGradient>();
  constructor(
    readonly c: CanvasRenderingContext2D,
    readonly art: Map<string, HTMLImageElement>,
    readonly seed: number,
  ) {}
  private seasonal = new SeasonalPaint();
  time = 0;
  holiday: HolidayId | null = null;
  title = '';
  box(x: number, y: number, w: number, h: number, color: Paint) {
    this.c.fillStyle = color;
    this.c.fillRect(x, y, w, h);
  }
  /**
   * a filled axis-aligned ellipse. built as a rounded rect whose
   * corners are its half-axes: the same ellipse, but skia files it as
   * an oval and the gpu draws it analytically, where a full ellipse()
   * arrives as two arcs, a generic path tessellated on the cpu. the
   * town draws hundreds a frame and on the shield they were a third
   * of the gpu thread's time. a negative radius keeps ellipse() so it
   * throws as before.
   */
  oval(x: number, y: number, w: number, h: number, color: Paint) {
    const c = this.c;
    c.fillStyle = color;
    c.beginPath();
    if (w >= 0 && h >= 0 && typeof c.roundRect === 'function')
      c.roundRect(x - w, y - h, 2 * w, 2 * h, [{ x: w, y: h }]);
    else c.ellipse(x, y, w, h, 0, 0, tau);
    c.fill();
  }
  path(color: Paint, width: number, ...p: number[]) {
    const c = this.c;
    c.beginPath();
    c.moveTo(p[0], p[1]);
    for (let i = 2; i < p.length; i += 2) c.lineTo(p[i], p[i + 1]);
    if (width) {
      c.strokeStyle = color;
      c.lineWidth = width;
      c.stroke();
    } else {
      c.fillStyle = color;
      c.fill();
    }
  }
  wash(y: number, b: number, ...colors: string[]) {
    const key = y + ',' + b + ',' + colors.join(',');
    const hit = this.washes.get(key);
    if (hit) return hit;
    const g = this.c.createLinearGradient(0, y, 0, b);
    colors.forEach((v, i) => g.addColorStop(i / (colors.length - 1), v));
    if (this.washes.size >= 256) this.washes.clear();
    this.washes.set(key, g);
    return g;
  }
  glow(x: number, y: number, r: number, color: string) {
    const alpha = hexAlpha(color);
    const sprite = alpha >= 0 && r > 0 ? glowSprite(color.slice(0, 7), glowSpriteSize(r)) : null;
    if (sprite) {
      if (alpha <= 0) return;
      const c = this.c;
      const before = c.globalAlpha;
      c.globalAlpha = before * alpha;
      c.drawImage(sprite, x - r, y - r, r * 2, r * 2);
      c.globalAlpha = before;
      return;
    }
    const g = this.c.createRadialGradient(x, y, 0, x, y, r);
    g.addColorStop(0, color);
    g.addColorStop(1, color.slice(0, 7) + '00');
    this.box(x - r, y - r, r * 2, r * 2, g);
  }
  label(s: string, x: number, y: number, size: number, w: number, color: string) {
    const c = this.c;
    c.save();
    c.textAlign = 'center';
    c.fillStyle = color;
    c.font = 'bold ' + size + 'px "Trebuchet MS", sans-serif';
    c.fillText(s, x, y, w);
    c.restore();
  }
  bulb(x: number, y: number, i: number) {
    const hue =
      this.holiday === 'christmas'
        ? [pink, ice, gold, '#48ffad'][i % 4]
        : this.holiday === 'halloween'
          ? '#ff812e'
          : gold;
    this.glow(x, y, 14, hue + '58');
    this.oval(x, y, 2.4, 2.4, hue);
  }
  // A travelling glint narrows and disappears before it wraps at the bank.
  shimmer(x: number, y: number, width: number, depth: number) {
    const c = this.c;
    c.save();
    const alpha = c.globalAlpha;
    for (let k = 0; k < Math.ceil(width / 9) + 9; k++) {
      const phase = this.time * (0.07 + 0.09 * hash(k + 7)) + hash(k + 41);
      const p = mod(phase, 1);
      const wavelet = wave(phase * 18 + k);
      c.globalAlpha = alpha * 0.48 * Math.sin(Math.PI * p) * wavelet;
      this.oval(
        x + width * (p - 0.5),
        y + depth * hash(29 + k) + Math.sin(phase * 12),
        2 + wavelet * 6,
        0.65 + 0.6 * hash(k),
        k % 3 ? '#a1ccf2' : '#ffd291',
      );
    }
    c.restore();
  }

  // Sample the wind at emission time so curls travel up the plume.
  chimney(x: number, y: number, key: number, size = 1) {
    const c = this.c;
    const phase = key * 2.79;
    const wind = this.windSign * (this.weather === 'wind' ? 126 : 39);
    c.save();
    const alpha = c.globalAlpha;
    for (let n = 0; n < 19; n++) {
      const age = mod(this.time * 0.163 + n / 19 + hash(key), 1);
      const emitted = this.time - age / 0.163;
      const radius = size * (6 + 27 * age);
      const drift =
        age * (wind + 19 * Math.sin(emitted * 0.83 + phase) + 10 * Math.sin(emitted * 2.2 + phase));
      c.globalAlpha = alpha * (1 - age) ** 1.65 * (0.5 + 0.09 * Math.sin(emitted * 3 + phase));
      this.glow(
        x + drift * size,
        y - size * age * (117 + 9 * Math.cos(emitted + phase)),
        radius,
        '#ebe3f2df',
      );
    }
    c.restore();
  }
  // Measured on the uncropped homes plate, using the same transform as the glass.
  private homeLife(key: number, preview?: number) {
    const c = this.c,
      t = this.time;
    c.save();
    c.scale(640 / 880, 640 / 880);
    const peek = preview ?? ease((4 - Math.abs(mod(t + key, 23) - 11)) / 1.25);
    if (peek > 0) {
      c.save();
      c.beginPath();
      c.rect(324, 176, 15, 41);
      c.clip();
      this.box(324, 176, 15, 41, this.wash(176, 217, '#ffdfa1', '#bb7148'));
      const x = 322 + peek * 9;
      this.oval(x, 212, 7, 16, '#395368');
      this.oval(x, 192 + Math.sin(t * 3), 4, 5, '#c58964');
      this.oval(x - 1, 189 + Math.sin(t * 3), 4.6, 3.6, '#382535');
      this.oval(x + 2, 192 + Math.sin(t * 3), 0.6, 0.8, '#241732');
      this.box(324, 176, 15 * (1 - peek * 0.72), 41, '#653a2d');
      c.restore();
    }
    const lift = preview ?? ease((9 - Math.abs(mod(t + key * 3, 37) - 18)) / 4);
    if (lift > 0) {
      c.save();
      c.beginPath();
      c.rect(139, 229 - 40 * lift, 59, 40 * lift);
      c.clip();
      this.box(139, 189, 59, 40, this.wash(189, 229, '#291e36', '#754361', '#30263a'));
      this.glow(172, 202, 29, '#ffaf6366');
      this.box(146, 197, 13, 21, '#211b28');
      for (const y of [202, 211]) this.oval(152, y, 4, 4, '#514353');
      this.box(161, 213, 33, 13, '#87444a');
      for (const x of [169, 184]) {
        const y = 206 + Math.sin(t * 3 + x);
        this.oval(x, 217, 6, 8, x === 169 ? '#385276' : '#c38845');
        this.oval(x, y, 4, 5, '#cb8968');
        this.oval(x - 1, y - 3, 4.5, 3, '#2b1a28');
        this.path('#242032', 3, x - 3, 220, x - 5, 227, x, 227);
        this.path('#242032', 3, x + 3, 220, x + 4, 227, x + 7, 227);
      }
      this.box(139, 229 - 40 * lift, 59, 1.5, '#ab8980');
      c.restore();
    }
    c.restore();
  }

  // Painted at the same size in the live scene and the TV sprite bake.
  treasure(index: number, x: number, y: number, width: number) {
    const c = this.c;
    c.save();
    c.translate(x - width / 2, y - width);
    c.scale(width / 40, width / 40);
    c.lineJoin = 'round';
    c.lineCap = 'round';
    const brass = '#e5a74e',
      cream = '#ffebbd',
      teal = '#419e91',
      red = '#c54945';
    const paint = (color: string, d: string) => {
      const shape = new Path2D(d);
      c.strokeStyle = '#241932';
      c.lineWidth = 1.5;
      c.fillStyle = color;
      c.fill(shape);
      c.stroke(shape);
    };
    const stud = (u: number, v: number, r: number, color: string) => {
      this.oval(u, v, r + 0.8, r + 0.8, '#302138');
      this.oval(u, v, r, r, color);
      this.oval(u - r * 0.3, v - r * 0.4, r * 0.32, r * 0.25, cream);
    };
    switch (index) {
      case 0:
        paint(red, 'M16 19Q3 22 5 39L18 31H22L35 39Q37 22 24 19Z');
        paint(cream, 'M15 35Q6 16 20 1Q34 16 25 35Z');
        paint(red, 'M14 11Q16 5 20 1L26 11ZM14 31H26L25 36H15Z');
        stud(20, 20, 5, '#457491');
        break;
      case 1:
        paint('#c3762b', 'M10 11H30Q43 34 30 39H10Q-3 34 10 11Z');
        paint(cream, 'M6 21H34V32H6Z');
        paint(brass, 'M8 4H32L36 13Q31 10 29 16T24 14Q19 8 12 15L4 12Z');
        paint(red, 'M7 6H33V10H7Z');
        stud(20, 26, 4, brass);
        this.path('#422a30', 2, 18, 24, 18, 28, 22, 24, 22, 28);
        break;
      case 2:
        for (const u of [9, 31]) stud(u, 36, 3, brass);
        paint(teal, 'M1 27L9 30H31L39 26Q39 35 30 34H8Q2 34 1 27Z');
        this.path(cream, 1.3, 14, 31, 21, 31);
        break;
      case 3:
        paint(brass, 'M5 19L32 6L36 14L7 23Z');
        paint('#925136', 'M18 18L21 17L34 39H30L21 25V39H18V25L9 39H5Z');
        paint(teal, 'M29 7L34 4L39 14L34 17Z');
        stud(20, 19, 3, brass);
        break;
      case 4:
        for (const u of [1, 17]) {
          this.path(teal, 2, u + 8, 25, u + 6, 11, u + 11, 5);
          for (let j = 0; j < 5; j++)
            this.oval(u + 11 + 4 * Math.sin(j * 1.26), 6 + 4 * Math.cos(j * 1.26), 2.6, 2.6, red);
          stud(u + 11, 6, 2, cream);
          c.save();
          c.translate(u, 0);
          paint(brass, 'M1 16H13V29Q22 29 21 38H2Z');
          paint(teal, 'M1 16H14V20H1ZM2 36H21V39H2Z');
          c.restore();
        }
        break;
      case 5:
        this.path('#58323d', 2, 19, 5, 19, 34);
        paint(cream, 'M17 6V28H3ZM21 11L35 28H21Z');
        paint(red, 'M2 31H38L31 39H10ZM19 4L30 6L19 9Z');
        this.path(brass, 1.5, 8, 34, 33, 34);
        break;
      case 6:
        paint(teal, 'M15 28L4 18L2 21L16 36M28 20C44 13 42 37 28 33V30C39 32 39 20 28 24Z');
        paint(teal, 'M12 19H31V39H12ZM14 19Q20 1 30 19H27Q21 8 17 19Z');
        paint(brass, 'M1 22L5 15L8 17L3 24Z');
        stud(21, 29, 4, brass);
        break;
      case 7:
        paint('#8e483a', 'M5 26H34V39H5ZM5 25L2 9H29L34 25Z');
        paint('#64436d', 'M8 22L6 12H26L29 22Z');
        paint(brass, 'M4 26H35V29H4ZM34 31H39V36H37V33H34Z');
        stud(19, 32, 2, brass);
        this.path(cream, 1.6, 16, 22, 16, 16, 22, 14, 22, 20);
        this.oval(14, 22, 2.7, 2, cream);
        this.oval(20, 20, 2.7, 2, cream);
    }
    c.restore();
  }

  cyclist(x: number, y: number, phase: number) {
    const c = this.c;
    c.save();
    c.translate(x, y);
    c.lineCap = 'round';
    this.oval(0, 0, 30, 2, '#15112566');
    for (const u of [-17, 17]) {
      c.beginPath();
      c.arc(u, -11, 10, 0, Math.PI * 2);
      c.strokeStyle = '#201e32';
      c.lineWidth = 2;
      c.stroke();
      for (let k = 0; k < 8; k++) {
        const a = (k * Math.PI) / 4 + phase * 1.9;
        this.path('#c1c7cc99', 0.7, u, -11, u + 10 * Math.cos(a), -11 + 10 * Math.sin(a));
      }
    }
    this.path('#cb7652', 2, -17, -11, -7, -26, 0, -11, -17, -11, -7, -24, 11, -24, 0, -11);
    this.path('#49435c', 2, 17, -11, 10, -31, 15, -32);
    const bob = Math.sin(phase * 2);
    for (const side of [-1, 1]) {
      const px = 5 * Math.cos(phase) * side,
        py = -11 + 5 * Math.sin(phase) * side;
      this.path(side === 1 ? '#39354b' : '#25243a', 4, -7, -27, px + 3, -21 + side * bob, px, py);
      this.path('#d8c4ac', 2, px - 1, py, px + 4, py);
    }
    this.path('#355971', 10, -7, -30, 2, -43 + bob);
    this.path('#477899', 4, 2, -42 + bob, 6, -33, 14, -32);
    this.oval(5, -50 + bob, 5, 6, '#dfaa84');
    this.oval(4, -53 + bob, 7, 4, '#f7bd54');
    this.path('#39374a', 2, 5, -51 + bob, 11, -51 + bob);
    c.restore();
  }

  person(x: number, y: number, i: number, speed = 25) {
    const c = this.c;
    c.save();
    c.translate(x, y);
    const size = 0.91 + 0.25 * hash(i + 73);
    c.scale(size, size);
    c.lineCap = 'round';
    c.lineJoin = 'round';
    const walk = (this.time * speed) / (size * 6.6) + i;
    // During stance the planted foot moves back exactly as fast as the body
    // advances. The opposite foot lifts on its forward stroke.
    const step = 6.6 * Math.asin(Math.sin(walk));
    const hip = -18 - 1.6 * Math.cos(walk) ** 2;
    x = 0;
    y = hip + 18;
    const coat = [
      '#883f50',
      '#394878',
      '#326263',
      '#93563d',
      '#be8141',
      '#534069',
      '#43543f',
      '#9a7362',
    ][Math.floor(hash(i + 13) * 8)];
    const skin = ['#d89870', '#ffe1b2', '#986347', '#c48665'][Math.floor(hash(i + 17) * 4)];
    const hair = ['#241a25', '#57352e', '#ae693e', '#ad9988'][Math.floor(hash(i + 3) * 4)];
    const pants = hash(i + 59) < 0.45 ? '#343951' : '#282136';
    this.oval(0, 1, 12, 2, '#17133059');
    for (const d of [-1, 1]) {
      const lift = Math.max(0, d * Math.cos(walk));
      const ankle = d * step;
      const foot = -2 - 4 * lift;
      this.path(
        d < 0 ? ink : pants,
        4.2,
        0,
        hip,
        ankle * 0.47 + 3.2 * lift,
        -10 - lift,
        ankle,
        foot,
      );
      this.path('#241829', 3, ankle - 1, foot, ankle + 3.5, foot + lift);
      this.path('#bc947e', 0.9, ankle, foot + 1, ankle + 4, foot + 1 + lift);
    }
    this.path(ink, 3.8, 2, y - 31, step * 0.45, y - 25, step + 3, y - 20);
    const hem = hip + (hash(i + 31) > 0.6 ? 5 : 1);
    this.path(coat, 0, -4, y - 33, 3, y - 35, 6, y - 27, 6, hem, -7, hem, -5, y - 26);
    this.path('#fbd29380', 1, 3, y - 33, 5, y - 26, 5, hem - 1);
    this.oval(1, y - 39, 4.5, 5.7, skin);
    this.path(skin, 0, 5, y - 41, 7, y - 38, 4, y - 37);
    this.oval(0, y - 42, 5.1, 3.6, hair);
    this.oval(-2, y - 39, 3, 4, hair);
    if (hash(i + 40) > 0.6) this.oval(-5, y - 37, 3, 5, hair);
    this.oval(4, y - 40, 0.65, 0.72, ink);
    const look = mod(i, 12);
    if (look === 0) {
      this.oval(0, y - 44, 6, 3.8, '#d39650');
      this.path('#6b3c38', 1.8, -6, y - 43, 9, y - 43);
    } else if (look === 1) {
      this.oval(-4, y - 45, 3.8, 3.7, hair);
      this.path('#edb568', 1, -6, y - 42, -3, y - 44);
    } else if (look === 2) {
      this.path('#251e34', 1.5, 0, y - 40, 6, y - 40);
      this.oval(4, y - 40, 1.6, 1.5, '#383751');
    } else if (look === 3) {
      this.path('#dbbc8b', 2, -4, y - 34, 4, y - 34, 3, y - 26);
    } else if (look === 4) {
      this.oval(0, y - 44, 5.4, 4.4, coat);
      this.oval(0, y - 49, 2.1, 2.1, '#ebdfb7');
    }
    if (look === 5) {
      this.oval(-3, y - 40, 2.6, 3.4, '#e99452');
      this.path('#e99452', 1.5, -4, y - 41, -3, y - 46, 2, y - 46, 5, y - 42);
    } else if (look === 6) {
      this.oval(0, y - 44, 6, 3, '#93434d');
      this.path('#ecb290', 1.4, -7, y - 43, 8, y - 43);
      this.path(hair, 4, -4, y - 41, -7, y - 36, -8, y - 31);
    } else if (look === 7) {
      this.oval(-2, y - 42, 7, 6, hair);
      this.oval(4, y - 37, 1.4, 1.4, '#f6ca7b');
    } else if (look === 8) {
      this.path('#e7d7ab', 2, -5, y - 34, 5, y - 19);
      this.box(-2, y - 22, 10, 8, '#9a603d');
      this.box(-2, y - 22, 10, 3, '#d6a06b');
    } else if (look === 9) {
      this.path('#749e99', 4, -5, y - 34, 5, y - 34);
      this.path('#749e99', 3, -5, y - 34, -13, y - 32 + Math.sin(walk), -16, y - 34);
    }
    if (hash(i + 7) > 0.6) {
      this.path('#382736', 6, -5, y - 29, -6, y - 21);
      this.path('#ac6e50', 3, -6, y - 28, -7, y - 22);
    }
    const wrist = 3 - step * 0.87;
    this.path('#1d192960', 5, -1, y - 30, -step * 0.46, y - 24, wrist, y - 19);
    this.path(coat, 3.6, -1, y - 31, -step * 0.46, y - 25, wrist, y - 20);
    this.oval(wrist, y - 18, 1.8, 2, skin);
    if (this.holiday === 'christmas' || this.weather === 'snow') {
      const yarn = ['#bd4140', '#57978e', '#bd803e', '#653d7e'][mod(i, 4)];
      this.oval(x - 1, y - 43, 5.6, 4.3, yarn);
      this.oval(x - 2, y - 48, 2.3, 2.3, '#eee3cf');
      this.box(x - 6, y - 43, 12, 2.3, '#ead6b1');
      this.path(
        yarn,
        3,
        x + 4,
        y - 34,
        x - 5,
        y - 33,
        x - 9,
        y - 31,
        x - 15 + 2 * Math.sin(walk),
        y - 33,
      );
      const age = mod(this.time * 0.35 + hash(i), 1);
      if (age < 0.48) {
        this.c.save();
        this.c.globalAlpha *= 0.3 * Math.sin((age * Math.PI) / 0.48);
        this.glow(x + 5 + age * 28, y - 37 - age * 18, 3 + age * 13, '#e5f5ffcc');
        this.c.restore();
      }
    }
    if (this.weather === 'rain') {
      this.path(ink, 1.6, x + 4, y - 21, x + 2, y - 59);
      const c = this.c;
      c.beginPath();
      c.ellipse(x + 2, y - 48, 22, 10, 0, Math.PI, 2 * Math.PI);
      c.fillStyle = i % 2 ? '#98415a' : '#283756';
      c.fill();
      c.strokeStyle = ink;
      c.lineWidth = 1.5;
      c.stroke();
      this.path('#ffd4af99', 1, x - 13, y - 54, x - 5, y - 57, x + 2, y - 58);
    }
    c.restore();
  }
  /**
   * the sky over the city: its washes and the sun or moon. they move
   * only with the hour, so they're painted into one transparent
   * canvas that a frame draws in a single blit. source-over is
   * associative, so that blit over the stars and the backdrop is the
   * same picture as the washes painted over them one by one. repainted
   * when the canvas, the width, the cloud cover, the holiday or the
   * hour (in 5 s steps: the sun moves a fifth of a pixel in that time)
   * moves on.
   */
  private skyCache: { key: string; image: Baked } | null = null;
  private readonly motion = new CityMotion();
  /** let the baked sky and caption go (the renderer stopped or resumed) */
  releaseCaches() {
    this.motion.clear();
    release(this.skyCache?.image);
    this.skyCache = null;
    release(this.captionShadow?.image);
    this.captionShadow = null;
    this.washes.clear();
  }
  private sky(w: number, hour: number, clouds: number, h: HolidayId | null) {
    const c = this.c;
    const target = canvasOf(c);
    const m = target ? c.getTransform() : null;
    if (!target || !m) {
      this.paintSky(w, hour, clouds, h);
      return;
    }
    const step = Math.floor(hour * 720) / 720;
    const halloween = h === 'halloween';
    const key = [
      target.width,
      target.height,
      w,
      step,
      clouds,
      halloween,
      m.a,
      m.b,
      m.c,
      m.d,
      m.e,
      m.f,
    ].join('|');
    if (this.skyCache?.key !== key) {
      const main = this.c;
      const image = bake(target.width, target.height, (sky) => {
        sky.setTransform(m);
        (this as { c: CanvasRenderingContext2D }).c = sky;
        try {
          this.paintSky(w, step, clouds, h);
        } finally {
          (this as { c: CanvasRenderingContext2D }).c = main;
        }
      });
      if (!image) {
        this.paintSky(w, hour, clouds, h);
        return;
      }
      release(this.skyCache?.image);
      this.skyCache = { key, image };
    }
    c.save();
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.globalAlpha = 1;
    c.drawImage(this.skyCache.image, 0, 0);
    c.restore();
  }
  /** the washes and the sun or moon, painted live onto this.c */
  paintSky(w: number, hour: number, clouds: number, h: HolidayId | null) {
    const c = this.c;
    c.save();
    const day = hour >= 6 && hour < 18;
    const progress = mod(hour - 6, 12) / 12;
    this.box(0, 0, w, 965, this.wash(0, 825, '#23305770', '#5e568aa0', '#f2969dc0', '#ffc393'));
    if (day) {
      c.globalAlpha = ease(Math.sin(progress * Math.PI) * 3);
      this.box(0, 0, w, 965, this.wash(0, 825, '#407bab', '#91c3da', '#ffe2c0'));
    }
    c.globalAlpha = clouds * 0.58;
    this.box(0, 0, w, 965, this.wash(0, 825, '#444963', '#99a1b0'));
    c.globalAlpha = ease(Math.min(progress, 1 - progress) * 25) * (1 - clouds * 0.78);
    const mx = w * (0.11 + 0.78 * progress),
      my = 465 - 320 * Math.sin(progress * Math.PI);
    this.reflectionStrength *= celestial(this, mx, my, day, h);
    c.restore();
  }
  city(
    w: number,
    t: number,
    h: HolidayId | null,
    hour: number,
    weather: SaverWeather | null = null,
    report: LocalWeather | null = null,
  ) {
    this.time = t;
    this.windSign = report?.wind !== undefined && report.wind > 0 && report.wind < 180 ? -1 : 1;
    this.weather = weather;
    this.holiday = h;
    const c = this.c,
      scroll = t * plan.speed;
    const day = hour >= 6 && hour < 18;
    const progress = mod(hour - 6, 12) / 12;
    const clouds = report?.clouds ?? (weather === 'rain' || weather === 'snow' ? 0.9 : 0.28);
    this.daylight = day ? ease(Math.sin(progress * Math.PI) * 3) * (1 - clouds * 0.55) : 0;
    // the water's sun or moon path follows the live hour
    this.reflectionX = w * (0.11 + 0.78 * progress);
    this.reflectionStrength = Math.max(
      0,
      Math.min(1, ease(Math.min(progress, 1 - progress) * 25) * (1 - clouds * 0.78)),
    );
    this.sky(w, hour, clouds, h);
    const winter = h === 'christmas';
    const night = day ? 0 : Math.max(0, 1 - clouds * 0.85);
    this.motion.draw(c, 'sky', 'sky', 0, w, t, night, winter);
    this.probe?.mark('sky');
    c.save();
    for (let j = 0; j < 2; j++) {
      // Keep cloud travel independent of both ridgelines, even on weather updates.
      const gap = j ? 970 : 690;
      const travel = t * (j ? 6.2 : 1.65) + 103 * j;
      for (let i = Math.floor(travel / gap) - 1; i <= (w + travel) / gap; i++) {
        const img = this.art.get('cirrus.png');
        if (img) {
          const width = gap * (0.44 + hash(i + 37 * j) * 0.54);
          const flip = hash(i + 71 * j) > 0.5;
          c.save();
          c.translate(i * gap - travel + (flip ? width : 0), 78 + j * 130 + hash(i + 47 * j) * 140);
          c.scale(flip ? -1 : 1, 0.78 + 0.42 * hash(i + 93));
          c.globalAlpha = Math.min(1, (j ? 0.36 : 0.12) + clouds * 0.52);
          c.drawImage(img, 0, 0, width, (width * img.height) / img.width);
          c.restore();
        }
      }
    }
    c.globalAlpha = 1;
    // Never project a second, faster hillside through the painted forest.
    const ridge = this.art.get('ridge.png');
    if (!ridge)
      for (let j = 0; j < 3; j++) {
        const speed = 3 + j * 4;
        const p = [-70, 980];
        for (let u = -mod(t * speed, 24) - 24; u < w + 48; u += 24) {
          const a = u + t * speed;
          p.push(
            u,
            625 +
              j * 80 +
              Math.sin(a / 254 + j) * 77 +
              Math.sin(a / 77) * 29 +
              Math.sin(a / 18) * 7,
          );
        }
        this.path(['#60517b', '#443761', '#2b2848'][j], 0, ...p, w + 70, 980);
      }
    this.probe?.mark('hills');

    const first = Math.floor(scroll / spacing),
      last = Math.floor((scroll + w) / spacing);
    // Draw distant strips before the coastline so their bases never cover the water.
    for (let j = 0; j < 2; j++) {
      const speed = j ? 8 : 4,
        span = j ? 1860 : 2340;
      c.globalAlpha = 1;
      if (!ridge) continue;
      for (let n = Math.floor((t * speed) / span); n * span - t * speed < w; n++) {
        const x = n * span - t * speed;
        c.save();
        c.translate(x + (n % 2 ? span : 0), 953);
        if (n % 2) c.scale(-1, 1);
        // The bottom sixth of ridge.png is transparent. Continue the
        // forest floor to the curb without changing the mountain skyline.
        if (j === 1) {
          const height = (span * ridge.height) / ridge.width;
          c.drawImage(
            ridge,
            32,
            ridge.height * 0.75,
            ridge.width - 64,
            ridge.height * 0.075,
            0,
            -height * 0.25,
            span + 0.5,
            height * 0.25,
          );
        }
        c.drawImage(
          ridge,
          32,
          0,
          ridge.width - 64,
          ridge.height,
          0,
          (-span * ridge.height) / ridge.width,
          span + 0.5,
          (span * ridge.height) / ridge.width,
        );
        c.restore();
      }
    }
    c.globalAlpha = 1;
    this.probe?.mark('ridges');
    // Choose a flight path once per flock so the birds never jump between
    // altitudes or disappear mid-flight as the route enters a holiday.
    this.migration(w, t);
    const calm = weather !== 'rain' && weather !== 'snow' && weather !== 'wind';
    // A high-altitude flight catches the last daylight, beyond the nearer traffic.
    const pass = mod(t + this.seed * 29, 173);
    const flightZone = Math.floor(((t - pass + 27) * plan.speed) / spacing);
    if (
      calm &&
      pass < 55 &&
      this.daylight < 0.85 &&
      section(flightZone, h) !== null &&
      mod(flightZone, 2) === 0
    ) {
      const x = ((w + 260) * pass) / 55 - 215,
        y = 165 - x * 0.054;
      c.save();
      c.translate(x, y);
      c.rotate(-0.054);
      c.scale(-1, 1);
      const trail = c.createLinearGradient(10, 0, 200, 0);
      trail.addColorStop(0, '#ffd8b66b');
      trail.addColorStop(1, '#ffd8b600');
      for (const dy of [-1, 1]) this.path(trail, 0, 10, dy, 200, dy * 3, 200, dy * 3 + 2);
      this.cutout('parks', plan.skyTraffic[0], 0, 4, 26);
      this.glow(-10, 0, 5, '#fff7cfba');
      if (mod(t, 2.8) < 0.16) this.glow(6, -2, 4, '#ff4531dc');
      c.restore();
    }
    this.skyTraffic(w, t);
    if (section(first, h) !== null) banner(this, w, t);

    if (calm)
      for (let i = first - 1; i <= last + 1; i++) {
        const slot = section(i, h);
        if (slot !== null) festival(this, slot, t, w, day, false, i);
      }
    this.probe?.mark('air');
    this.strips(scroll, w, true);
    this.probe?.mark('far strips');
    for (let i = first - 1; i <= last + 1; i++) {
      const x = i * spacing - scroll,
        d = district(i, this.holiday);
      if (
        (d === 'beacon' || d === 'cruise') &&
        x < w + plan.coastOverlap &&
        x + block > -plan.coastOverlap
      ) {
        this.bay(x, d === 'beacon', w, calm && !day ? i : undefined);
        this.motion.draw(c, 'water', d, x, w, t, night, winter);
      }
    }
    this.probe?.mark('bay');
    const lap = Math.floor(scroll / (spacing * (route.length + Number(!!h))));
    for (let i = first; i <= last; i++) {
      const zone = district(i, this.holiday);
      if (
        report?.temperature &&
        report.condition &&
        (zone === 'neighborhood' || zone === 'downtown')
      ) {
        const bx = i * spacing - scroll + (zone === 'neighborhood' ? 1390 : 3225);
        if (bx > -160 && bx < w + 160)
          this.weatherSign(bx, zone === 'downtown' ? 229 : 491, report);
      }
      if (district(i, this.holiday) === 'downtown')
        this.billboard(
          i * spacing - scroll + 1250,
          365,
          Math.floor(i / (route.length + Number(!!h))) * 3,
          650,
        );
    }
    this.probe?.mark('signs');
    if (h)
      for (let i = first - 1; i <= last + 1; i++)
        if (section(i, h) === null) holidayWoods(this, i * spacing - scroll, w);
    this.strips(scroll, w, false);
    this.probe?.mark('near strips');
    for (let i = first; i <= last; i++) {
      const x = i * spacing - scroll,
        d = district(i, this.holiday);

      if (d === 'highway') {
        this.railway(x, w);
        if (report?.temperature && report.condition) this.weatherSign(x + 1180, 455, report);
        this.billboard(x + 570, 524, lap * 3 + 1, 947);
        this.billboard(x + 2890, 530, lap * 3 + 2, 947);
      }
      if (d === 'valley') this.farm(x, w, section(i, h) ?? i);
      if (d === 'downtown') {
        // The clear cornice between the vent pipes and the chimney.
        if (!h) lookout(this, x + 1290, 434, i);
        if (!h && encounter(i + 19, this.seed) < 0.6)
          this.cutout('cameos', plan.cameos[0], x + 1491, 647, 67);

        this.glow(x + 957, 777, 240, '#ff965522');
        this.glow(x + 1590, 778, 136, '#ff58ce' + (32 + Math.floor(38 * wave(t))).toString(16));
      } else if (d === 'neighborhood') {
        this.cutout('cameos', plan.cameos[2], x + 1775, 942, 70);
        if (weather === 'rain' || weather === 'snow' || day || h === 'christmas') continue;
        for (let k = 0; k < 48; k++) {
          const a = x + k * 90;
          // off-screen fireflies draw nothing; their sway stays inside 30
          if (this.cull && (a < -30 || a > w + 30)) continue;
          this.glow(
            a + 12 * Math.sin(k + t * 0.6),
            924 + Math.sin(k * 27 + t * 0.7) * 18,
            5,
            '#ffef8c' + (32 + Math.round(150 * wave(t * 1.85 + k * 9) ** 3)).toString(16),
          );
        }
      }
      if (d === 'beacon' || d === 'cruise') {
        this.bridge(x, w, i);
      }
    }
    this.probe?.mark('districts');
    // Transition scenery overlaps both neighbours.
    for (let i = first - 1; i <= last + 1; i++) {
      const zone = district(i, this.holiday);
      const slot = section(i, h);
      if (h && slot === null) holidayTown(this, i * spacing - scroll, w, h, t);
      if (slot !== null && (!h || zone !== 'valley'))
        greenway(this, i * spacing - scroll + block, w, slot, t);
      if (zone !== 'beacon' && zone !== 'cruise') continue;
      const origin = i * spacing - scroll;
      this.approach(origin, w, 1, zone === 'beacon' ? 0 : 1);
      this.approach(origin + block, w, -1, zone === 'beacon' ? 1 : 0);
    }
    this.probe?.mark('greenway');
    this.road(w, scroll);
    for (let i = first - 1; i <= last; i++) {
      this.motion.draw(c, 'street', district(i, h), i * spacing - scroll, w, t, night, winter);
    }
    this.probe?.mark('road');
    for (let i = first; i <= last; i++) {
      const zone = district(i, h);
      for (const approach of [false, true]) {
        const secret = streetSecret(zone, i, this.seed, approach, h);
        if (!secret) continue;
        const u = i * spacing - scroll + secret.offset;
        if (u >= -70 && u <= w + 70) drawSecret(this, secret.kind, u, t);
      }
    }
    const bike = mod(t * 83, 5400) - 100;
    if (bike < w + 50) this.cyclist(bike, 969, t * 4.3);
    neighbors(this, w, t, weather === 'rain' || weather === 'snow');
    this.probe?.mark('neighbors');
    for (const second of [false, true]) {
      const target = streetFind(w, t, this.seed, this.holiday, second);
      if (!target.visible || !this.art.has('curios.png')) continue;
      const { x, id, y } = target;
      c.save();
      c.globalAlpha = target.opacity;
      const width = plan.curioSizes[id];
      this.oval(x, y - 1, width * 0.44, 3, '#120c2555');
      if (id < plan.curios.length) this.cutout('curios', plan.curios[id], x, y, width);
      else if (id < 12)
        this.cutout('keepsakes', plan.keepsakes[id - plan.curios.length + 3], x, y, width);
      else this.treasure(id - 12, x, y, width);
      c.restore();
    }
    streak(this, w, t);
    this.probe?.mark('curio + streak');
    this.traffic(w, t);
    if (h === 'christmas' && weather !== 'snow' && weather !== 'rain') {
      const lapWidth = spacing * (route.length + 1);
      const distance =
        mod(scroll + w / 2 - 4 * spacing - block / 2 + lapWidth / 2, lapWidth) - lapWidth / 2;
      winterFlurries(this, distance, w, t);
    }
    this.probe?.mark('traffic');
    c.restore();
  }

  strips(scroll: number, w: number, distant: boolean) {
    const c = this.c;
    for (const strip of plan.strips) {
      const { left, bottom, width, parallax, opacity, asset } = strip;
      if (parallax < 1 !== distant) continue;
      const start = Math.floor((scroll - (width + left) / parallax) / spacing);
      for (let i = start; i <= (scroll + (w - left) / parallax) / spacing; i++) {
        if (district(i, this.holiday) !== strip.district) continue;
        const x = (i * spacing - scroll) * parallax + left;
        if (x + width <= 0) continue;
        c.globalAlpha = asset === 'towers' ? 1 : opacity;
        const alternate = mod(
          Math.floor(i / (route.length + Number(!!this.holiday))) + this.seed,
          2,
        )
          ? strip.alternate
          : undefined;
        const name = alternate ?? asset;
        // Last continuous opaque row in each 2172 x 724 source. Tuck four
        // pixels under the pavement so sampling never reveals the back plate.
        const foot = facadeFeet[name];
        const base = foot ? 951 + ((724 - foot) * width) / 2172 : bottom;
        if (foot) {
          // The painted lawns and stoops have feathered edges. Extend their
          // earth or paving underneath, leaving the bridge openings clear.
          const lawn = strip.district === 'neighborhood';
          const ground = this.holiday === 'christmas' ? '#aeb4cd' : lawn ? '#384133' : '#79616a';
          this.box(
            Math.floor(x),
            933,
            Math.ceil(x + width) - Math.floor(x),
            16,
            this.wash(933, 939, ground + '00', ground),
          );
        }
        this.facade(name, x, base, width, i * spacing + left, this.time);
      }
    }
    c.globalAlpha = 1;
  }
  private weather: SaverWeather | null = null;
  private daylight = 0;
  private reflectionX = 0;
  private reflectionStrength = 0;
  private windSign = 1;
  private weatherSign(x: number, y: number, report: LocalWeather) {
    this.box(x - 7, y, 14, 947 - y, '#241f35');
    this.box(x - 126, y - 47, 252, 98, '#17182a');
    this.box(x - 122, y - 43, 244, 86, '#bd9066');
    this.box(x - 120, y - 41, 240, 82, this.wash(y - 41, y + 41, '#35415a', '#161e33'));
    this.label('S O U L   •   W E A T H E R', x, y - 15, 14, 212, '#f2c995');
    this.box(x - 105, y - 7, 210, 1, '#e7be8877');
    this.label(report.temperature, x - 67, y + 25, 29, 82, '#fff2cd');
    this.label(report.condition, x + 42, y + 22, 19, 128, '#d4e5f2');
  }

  // The glass, lights and actors live on a transparent plane. The TV pack
  // samples this same method without flattening the actors into the walls.
  interiorLayer(name: string, img: HTMLImageElement, rooms: number[][], key: number) {
    this.windows(img, name, rooms, key, img.width / plan.referenceWidth);
    const c = this.c,
      t = this.time;
    c.save();
    c.scale(640 / 880, 640 / 880);
    if (name === 'towers') {
      for (const [x, y] of [
        [47, 133],
        [319, 11],
        [522, 89],
        [534, 117],
        [616, 114],
        [633, 137],
      ])
        this.signal(x, y, x, 0.58);
    }
    const panes = storefronts[name] ?? [];
    panes.forEach(([x, y, w, h], i) => {
      const phase = key + i * 37;
      const beat = t + hash(phase) * 67;
      const level = 0.65 + 0.35 * wave(beat * 0.77);
      c.save();
      c.beginPath();
      c.rect(x, y, w, h);
      c.clip();
      c.globalAlpha *= level;
      this.glow(x + w * 0.5, y + h * 0.22, w * 0.64, '#ffce7754');
      // Reflections follow passing traffic across the panes.
      const glint = x + mod(t * 42 + phase, 360) - 35;
      this.path('#ffeace38', 0, glint, y, glint + 4, y, glint - 7, y + h, glint - 12, y + h);
      if (i % 3 === 0) {
        const sway = x + w * 0.54 + Math.sin(beat * 1.4) * 1.5;
        this.path('#443243', 0.8, x + w * 0.54, y, sway, y + 6);
        this.path('#744632', 0, sway - 4, y + 9, sway, y + 5, sway + 4, y + 9);
        this.oval(sway, y + 9, 2, 1, '#fff2bf');
      }
      // Keep the painted patrons and door frames intact. A soft shadow passes
      // behind the counter, at a fixed scale independent of display height.
      const p = mod(beat, 24 + (i % 5)) / 4;
      if (p < 1 && w >= 24) {
        const xPos = x + w * (0.2 + 0.6 * (i % 2 ? p : 1 - p));
        const base = y + h * 0.84;
        c.globalAlpha *= 0.38 * Math.sin(Math.PI * p);
        this.oval(xPos, base - 9 + 0.35 * Math.sin(p * 19), 1.6, 2, '#392839');
        this.oval(xPos, base - 3.8, 3, 4, '#392839');
      }
      c.restore();
    });
    if (name === 'palace') {
      const neon = ['#49efff', '#ff50bd', '#9aff8c', '#ffe876'];
      for (const [i, x] of [606, 634, 650, 677].entries()) {
        const y = i === 1 || i === 2 ? 224 : 222;
        const frame = Math.floor(t * 6) + i * 7;
        const hue = neon[mod(i + Math.floor(frame / 21), 4)];
        const flash = mod(frame, 21) === 0;
        this.box(x - 5, y - 3, 10, 7, '#1a1937');
        for (let k = 0; k < 4; k++) this.box(x - 4 + mod(frame + 3 * k, 8), y - 2 + k, 2, 1, hue);
        this.box(x - 4 + mod(frame, 7), y + 2, 3, 1, '#fff6db');
        c.save();
        c.globalCompositeOperation = 'screen';
        c.globalAlpha *= flash ? 1 : 0.46 + 0.25 * wave(t * 4 + i);
        this.glow(x, y, flash ? 18 : 13, hue + 'd5');
        this.glow(x, y + 13, 11, hue + '8a');
        c.restore();
      }
    }
    c.restore();
  }

  signal(x: number, y: number, seed: number, scale = 1) {
    this.c.save();
    this.oval(x, y, 2.25 * scale, 2.35 * scale, '#37223a');
    const power = ease((wave(this.time * 1.47 + seed * 1.37) - 0.42) / 0.35);
    this.c.globalAlpha *= power;
    this.glow(x, y, 17 * scale, '#ff2316a8');
    this.oval(x, y, 2.1 * scale, 2.1 * scale, '#ff2319');
    this.oval(x, y, scale, scale, '#ffeed2');
    this.c.restore();
  }

  private porchActivity(name: string, key: number) {
    const c = this.c;
    c.save();
    c.scale(640 / 880, 640 / 880);
    const t = this.time;
    entrances[name].forEach(([x, y, w, h], i) => {
      const phase = mod(t + key * 7 + i * 13, 41);
      const open = ease(Math.min(phase, 7 - phase) / 1.3);
      if (open <= 0) return;
      c.save();
      c.beginPath();
      c.rect(x, y, w, h);
      c.clip();
      this.box(x, y, w, h, this.wash(y, y + h, '#e89c58', '#ffe5ad', '#84503f'));
      const head = x + w * (0.1 + 0.46 * open),
        height = y + h * (i === 1 ? 0.58 : 0.34) + Math.sin(t * 2) * 0.55;
      this.oval(head, height + 15, 6, 12, ['#315367', '#813747', '#4d6044'][i]);
      this.oval(head, height, 3.6, 4.6, ['#a26040', '#ebaf7a', '#bd8055'][i]);
      this.oval(head - 0.6, height - 3, 4.3, 2.9, ['#32232b', '#863d24', '#cbc0af'][i]);
      this.oval(head + 1.7, height, 0.52, 0.65, '#331d2a');
      this.path(
        '#b5754e',
        1.7,
        head + 2,
        height + 10,
        head + 5,
        height + 7,
        head + 5 + 1.7 * Math.sin(6 * t),
        height + 2,
      );
      this.box(x, y, w * (1 - 0.77 * open), h, '#493034');
      this.box(x + w * (1 - 0.77 * open) - 1, y, 1, h, '#905945');
      c.restore();
      this.glow(x + w * 0.5, y + h, w * 1.25, '#ffd07c44');
    });
    garages[name]?.forEach(([x, y, w, h], i) => {
      const phase = mod(t + key * 11 + i * 24, 53);
      const lift = ease(Math.min(phase, 20 - phase) / 4);
      if (lift <= 0) return;
      c.save();
      c.beginPath();
      c.rect(x, y + h * (1 - lift), w, h * lift);
      c.clip();
      this.box(x, y, w, h, this.wash(y, y + h, '#241d35', '#774758', '#372638'));
      c.translate(x + w / 2, y + h);
      c.scale(Math.min(1, w / 48), 1);
      if (name === 'porches') {
        for (const side of [-1, 1]) {
          this.box(side * 25 - 6, -27, 12, 27, '#1e192b');
          for (const v of [-19, -7]) this.oval(side * 25, v, 4.5, 4.5, '#544055');
        }
        const beat = Math.sin(t * 6);
        this.oval(0, -19, 8, 10, '#476895');
        this.oval(0, -30 + beat, 5, 5, '#af7056');
        this.oval(-1, -33 + beat, 6, 4, '#251d29');
        for (const d of [-1, 1]) {
          this.path('#eabc88', 1, d * 5, -20, d * 14, -23 + d * beat * 6);
          this.path('#b87939', 1, d * 14, -1, d * 14, -16);
          this.oval(d * 14, -16, 6, 1.6, '#dbb46c');
        }
        this.oval(0, -9, 9, 9, '#aa513c');
        this.oval(0, -9, 7, 7, '#302637');
        this.glow(0, -30, 19, '#9d7aff55');
      } else {
        this.box(-19, -30, 38, 3, '#71432f');
        for (let k = 0; k < 5; k++) this.box(-17 + k * 7, -36, 4, 6, k % 2 ? '#bf8655' : '#618981');
        for (const d of [-12, 12]) {
          this.oval(d, -10, 9, 9, '#aca489');
          this.oval(d, -10, 7.6, 7.6, '#34283b');
        }
        this.path(
          i ? '#e7ac4d' : '#6bb8aa',
          1.7,
          -12,
          -10,
          -5,
          -22,
          1,
          -10,
          -12,
          -10,
          10,
          -21,
          12,
          -10,
        );
        this.path('#ccc0a6', 1.5, 10, -21, 8, -26, 13, -26);
        this.path('#241d27', 2.6, -9, -22, -3, -22);
        this.glow(-9, -28, 19, '#ffb85b66');
      }
      c.restore();
      this.box(x, y + h * (1 - lift), w, 1.3, '#c49175');
    });
    c.restore();
  }

  windows(
    img: HTMLImageElement,
    name: string,
    rooms: number[][],
    key: number,
    ratio: number,
    frame?: number,
    guestsOnly = false,
  ) {
    const c = this.c,
      // The TV panels are held for seconds. Sampling curtain motion and
      // television flicker at that rate makes every lit pane jump together.
      t = frame === undefined ? this.time : 0,
      alpha = c.globalAlpha;
    if (!this.holiday && rooms.length && entrances[name]) this.porchActivity(name, key);
    // Seasonal panes use atlas coordinates and share the street clock.
    const building = name.replace(/^(town\d|more\d?)/, '');
    const track = windowTrack(name, key - this.seed * 37);
    const clock = key + name.charCodeAt(0) * 103 + name.length;
    rooms.forEach(([u, v, w, h], i) => {
      const life = facadeRoomLife(t, clock, i, rooms.length, frame, track);
      const { light, arrival } = life;
      // TV glass is held for several seconds. Export an arriving guest separately
      // so the clients can ease them across only the pane that just lit up.
      if (
        guestsOnly &&
        (frame === undefined ||
          !light ||
          !arrival ||
          frame % 2 !== 0 ||
          facadeRoomLife(t, clock, i, rooms.length, mod(frame - 1, 8), track).light)
      )
        return;
      const crossing = guestsOnly ? 0.5 : frame === undefined ? life.crossing : -1;
      // Tint the glass only. The lit state reveals the actual painted room.
      if (light < 1) {
        c.globalAlpha = alpha * (1 - light);
        this.darkPane(img, name + i, u, v, w, h, ratio);
      }
      c.globalAlpha = alpha * light;
      if (name === 'towers' || name === 'orbit') {
        this.box(u, v, w, h, '#ffdc947a');
        return;
      }
      const tv = name === 'homes' && i === 6;
      if (tv) {
        c.globalAlpha *= 0.61 + 0.23 * wave(t * 1.19) + 0.16 * wave(t * 2.6);
        this.glow(u + w / 2, v + h / 2, w, '#76caff78');
        c.globalAlpha = alpha * light;
      } else if (!guestsOnly && w >= 15 && light > 0) {
        // Warm spill fades with the switch and never stays behind on dark panes.
        c.globalAlpha *= 1 - this.daylight;
        this.glow(u + w * 0.5, v + h * 0.6, Math.max(w, h) * 0.88, '#ffbf5a1e');
        c.globalAlpha = alpha * light;
      }
      if (!guestsOnly && w >= 6 && h >= 9 && !tv) {
        c.save();
        c.beginPath();
        c.rect(u, v, w, h);
        c.clip();
        const open = ease((10 - Math.abs(mod(t + key + i * 11, 39) - 19)) / 3);
        const sash = v + h * (0.5 - 0.28 * open);
        this.box(u, sash, w, 0.55, '#372839');
        for (const sign of [-1, 1]) {
          const edge = sign === 1 ? u : u + w;
          const hem = edge + sign * w * (0.22 + 0.09 * open * Math.sin(t * 2.7 + i));
          this.path(
            '#79384caa',
            0,
            edge,
            v,
            edge + sign * w * 0.29,
            v,
            hem,
            v + h * 0.65,
            edge + sign * w * 0.12,
            v + h,
            edge,
            v + h,
          );
        }
        c.restore();
      }
      if (h < 8 || tv) return;
      const downtown = Object.hasOwn(storefronts, building);
      if (crossing <= 0 || crossing >= 1) {
        c.save();
        c.beginPath();
        c.rect(u, v, w, h);
        c.clip();
        if (downtown) {
          // Existing artwork already includes table lamps and seated guests.
          this.glow(u + w / 2, v + h * 0.68, h * 0.45, '#ffcb7333');
          c.restore();
          return;
        }
        const motion = t * 0.93 + key + i * 37;
        const px = u + w * (0.5 + 0.16 * Math.sin(motion * 0.37));
        if (i % 3 === 0) {
          const shade = v + h * 0.35;
          this.path('#492a39', 0.32, u + w * 0.5, v, px, shade);
          this.path(
            '#823f37',
            0,
            px - h * 0.12,
            shade + h * 0.11,
            px,
            shade,
            px + h * 0.12,
            shade + h * 0.11,
          );
          this.glow(px, shade + h * 0.12, h * 0.3, '#ffda8363');
        } else if (i % 3 === 1) {
          const tint = wave(motion * 0.82) > 0.5 ? '#62b4ff' : '#c58cfa';
          this.box(u + w * 0.17, v + h * 0.63, w * 0.58, h * 0.23, '#322639');
          this.box(u + w * 0.21, v + h * 0.66, w * 0.5, h * 0.15, tint + 'b0');
          this.glow(u + w * 0.47, v + h * 0.68, h * 0.55, tint + '58');
        } else {
          this.oval(px, v + h * 0.63, h * 0.105, h * 0.123, '#4b303dcc');
          this.oval(px + h * 0.025, v + h * 0.98, h * 0.19, h * 0.28, '#402b3adb');
          this.path(
            '#533545',
            h * 0.045,
            px,
            v + h * 0.83,
            px + w * 0.23,
            v + h * (0.7 + 0.12 * Math.sin(motion)),
          );
        }
        c.restore();
        return;
      }
      c.save();
      c.beginPath();
      c.rect(u, v, w, h);
      c.clip();
      const cx = u - h * 0.3 + (w + h * 0.6) * (i % 2 ? crossing : 1 - crossing);
      const stride = crossing * (w / h + 0.6) * 8;
      const size = Math.min(w * 0.94, h * (downtown ? 0.58 : 0.72), ratio === 1 ? 24 : 15);
      c.translate(
        cx,
        v +
          (h - size) * 0.82 +
          size * (0.27 + hash(key + i + 23) * 0.15 + 0.022 * Math.cos(2 * stride)),
      );
      c.scale(guestsOnly ? size : size * (i % 2 ? 1 : -1) * (arrival ? -1 : 1), size);
      c.fillStyle = '#271e32';
      c.globalAlpha *= downtown ? 0.5 : 0.8;
      // A single filled profile keeps head, shoulders and swinging arm at the same opacity.
      const swing = 0.17 * Math.sin(stride);
      c.beginPath();
      c.moveTo(-0.18, 0.8);
      c.lineTo(-0.16, 0.27);
      c.quadraticCurveTo(-0.16, 0.14, -0.06, 0.105);
      c.bezierCurveTo(-0.26, -0.22, 0.13, -0.21, 0.104, -0.02);
      c.lineTo(0.14, 0.033);
      c.lineTo(0.107, 0.043);
      c.lineTo(0.094, 0.098);
      c.lineTo(0.05, 0.106);
      c.quadraticCurveTo(0.17, 0.15, 0.16, 0.33);
      c.lineTo(0.17 + swing, 0.53);
      c.lineTo(0.25 + swing, 0.69);
      c.lineTo(0.17 + swing, 0.71);
      c.lineTo(0.13, 0.49);
      c.lineTo(0.17, 0.8);
      c.fill();
      c.restore();
    });
    c.globalAlpha = alpha;
  }
  private panes = new Map<string, HTMLCanvasElement>();

  // Cap the highlights on a copy of the original art. Overscan covers arched
  // tops and the sill, while the darker ironwork and framing survive intact.
  private darkPane(
    img: HTMLImageElement,
    id: string,
    u: number,
    v: number,
    w: number,
    h: number,
    ratio: number,
  ) {
    const border = h <= 5 ? 0.5 : ratio === 1 ? 7 : 2.6;
    const width = w + 2 * border,
      height = h + 2 * border;
    let tile = this.panes.get(id);
    if (!tile) {
      tile = document.createElement('canvas');
      tile.width = Math.ceil(width * ratio);
      tile.height = Math.ceil(height * ratio);
      const ctx = tile.getContext('2d');
      if (!ctx) return;
      ctx.drawImage(
        img,
        (u - border) * ratio,
        (v - border) * ratio,
        width * ratio,
        height * ratio,
        0,
        0,
        tile.width,
        tile.height,
      );
      // Retain mullions, curtains and masonry. Only the warm spill from the room goes dark.
      const pixels = ctx.getImageData(0, 0, tile.width, tile.height);
      const d = pixels.data;
      for (let n = 0; n < d.length; n += 4) {
        const r = d[n],
          g = d[n + 1],
          b = d[n + 2];
        const warm = ease((r - b - 2) / 38) * ease((g - 42) / 53);
        const cool = ease((b - r - 18) / 54) * ease((Math.max(r, g) - 65) / 60);
        const power = Math.max(warm, cool);
        const reflected = 0.13 * d[n + 1] + 9 * (1 - n / d.length);
        d[n] = 16 + reflected;
        d[n + 1] = 21 + reflected;
        d[n + 2] = 42 + reflected;
        d[n + 3] *= power;
      }
      ctx.putImageData(pixels, 0, 0);
      this.panes.set(id, tile);
    }
    this.c.drawImage(tile, u - border, v - border, width, height);
  }

  // Coordinates in the manifest are measured on each uncropped strip at 640px.
  private facade(name: string, x: number, bottom: number, width: number, slot: number, t: number) {
    if (painting(this, name, x + width / 2, facadeFeet[name] ? 951 : bottom - 40, width))
      return true;
    const img = this.art.get(name + '.png');
    if (!img || !this.stamp(name, x, bottom, width)) return false;
    // Secondary stacks on the split-level and the last two bungalows.
    const roof = bottom - (width * img.height) / img.width;
    if (name === 'homes')
      this.chimney(x + (width * 178) / 880, roof + (width * 87) / 880, 41, width / 2350);
    if (name === 'estate')
      this.chimney(x + (width * 422) / 880, roof + (width * 113) / 880, 52, width / 2120);
    if (name === 'porches')
      this.chimney(x + (width * 320) / 880, roof + (width * 133) / 880, 67, width / 2350);
    const pot = (
      {
        homes: [127, 36],
        estate: [63, 56],
        porches: [46, 31],
        barn: [370, 59],
        orchard: [309, 23],
      } as Record<string, number[]>
    )[name];
    if (pot)
      this.chimney(
        x + (width * pot[0]) / 440,
        bottom - width * (img.height / img.width - pot[1] / 440),
        pot[0],
        width / 1440,
      );
    if (name === 'palace')
      marquee(this, 'palace', x, bottom - (width * img.height) / img.width, width / 2172);
    const c = this.c;
    const scale = width / plan.referenceWidth;
    const height = (plan.referenceWidth * img.height) / img.width;
    const key = slot + this.seed * 37;
    c.save();
    c.translate(x, bottom - height * scale);
    c.scale(scale, scale);
    const rooms = Object.hasOwn(plan.rooms, name)
      ? plan.rooms[name as keyof typeof plan.rooms]
      : [];
    if (name === 'homes' && !this.holiday) this.homeLife(key);
    const extra = extraRooms[name]?.map((rect) => rect.map((v) => (v * 640) / 880)) ?? [];
    if (name === 'palace') {
      c.save();
      c.scale(640 / 880, 640 / 880);
      c.globalCompositeOperation = 'screen';
      c.globalAlpha *= 1 - this.daylight * 0.85;
      for (let n = 0; n < 23; n++) {
        const a = wave(t * 3.1 - n * 0.94);
        this.glow(300 + n * 7.9, 201, 4 + a * 3, '#ffb93a99');
      }
      this.glow(387, 120, 65, '#ff76312e');
      c.globalAlpha *= 0.68 + 0.25 * wave(t * 2) - (mod(t, 31) < 0.12 ? 0.33 : 0);
      for (const u of [612, 643, 672]) this.glow(u, 188, 31, '#ef42fe60');
      c.restore();
    }
    this.interiorLayer(name, img, rooms.concat(extra), key);
    // Evergreen swags follow the actual window frames, even when the
    // lights inside the room are switched off.
    if (this.holiday && name !== 'towers') {
      const palette = {
        christmas: ['#ff5942', '#ffeb86', '#71ffc2'],
        halloween: ['#ff8831', '#dc74ff'],
        thanksgiving: ['#ffcb65', '#ff8f4b'],
        fireworks: ['#83dcff', '#fff2af', '#ff7398'],
      }[this.holiday];
      for (const [u, v, w] of rooms) {
        if (w < 9) continue;
        c.beginPath();
        c.moveTo(u - 1, v - 2);
        c.quadraticCurveTo(u + w / 2, v + 2, u + w + 1, v - 2);
        c.strokeStyle = this.holiday === 'christmas' ? '#154333' : '#50313d';
        c.lineWidth = 1.7;
        c.stroke();
        for (let n = 0; n <= 6; n++) {
          const p = n / 6;
          this.oval(u + w * p, v - 2 + 8 * p * (1 - p), 0.68, 0.86, palette[n % palette.length]);
        }
      }
    }
    if (Object.hasOwn(plan.canopies, name)) {
      const wind = breeze(this.weather);
      for (const [u, v] of plan.canopies[name as keyof typeof plan.canopies]) {
        for (let j = 0; j < wind.count; j++) {
          const id = key + u + 17 * j;
          const age = mod(t + hash(id) * 15, 11 + hash(id + 3) * 6);
          if (age >= wind.duration) continue;
          const p = age / wind.duration;
          const a = age * 2.6 + id;
          const dx =
            u + (hash(id + 7) - 0.5) * 46 + p * wind.drift * this.windSign + 11 * Math.sin(a);
          const dy = v + (height - v - 38) * p + 4 * Math.sin(a * 1.4);
          c.save();
          c.globalAlpha *= ease(Math.min(p, 1 - p) * 7);
          c.translate(dx, dy);
          c.rotate(a * 0.61);
          this.oval(0, 0, 2.6, 0.35 + wave(a), ['#cf9345', '#aaad58', '#dec071', '#76854c'][j % 4]);
          c.restore();
        }
      }
    }
    c.restore();
    return true;
  }

  // Each event gets an uninterrupted pass and then a quiet interval.
  private skyTraffic(w: number, t: number) {
    const { id, progress: p, visible } = skyPass(t, this.holiday);
    if (!visible || !this.art.has('parks.png')) return;
    const c = this.c;
    const x = w + 310 - p * (w + 620);
    const y =
      [191, 114, 228, 246][id] +
      [62, -108, 26, 88][id] * (p - 0.5) +
      (id === 3 ? 33 * Math.sin(t * 0.48) : id === 2 ? 7 * Math.sin(t * 0.32) : 0);
    c.save();
    c.translate(x, y);
    c.globalAlpha = 1;
    const width = [118, 16, 184, 132][id];
    if (id === 0) {
      c.rotate(-0.035);
      const trail = c.createLinearGradient(26, 0, 288, 0);
      trail.addColorStop(0, '#fff4df61');
      trail.addColorStop(1, '#ffffff00');
      for (const dy of [2, 7]) this.path(trail, 0, 24, dy, 288, dy - 7, 288, dy + 3);
    } else if (id === 1) c.rotate(t * 0.08);
    else if (id === 2) c.rotate(Math.sin(t * 0.4) * 0.035);
    else c.rotate(-0.22 * Math.cos(t * 0.48));
    const rect = plan.skyTraffic[id];
    if (id === 3) {
      // Sweep jointed wings through a short beat, then hold a long glide.
      const phase = mod(t, 6);
      const beat =
        phase < 3 ? Math.sin((phase * Math.PI * 4) / 3) * Math.sin((phase * Math.PI) / 3) : 0;
      const wing = (far: boolean) => {
        c.save();
        c.translate(-13, 9);
        const wrist = -23 + beat * 17;
        const tip = -30 + beat * 29;
        const reach = far ? 12 : 51;
        c.beginPath();
        c.moveTo(0, 0);
        c.quadraticCurveTo(-2, wrist, reach, tip);
        c.quadraticCurveTo(reach * 0.54, tip + 6, reach * 0.74, wrist + 8);
        c.quadraticCurveTo(reach * 0.44, wrist + 3, reach * 0.51, wrist + 15);
        c.quadraticCurveTo(12, wrist + 14, 8, 1);
        c.closePath();
        c.fillStyle = far ? '#211c39' : '#362751';
        c.fill();
        this.path('#594573', 0.85, 0, 0, 10, wrist + 6, reach, tip);
        c.restore();
      };
      wing(true);
      this.cutout('parks', [1244, 752, 518, 110], 0, 26, width);
      wing(false);
    } else if (
      !(
        (id === 0 || id === 2) &&
        painting(this, id === 0 ? 'plane' : 'blimp', 0, id === 0 ? 21 : 36, width)
      )
    )
      this.cutout('parks', rect, 0, (width * rect[3]) / rect[2] / 2, width);
    if (id === 0) {
      this.glow(-47, 6, 13, '#fff9ccca');
      if (mod(t, 2.3) < 0.16) this.glow(38, -12, 10, '#ff493fee');
    } else if (id === 1) {
      c.scale(0.38, 0.38);
      c.globalAlpha *= Math.pow(wave(t * 0.95), 12);
      this.glow(11, -4, 29, '#efffffed');
      this.path('#ffffff', 1, -4, -4, 26, -4);
      this.path('#ffffff', 1, 11, -13, 11, 5);
    } else if (id === 2) this.glow(-8, 33, 31, '#ffc28093');
    c.restore();
  }

  migration(w: number, t: number) {
    const period = 73,
      turn = Math.floor(t / period),
      age = t % period;
    if (age < 8 || age > 41) return;
    const zone = Math.floor(((turn * period + 24) * plan.speed) / spacing);
    if (section(zone, this.holiday) === null) return;
    const start = (age - 8) / 33,
      dir = turn % 2 ? 1 : -1;
    const x = -320 + start * (w + 640);
    const c = this.c;
    c.save();
    if (dir < 0) {
      c.translate(w, 0);
      c.scale(-1, 1);
    }
    c.globalAlpha = 1;
    for (let j = 0; j < 6 + Math.floor(hash(turn) * 6); j++) {
      const rank = Math.ceil(j / 2);
      const u = x - rank * 38 + Math.sin(j + t * 0.6) * 7;
      const v =
        335 + hash(turn + this.seed) * 63 + rank * (j % 2 ? 14 : -14) + Math.sin(t * 0.47 + j) * 8;
      bird(this, u, v, t * 8 + j * 0.72, 29 + hash(j) * 16, false);
    }
    c.restore();
  }

  shoal(w: number, t: number) {
    const age = mod(t, 81);
    if (age > 39) return;
    const c = this.c;
    c.save();
    const x = ((w + 750) * age) / 39 - 375;
    for (let i = 0; i < 54; i++) {
      const a = i * 2.399 + t * 0.22,
        r = Math.sqrt(i / 54),
        u = x + 215 * Math.cos(a) * r;
      const y = 340 + 120 * Math.sin(u * 0.004 + t * 0.45) + 78 * Math.sin(a) * r;
      const shine = wave(a * 3 + t * 2);
      c.globalAlpha = 0.25 + shine * 0.6;
      const color = i % 4 ? '#71dce0' : '#ffd492';
      c.save();
      c.translate(u, y);
      c.rotate(0.45 * Math.cos(u * 0.004 + t * 0.45));
      const tail = Math.sin(8 * t + i) * 2.1;
      this.oval(0, 0, 8, 2.4, color);
      this.path(color, 0, -6, 0, -13, tail - 3, -13, tail + 3);
      this.oval(4, -0.4, 0.85, 0.85, ink);
      c.restore();
      if (shine > 0.94) this.glow(u, y, 15, '#85faff91');
    }
    c.restore();
  }

  constellation(w: number, t: number) {
    const age = mod(t, 92) - 26;
    if (age <= 0 || age >= 21) return;
    const c = this.c;
    const turn = Math.floor(t / 92) + this.seed;
    c.save();
    const opacity = Math.min(1, age / 4, (21 - age) / 5);
    const x = w * (0.25 + 0.5 * hash(turn)) - age * 2;
    const y = 195 + hash(turn + 2) * 380;
    const points = [0, 0];
    for (let i = 0; i < 8; i++) {
      const u = x + (hash(turn + i + 5) - 0.5) * Math.min(412, w * 0.38),
        v = y + hash(turn + i + 14) * 199;
      c.globalAlpha = opacity * Math.min(1, Math.max(0, age - i * 0.55));
      if (i) this.path('#bddcff68', 1.4, points[0], points[1], u, v);
      this.glow(u, v, 18, '#95c4ffc0');
      this.oval(u, v, 2.6, 2.6, '#fff8ec');
      points[0] = u;
      points[1] = v;
    }
    c.restore();
  }
  landmark(id: 'sea' | 'voyage', w: number, t: number) {
    expedition(this, id, w, t);
  }
  garden(center: number, y: number, t: number) {
    const c = this.c;
    const x = center - 370;
    c.save();
    this.stamp('saturn', center - 925, 789, 960);
    const satellites = (near: boolean) => {
      for (let k = 0; k < 3; k++) {
        const a = (k * tau) / 3 + t / 11;
        if (Math.sin(a) >= 0 !== near) continue;
        const b = x + 370 + 420 * Math.cos(a),
          v = y + 117 * Math.sin(a);
        c.globalAlpha = near ? 0.96 : 0.55;
        for (let n = 1; n <= 7; n++) {
          const past = a - n * 0.009;
          this.oval(
            x + 370 + 420 * Math.cos(past),
            y + 117 * Math.sin(past),
            2 - n * 0.18,
            1.1,
            '#94ebff66',
          );
        }
        this.glow(b, v, near ? 27 : 17, '#85e7ffbc');
        this.oval(b, v, near ? 4 : 2.8, 2.5, ice);
      }
    };
    if (this.art.has('orbit.png')) satellites(false);
    c.globalAlpha = 0.86;
    if (!this.facade('orbit', x, y + 245, 740, 851, t)) {
      c.restore();
      return;
    }
    satellites(true);
    c.restore();
  }
  /**
   * the find's caption, with its 6px ink shadow. a live shadowBlur
   * blurs the glyphs again every frame (slow on android's web view),
   * so the shadow alone is rendered once per caption and canvas
   * transform into a sprite, pixel-aligned with where it fell, and
   * the frame draws that sprite and then the plain text over it. the
   * text is the same fill call either way; the shadow is the same
   * blur of the same glyphs at the same device position.
   */
  private captionShadow: { key: string; image: Baked; x: number; y: number } | null = null;
  shadowedText(text: string, x: number, y: number, maxWidth: number) {
    const c = this.c;
    const sprite = this.textShadow(text, x, y, maxWidth);
    if (!sprite) {
      c.shadowBlur = 6;
      c.fillText(text, x, y, maxWidth);
      c.shadowBlur = 0;
      return;
    }
    c.save();
    c.setTransform(1, 0, 0, 1, 0, 0);
    c.drawImage(sprite.image, sprite.x, sprite.y);
    c.restore();
    c.fillText(text, x, y, maxWidth);
  }
  private textShadow(text: string, x: number, y: number, maxWidth: number) {
    const c = this.c;
    if (!canvasOf(c)) return null;
    if (c.textBaseline !== 'alphabetic' || (c.textAlign !== 'start' && c.textAlign !== 'left'))
      return null;
    const m = c.getTransform();
    // only a plain colour caption keys cleanly; anything else blurs live
    const fill = c.fillStyle;
    if (!m || typeof fill !== 'string') return null;
    const key = [text, x, y, maxWidth, m.a, m.b, m.c, m.d, m.e, m.f, c.font, fill].join('|');
    if (this.captionShadow?.key === key) return this.captionShadow;
    const px = m.a * x + m.c * y + m.e,
      py = m.b * x + m.d * y + m.f;
    const sx = Math.hypot(m.a, m.b),
      sy = Math.hypot(m.c, m.d);
    const size = (parseFloat(/(\d+(?:\.\d+)?)px/.exec(c.font)?.[1] ?? '31') || 31) * sy;
    const pad = 16;
    const left = Math.floor(px) - pad,
      top = Math.floor(py - size * 1.1) - pad;
    const width = Math.ceil(Math.min(c.measureText(text).width, maxWidth) * sx) + 2 * pad;
    const height = Math.ceil(size * 1.5) + 2 * pad;
    const { font, fillStyle, shadowColor } = c;
    // draw the glyphs a whole sprite to the left and throw only their
    // shadow back in: shadow offsets are in device pixels, untransformed
    const away = width + 4 * pad;
    const image = bake(width, height, (s) => {
      s.setTransform(m.a, m.b, m.c, m.d, m.e - left - away, m.f - top);
      s.font = font;
      s.fillStyle = fillStyle;
      s.shadowColor = shadowColor;
      s.shadowBlur = 6;
      s.shadowOffsetX = away;
      s.fillText(text, x, y, maxWidth);
    });
    if (!image) return null;
    release(this.captionShadow?.image);
    this.captionShadow = { key, image, x: left, y: top };
    return this.captionShadow;
  }
  find(id: string, w: number, t: number) {
    if (id !== 'sea' && id !== 'city' && id !== 'voyage') return;
    const target = streetFind(w, t, this.seed, this.holiday);
    if (id === 'city' && (!target.visible || !this.art.has('curios.png'))) return;
    if (id !== 'city' && !this.art.has('relics.png')) return;
    const phase = mod(t, plan.findPeriod) - plan.findStart;
    if (phase < 0 || phase >= plan.findDuration) return;
    const turn = Math.floor(t / plan.findPeriod) + this.seed,
      k = mod(turn, plan.find[id].length);
    const c = this.c;
    c.save();
    c.globalAlpha =
      id === 'city' ? target.opacity : Math.min(1, phase / 2, (plan.findDuration - phase) / 2);
    c.fillStyle = '#fff7edce';
    c.font = '400 31px system-ui';
    c.shadowColor = ink;
    const clue =
      id === 'city'
        ? plan.find.city[target.id] +
          '  &  ' +
          plan.find.city[streetFind(w, t, this.seed, this.holiday, true).id]
        : plan.find[id][k];
    this.shadowedText('Find: ' + clue, 48, w < 920 ? 147 : 76, Math.max(100, w - 100));
    if (id === 'city') {
      c.restore();
      return;
    }
    const sea = id === 'sea';
    const slot = k + (sea ? 0 : 6);
    const width = [65, 59, 54, 75, 62, 74, 59, 54, 66, 57, 53, 76][slot];
    const travel = Math.min(w * 0.53, plan.findDuration * (sea ? 11 : 14));
    const x =
      width +
      hash(turn + 3) * Math.max(0, w - 2 * width - travel) +
      travel * (1 - phase / plan.findDuration);
    const y = sea ? 908 + hash(turn + 7) * 104 : 185 + hash(turn + 4) * 465;
    if (!sea) {
      const p = phase / plan.findDuration;
      const scale = (0.9 * p) / (1.08 - p);
      const side = hash(turn + 3) > 0.5 ? 1 : -1;
      c.globalAlpha = 1;
      c.translate(w / 2 + side * w * 0.24 * scale, 410 + (hash(turn + 4) - 0.5) * 175 * scale);
      c.scale(scale, scale);
      c.rotate(k === 2 || k === 5 ? 0.12 * Math.sin(t * 0.5) : t * 0.24);
    } else c.translate(x, y);
    if (sea && k === 4) {
      c.translate(0, -320 + 16 * Math.sin(t * 0.53));
      c.rotate(Math.sin(t * 0.37) * 0.23);
    } else if (sea) this.oval(0, -2, width * 0.49, 5, '#00182784');
    c.globalAlpha *= 0.84;
    this.cutout('relics', plan.relics[slot], 0, sea ? 0 : width / 2, width);
    c.restore();
  }
  cutout(name: string, rect: number[], x: number, y: number, width: number) {
    if (snowScene(this, name, rect, x, y, width)) return;
    const img = this.art.get(name + '.png');
    if (!img) return;
    const [sx, sy, sw, sh] = rect;
    const h = (width * sh) / sw;
    this.c.drawImage(
      this.seasonal.image(name, img, this.holiday, this.art.get('trimmings.png')),
      sx,
      sy,
      sw,
      sh,
      x - width / 2,
      y - h,
      width,
      h,
    );
    this.illuminated(name, img, rect, x - width / 2, y - h, width, h, 0);
    if (name === 'northline')
      sparkle(
        this,
        'northline' + (sy === 0 ? 0 : sy === 195 ? 1 : 2),
        x - width / 2,
        y - h,
        width,
        h,
        rect,
      );
  }
  private waterfront(edge: number, w: number) {
    const image = this.art.get('quay.png');
    if (!image) return;
    // The small houses sit across the harbour, far beyond the liner.
    const left = edge - 3550;
    if (left > w || edge < -170) return;
    const c = this.c;
    const span = (3550 + 160) / 6;
    // Move the far town through the opening between the headlands.
    // Repeat mirrored pairs, including negative indices on the return side.
    const origin = w / 2 + (edge - block / 2 - w / 2) * 0.28;
    c.save();
    c.beginPath();
    c.rect(left, 460, edge + 160 - left, 275);
    c.clip();
    for (
      let i = Math.floor((Math.max(0, left) - origin) / span);
      origin + i * span < Math.min(w, edge + 160);
      i++
    ) {
      c.save();
      c.translate(origin + (i + mod(i, 2)) * span, 651);
      if (i % 2) c.scale(-1, 1);
      const sourceWidth = image.width - 8;
      c.drawImage(image, 0, 236, sourceWidth, 268, 0, -91, span + 1, 92);
      this.illuminated('quay', image, [0, 236, sourceWidth, 268], 0, -91, span + 1, 92, i);
      // Break the mirror image into shifting bands at the waterline.
      for (let j = 0; j < 31; j++) {
        const phase = this.time * 1.45 + j * 2.7;
        c.globalAlpha = 0.38 * (1 - j / 31);
        const shift = Math.sin(phase) * (1 + j * 0.22);
        c.drawImage(image, 0, 498 - j * 5, sourceWidth, 5, shift, j * 2, span - shift + 0.5, 2.1);
      }
      for (const lamp of [111, 155, 286, 339, 381, 524, 644]) {
        for (let j = 0; j < 12; j++) {
          const phase = this.time * 1.7 + j * 5 + lamp;
          c.globalAlpha = 0.56 * wave(phase) * (1 - j / 12);
          this.oval(lamp + Math.sin(phase) * 5, 3 + j * 3.6, 2 + wave(phase) * 9, 0.9, '#ffd298');
        }
      }
      c.restore();
    }
    c.restore();
  }
  // Only the projecting tips face open water. The roots tuck behind the
  // cabin slope, which shares their world anchor on both sides of the bay.
  private inlet(origin: number, side: number, beacon: boolean, w: number) {
    const img = this.art.get('inlet.png');
    if (!img) return;
    const c = this.c;
    c.save();
    c.translate(origin, 0);
    c.scale(side, 1);
    const long = (side === 1) === beacon;
    for (const far of [true, false]) {
      const span = far ? (long ? 1950 : 1620) : long ? 1240 : 1030;
      // Let the tips pass at different depths while the hidden roots
      // stay beneath the headland. Reflections share the same transform.
      const distance = (w / 2 - origin) * side - (far ? 900 : 420);
      const start = far
        ? -545 + 300 * Math.tanh(distance / 640)
        : -620 + 142 * Math.tanh(distance / 720);
      // Keep the inland edge behind the cabin hill even at maximum parallax.
      // Preserve the offshore tip and its travel so the channel stays open.
      const left = Math.max(start, far ? -440 : -495);
      const width = span + start - left;
      const y = far ? 648 : 706;
      const height = span * (far ? 0.139 : 0.204);
      c.globalAlpha = 1;
      c.drawImage(img, 0, 100, 2172, 438, left, y - height, width, height);
      this.illuminated('shore', img, [0, 100, 2172, 438], left, y - height, width, height, side);
      // Reflect just the visible part of the bank in broken horizontal strips.
      for (let n = 0; n < 22; n++) {
        const phase = this.time * 1.32 + n * 2.4 + side;
        c.globalAlpha = (far ? 0.32 : 0.55) * (1 - n / 22);
        const shift = (1 + n * 0.42) * Math.sin(phase);
        c.drawImage(img, 0, 538 - (n + 1) * 12, 2172, 12, left + shift, y + n * 2.5, width, 2.65);
      }
      for (const lamp of [0.26, 0.776]) {
        for (let n = 0; n < 12; n++) {
          const phase = this.time * 2 + lamp * 73 + n * 4;
          c.globalAlpha = (1 - n / 12) * wave(phase) * 0.65;
          this.oval(
            left + width * lamp + Math.sin(phase) * 4,
            y + 3 + n * 3,
            2 + n * 0.66,
            0.84,
            '#ffbd75',
          );
        }
      }
    }
    c.restore();
  }
  bay(x: number, beacon: boolean, w: number, show?: number) {
    const t = this.time,
      c = this.c;
    // Extend the water behind wooded banks on both sides. The near
    // shoreline closes underneath the pier rather than across the mountains.
    const edge = plan.coastOverlap;
    c.save();
    c.beginPath();
    c.moveTo(x - 435, 640);
    c.lineTo(x + block + 435, 640);
    c.bezierCurveTo(x + block + 360, 773, x + block - 320, 704, x + block + 55, 952);
    c.lineTo(x - 55, 952);
    c.bezierCurveTo(x + 320, 704, x - 360, 773, x - 435, 640);
    c.closePath();
    c.clip();
    this.box(
      x - edge,
      640,
      block + edge * 2,
      312,
      this.wash(640, 952, '#655e81', '#464f79', '#293d60', '#172544'),
    );
    if (this.daylight > 0) {
      c.globalAlpha = this.daylight;
      this.box(
        x - edge,
        640,
        block + edge * 2,
        312,
        this.wash(640, 952, '#97b1c9', '#50799a', '#21395a'),
      );
      c.globalAlpha = 1;
    }
    // A low tidal shelf behind both crossings breaks up the straight horizon.
    for (let n = 0; n < 18; n++) {
      const u = x - 480 + n * 310;
      if (u > w + 380 || u < -380) continue;
      const hill = 11 + hash(n + 52) * 25;
      this.path(
        this.wash(640, 686, '#423f5c', '#514d6a00'),
        0,
        u - 330,
        640,
        u + 330,
        640,
        u + 215,
        649,
        u + 93,
        649 + hill * 0.48,
        u,
        643 + hill,
        u - 86,
        649 + hill * 0.35,
        u - 177,
        650,
      );
      for (let k = 0; k < 8; k++) {
        const lamp = u + hash(n * 12 + k) * 200 - 100;
        this.oval(lamp, 646 + hash(k) * 4, 1.7, 1, '#ffe8b077');
        this.oval(
          lamp + Math.sin(t + k) * 2,
          666 + hill,
          3 + wave(t + n + k) * 6,
          0.9,
          '#ffe1a544',
        );
      }
    }
    // Ripples get broader and faster toward the deck. Their motion is
    // independent of the foreground scroll, so the waves travel past the shore.
    // the clip spans x - 435 .. x + block + 435: a ripple wholly outside
    // it (77 units is the longest one) paints nothing, so skip it
    const clipLeft = Math.max(-80, x - 435),
      clipRight = Math.min(w, x + block + 435);
    for (let i = 0; i < 920; i++) {
      const depth = hash(i + 89),
        y = 642 + depth * 301;
      const u = mod(hash(i) * 6200 - t * (6 + depth * 15), 6200) - 120;
      if (this.cull ? u > clipRight + 2 || u + 80 < clipLeft : u > w) continue;
      const phase = t * (0.55 + depth) + i;
      const length = (12 + depth * 65) * (0.28 + 0.72 * wave(phase));
      const v = y + (1 + depth * 4) * Math.sin(phase);
      this.path(
        i % 3 ? '#f9d5bc42' : '#161c474a',
        1 + depth * 1.8,
        u,
        v,
        u + length * 0.42,
        v - 2 * depth,
        u + length,
        v + Math.sin(phase),
      );
    }
    c.globalAlpha = this.reflectionStrength;
    for (let i = 0; i < 94; i++) {
      const v = 643 + i * 3.1,
        u = this.reflectionX + (hash(i) * 2 - 1) * (24 + i * 1.32) + 7 * Math.sin(t + i);
      this.oval(u, v, 3 + wave(t * 1.4 + i) * 27, 1.2, '#ffe5ad73');
    }
    c.globalAlpha = 1;
    if (!beacon && show !== undefined)
      festival(this, section(show, this.holiday) ?? show, t, w, false, true, show);
    c.restore();
    if (!beacon) this.waterfront(x + block, w);
    if (x < w + edge && x > -1740) this.inlet(x, 1, beacon, w);
    if (x + block > -edge && x + block < w + 1740) this.inlet(x + block, -1, beacon, w);
    for (const side of [1, -1]) {
      const u = side === 1 ? x : x + block;
      if (u < -edge || u > w + edge) continue;
      c.save();
      c.translate(u, 0);
      c.scale(side, 1);
      for (let j = 0; j < 18; j++) {
        const v = 790 + j * 8;
        this.oval(106 + Math.sin(j + t) * 38, v, 25 + 30 * wave(j + t), 1.7, '#fff1dd66');
      }
      this.stamp('headland', -900, 962, 1410);
      this.stamp('shore', -293, 986, 719);
      c.restore();
    }
    if (x > w || x + block < 0) return;
    const a = x + 2160 + 1160 * Math.tanh((w / 2 - x - 2160) / 2000);
    if (beacon) {
      const { depth, dx, y: v, targetX, targetY, opacity } = beaconSweep(t, this.seed);
      const b = a + dx;
      const tower = () =>
        painting(this, 'light', a + 11, 712, 215) || this.stamp('light', a - 134, 712, 324);
      if (depth >= 0) tower();
      c.save();
      c.globalAlpha = (1 - this.daylight * 0.85) * (0.71 + 0.29 * wave(depth * 1.5));
      const beam = c.createLinearGradient(a, 545, b, v);
      beam.addColorStop(0, '#fff6bdc9');
      beam.addColorStop(0.8, '#ffe9b03a');
      beam.addColorStop(1, '#ffe9b000');
      const spread = 68 + depth * 31;
      const length = Math.hypot(dx, v - 545);
      const nx = (545 - v) / length,
        ny = dx / length;
      this.path(
        beam,
        0,
        a + nx * 3,
        545 + ny * 3,
        b + nx * spread,
        v + ny * spread,
        b - nx * spread,
        v - ny * spread,
        a - nx * 3,
        545 - ny * 3,
      );
      if (depth > 0) {
        c.globalAlpha = (1 - this.daylight * 0.85) * Math.min(1, depth * 3);
        this.oval(b, v, spread, 12, '#ffedb759');
        for (let j = 0; j < 12; j++)
          this.oval(
            b + Math.sin(j * 7 + t) * spread * 0.63,
            v - 13 + j * 2,
            12 + wave(t + j) * 20,
            1,
            '#fff9c955',
          );
      }
      c.restore();
      if (depth < 0) tower();
      this.glow(a, 545, 56, '#ffeab6cd');
      // Small wavelets catch the lamp, breaking the island's hard waterline.
      const waterline = this.holiday === 'christmas' && this.art.has('fest-coast.png') ? 704 : 706;
      c.save();
      for (let k = 0; k < 26; k++) {
        const p = k / 26,
          phase = t * 1.7 + k * 4.23;
        c.globalAlpha = (1 - p) * (0.18 + 0.43 * wave(phase)) * (1 - 0.81 * this.daylight);
        const u = a + (hash(k + 317) - 0.5) * (25 + p * 79) + Math.sin(phase) * 5;
        this.oval(u, waterline + 3 + k * 3, 5 + wave(phase + 0.5) * 15, 1.35, '#ffdd9a');
      }
      c.restore();
      if (opacity > 0) {
        c.save();
        c.globalAlpha = opacity;
        this.stamp('serpent', a + targetX - 83, targetY + 4 + 2 * Math.sin(t * 2), 166);
        c.restore();
      }
    } else {
      const winterHull = painting(this, 'harbor', a, 726 + 2 * Math.sin(t * 0.53), 796);
      if (!winterHull && !this.stamp('harbor', a - 398, 738 + 2 * Math.sin(t * 0.53), 796)) {
        this.path('#b598ad', 0, a - 262, 683, a + 225, 683, a + 207, 728, a - 219, 728);
        for (let j = 0; j < 5; j++) {
          this.box(a - 213 + j * 15, 668 - j * 17, 425 - j * 22, 16, '#302843');
          for (let k = 0; k < 36 - j * 2; k++)
            this.box(a - 207 + j * 15 + k * 11, 673 - j * 17, 6, 6, k % 4 ? gold : ice);
        }
        for (let k = 0; k < 33; k++)
          this.bulb(a - 152 + k * 10, 560 + 31 * Math.sin((k * Math.PI) / 32), k);
      }
      if (!winterHull) this.chimney(a - 198, 521 + 2 * Math.sin(t * 0.53), 73, 0.64);
      const hull = this.art.get(winterHull ? 'fest-coast.png' : 'harbor.png');
      if (hull) {
        const line = 726 + 2 * Math.sin(t * 0.53);
        c.save();
        for (let i = 0; i < 36; i++) {
          const shift = (3 + 0.36 * i) * Math.sin(t * 1.37 + i * 2.8);
          c.globalAlpha = (1 - i / 36) * 0.52;
          c.drawImage(
            hull,
            0,
            winterHull ? 320 - 5 * i : 686 - 12 * i,
            hull.width,
            winterHull ? 5 : 12,
            a - 398 + shift,
            line + 3 * i,
            796,
            3.2,
          );
        }
        c.restore();
        for (let i = 0; i < 38; i++) {
          const age = mod(t * 0.16 + hash(i), 1);
          this.oval(
            a - 310 - age * 222,
            line + age * hash(i + 1) * 19,
            2 + 10 * wave(i + t),
            1,
            '#c7e5f365',
          );
        }
      }
    }
    for (let k = 0; k < 6; k++) {
      const id = mod(k * 5 + this.seed + (beacon ? 0 : 3), 6);
      const u = x + 510 + k * 650 + Math.sin(t / 19 + k) * 105;
      if (u < -155 || u > w + 155) continue;
      const v = 748 + hash(k + 7) * 136 + 3 * Math.sin(t * 1.4 + k);
      const width = plan.boatSizes[id] * (v / 815);
      c.save();
      c.translate(u, v);
      // A short, broken reflection inherits the boat's own hull and sails.
      const boats = this.art.get('flotilla.png');
      if (boats) {
        const [sx, sy, sw, sh] = plan.flotilla[id];
        const slice = sh / 16;
        for (let n = 0; n < 12; n++) {
          const phase = t * 2.1 + n * 1.7 + k;
          c.globalAlpha = 0.35 * (1 - n / 12);
          c.drawImage(
            boats,
            sx,
            sy + sh - (n + 1) * slice,
            sw,
            slice,
            -width / 2 + (2 + n * 0.53) * Math.sin(phase),
            n * 2.7,
            width,
            2.1,
          );
        }
        c.globalAlpha = 1;
      }
      c.rotate(0.025 * Math.sin(t + k));
      this.cutout('flotilla', plan.flotilla[id], 0, 0, width);
      c.restore();
      for (let j = 0; j < 9; j++)
        this.oval(
          u + 7 * Math.sin(t * 2 + j),
          v + 2 + j * 3,
          width * 0.39 * wave(j + t),
          1,
          j % 3 ? '#ffe3b255' : '#1e204955',
        );
    }
  }
  private approach(edge: number, w: number, side: number, id: number) {
    const c = this.c;
    if (edge < -1200 || edge > w + 1200 || !this.art.has('parks.png')) return;
    c.save();
    c.translate(edge, 0);
    c.scale(side, 1);
    const winter = this.holiday === 'christmas' && this.art.has('fest-snowgreenways.png');
    if (winter) this.cutout('greenways', plan.greenways[id], 325, 952, 1260);
    else this.cutout('parks', plan.parks[id], 325, 950, 1260);
    const lamps = winter
      ? id === 0
        ? [
            [-33, 872],
            [246, 878],
            [683, 876],
          ]
        : [
            [68, 891],
            [334, 889],
            [631, 887],
          ]
      : id === 0
        ? [
            [-126, 837],
            [355, 831],
            [520, 829],
            [858, 827],
          ]
        : [
            [260, 847],
            [378, 868],
          ];
    for (const [x, y] of lamps) {
      this.glow(x, y, 36, '#ffbc6570');
      this.glow(x, 936, 54, '#ffc07032');
    }
    if (!winter && this.weather !== 'rain' && this.weather !== 'snow') {
      for (let k = 0; k < 22; k++) {
        const a = this.time * 0.72 + k * 9;
        c.globalAlpha = wave(a * 1.6) ** 3;
        this.glow(k * 45 - 150 + 19 * Math.sin(a), 903 + 29 * Math.cos(a * 0.64), 6, '#f4ff98ed');
      }
    }
    c.restore();
  }
  bridge(x: number, w: number, index: number) {
    this.box(x + 580, 912, block - 1160, 7, ink);
    this.box(x + 580, 912, block - 1160, 1.6, '#a49297');
    this.box(x + 580, 938, block - 1160, 4, ink);
    for (let i = 600; i < block - 580; i += 30) {
      if (x + i < -30 || x + i > w) continue;
      this.box(x + i, 918, 4, 33, ink);
      if (i % 120 === 0) {
        this.box(x + i - 3, 905, 10, 43, ink);
        this.box(x + i - 5, 904, 14, 3, '#847182');
      } else this.box(x + i + 15, 918, 1.8, 21, '#201932');
    }
    const garland = this.holiday && this.art.get('trimmings.png');
    if (garland && this.holiday)
      for (let i = 600; i + 120 <= block - 580; i += 120) {
        if (x + i >= -135 && x + i < w) festiveRail(this.c, this.holiday, garland, x + i);
      }
    for (const start of [x + 780, x + 2460]) {
      const arch = (i: number) => 898 - 392 * Math.sin((Math.PI * i) / 36);
      const watch =
        encounter(index + 19, this.seed) < 0.6 &&
        start === x + (district(index, this.holiday) === 'beacon' ? 780 : 2460);
      for (let i = 0; i < 36; i++) {
        const u = start + i * 30,
          y = arch(i),
          end = arch(i + 1);
        if (u < -50 || u > w) continue;
        this.path(ink, 13, u, y, u + 31, end);
        this.path('#887194', 4, u, y - 4, u + 31, end - 4);
        this.path(ink, 7, u, y + 47, u + 31, end + 47);
        const flip = i % 2 === 1;
        this.path('#241d3e', 5, u, y + (flip ? 47 : 0), u + 30, end + (flip ? 0 : 47));
        this.oval(u, y, 2, 2, '#a69ab0');
        if (i % 3 === 0) this.path(ink, 4, u, y, u, 950);
        this.c.globalAlpha = (1 - this.daylight * 0.85) * (0.74 + 0.26 * wave(i * 0.3 - this.time));
        if (!watch || Math.abs(i - 18) > 1) this.bulb(u, y - 10, i);
        this.c.globalAlpha = 1;
      }
      if (watch) {
        const center = start + 540,
          top = arch(18) - 10;
        this.box(center - 32, top, 64, 9, ink);
        this.box(center - 32, top, 64, 2, '#a398ae');
        lookout(this, center, top, index, true);
      }
    }
  }
  // The pasture sits behind the split-rail fence. Paired diagonal legs
  // alternate in a trot, with the hoof planted through the support phase.
  pony(x: number, y: number, t: number) {
    const c = this.c;
    c.save();
    c.translate(x, y);
    const stride = t * 8.5;
    const bob = 1.7 * Math.sin(2 * stride);
    const coat = '#743d35',
      dark = '#301f2c';
    for (const side of [-1, 1]) {
      for (const end of [-1, 1]) {
        const phase = stride + (side * end < 0 ? Math.PI : 0);
        const hip = end * 20,
          foot = hip + 10 * Math.sin(phase);
        const lift = 8 * Math.max(0, Math.cos(phase));
        this.path(
          side < 0 ? dark : coat,
          4,
          hip,
          -30 + bob,
          hip + end * 5 - lift * 0.5,
          -15 - lift,
          foot,
          -2 - lift,
        );
        this.box(foot - 4, -4 - lift, 7, 4, dark);
      }
    }
    c.translate(0, bob);
    this.path(dark, 6, 21, -39, 32, -29, 38, -12 + 4 * Math.sin(stride));
    this.oval(0, -35, 29, 12, coat);
    this.path(dark, 9, -13, -42, -26, -58, -34, -58);
    this.path(coat, 13, -20, -34, -31, -55);
    this.path(coat, 9, -33, -55, -45, -42);
    this.path(dark, 0, -30, -56, -32, -68, -37, -56);
    this.oval(-37, -53, 1.5, 1.5, ink);
    this.box(-10, -48, 22, 13, '#4f6376');
    this.box(-10, -37, 22, 2, gold);
    this.oval(8, -48, 10, 4, dark);
    c.restore();
  }
  private winterSlope?: HTMLCanvasElement;
  snowline(left: number, width: number, reverse: boolean) {
    const img = this.art.get('snowline.png');
    if (!img) return;
    if (!this.winterSlope) {
      const tile = document.createElement('canvas');
      tile.width = img.width;
      tile.height = 654;
      const ctx = tile.getContext('2d');
      if (!ctx) return;
      // The original slope begins in autumn. Mirror the snowy end around
      // the firs so the snow cover continues on both sides of the village.
      const mid = tile.width / 2;
      ctx.drawImage(img, mid, 0, mid, tile.height, mid, 0, mid, tile.height);
      ctx.save();
      ctx.translate(tile.width, 0);
      ctx.scale(-1, 1);
      ctx.drawImage(img, mid, 0, mid, tile.height, mid, 0, mid, tile.height);
      ctx.restore();
      ctx.globalCompositeOperation = 'destination-in';
      const taper = ctx.createLinearGradient(0, 0, tile.width, 0);
      for (const [at, alpha] of [
        [0, 0],
        [0.045, 1],
        [0.96, 1],
        [1, 0],
      ] as const)
        taper.addColorStop(at, 'rgba(0,0,0,' + alpha + ')');
      ctx.fillStyle = taper;
      ctx.fillRect(0, 0, tile.width, tile.height);
      this.winterSlope = tile;
    }
    const height = (width * this.winterSlope.height) / this.winterSlope.width;
    this.c.save();
    this.c.translate(left + (reverse ? width : 0), 954);
    if (reverse) this.c.scale(-1, 1);
    this.c.drawImage(this.winterSlope, 0, -height, width, height);
    this.c.restore();
  }
  // Only cache the narrow outer slopes. Reflect the middle section, leaving
  // matching source edges at both joins (right/right, then left/left).
  private meadowEdges = new WeakMap<HTMLImageElement, HTMLCanvasElement>();
  private meadow(img: HTMLImageElement, x: number, w: number) {
    const c = this.c,
      span = 1440,
      height = 482,
      fade = 252;
    const sw = img.width - 16,
      strip = (fade * sw) / span;
    let edges = this.meadowEdges.get(img);
    if (!edges) {
      edges = document.createElement('canvas');
      edges.width = 2 * fade;
      edges.height = height;
      const ctx = edges.getContext('2d');
      if (ctx) {
        // Follow the outermost firs. Blend only the low grass along
        // the edge of the bank, keeping the trees at full opacity.
        for (const side of [0, 1]) {
          ctx.save();
          ctx.translate(side * 2 * fade, 0);
          if (side) ctx.scale(-1, 1);
          ctx.beginPath();
          ctx.moveTo(0, height);
          ctx.lineTo(0, 205);
          for (const [u, v] of [
            [9, 176],
            [4, 177],
            [20, 151],
            [15, 153],
            [30, 127],
            [26, 128],
            [48, 83],
            [48, 0],
          ])
            ctx.lineTo(u, v);
          ctx.lineTo(fade, 0);
          ctx.lineTo(fade, height);
          ctx.closePath();
          ctx.clip();
          if (side) {
            ctx.translate(fade, 0);
            ctx.scale(-1, 1);
          }
          ctx.drawImage(img, 8 + side * (sw - strip), 0, strip, img.height, 0, 0, fade, height);
          ctx.restore();
        }
        ctx.globalCompositeOperation = 'destination-in';
        const edge = ctx.createLinearGradient(0, 0, 2 * fade, 0);
        edge.addColorStop(0, 'transparent');
        edge.addColorStop(0.083, 'black');
        edge.addColorStop(0.917, 'black');
        edge.addColorStop(1, 'transparent');
        ctx.fillStyle = edge;
        ctx.fillRect(0, 0, 2 * fade, height);
        this.meadowEdges.set(img, edges);
      } else edges = undefined;
    }
    const top = 950 - height;
    for (let i = 0; i < 3; i++) {
      const left = x + i * span;
      if (left + span < 0 || left > w) continue;
      c.save();
      c.translate(left + (i === 1 ? span : 0), top);
      if (i === 1) c.scale(-1, 1);
      const start = i === 0 && edges ? fade : 0,
        end = i === 2 && edges ? fade : 0;
      const width = span - start - end;
      c.drawImage(
        img,
        8 + (start * sw) / span,
        0,
        (width * sw) / span,
        img.height,
        start,
        0,
        width + 0.65,
        height,
      );
      if (edges && i !== 1)
        c.drawImage(
          edges,
          i === 0 ? 0 : fade,
          0,
          fade,
          height,
          i === 0 ? 0 : span - fade,
          0,
          fade + 0.65,
          height,
        );
      c.restore();
    }
  }
  farm(x: number, w: number, index: number) {
    const c = this.c;
    const mast = this.art.get('mast.png');
    if (mast)
      for (const [i, position] of [465, 1530, 2730, 3840].entries()) {
        const u = x + position,
          h = 300 + hash(i) * 195;
        if (u < -120 || u > w + 120) continue;
        c.globalAlpha = 1;
        c.drawImage(
          mast,
          0,
          mast.height * 0.022,
          mast.width,
          mast.height * 0.978,
          u - h / 8,
          742 - h * 0.978,
          h / 4,
          h * 0.978,
        );
        this.signal(u, 742 - h * 0.98, i * 3);
      }
    // Mirror the same edge texels where adjoining meadow panels meet.
    const meadow =
      (this.holiday === 'christmas' ? this.art.get('fest-snowpasture.png') : undefined) ??
      this.art.get('pasture.png');
    if (meadow) this.meadow(meadow, x, w);
    for (let k = 0; k < 3; k++) {
      const u = x + 1440 * k;
      if (u + 1080 < 0 || u > w) continue;
      if (this.holiday === 'christmas') {
        c.save();
        c.translate(u + 527, k === 2 ? 868 : 864);
        c.scale(1, 0.056);
        this.glow(0, 0, 548, '#1a244dbd');
        c.restore();
      }
      if (k === 1) this.facade('estate', u + 104, 906, 856, k, this.time);
      else if (k === 2) this.facade('orchard', u + 45, 910, 948, k, this.time);
      else this.facade('barn', u + 104, 897, 890, k, this.time);
      if (k === 2 && u + 250 > 0 && u + 90 < w) {
        watermill(this, u + 169, this.time);
        this.shimmer(u + 168, 863, 86, 5);
      }
    }
    herd(this, x, w, index, this.time);
    const ponyX = x + block + (x * 53) / plan.speed;
    if (ponyX > -80 && ponyX < w + 80) this.pony(ponyX, 922, this.time);
    for (let k = 0; k < block; k += 90) {
      // a post and its firefly reach 22 either side at most
      if (this.cull && (x + k < -30 || x + k > w + 30)) continue;
      this.box(x + k, 894, 8, 56, ink);
      this.glow(
        x + k + Math.sin(this.time + k) * 16,
        849 + wave(this.time + k) * 77,
        6,
        '#e8ff89aa',
      );
    }
    for (const y of [903, 929]) this.box(x, y, block, 6, ink);
  }
  private railway(x: number, w: number) {
    const sheet = this.art.get('railway.png');
    if (!sheet) return;
    const c = this.c,
      rail = plan.railway;
    const { track } = rail;
    const seconds = -x / plan.speed;
    const { nose, coaches } = expressAt(seconds);
    c.save();
    c.beginPath();
    c.rect(x, 0, block, 949);
    c.clip();
    const winter = this.holiday === 'christmas' && this.art.has('fest-coast.png');
    const grove = x + 3070;
    const hill = winter
      ? grove + 160 * Math.tanh((seconds - 54) / 32)
      : x + 2460 + 620 * Math.tanh((seconds - 42) / 44);
    c.globalAlpha = 1;
    if (!painting(this, 'castle', hill, track - 155, 1390))
      this.cutout('railway', rail.castle, hill, track - 155, 1390);
    // Tie the banks to the railway, not the moving castle. Their rocky ends
    // overlap the portal slopes and continue behind the foreground snow.
    for (const side of [-1, 1]) {
      const portal = side === 1 ? x + block - 494 : x + 494;
      const span = 1920;
      const center = portal - side * (span / 2 - 370);
      if (center + span / 2 < 0 || center - span / 2 > w) continue;
      c.save();
      c.translate(center, track);
      c.scale(-side, 1);
      if (!winter || !painting(this, 'forest', 0, 34, span))
        this.cutout('parks', plan.parks[1], 0, 15, span);
      c.restore();
    }
    // The snow sprite includes a transparent apron. Bury its uneven edge
    // below the deck, which is painted later along with the original bore.
    if (winter) {
      // Back the castle's full range of motion with continuous forest.
      this.cutout('parks', plan.parks[1], grove, track + 15, 2240);
      painting(this, 'forest', grove, track + 34, 1520);
    } else this.cutout('parks', plan.parks[1], hill, track + 15, 1780);
    const cabin = x + 1640 + Math.max(-200, Math.min(200, (seconds - 42) * 6));
    this.stamp('cove', cabin - 192, track + 6, 1030);
    this.glow(cabin, track - 194, 31, '#ffb66155');
    this.chimney(cabin - 39, track - 203, 12, 0.78);
    // The ridge art ends at deck level. Cover the entire opening behind
    // each arch with the same riverbank, including the gaps between piers.
    const gorge = this.art.get('gorge.png');
    const span = block / 6;
    for (let i = 0; i < 6; i++) {
      const left = x + i * span;
      if (left > w || left + span < 0) continue;
      c.save();
      c.translate(left + (i % 2) * span, track);
      if (i % 2) c.scale(-1, 1);
      if (gorge) c.drawImage(gorge, 0, 0, span + 0.5, 225);
      else this.box(0, 0, span + 0.5, 225, this.wash(0, 225, '#191633', '#364563'));
      this.box(0, 0, span + 0.5, 225, this.wash(0, 225, '#120d29cb', '#221a3933'));
      for (let j = 0; j < 32; j++) {
        const phase = this.time * 1.4 + j * 19 + i;
        c.globalAlpha = 0.24 * wave(phase);
        this.oval(
          24 + hash(j + i * 32) * 670 + 6 * Math.sin(phase),
          130 + hash(j + 85) * 76,
          4 + 12 * wave(phase),
          0.9,
          '#f7d6aa',
        );
      }
      c.restore();
    }
    for (let i = 0; i < 2; i++) {
      const start = x + (i * block) / 2;
      if (start > w || start + block / 2 < 0) continue;
      for (let n = 0; n < 13; n++) {
        const u = start + ((34 + n * 63.5) * 2160) / 825;
        if (u > x + 558 && u < x + block - 558 && u > -60 && u < w + 60)
          this.shimmer(u, 878, 78, 62);
      }
      const [sx, sy, sw, sh] = rail.arches;
      c.drawImage(sheet, sx, sy, sw, sh, start, track, block / 2 + 0.5, 220);
    }
    this.box(x, track - 2, block, 3, '#272033');
    this.box(x, track - 3, block, 1, '#e2b893');
    // Paint the intact bore beneath the train. Only the front layer
    // has a clearance mask, so the sky cannot show through the opening.
    const tunnel = (winter && this.art.get('fest-tunnel.png')) || this.art.get('tunnel.png');
    if (tunnel)
      for (const side of [-1, 1]) {
        const portal = side === 1 ? x + block - 494 : x + 494;
        c.save();
        c.translate(portal, track);
        c.scale(side, 1);
        c.drawImage(tunnel, 0, -344, 680, 420);
        this.illuminated(
          'tunnel',
          tunnel,
          [0, 0, tunnel.width, tunnel.height],
          0,
          -344,
          680,
          420,
          side,
        );
        c.restore();
      }
    const head = x + nose;
    if (head < w && head + 380 + coaches * 384 > 0) {
      const stack = head + 55;
      // Each puff remains tied to its emission point as the engine rolls on.
      const drift = (this.weather === 'wind' ? 43 : 12) * this.windSign;
      for (let k = 22; k >= 0; k--) {
        const birth = Math.floor(this.time * 4) - k;
        const age = this.time - birth / 4;
        const emitted = stack + rail.speed * age - x;
        if (emitted > block - 445 || emitted < 445) continue;
        const u = stack + (rail.speed + drift) * age;
        if (u < -120 || u > w + 120) continue;
        const v = track - 73 - 68 * Math.log1p(age * 1.55) - age * 6;
        const r = 13 + age * (12 + hash(birth) * 7);
        c.globalAlpha = 0.76 * (1 - ease(age / 5.5));
        this.glow(u, v, r * 1.3, '#998da9ed');
        for (let j = 0; j < 3; j++) {
          const a = hash(birth * 5 + j) * tau + age * 0.4;
          this.glow(
            u + r * 0.42 * Math.cos(a),
            v - r * 0.28 + r * 0.32 * Math.sin(a),
            r * 0.8,
            '#fff2e6ce',
          );
        }
      }
      c.globalAlpha = 1;
      this.box(head + 320, track - 14, coaches * 384, 5, ink);
      if (!painting(this, 'engine', head + 178, track, 356))
        this.cutout('railway', rail.engine, head + 178, track, 356);
      const angle = (-this.time * rail.speed) / 15;
      const pinX = head + 104 + 6 * Math.cos(angle),
        pinY = track - 17 + 6 * Math.sin(angle);
      this.path('#352337', 3.2, pinX, pinY, pinX + 77, pinY);
      this.path('#cfad86', 1.4, pinX, pinY, pinX + 77, pinY);
      for (const axle of [0, 38, 77]) this.oval(pinX + axle, pinY, 2, 2, '#deb977');
      this.glow(head + 34, track - 59, 44, '#ffce7099');
      this.oval(head + 34, track - 59, 3, 4, '#fff4c9');
      for (let i = 0; i < coaches; i++) {
        const center = head + 551 + i * 384;
        if (center < -195 || center > w + 195) continue;
        if (!painting(this, 'coach', center, track, 380))
          this.cutout('railway', rail.coach, center, track, 380);
        this.glow(center + Math.sin(i * 41) * 103, track - 40, 51, '#ffb75145');
      }
    }
    c.restore();
    // Keep the arch, lamps and far jamb in front. Cut away the near jamb
    // at rail height and shade the rolling stock as it enters the bore.
    if (!tunnel) return;
    for (const side of [-1, 1]) {
      const portal = side === 1 ? x + block - 494 : x + 494;
      if (portal + Math.max(0, side * 680) < 0 || portal + Math.min(0, side * 680) > w) continue;
      c.save();
      c.translate(portal, track);
      c.scale(side, 1);
      // The portal extends beyond the viaduct clip. Carry solid rock down
      // to the verge under the full overhang, including the outer toe.
      c.drawImage(tunnel, 245, 722, 1080, 248, 30, -2, 650, 225);
      c.save();
      c.beginPath();
      c.rect(0, -344, 680, 420);
      c.moveTo(0, 1);
      c.lineTo(0, -84);
      c.lineTo(40, -84);
      c.quadraticCurveTo(62, -90, 64, -65);
      c.lineTo(64, 1);
      c.closePath();
      c.clip('evenodd');
      c.drawImage(tunnel, 0, -344, 680, 420);
      c.restore();
      const shade = c.createLinearGradient(-18, 0, 65, 0);
      shade.addColorStop(0, '#100d2900');
      shade.addColorStop(0.68, '#100d2966');
      shade.addColorStop(1, '#090819fd');
      this.box(-18, -82, 82, 82, shade);
      const proximity = ease(1 - Math.abs(head + 34 - portal) / 168);
      c.globalAlpha = 0.45 + proximity * 0.55;
      this.glow(21, -89, 32 + proximity * 38, '#ffc36d96');
      c.globalAlpha = 1;
      this.stamp('cove', -18, 240, 704);
      this.chimney(87, 97, side + 31, 0.41);
      c.restore();
    }
  }
  stamp(name: string, x: number, bottom: number, width: number) {
    const img =
      (name === 'cove' && this.holiday === 'christmas' && this.art.get('fest-cove.png')) ||
      this.art.get(name + '.png');
    if (!img) return false;
    const h = (width * img.height) / img.width;
    this.c.drawImage(
      this.seasonal.image(name, img, this.holiday, this.art.get('trimmings.png')),
      x,
      bottom - h,
      width,
      h,
    );
    this.illuminated(name, img, [0, 0, img.width, img.height], x, bottom - h, width, h);
    return true;
  }

  billboard(x: number, y: number, slot: number, base: number) {
    const c = this.c;
    const banner =
      this.banners[
        mod(
          slot + Math.floor(slot / 3) * (this.banners.length === 3 ? 1 : 0),
          this.banners.length || 1,
        )
      ];
    if (!banner && base < 900) return;
    c.save();
    c.translate(x, y);
    for (const dx of [-103, 103]) {
      this.box(dx, -3, 10, base - y + 3, ink);
      this.box(dx + 2, 0, 2, base - y, '#634568');
    }
    this.box(-179, -201, 358, 211, ink);
    this.box(-176, -198, 352, 204, this.wash(-198, 6, '#e1b786', '#735166', '#b48a73'));
    this.box(-173, -195, 346, 198, '#33273e');
    this.box(-165, -189, 330, 186, '#dba86c');
    this.box(-163, -187, 326, 182, this.wash(-187, -5, '#343658', '#16152e'));
    for (const d of [-1, 1]) {
      this.path('#201a30', 6, d * 103, 62, d * 166, 7);
      for (let k = 0; k < 9; k++) this.oval(d * 170, -183 + k * 22, 1.7, 1.7, '#ffe2ac');
    }
    if (banner) {
      const { image, title } = banner;
      const scale = Math.min(326 / image.width, 182 / image.height);
      const width = image.width * scale,
        height = image.height * scale;
      if (width < 246) {
        c.drawImage(image, -163, -187, width, height);
        this.label('CONTINUE WATCHING', width / 2, -115, 13, 300 - width, gold);
        this.label(title, width / 2, -81, 23, 300 - width, '#ffe8da');
      } else {
        c.drawImage(image, -width / 2, -96 - height / 2, width, height);
        this.box(-163, -110, 326, 105, this.wash(-110, -5, '#100d2900', '#100d29fd'));
        this.label('CONTINUE WATCHING', 0, -51, 13, 258, gold);
        this.label(title, 0, -22, 23, 298, '#fff6df');
      }
    } else {
      const rail = mod(slot, 3) === 1;
      // The fallback is a miniature travel poster, using the same railway
      // and liner as the destinations. Continue Watching retains the full face.
      this.box(
        -163,
        -187,
        326,
        182,
        this.wash(-187, -5, rail ? '#302747' : '#1b3555', rail ? '#be7860' : '#996c86', '#17182e'),
      );
      this.glow(93, -129, 62, '#ffe4ab67');
      this.oval(93, -129, 24, 24, '#ffe7bd');
      for (let i = 0; i < 26; i++)
        this.oval(hash(i + 12) * 310 - 155, -179 + hash(i + 231) * 64, 1, 1, '#ffefd390');
      if (rail) {
        this.cutout('railway', plan.railway.castle, 14, -95, 332);
        this.cutout('railway', plan.railway.engine, -21, -69, 181);
      } else {
        this.box(-163, -88, 326, 24, '#34375a');
        this.stamp('harbor', -124, -78, 248);
        for (let i = 0; i < 16; i++) this.oval(121 - 16 * i, -86 + hash(i) * 8, 6, 1, '#ffbe845a');
      }
      this.box(-163, -85, 326, 80, this.wash(-85, -5, '#16142c00', '#16142cfb', '#121129'));
      this.label(rail ? 'Starlight Express' : 'Moonlight Bay', 0, -39, 28, 286, '#fff0c9');
      this.label(
        rail ? 'NIGHT LINE   •   MIDNIGHT' : 'SOUL CITY   •   SCENIC ROUTE',
        0,
        -17,
        11,
        270,
        ice,
      );
    }
    for (const dx of [-120, 0, 120]) {
      this.box(dx - 3, -216, 6, 18, ink);
      this.path(ink, 0, dx - 13, -218, dx + 13, -218, dx + 20, -205, dx - 20, -205);
      this.box(dx - 15, -205, 30, 3, '#ffe2af');
      this.glow(dx, -201, 36, '#ffd5868b');
    }
    c.restore();
  }
  private highlights = new Map<string, HTMLCanvasElement>();
  // Cache the silhouette of the painted roof. Only a narrow moving strip
  // of this tint is drawn as a lamp passes over the body, never over the sky.
  private roofLight(
    key: string,
    img: HTMLImageElement,
    rect: number[],
    width: number,
    height: number,
    offset: number,
  ) {
    if (!img.naturalWidth) return;
    let mask = this.highlights.get(key);
    if (!mask) {
      const [sx, sy, sw, sh] = rect;
      mask = document.createElement('canvas');
      mask.width = Math.ceil(width);
      mask.height = Math.ceil(height);
      const ctx = mask.getContext('2d');
      if (!ctx) return;
      ctx.drawImage(img, sx, sy, sw, sh, 0, 0, mask.width, mask.height);
      ctx.globalCompositeOperation = 'source-in';
      const tint = ctx.createLinearGradient(0, 0, 0, mask.height);
      tint.addColorStop(0, '#fff5c9');
      tint.addColorStop(0.5, '#ffb7659a');
      tint.addColorStop(0.91, '#ffb76500');
      ctx.fillStyle = tint;
      ctx.fillRect(0, 0, mask.width, mask.height);
      this.highlights.set(key, mask);
    }
    const c = this.c;
    c.save();
    c.globalCompositeOperation = 'screen';
    c.drawImage(mask, -width / 2, -height, width, height);
    const band = width * 0.17;
    const start = Math.max(0, offset + width / 2 - band),
      end = Math.min(width, offset + width / 2 + band);
    if (end > start) {
      c.globalAlpha *= 0.65;
      c.drawImage(
        mask,
        (start * mask.width) / width,
        0,
        ((end - start) * mask.width) / width,
        mask.height,
        start - width / 2,
        -height,
        end - start,
        height,
      );
    }
    c.restore();
  }
  private drivers = new Map<string, ReturnType<typeof routeVehicle>>();
  private trailer(width: number, height: number, extension: number, dir: number) {
    const c = this.c;
    c.save();
    c.translate(width * 0.16, 0);
    const length = extension + width * 0.34,
      top = -height * 0.98;
    this.box(0, top, length, height * 0.66, ink);
    this.box(
      2,
      top + 2,
      length - 4,
      height * 0.66 - 4,
      this.wash(top, top + height * 0.66, '#e5c8a9', '#958997', '#756b7e'),
    );
    for (let u = 8; u < length - 4; u += 9) {
      this.box(u, top + 3, 1, height * 0.66 - 7, '#3e35454d');
      this.box(u + 1, top + 3, 1, height * 0.66 - 7, '#ffefd535');
    }
    this.box(2, -height * 0.4, length - 4, 4, '#813342');
    c.save();
    c.translate(length / 2, 0);
    c.scale(-dir, 1);
    this.label(
      'S O U L   •   F R E I G H T',
      0,
      -height * 0.59,
      height * 0.14,
      length * 0.8,
      '#342736',
    );
    c.restore();
    this.box(length - 87, -height * 0.33, 84, 10, '#211c30');
    for (const u of [length - 61, length - 27]) {
      const r = height * 0.16;
      this.oval(u, -r, r, r, '#161424');
      this.oval(u, -r, r * 0.73, r * 0.73, '#595465');
      this.oval(u, -r, r * 0.54, r * 0.54, '#28253a');
      this.oval(u, -r, r * 0.37, r * 0.37, '#b2a59d');
    }
    for (let u = 6; u < length; u += 36) this.box(u, top + 3, 5, 2, '#ffe0a0');
    this.box(length - 5, -height * 0.43, 4, 9, '#ff7258');
    c.restore();
  }
  traffic(w: number, t: number) {
    // Keep both lanes reserved until a vehicle has completely cleared the frame.
    const present = new Set<string>();
    const model = (car: ReturnType<typeof routeVehicle>) =>
      car.sheet === 'locals' && car.index === 0 ? 'fleet1' : car.sheet + car.index;
    const taken = new Set(Array.from(this.drivers.values(), model));

    const c = this.c;
    for (const lane of plan.lanes) {
      const dir = Math.sign(lane.speed),
        travel = t * lane.speed;
      const span = 4 * lane.spacing;
      for (
        let group = Math.floor((-travel - 320) / span);
        group * span + travel < w + 320;
        group++
      ) {
        const positions = trafficGroup(group, lane, this.seed, t);
        for (const [slot, x] of positions.entries()) {
          if (x < -300 || x > w + 300) continue;
          const i = group * 4 + slot;
          const key = this.holiday + ':' + dir + ':' + i;
          present.add(key);
          let car = this.drivers.get(key);
          if (!car) {
            for (let attempt = 0; attempt < 64; attempt++) {
              const candidate =
                attempt === 0
                  ? routeVehicle(i, lane, this.seed, this.holiday)
                  : vehicle(i + attempt, dir, this.seed);
              if (!taken.has(model(candidate)) && this.art.has(candidate.sheet + '.png')) {
                car = candidate;
                this.drivers.set(key, car);
                taken.add(model(car));
                break;
              }
            }
          }
          if (!car) continue;
          const { sheet, index, rect, scale } = car;
          const artCar = winterCar(this, sheet, index);
          const fleet = artCar?.img ?? this.art.get(sheet + '.png');
          if (!fleet) continue;
          const bounds = artCar?.rect ?? rect;
          const [sx, sy, sw, sh] = bounds;
          const towing = sheet === 'locals' && index === 9 && !artCar;
          const extension = towing ? lane.width * trailerLength : 0;
          const width = lane.width * scale,
            height = (width * sh) / sw;
          const y = 1080 - lane.groundOffset;
          c.save();
          c.translate(x, y);
          const roll = Math.sin((x + t * plan.speed) * 0.048);
          c.translate(0, -0.65 * roll * roll);
          c.rotate(0.003 * roll);
          c.scale(-dir, 1);
          this.oval(0, -2, (width + extension) * 0.5, 6, '#09061699');
          c.translate(-extension / 2, 0);
          c.save();
          const wet = this.weather === 'rain';
          c.globalAlpha *= 1 - 0.87 * this.daylight;
          c.scale(1, wet ? 0.15 : 0.075);
          this.glow(-width * 0.68, 0, width * 0.61, wet ? '#ffdf9899' : '#ffdc9649');
          if (wet) this.glow(width * 0.51 + extension, 0, width * 0.38, '#ff436599');
          c.restore();
          if (sheet === 'visitors' && index === 6) {
            c.translate(0, -10 - 4 * Math.sin(t * 2));
            this.glow(0, 4, 48, '#49d8ff88');
          }
          // Several tall roofs nest between the tires of the preceding row.
          // Clip the unused margins in atlas coordinates, keeping the full wheels.
          const notch = !artCar && sheet === 'locals' ? localNotches[index] : undefined;
          if (notch) {
            c.save();

            const unit = width / sw;
            c.beginPath();
            c.rect(-width / 2, -height, width, height);
            for (const [left, right, top, bottom] of notch)
              c.rect(
                (left - sx) * unit - width / 2,
                (top - sy) * unit - height,
                (right - left) * unit,
                (bottom - top) * unit,
              );
            c.clip('evenodd');
          }
          c.drawImage(fleet, sx, sy, sw, sh, -width / 2, -height, width, height);
          if (notch) c.restore();
          if (towing) this.trailer(width, height, extension, dir);
          if (artCar) sparkle(this, artCar.lights, -width / 2, -height, width, height, bounds);
          const lamp =
            sheet === 'locals'
              ? plan.localLights[index]
              : sheet === 'parade'
                ? plan.paradeLights[index]
                : null;
          const hx = width * (lamp ? lamp[0] - 0.5 : -0.46),
            hy = lamp ? -height * lamp[1] : -19;
          c.save();
          c.globalAlpha *= 1 - 0.84 * this.daylight;
          const reach = wet ? 115 : 82;
          const beam = c.createLinearGradient(hx, hy, hx - reach, hy);
          beam.addColorStop(0, '#ffe5a774');
          beam.addColorStop(1, '#ffdf9800');
          this.path(beam, 0, hx, hy - 2, hx - reach, hy * 0.67, hx - reach, 1, hx, hy + 3);
          this.glow(hx, hy, 33 + 2 * roll, '#ffeab899');
          this.oval(hx, hy, 3, 3, '#fff5d3');
          this.glow(width * 0.46 + extension, -20, 21, '#ff414691');
          c.restore();
          const location = x + (dir * extension) / 2 + t * plan.speed;
          const pole = Math.floor((location - 22) / 360);
          for (const k of [pole, pole + 1]) {
            const lamp = streetLamp(k, this.holiday);
            if (!lamp) continue;
            const light = 1 - Math.abs(location - lamp.bulb) / 106;
            if (light > 0) {
              c.globalAlpha = light * 0.32 * lampPower(t, k, this.seed) * (1 - this.daylight);
              if (c.globalAlpha > 0)
                this.roofLight(
                  artCar?.lights ?? sheet + index,
                  fleet,
                  bounds,
                  width,
                  height,
                  (location - lamp.bulb) * dir,
                );
            }
          }
          c.restore();
        }
      }
    }
    for (const key of this.drivers.keys()) if (!present.has(key)) this.drivers.delete(key);
  }
  private wetReflection(x: number, color: string) {
    const c = this.c;
    c.save();
    c.translate(x, 1029);
    c.scale(0.48, 1);
    this.glow(0, 0, 92, color + '50');
    c.restore();
    for (let n = 0; n < 30; n++) {
      const offset = hash(n + 7) * 36 - 18 + 4 * Math.sin(n + this.time * 2);
      this.oval(x + offset, 982 + n * 3.3, 3 + hash(n) * 18, 0.9, color + '44');
    }
  }
  road(w: number, s: number) {
    this.box(
      0,
      947,
      w,
      133,
      this.wash(947, 1080, '#8a7695', '#4c415f', '#1d1833', '#373049', '#18172c'),
    );
    this.box(0, 972, w, 5, ink);
    this.box(0, 971, w, 1.5, '#e6cba78c');
    this.box(0, 1075, w, 2, '#ad94a466');
    if (this.daylight > 0)
      this.box(0, 947, w, 133, 'rgba(176,182,191,' + this.daylight * 0.27 + ')');
    for (let x = -mod(s, 120); x < w; x += 120) {
      const pos = Math.round((x + s) / 120) * 120;
      const zone = district(Math.floor(pos / spacing), this.holiday);
      const country = zone === 'valley' && mod(pos, spacing) < block;
      const bridge = (zone === 'cruise' || zone === 'beacon') && mod(pos, spacing) < block;
      if (country || bridge) {
        this.box(x, 1019, 120.5, 2, '#ddac7799');
        this.box(x, 1025, 120.5, 2, '#ddac7799');
      } else this.box(x, 1021, 58, 3, '#ddac77a3');
      if (bridge && pos % 600 === 0) this.path('#110c2277', 4, x + 30, 977, x + 14, 1080);
      if (!country && !bridge && pos % 720 === 0) {
        this.box(x + 44, 978, 57, 7, '#121129b0');
        for (let n = 0; n < 10; n++) this.box(x + 47 + n * 5.5, 979, 1, 5, '#96869999');
      }
      this.path('#35293f', 1, x, 948, x - 10, 972);
    }
    for (let k = Math.floor(s / 360) - 1; k * 360 - s < w; k++) {
      const x = k * 360 - s + 22,
        d = district(Math.floor((k * 360) / spacing), this.holiday);
      if ((d === 'downtown' || d === 'neighborhood') && mod(k * 360, spacing) < block) {
        if (this.weather === 'rain')
          this.wetReflection(x + 175, ['#ff639c', '#74ccff', '#ffb451'][mod(k, 3)]);
        const extent = mod(k, 18) === 3 ? 112 : 210;
        const pace =
          plan.speed + plan.motion.walkMin + hash(k + this.seed) * plan.motion.walkSpread;
        const { offset, facing } = sidewalkMotion(this.time, k * 75, extent, pace);
        this.c.save();
        this.c.translate(x + 39 + offset, 0);
        this.c.scale(facing, 1);
        this.person(0, 962, k + this.seed, pace);
        if (mod(k, 3) !== 1) this.person(-27 * facing, 965, k + this.seed + 97, pace);
        if (d === 'downtown' && mod(k, 2) === 0)
          this.person(45 * facing, 959, k + this.seed + 173, pace);
        this.c.restore();
        const prop = ['sp-hotdog', 'sp-hydrant', 'sp-mailbox', 'sp-newsstand'][mod(k, 4)];
        if (d === 'downtown' && k % 3 === 0)
          this.stamp(prop, x + 148, 965, [74, 21, 28, 68][mod(k, 4)]);
      }
      const lamp = streetLamp(k, this.holiday);
      if (!lamp) continue;
      const { kind, scale, top, bulb } = lamp;
      const rect = plan.lamps[kind];
      const b = bulb - s;
      this.cutout(
        'lamps',
        rect,
        x + lamp.shift + [0, 100, 128][kind] * scale,
        957,
        rect[2] * scale,
      );
      if (this.holiday) trim(this, this.holiday, x, top, k);
      this.c.save();
      this.c.globalAlpha *= lampPower(this.time, k, this.seed) * (1 - this.daylight);
      if (this.weather === 'rain') this.wetReflection(b, '#ffcb78');
      this.c.save();
      this.c.translate(b, top);
      this.c.scale(1, (992 - top) / 130);
      this.glow(0, 53, 94, '#ffb95724');
      this.c.restore();
      this.path(
        this.wash(top, 997, '#ffce834a', '#ffb56109'),
        0,
        b - 7,
        top,
        b + 7,
        top,
        b + 125,
        994,
        b - 125,
        994,
      );
      this.oval(b, top, 5, 4, '#fff2ba');
      this.c.save();
      this.c.translate(b, 966);
      this.c.scale(1, 0.17);
      this.glow(0, 0, 123, '#ffcc795c');
      this.c.restore();
      this.glow(b, top, 58, '#ffd98aab');
      this.glow(b, 968, 98, '#ffae583c');
      for (let i = 0; i < 12; i++) {
        const phase = hash(k * 17 + i) * 6.28;
        const age = mod(this.time * (0.08 + 0.04 * hash(i)) + phase, 1);
        const drop = 20 + hash(k * 13 + i) * 117 + 12 * Math.sin(phase + this.time);
        const u = b + (age - 0.5) * drop * 0.62;
        this.oval(
          u,
          top + drop,
          1.3,
          1.1,
          'rgba(255,225,151,' + 0.75 * Math.sin(Math.PI * age) ** 2 + ')',
        );
      }
      this.c.restore();
    }
  }
}
