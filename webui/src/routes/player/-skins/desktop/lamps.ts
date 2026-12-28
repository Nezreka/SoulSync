/** the monitor's flat pictures: lamps, a tube with the wave on it, stars */

import { dim } from './colours';
import { dice, OldScreen } from './screen';
import { Bars, type OldSound } from './sound';

const clamp = (v: number, low: number, high: number) => Math.min(high, Math.max(low, v));

/** rows of little lamps, green to yellow to red, with the last peak left hanging */
export class Lamps extends OldScreen {
  private readonly cols = clamp(Math.floor(this.w / 9), 8, 28);
  private readonly rows = clamp(Math.floor(this.h / 6), 8, 40);
  private readonly bars = new Bars(this.cols);

  step(sound: OldSound, dt: number) {
    const { cols, rows, bars } = this;
    bars.step(sound.bands, dt);
    this.px.fill(0);
    const cw = Math.floor(this.w / cols);
    const ch = Math.floor(this.h / rows);
    const left = (this.w - cw * cols) >> 1;
    const top = (this.h - ch * rows) >> 1;
    for (let c = 0; c < cols; c++) {
      const lit = Math.floor(bars.at[c] * rows + 0.5);
      const peak = Math.floor(bars.peak[c] * rows + 0.5) - 1;
      for (let r = 0; r < rows; r++) {
        const high = r / rows;
        const colour = high > 0.86 ? 0xf23a24 : high > 0.66 ? 0xf2e21c : 0x10e42c;
        const on = r < lit || (r === peak && r > 0);
        this.box(
          left + c * cw + 1,
          top + (rows - 1 - r) * ch + 1,
          cw - 1,
          ch - 1,
          on ? colour : dim(colour, 0.17),
        );
      }
    }
  }
}

/** the wave itself on a green tube, with the squares behind it. the last ones glow on a little */
export class Scope extends OldScreen {
  private readonly glow = new Float32Array(this.w * this.h);

  step(sound: OldSound, dt: number) {
    const { w, h, glow, px } = this;
    const fade = clamp(1 - dt * 9, 0, 1);
    for (let i = 0; i < glow.length; i++) glow[i] *= fade;
    const n = sound.wave.length;
    let before = h >> 1;
    for (let x = 0; x < w; x++) {
      const v = n ? sound.wave[Math.floor((x * (n - 1)) / Math.max(1, w - 1))] : 0;
      const y = clamp(Math.floor(h / 2 - clamp(v, -1, 1) * h * 0.44), 0, h - 1);
      for (let yy = Math.min(y, before); yy <= Math.max(y, before); yy++) {
        glow[yy * w + x] = 1;
        if (yy + 1 < h) glow[(yy + 1) * w + x] = Math.max(glow[(yy + 1) * w + x], 0.45);
      }
      before = y;
    }
    const sx = Math.max(8, w >> 3);
    const sy = Math.max(8, h >> 3);
    for (let y = 0; y < h; y++)
      for (let x = 0; x < w; x++) {
        const i = y * w + x;
        const line = (x - (w >> 1)) % sx === 0 || (y - (h >> 1)) % sy === 0;
        const g = Math.max(glow[i], line ? 0.22 : 0.05);
        px[i] =
          (Math.floor(glow[i] * glow[i] * 110) << 16) |
          (Math.floor(g * 255) << 8) |
          Math.floor(g * 70);
      }
  }
}

/** stars coming at you, faster the more bass there is, and a jump on a beat */
export class Stars extends OldScreen {
  private readonly r = dice(7);
  private readonly n = clamp(Math.floor((this.w * this.h) / 130), 60, 420);
  private readonly x = Float32Array.from({ length: this.n }, () => this.r.next() * 2 - 1);
  private readonly y = Float32Array.from({ length: this.n }, () => this.r.next() * 2 - 1);
  private readonly z = Float32Array.from({ length: this.n }, () => this.r.next() * 0.98 + 0.02);
  private speed = 0.1;

  step(sound: OldSound, dt: number) {
    const { w, h, x, y, z, r } = this;
    const to = 0.1 + sound.bass * 0.9 + sound.loud * 0.35;
    this.speed += (to - this.speed) * clamp(dt * (to > this.speed ? 9 : 2.2), 0, 1);
    if (sound.beat) this.speed += 0.35;
    this.px.fill(0);
    const half = Math.max(w, h) / 2;
    for (let i = 0; i < this.n; i++) {
      const was = z[i];
      z[i] -= dt * this.speed;
      if (z[i] < 0.02) {
        x[i] = r.next() * 2 - 1;
        y[i] = r.next() * 2 - 1;
        z[i] = 1;
        continue;
      }
      const sx = w / 2 + (x[i] / z[i]) * half;
      const sy = h / 2 + (y[i] / z[i]) * half;
      if (sx < 0 || sy < 0 || sx >= w || sy >= h) {
        z[i] = 0;
        continue;
      }
      const near = 1 - z[i];
      const c = dim(
        i % 9 === 0 ? 0x9cc4ff : i % 13 === 0 ? 0xffd9a0 : 0xffffff,
        0.25 + near * 0.75,
      );
      // a fast one leaves a line behind it
      const fx = w / 2 + (x[i] / was) * half;
      const fy = h / 2 + (y[i] / was) * half;
      const long = Math.min(40, Math.floor(Math.max(Math.abs(sx - fx), Math.abs(sy - fy))));
      for (let k = 1; k <= long; k++)
        this.dot(
          Math.floor(sx + ((fx - sx) * k) / long),
          Math.floor(sy + ((fy - sy) * k) / long),
          dim(c, 0.55 * (1 - k / (long + 1))),
        );
      const big = near > 0.86 ? 3 : near > 0.6 ? 2 : 1;
      this.box(Math.floor(sx), Math.floor(sy), big, big, c);
    }
  }
}
