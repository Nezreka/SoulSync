/** a picture that moves to the music, dot by dot. nothing but numbers, so it's
 *  drawn the same everywhere */

import type { OldSound } from './sound';

/** a cover, small and in few colours */
export interface OldPicture {
  w: number;
  h: number;
  px: Uint32Array;
}

/** the same numbers every time for the same start (mulberry32) */
export function dice(seed: number) {
  let a = seed >>> 0;
  const next = () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
  return {
    /** 0 to 1 */
    next,
    /** ``from`` up to, not with, ``to`` */
    int: (from: number, to: number) => from + Math.floor(next() * (to - from)),
  };
}

export abstract class OldScreen {
  readonly px: Uint32Array;

  /** the covers of the queue, the one playing first. they come when they're loaded */
  pictures: readonly OldPicture[] = [];

  /** what's painted in a colour of its own takes one of these */
  colours: readonly number[] = [0xe23b3b, 0x2fb344, 0x3b6fe2, 0xe2b93b, 0xb23be2, 0x2fc4c4];

  constructor(
    readonly w: number,
    readonly h: number,
  ) {
    this.px = new Uint32Array(w * h);
  }

  /** ``dt`` seconds later */
  abstract step(sound: OldSound, dt: number): void;

  protected dot(x: number, y: number, c: number) {
    if (x >= 0 && y >= 0 && x < this.w && y < this.h) this.px[y * this.w + x] = c;
  }

  protected box(x: number, y: number, bw: number, bh: number, c: number) {
    const left = Math.max(0, x);
    const right = Math.min(this.w, x + bw);
    if (right <= left) return;
    for (let yy = Math.max(0, y); yy < Math.min(this.h, y + bh); yy++)
      this.px.fill(c, yy * this.w + left, yy * this.w + right);
  }
}
