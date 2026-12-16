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
  streak,
  watermill,
} from './city-life';
import { expedition } from './expeditions';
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
export function skyPass(t: number) {
  const turn = Math.floor(t / skyInterval);
  const id = [0, 2, 1, 0, 2, 1, 0, 2, 3, 1, 0, 2][mod(turn, 12)];
  const duration = [29, 24, 51, 45][id];
  const progress = (mod(t, skyInterval) - 5) / duration;
  return { id, progress, visible: progress >= 0 && progress <= 1 };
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
export function roomLife(t: number, key: number) {
  const period = 49 + 56 * hash(key);
  const phase = mod(t + period * hash(key + 13), period);
  const bedtime = period * (0.52 + hash(key + 31) * 0.26);
  const light = ease(Math.min(phase, bedtime - phase) / 0.85);
  const crossing = (phase - bedtime + 5) / 3.5;
  return { light, crossing };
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
export function district(i: number) {
  return route[mod(i, route.length)];
}

// Street furniture and moving reflections share the actual bulb position.
export function streetLamp(k: number) {
  const offset = mod(k * 360, spacing);
  const zone = district(Math.floor((k * 360) / spacing));
  if (offset >= block && offset % 720 !== 0) return null;
  if (zone === 'valley' && offset < block && offset % 1080) return null;
  const kind =
    zone === 'highway' && offset < block ? 2 : zone === 'neighborhood' || zone === 'valley' ? 1 : 0;
  const scale = [0.209, 0.255, 0.48][kind];
  return {
    kind,
    scale,
    bulb: k * 360 + 22 + [0, 195, 245][kind] * scale,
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
// Reserve truck clearance first, then scatter the remaining space between
// four drivers. The same clearance holds across adjacent group boundaries.
export function trafficGroup(
  group: number,
  lane: (typeof plan.lanes)[number],
  seed: number,
  t: number,
) {
  const key = group * 4 + seed + Math.sign(lane.speed) * 103;
  const clearance = lane.width * 1.9;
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
export function streetFind(width: number, time: number, seed: number) {
  const turn = Math.floor(time / plan.findPeriod);
  const phase = mod(time, plan.findPeriod) - plan.findStart;
  const id = mod(turn + seed, plan.find.city.length);
  const travel = Math.min(plan.findDuration * plan.speed, Math.max(0, width - 120));
  const start = 60 + travel + hash(turn + seed) * Math.max(0, width - 120 - travel);
  const x = start - phase * plan.speed;
  const location = mod(x + time * plan.speed, spacing);
  const zone = district(Math.floor((x + time * plan.speed) / spacing));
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

export class Journey {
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
  person(x: number, y: number, i: number) {
    const walk = this.time * (3.1 + hash(i) * 0.4) + i;
    const step = 8 * Math.sin(walk);
    y -= 1.4 * Math.abs(Math.cos(walk));
    this.oval(x, y - 39, 5, 6, ink);
    const coat = ['#63354b', '#29304b', '#364857', '#7f513f'][mod(i, 4)];
    this.oval(x, y + 1, 12, 2, '#17133059');
    for (const d of [-1, 1]) {
      const lift = Math.max(0, d * Math.cos(walk));
      this.path(
        ink,
        4,
        x,
        y - 17,
        x + d * step * 0.54 + 3 * lift,
        y - 9,
        x + d * step,
        y - 3 * lift,
      );
    }
    this.path(coat, 11, x, y - 33, x + 1, y - 16);
    this.path(ink, 3, x, y - 31, x - step * 0.45, y - 24, x - step * 0.82 + 3, y - 19);
    this.path('#ffca906e', 1.4, x - 4, y - 34, x + 4, y - 34);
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
  /** let the baked sky and caption go (the renderer stopped or resumed) */
  releaseCaches() {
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
    this.glow(mx, my, 194, day ? '#ffb0578a' : '#fbe8cd48');
    c.beginPath();
    c.arc(mx, my, 63, 0, tau);
    if (!day) {
      c.moveTo(mx + 37, my - 13);
      c.arc(mx - 23, my - 13, 60, 0, tau, true);
    }
    c.clip();
    this.oval(
      mx,
      my,
      63,
      63,
      this.wash(my - 64, my + 64, '#fffbef', day || h === 'halloween' ? '#ff9966' : '#ffe3c0'),
    );
    for (let k = 1; !day && k < 32; k++) {
      const a = k * 2.4,
        r = 57 * Math.sqrt(hash(k));
      this.oval(
        mx + r * Math.cos(a),
        my + r * Math.sin(a),
        3 + hash(k + 6) * 9,
        3 + hash(k + 6) * 8,
        '#77599916',
      );
    }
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
    this.probe?.mark('sky');
    c.save();
    for (let j = 0; j < 2; j++) {
      const gap = j ? 970 : 690;
      for (let i = Math.floor((t * (4 + j * 4)) / gap) - 1; i <= (w + t * (4 + j * 4)) / gap; i++) {
        const img = this.art.get('cirrus.png');
        if (img) {
          const width = gap * (0.44 + hash(i + 37 * j) * 0.54);
          const flip = hash(i + 71 * j) > 0.5;
          c.save();
          c.translate(i * gap - t * (4 + j * 4) + (flip ? width : 0), 78 + j * 130 + hash(i) * 140);
          c.scale(flip ? -1 : 1, 0.78 + 0.42 * hash(i + 93));
          c.globalAlpha = Math.min(1, (j ? 0.36 : 0.12) + clouds * 0.52);
          c.drawImage(img, 0, 0, width, (width * img.height) / img.width);
          c.restore();
        }
      }
    }
    c.globalAlpha = 1;
    this.probe?.mark('clouds');
    for (let j = 0; j < 3; j++) {
      const speed = 3 + j * 4;
      const p = [-70, 980];
      for (let u = -mod(t * speed, 24) - 24; u < w + 48; u += 24) {
        const a = u + t * speed;
        p.push(
          u,
          625 + j * 80 + Math.sin(a / 254 + j) * 77 + Math.sin(a / 77) * 29 + Math.sin(a / 18) * 7,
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
      c.globalAlpha = j ? 0.56 : 0.35;
      const ridge = this.art.get('ridge.png');
      if (!ridge) continue;
      for (let n = Math.floor((t * speed) / span); n * span - t * speed < w; n++) {
        const x = n * span - t * speed;
        c.save();
        c.translate(x + (n % 2 ? span : 0), 953);
        if (n % 2) c.scale(-1, 1);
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
    this.migration(w, t);
    this.skyTraffic(w, t);
    banner(this, w, t);
    const calm = weather !== 'rain' && weather !== 'snow' && weather !== 'wind';
    if (calm) for (let i = first - 1; i <= last + 1; i++) festival(this, i, t, w, day);
    this.probe?.mark('air');
    this.strips(scroll, w, true);
    this.probe?.mark('far strips');
    for (let i = first - 1; i <= last + 1; i++) {
      const x = i * spacing - scroll,
        d = district(i);
      if (
        (d === 'beacon' || d === 'cruise') &&
        x < w + plan.coastOverlap &&
        x + block > -plan.coastOverlap
      )
        this.bay(x, d === 'beacon', w, calm && !day ? i : undefined);
    }
    this.probe?.mark('bay');
    const lap = Math.floor(scroll / (spacing * route.length));
    for (let i = first; i <= last; i++) {
      const zone = district(i);
      if (
        report?.temperature &&
        report.condition &&
        (zone === 'neighborhood' || zone === 'downtown')
      ) {
        const bx = i * spacing - scroll + (zone === 'neighborhood' ? 1390 : 3225);
        if (bx > -160 && bx < w + 160)
          this.weatherSign(bx, zone === 'downtown' ? 229 : 491, report);
      }
      if (district(i) === 'downtown')
        this.billboard(i * spacing - scroll + 1250, 365, Math.floor(i / route.length) * 3, 650);
    }
    this.probe?.mark('signs');
    this.strips(scroll, w, false);
    this.probe?.mark('near strips');
    for (let i = first; i <= last; i++) {
      const x = i * spacing - scroll,
        d = district(i);

      if (d === 'highway') {
        this.railway(x, w);
        if (report?.temperature && report.condition) this.weatherSign(x + 1180, 455, report);
        this.billboard(x + 570, 524, lap * 3 + 1, 947);
        this.billboard(x + 2890, 530, lap * 3 + 2, 947);
      }
      if (d === 'valley') this.farm(x, w, i);
      if (d === 'downtown') {
        // The clear cornice between the vent pipes and the chimney.
        lookout(this, x + 1290, 434, i);
        if (encounter(i + 19, this.seed) < 0.6)
          this.cutout('cameos', plan.cameos[0], x + 1491, 647, 67);
        if (this.title && this.art.has('palace.png')) {
          this.box(x + 777, 770, 360, 30, '#fff0c8');
          this.label(this.title, x + 957, 793, 23, 350, ink);
        }
        this.glow(x + 957, 777, 240, '#ff965522');
        this.glow(x + 1590, 778, 136, '#ff58ce' + (32 + Math.floor(38 * wave(t))).toString(16));
      } else if (d === 'neighborhood') {
        this.cutout('cameos', plan.cameos[2], x + 1775, 942, 70);
        if (weather === 'rain' || weather === 'snow' || day) continue;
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
      const zone = district(i);
      greenway(this, i * spacing - scroll + block, w, i, t);
      if (zone !== 'beacon' && zone !== 'cruise') continue;
      const origin = i * spacing - scroll;
      this.approach(origin, w, 1, zone === 'beacon' ? 0 : 1);
      this.approach(origin + block, w, -1, zone === 'beacon' ? 1 : 0);
    }
    this.probe?.mark('greenway');
    this.road(w, scroll);
    this.probe?.mark('road');
    neighbors(this, w, t, weather === 'rain' || weather === 'snow');
    this.probe?.mark('neighbors');
    const target = streetFind(w, t, this.seed);
    if (target.visible && this.art.has('curios.png')) {
      const { x, id, y } = target;
      c.save();
      c.globalAlpha = target.opacity;
      const width = plan.curioSizes[id];
      this.oval(x, y - 1, width * 0.44, 3, '#120c2555');
      if (id < plan.curios.length) this.cutout('curios', plan.curios[id], x, y, width);
      else this.cutout('keepsakes', plan.keepsakes[id - plan.curios.length + 3], x, y, width);
      c.restore();
    }
    streak(this, w, t);
    this.probe?.mark('curio + streak');
    this.traffic(w, t);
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
        if (district(i) !== strip.district) continue;
        const x = (i * spacing - scroll) * parallax + left;
        if (x + width <= 0) continue;
        c.globalAlpha = opacity;
        const alternate = mod(Math.floor(i / route.length) + this.seed, 2)
          ? strip.alternate
          : undefined;
        this.facade(alternate ?? asset, x, bottom, width, i * spacing + left, this.time);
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

  private panes = new Map<string, HTMLCanvasElement>();

  // Cap the highlights on a copy of the original art. Overscan covers arched
  // tops and the sill, while the darker ironwork and framing survive intact.
  private darkPane(img: HTMLImageElement, id: string, u: number, v: number, w: number, h: number) {
    const border = h <= 5 ? 0.5 : 2.6;
    const width = w + 2 * border,
      height = h + 2 * border;
    let tile = this.panes.get(id);
    if (!tile) {
      const ratio = img.width / plan.referenceWidth;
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
      ctx.globalCompositeOperation = 'multiply';
      ctx.fillStyle = '#787ca8';
      ctx.fillRect(0, 0, tile.width, tile.height);
      ctx.globalCompositeOperation = 'darken';
      const shade = ctx.createLinearGradient(0, 0, 0, tile.height);
      shade.addColorStop(0, '#34364c');
      shade.addColorStop(1, '#20263c');
      ctx.fillStyle = shade;
      ctx.fillRect(0, 0, tile.width, tile.height);
      this.panes.set(id, tile);
    }
    this.c.drawImage(tile, u - border, v - border, width, height);
  }

  // Coordinates in the manifest are measured on each uncropped strip at 640px.
  private facade(name: string, x: number, bottom: number, width: number, slot: number, t: number) {
    const img = this.art.get(name + '.png');
    if (!img || !this.stamp(name, x, bottom, width)) return false;
    const c = this.c;
    const scale = width / plan.referenceWidth;
    const height = (plan.referenceWidth * img.height) / img.width;
    const key = slot + this.seed * 37;
    const alpha = c.globalAlpha;
    c.save();
    c.translate(x, bottom - height * scale);
    c.scale(scale, scale);
    const rooms = Object.hasOwn(plan.rooms, name)
      ? plan.rooms[name as keyof typeof plan.rooms]
      : [];
    rooms.forEach(([u, v, w, h], i) => {
      const { light, crossing } = roomLife(t, key + i * 71);
      // Tint the glass only. The lit state reveals the actual painted room.
      if (light < 1) {
        c.globalAlpha = alpha * (1 - light);
        this.darkPane(img, name + i, u, v, w, h);
      }
      c.globalAlpha = alpha * light;
      if (name === 'towers' || name === 'orbit') {
        this.box(u, v, w, h, '#ffdc947a');
        return;
      }
      const tv = name === 'homes' && i === 6;
      if (tv) this.glow(u + w / 2, v + h / 2, w, '#76caff55');
      if (w < 10 || crossing <= 0 || crossing >= 1 || hash(key + i) < 0.4) return;
      c.save();
      c.beginPath();
      c.rect(u, v, w, h);
      c.clip();
      const cx = u - h * 0.3 + (w + h * 0.6) * (i % 2 ? crossing : 1 - crossing);
      const cy = v + h * (0.44 + 0.025 * Math.sin(crossing * 23));
      this.oval(cx, cy, h * 0.115, h * 0.145, '#28172bb0');
      this.oval(cx, cy + h * 0.52, h * 0.21, h * 0.43, '#28172bb0');
      c.restore();
    });
    c.globalAlpha = alpha;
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
          c.globalAlpha = alpha * ease(Math.min(p, 1 - p) * 7);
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
    const { id, progress: p, visible } = skyPass(t);
    if (!visible || !this.art.has('parks.png')) return;
    const c = this.c;
    const x = w + 310 - p * (w + 620);
    const y =
      [191, 114, 228, 246][id] +
      [62, -108, 26, 88][id] * (p - 0.5) +
      (id === 3 ? 33 * Math.sin(t * 0.48) : id === 2 ? 7 * Math.sin(t * 0.32) : 0);
    c.save();
    c.translate(x, y);
    c.globalAlpha = this.weather === 'rain' ? 0.4 : 0.74;
    const width = [118, 49, 184, 132][id];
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
    } else this.cutout('parks', rect, 0, (width * rect[3]) / rect[2] / 2, width);
    if (id === 0) {
      this.glow(-47, 6, 13, '#fff9ccca');
      if (mod(t, 2.3) < 0.16) this.glow(38, -12, 10, '#ff493fee');
    } else if (id === 1) {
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
    const start = (age - 8) / 33,
      dir = turn % 2 ? 1 : -1;
    const x = -320 + start * (w + 640);
    const c = this.c;
    c.save();
    if (dir < 0) {
      c.translate(w, 0);
      c.scale(-1, 1);
    }
    c.globalAlpha = 0.69;
    for (let j = 0; j < 6 + Math.floor(hash(turn) * 6); j++) {
      const rank = Math.ceil(j / 2);
      const u = x - rank * 38 + Math.sin(j + t * 0.6) * 7;
      const v =
        185 + hash(turn + this.seed) * 140 + rank * (j % 2 ? 18 : -18) + Math.sin(t * 0.47 + j) * 8;
      const flap = Math.sin(t * 4 + j * 3) * 6;
      this.path(
        '#28203d',
        2,
        u - 10,
        v + flap,
        u - 4,
        v - 2,
        u,
        v + 2,
        u + 5,
        v - 2,
        u + 11,
        v + flap,
      );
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
    const target = streetFind(w, t, this.seed);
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
    this.shadowedText('Find: ' + plan.find[id][k], 48, w < 920 ? 147 : 76, Math.max(100, w - 100));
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
    const img = this.art.get(name + '.png');
    if (!img) return;
    const [sx, sy, sw, sh] = rect;
    const h = (width * sh) / sw;
    this.c.drawImage(img, sx, sy, sw, sh, x - width / 2, y - h, width, h);
  }
  private waterfront(edge: number, w: number) {
    const image = this.art.get('quay.png');
    if (!image) return;
    // The small houses sit across the harbour, far beyond the liner.
    const left = edge - 3550;
    if (left > w || edge < -170) return;
    const c = this.c;
    const span = (3550 + 160) / 6;
    c.save();
    c.beginPath();
    c.rect(left, 460, edge + 160 - left, 275);
    c.clip();
    for (
      let i = Math.max(0, Math.floor(-left / span));
      left + i * span < Math.min(w, edge + 160);
      i++
    ) {
      c.save();
      c.translate(left + (i + (i % 2)) * span, 651);
      if (i % 2) c.scale(-1, 1);
      const sourceWidth = image.width - 8;
      c.drawImage(image, 0, 236, sourceWidth, 268, 0, -91, span + 1, 92);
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
  private inlet(origin: number, side: number, beacon: boolean) {
    const img = this.art.get('inlet.png');
    if (!img) return;
    const c = this.c;
    c.save();
    c.translate(origin, 0);
    c.scale(side, 1);
    const long = (side === 1) === beacon;
    for (const far of [true, false]) {
      const width = far ? (long ? 1950 : 1620) : long ? 1240 : 1030;
      const left = far ? -545 : -620;
      const y = far ? 648 : 706;
      const height = width * (far ? 0.139 : 0.204);
      c.globalAlpha = far ? 0.71 : 1;
      c.drawImage(img, 0, 100, 2172, 438, left, y - height, width, height);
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
    if (!beacon && show !== undefined) festival(this, show, t, w, false, true);
    c.restore();
    if (!beacon) this.waterfront(x + block, w);
    if (x < w + edge && x > -1420) this.inlet(x, 1, beacon);
    if (x + block > -edge && x + block < w + 1420) this.inlet(x + block, -1, beacon);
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
    const a = x + 2160 + Math.max(-1160, Math.min(1160, (w / 2 - x - 2160) * 0.58));
    if (beacon) {
      const { depth, dx, y: v, targetX, targetY, opacity } = beaconSweep(t, this.seed);
      const b = a + dx;
      const tower = () => this.stamp('light', a - 134, 712, 324);
      if (depth >= 0) tower();
      c.save();
      c.globalAlpha = 0.71 + 0.29 * wave(depth * 1.5);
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
        c.globalAlpha = Math.min(1, depth * 3);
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
      if (opacity > 0) {
        c.save();
        c.globalAlpha = opacity;
        this.stamp('serpent', a + targetX - 83, targetY + 4 + 2 * Math.sin(t * 2), 166);
        c.restore();
      }
    } else {
      if (!this.stamp('harbor', a - 398, 738 + 2 * Math.sin(t * 0.53), 796)) {
        this.path('#b598ad', 0, a - 262, 683, a + 225, 683, a + 207, 728, a - 219, 728);
        for (let j = 0; j < 5; j++) {
          this.box(a - 213 + j * 15, 668 - j * 17, 425 - j * 22, 16, '#302843');
          for (let k = 0; k < 36 - j * 2; k++)
            this.box(a - 207 + j * 15 + k * 11, 673 - j * 17, 6, 6, k % 4 ? gold : ice);
        }
        for (let k = 0; k < 33; k++)
          this.bulb(a - 152 + k * 10, 560 + 31 * Math.sin((k * Math.PI) / 32), k);
      }
      const hull = this.art.get('harbor.png');
      if (hull) {
        const line = 726 + 2 * Math.sin(t * 0.53);
        c.save();
        for (let i = 0; i < 36; i++) {
          const shift = (3 + 0.36 * i) * Math.sin(t * 1.37 + i * 2.8);
          c.globalAlpha = (1 - i / 36) * 0.52;
          c.drawImage(
            hull,
            0,
            686 - 12 * i,
            hull.width,
            12,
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
    this.cutout('parks', plan.parks[id], 325, 950, 1260);
    const lamps =
      id === 0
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
    if (this.weather !== 'rain' && this.weather !== 'snow') {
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
    for (const start of [x + 780, x + 2460]) {
      const arch = (i: number) => 898 - 392 * Math.sin((Math.PI * i) / 36);
      const watch =
        encounter(index + 19, this.seed) < 0.6 &&
        start === x + (district(index) === 'beacon' ? 780 : 2460);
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
  private meadowEdge?: HTMLCanvasElement;
  private featherMeadow(img: HTMLImageElement) {
    if (this.meadowEdge) return this.meadowEdge;
    const tile = document.createElement('canvas');
    tile.width = 1440;
    tile.height = 482;
    const ctx = tile.getContext('2d');
    if (!ctx) return img;
    ctx.drawImage(img, 8, 0, img.width - 16, img.height, 0, 0, 1440, 482);
    ctx.globalCompositeOperation = 'destination-in';
    const fade = ctx.createLinearGradient(0, 0, 242, 50);
    fade.addColorStop(0, 'transparent');
    fade.addColorStop(0.24, 'transparent');
    fade.addColorStop(1, 'black');
    ctx.fillStyle = fade;
    ctx.fillRect(0, 0, 1440, 482);
    this.meadowEdge = tile;
    return tile;
  }
  farm(x: number, w: number, index: number) {
    const c = this.c;
    const mast = this.art.get('mast.png');
    if (mast)
      for (const [i, position] of [465, 1530, 2730, 3840].entries()) {
        const u = x + position,
          h = 300 + hash(i) * 195;
        if (u < -120 || u > w + 120) continue;
        c.globalAlpha = 0.78;
        c.drawImage(mast, u - h / 8, 742 - h, h / 4, h);
        c.globalAlpha = wave(this.time * 2.1 + i * 4);
        this.glow(u, 742 - h * 0.988, 16, '#ff634dbb');
        this.oval(u, 742 - h * 0.988, 2.6, 2.6, '#ff7959');
        c.globalAlpha = 1;
      }
    // Mirror the same edge texels where adjoining meadow panels meet.
    const meadow = this.art.get('pasture.png');
    if (meadow) {
      c.save();

      for (let i = 0; i < 3; i++) {
        c.save();
        c.translate(x + 1440 * (i + (i % 2)), 950);
        if (i % 2) c.scale(-1, 1);
        if (i === 2) {
          c.translate(1440, 0);
          c.scale(-1, 1);
        }
        if (i === 1)
          c.drawImage(meadow, 8, 0, meadow.width - 16, meadow.height, 0, -482, 1441, 482);
        else c.drawImage(this.featherMeadow(meadow), 0, -482, 1441, 482);
        c.restore();
      }
      c.restore();
    }
    for (let k = 0; k < 3; k++) {
      const u = x + 1440 * k;
      if (k === 1) this.facade('estate', u + 104, 906, 856, k, this.time);
      else if (k === 2) this.facade('orchard', u + 45, 910, 948, k, this.time);
      else this.facade('barn', u + 104, 897, 890, k, this.time);
      if (k === 2 && u + 250 > 0 && u + 90 < w) watermill(this, u + 169, this.time);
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
    const hill = x + 2460 + Math.max(-620, Math.min(620, (seconds - 42) * 14));
    c.globalAlpha = this.weather === 'rain' ? 0.56 : 0.8;
    this.cutout('railway', rail.castle, hill, track - 155, 1390);
    // Separate the distant ridge from the line with two wooded foothills.
    c.globalAlpha = 0.91;
    this.cutout('parks', plan.parks[1], hill, track + 15, 1780);
    const cabin = x + 1640 + Math.max(-200, Math.min(200, (seconds - 42) * 6));
    this.stamp('cove', cabin - 192, track + 6, 1030);
    this.glow(cabin, track - 194, 31, '#ffb66155');
    for (let j = 0; j < 10; j++) {
      const age = mod(this.time + j * 0.8, 8);
      c.globalAlpha = 0.35 * (1 - age / 8);
      this.glow(
        cabin + 19 + this.windSign * age * 7,
        track - 221 - age * 12,
        8 + age * 2,
        '#ebd8eda0',
      );
    }
    c.globalAlpha = 1;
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
      const [sx, sy, sw, sh] = rail.arches;
      c.drawImage(sheet, sx, sy, sw, sh, start, track, block / 2 + 0.5, 220);
    }
    this.box(x, track - 2, block, 3, '#272033');
    this.box(x, track - 3, block, 1, '#e2b893');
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
        this.cutout('railway', rail.coach, center, track, 380);
        this.glow(center + Math.sin(i * 41) * 103, track - 40, 51, '#ffb75145');
      }
    }
    c.restore();
    // Keep the arch, lamps and far jamb in front. Cut away the near jamb
    // at rail height and shade the rolling stock as it enters the bore.
    const tunnel = this.art.get('tunnel.png');
    if (!tunnel) return;
    for (const side of [-1, 1]) {
      const portal = side === 1 ? x + block - 494 : x + 494;
      if (portal + Math.max(0, side * 680) < 0 || portal + Math.min(0, side * 680) > w) continue;
      c.save();
      c.translate(portal, track);
      c.scale(side, 1);
      c.drawImage(tunnel, 245, 610, 1290, 360, 30, -2, 650, 218);
      c.save();
      c.beginPath();
      c.rect(0, -344, 680, 420);
      c.moveTo(0, 1);
      c.lineTo(0, -86);
      c.lineTo(40, -86);
      c.quadraticCurveTo(64, -106, 65, -67);
      c.lineTo(65, 1);
      c.closePath();
      c.clip('evenodd');
      c.drawImage(tunnel, 0, -344, 680, 420);
      c.restore();
      const shade = c.createLinearGradient(-18, 0, 65, 0);
      shade.addColorStop(0, '#100d2900');
      shade.addColorStop(0.68, '#100d2966');
      shade.addColorStop(1, '#090819fd');
      this.box(-18, -86, 83, 87, shade);
      const proximity = ease(1 - Math.abs(head + 34 - portal) / 168);
      c.globalAlpha = 0.45 + proximity * 0.55;
      this.glow(21, -89, 32 + proximity * 38, '#ffc36d96');
      c.globalAlpha = 1;
      this.stamp('cove', -18, 225, 704);
      c.restore();
    }
  }
  stamp(name: string, x: number, bottom: number, width: number) {
    const img = this.art.get(name + '.png');
    if (!img) return false;
    const h = (width * img.height) / img.width;
    this.c.drawImage(img, x, bottom - h, width, h);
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
      this.glow(0, -99, 130, rail ? '#df82743d' : '#4abcbf3b');
      this.label(rail ? '✦   NIGHT LINE   ✦' : '✦   SOUL CITY   ✦', 0, -145, 16, 252, gold);
      this.label(rail ? 'Starlight Express' : 'Moonlight Bay', 0, -88, 35, 297, '#fff1ce');
      this.label(rail ? 'LAST TRAIN  •  MIDNIGHT' : 'SCENIC ROUTE   ↗', 0, -43, 17, 268, ice);
    }
    for (const dx of [-120, 0, 120]) {
      this.box(dx - 3, -216, 6, 18, ink);
      this.path(ink, 0, dx - 13, -218, dx + 13, -218, dx + 20, -205, dx - 20, -205);
      this.box(dx - 15, -205, 30, 3, '#ffe2af');
      this.glow(dx, -201, 36, '#ffd5868b');
    }
    c.restore();
  }
  traffic(w: number, t: number) {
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
          const { sheet, index, rect, scale } = vehicle(i, dir, this.seed);
          const fleet = this.art.get(sheet + '.png');
          if (!fleet) continue;
          const [sx, sy, sw, sh] = rect;
          const width = lane.width * scale,
            height = (width * sh) / sw;
          const y = 1080 - lane.groundOffset;
          c.save();
          c.translate(x, y);
          c.scale(-dir, 1);
          this.oval(0, -2, width * 0.5, 6, '#09061699');
          c.save();
          const wet = this.weather === 'rain';
          c.scale(1, wet ? 0.15 : 0.075);
          this.glow(-width * 0.68, 0, width * 0.61, wet ? '#ffdf9899' : '#ffdc9649');
          if (wet) this.glow(width * 0.51, 0, width * 0.38, '#ff436599');
          c.restore();
          if (sheet === 'visitors' && index === 6) {
            c.translate(0, -10 - 4 * Math.sin(t * 2));
            this.glow(0, 4, 48, '#49d8ff88');
          }
          c.drawImage(fleet, sx, sy, sw, sh, -width / 2, -height, width, height);
          this.glow(-width * 0.46, -19, 40, '#ffeab899');
          this.oval(-width * 0.46, -19, 3, 3, '#fff5d3');
          this.glow(width * 0.46, -20, 21, '#ff414691');
          const location = x + t * plan.speed;
          const pole = Math.floor((location - 22) / 360);
          for (const k of [pole, pole + 1]) {
            const lamp = streetLamp(k);
            if (!lamp) continue;
            const light = 1 - Math.abs(location - lamp.bulb) / 106;
            if (light > 0) {
              c.globalAlpha = light * 0.32 * lampPower(t, k, this.seed) * (1 - this.daylight);
              this.glow(0, -height, 87, '#ffaf59dd');
            }
          }
          c.restore();
        }
      }
    }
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
      const zone = district(Math.floor(pos / spacing));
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
        d = district(Math.floor((k * 360) / spacing));
      if (d === 'downtown' && mod(k * 360, spacing) < block) {
        if (this.weather === 'rain')
          this.wetReflection(x + 175, ['#ff639c', '#74ccff', '#ffb451'][mod(k, 3)]);
        const extent = mod(k, 18) === 3 ? 112 : 210;
        const walk = mod(this.time * 22 + k * 75, 2 * extent);
        const offset = walk < extent ? walk : 2 * extent - walk;
        this.person(x + 39 + offset, 962, k);
        if (k % 2) this.person(x + 63 + offset, 964, k + 4);
        const prop = ['sp-hotdog', 'sp-hydrant', 'sp-mailbox', 'sp-newsstand'][mod(k, 4)];
        if (k % 3 === 0) this.stamp(prop, x + 148, 965, [74, 21, 28, 68][mod(k, 4)]);
      }
      const lamp = streetLamp(k);
      if (!lamp) continue;
      const { kind, scale, top, bulb } = lamp;
      const rect = plan.lamps[kind];
      const b = bulb - s;
      this.cutout('lamps', rect, x + [0, 100, 128][kind] * scale, 957, rect[2] * scale);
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
