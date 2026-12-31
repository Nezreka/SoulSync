/** the monitor's deep pictures: pipes through a dark room, and covers flying past */

import type { OldSound } from './sound';

import { dim } from './colours';
import { dice, OldScreen } from './screen';

const clamp = (v: number, low: number, high: number) => Math.min(high, Math.max(low, v));

const UP = 4;
const DEEP = 7;
const AWAY = 9;
const THICK = 0.2;
const JOINT = 0.32;
const DX = [1, -1, 0, 0, 0, 0];
const DY = [0, 0, 1, -1, 0, 0];
const DZ = [0, 0, 0, 0, 1, -1];

interface Head {
  x: number;
  y: number;
  z: number;
  d: number;
  colour: number;
  gone: number;
  drawn: number;
}

const key = (x: number, y: number, z: number) => (x + 50) * 10_000 + (y + 50) * 100 + z;

/**
 * pipes that grow through a dark room, a turn on every beat. with the bass
 * they grow fast. when it's full it melts away and starts over.
 */
export class Pipes extends OldScreen {
  private readonly r = dice(5);
  private readonly deep = new Float32Array(this.w * this.h).fill(Infinity);
  private readonly taken = new Set<number>();
  // a wide glass gets a wide room, a tall one a tall room
  private readonly across = clamp(Math.floor((UP * this.w) / this.h), 3, 9);
  private readonly up = clamp(Math.floor((UP * this.h) / this.w), UP, 9);
  private readonly full = 26 * Math.max(this.across, this.up) + 60;
  private heads: Head[] = [];
  private made = 0;
  private hue = 0;
  private melting = 0;

  private empty() {
    this.px.fill(0);
    this.deep.fill(Infinity);
    this.taken.clear();
    this.heads = [];
    this.made = 0;
    this.melting = 0;
  }

  private open(x: number, y: number, z: number) {
    return (
      Math.abs(x) <= this.across &&
      Math.abs(y) <= this.up &&
      z >= 0 &&
      z <= DEEP &&
      !this.taken.has(key(x, y, z))
    );
  }

  step(sound: OldSound, dt: number) {
    if (this.melting > 0) {
      // a handful of dots more goes dark every picture
      this.melting -= dt;
      const n = Math.floor(this.w * this.h * dt * 3.2);
      for (let i = 0; i < n; i++) this.px[this.r.int(0, this.px.length)] = 0;
      if (this.melting <= 0) this.empty();
      return;
    }
    while (this.heads.length < 3 && this.start());
    if (!this.heads.length || this.made > this.full) {
      this.melting = 1.5;
      return;
    }
    const by = dt * (2.2 + sound.bass * 11 + sound.loud * 3);
    for (const head of this.heads) this.grow(head, by, sound.beat);
  }

  private start() {
    const { r, across, up } = this;
    for (let n = 0; n < 40; n++) {
      const x = r.int(-across, across + 1);
      const y = r.int(-up, up + 1);
      const z = r.int(0, DEEP + 1);
      const d = r.int(0, 6);
      if (!this.open(x, y, z) || !this.open(x + DX[d], y + DY[d], z + DZ[d])) continue;
      this.taken.add(key(x, y, z)).add(key(x + DX[d], y + DY[d], z + DZ[d]));
      const colour = this.colours[this.hue++ % this.colours.length];
      this.ball(x, y, z, JOINT, colour);
      this.heads.push({ x, y, z, d, colour, gone: 0, drawn: 0 });
      return true;
    }
    return false;
  }

  private grow(head: Head, by: number, turn: boolean) {
    head.gone += by;
    while (head.drawn < Math.min(head.gone, 1)) {
      const t = head.drawn;
      this.ball(
        head.x + DX[head.d] * t,
        head.y + DY[head.d] * t,
        head.z + DZ[head.d] * t,
        THICK,
        head.colour,
      );
      head.drawn += THICK / 6;
    }
    if (head.gone < 1) return;
    head.gone = Math.min(0.5, head.gone - 1);
    head.drawn = 0;
    head.x += DX[head.d];
    head.y += DY[head.d];
    head.z += DZ[head.d];
    this.made++;
    const ways = [0, 1, 2, 3, 4, 5].filter((d) =>
      this.open(head.x + DX[d], head.y + DY[d], head.z + DZ[d]),
    );
    if (!ways.length) {
      this.ball(head.x, head.y, head.z, JOINT, head.colour);
      this.heads = this.heads.filter((h) => h !== head);
      return;
    }
    let next = head.d;
    if (!ways.includes(head.d) || turn || this.r.int(0, 4) === 0) {
      const others = ways.filter((d) => d !== head.d);
      const from = others.length ? others : ways;
      next = from[this.r.int(0, from.length)];
    }
    if (next !== head.d) this.ball(head.x, head.y, head.z, JOINT, head.colour);
    head.d = next;
    this.taken.add(key(head.x + DX[next], head.y + DY[next], head.z + DZ[next]));
  }

  /** a pipe is balls, one close behind the other: what's nearer covers what's behind it by itself */
  private ball(x: number, y: number, z: number, size: number, colour: number) {
    const { w, h, deep, px } = this;
    const far = z + AWAY;
    const f = Math.min(w / (2 * (this.across + 0.4)), h / (2 * (this.up + 0.4))) * AWAY;
    const cx = w / 2 + (x * f) / far;
    const cy = h / 2 + (y * f) / far;
    const rad = (size * f) / far;
    const fog = 1 - (z / DEEP) * 0.45;
    for (let sy = Math.max(0, Math.floor(cy - rad)); sy <= Math.min(h - 1, cy + rad); sy++)
      for (let sx = Math.max(0, Math.floor(cx - rad)); sx <= Math.min(w - 1, cx + rad); sx++) {
        const nx = (sx + 0.5 - cx) / rad;
        const ny = (sy + 0.5 - cy) / rad;
        const rest = 1 - nx * nx - ny * ny;
        if (rest <= 0) continue;
        const nz = Math.sqrt(rest);
        const d = far - nz * size;
        const i = sy * w + sx;
        if (d >= deep[i]) continue;
        deep[i] = d;
        const light = Math.max(0, -nx * 0.45 - ny * 0.6 + nz * 0.66);
        const shine = 190 * light ** 8 * fog;
        const k = (0.2 + light * 0.8) * fog;
        const one = (s: number) =>
          Math.min(255, Math.floor(((colour >> s) & 255) * k + shine)) << s;
        px[i] = one(16) | one(8) | one(0);
      }
  }
}

interface Flying {
  x: number;
  y: number;
  z: number;
  what: number;
}

/** the covers of the queue, flying out of the dark and past you */
export class FlyingCovers extends OldScreen {
  private readonly r = dice(3);
  private count = 0;
  private speed = 0.1;
  private readonly all = Array.from({ length: 22 }, (_, i) =>
    this.put({ x: 0, y: 0, z: 0, what: 0 }, (i + 1) / 22),
  );

  private put(o: Flying, z: number) {
    // not straight at you: one that fills the glass hides the rest
    do {
      o.x = this.r.next() * 2 - 1;
      o.y = this.r.next() * 2 - 1;
    } while (o.x * o.x + o.y * o.y < 0.2);
    // as wide and as high as the glass, or half of them pass over it
    o.x *= (0.75 * this.w) / Math.max(this.w, this.h);
    o.y *= (0.75 * this.h) / Math.max(this.w, this.h);
    o.z = z;
    o.what = this.count++;
    return o;
  }

  step(sound: OldSound, dt: number) {
    const { w, h } = this;
    const to = 0.1 + sound.bass * 0.5 + sound.loud * 0.2;
    this.speed += (to - this.speed) * clamp(dt * (to > this.speed ? 8 : 2), 0, 1);
    if (sound.beat) this.speed += 0.18;
    this.px.fill(0);
    const half = Math.max(w, h) / 2;
    for (const o of this.all) {
      o.z -= dt * this.speed;
      if (o.z < 0.09) this.put(o, 1);
    }
    for (const o of this.all.toSorted((a, b) => b.z - a.z)) {
      const cx = w / 2 + (o.x / o.z) * half * 0.9;
      const cy = h / 2 + (o.y / o.z) * half * 0.9;
      const size = Math.floor((half * 0.17) / o.z);
      if (size < 2 || cx + size < 0 || cy + size < 0 || cx - size >= w || cy - size >= h) continue;
      const k = clamp((1.05 - o.z) * 2.4, 0, 1);
      const p = this.pictures.length ? this.pictures[o.what % this.pictures.length] : null;
      const plain = this.colours[o.what % this.colours.length];
      const side = size * 2;
      const left = Math.floor(cx) - size;
      const top = Math.floor(cy) - size;
      for (let yy = Math.max(0, -top); yy < Math.min(side, h - top); yy++)
        for (let xx = Math.max(0, -left); xx < Math.min(side, w - left); xx++) {
          const edge = !xx || !yy || xx === side - 1 || yy === side - 1;
          const c = edge
            ? 0xe8e8e8
            : p
              ? p.px[Math.floor((yy * p.h) / side) * p.w + Math.floor((xx * p.w) / side)]
              : plain;
          this.px[(top + yy) * w + left + xx] = dim(c, k);
        }
    }
  }
}
